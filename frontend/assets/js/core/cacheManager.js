/**
 * Nexus ERP Centralized Cache Manager (Vanilla JS)
 *
 * Features:
 * - User & role partitioned keys (prevents cross-user data leakage)
 * - Tiered TTLs per ERP data domain (Master, Employees, Purchase, Inventory, Accounts, Projects)
 * - Stale-While-Revalidate (SWR) semantics: returns cached data immediately while signaling background refresh
 * - Bounded LRU memory cache + optional safe IndexedDB persistence for non-sensitive Master reference data only
 * - Strict security exclusion: never caches auth, tokens, passwords, PDFs, downloads, or exports
 * - Per-module UI view state preservation (filters, search, sorting, pagination) across navigation
 */
(function (window) {
  'use strict';

  const MAX_MEMORY_ENTRIES = 350;
  const IDB_NAME = 'nexus_erp_ref_cache_v1';
  const IDB_STORE = 'master_entries';
  const IDB_MAX_BYTES_PER_ENTRY = 512 * 1024; // 512 KB cap per entry

  // Tiered TTL policy by ERP module / data volatility (in milliseconds)
  const CACHE_TIERS = {
    master: {
      name: 'master',
      freshMs: 300 * 1000,      // 5 minutes fresh
      staleMs: 1800 * 1000,     // 30 minutes SWR window
      persistIdb: true          // Safe non-sensitive master/reference lists
    },
    employees: {
      name: 'employees',
      freshMs: 120 * 1000,      // 2 minutes fresh
      staleMs: 600 * 1000,      // 10 minutes SWR window
      persistIdb: false
    },
    purchase: {
      name: 'purchase',
      freshMs: 25 * 1000,       // 25 seconds fresh (operational)
      staleMs: 300 * 1000,      // 5 minutes SWR window
      persistIdb: false
    },
    inventory: {
      name: 'inventory',
      freshMs: 20 * 1000,       // 20 seconds fresh (high-churn stock)
      staleMs: 300 * 1000,
      persistIdb: false
    },
    accounts: {
      name: 'accounts',
      freshMs: 30 * 1000,       // 30 seconds fresh
      staleMs: 300 * 1000,
      persistIdb: false
    },
    projects: {
      name: 'projects',
      freshMs: 30 * 1000,       // 30 seconds fresh
      staleMs: 300 * 1000,
      persistIdb: false
    },
    default: {
      name: 'default',
      freshMs: 30 * 1000,
      staleMs: 300 * 1000,
      persistIdb: false
    }
  };

  const _memoryCache = new Map();
  const _viewStateStore = new Map();
  const _prefixEpochs = new Map();
  let _globalMutationEpoch = 0;
  let _activeUserPartition = null;
  let _idbPromise = null;

  function _extractEpochPrefix(urlOrEndpoint) {
    const norm = _normalizeEndpoint(urlOrEndpoint).toLowerCase().split('?')[0];
    const segs = norm.split('/').filter(Boolean);
    return segs.length ? '/' + segs.slice(0, 2).join('/') : '/';
  }

  function getMutationEpoch(urlOrEndpoint) {
    const prefix = _extractEpochPrefix(urlOrEndpoint);
    return _globalMutationEpoch + (_prefixEpochs.get(prefix) || 0);
  }

  function bumpMutationEpoch(prefix) {
    if (!prefix || prefix === '/') {
      _globalMutationEpoch += 1;
      return _globalMutationEpoch;
    }
    const normPrefix = _extractEpochPrefix(prefix);
    const next = (_prefixEpochs.get(normPrefix) || 0) + 1;
    _prefixEpochs.set(normPrefix, next);
    return _globalMutationEpoch + next;
  }

  function _clone(val) {
    if (val === null || val === undefined || typeof val !== 'object') return val;
    try {
      if (typeof structuredClone === 'function') return structuredClone(val);
    } catch (_) {}
    try {
      return JSON.parse(JSON.stringify(val));
    } catch (_) {
      return val;
    }
  }

  function _normalizeEndpoint(urlOrEndpoint) {
    if (!urlOrEndpoint) return '';
    let s = String(urlOrEndpoint).trim();
    try {
      if (s.startsWith('http://') || s.startsWith('https://')) {
        const u = new URL(s);
        s = u.pathname + u.search;
      }
    } catch (_) {}
    const apiIdx = s.indexOf('/api/v1');
    if (apiIdx !== -1) {
      s = s.slice(apiIdx + '/api/v1'.length);
    }
    if (!s.startsWith('/')) s = '/' + s;
    return s;
  }

  function isCacheableEndpoint(urlOrEndpoint) {
    const norm = _normalizeEndpoint(urlOrEndpoint).toLowerCase();
    if (!norm || norm === '/') return false;
    // Strict security & binary exclusions: never cache auth, secrets, streams, or files
    if (
      norm.includes('/auth/') ||
      norm.includes('/health') ||
      norm.includes('/realtime/') ||
      norm.includes('/download') ||
      norm.includes('/export') ||
      norm.includes('/pdf') ||
      norm.includes('/template') ||
      norm.includes('/document/')
    ) {
      return false;
    }
    return true;
  }

  function resolveTier(urlOrEndpoint) {
    const norm = _normalizeEndpoint(urlOrEndpoint).toLowerCase();
    if (norm.startsWith('/master/employees') || norm.startsWith('/employee-subdetails') || norm.startsWith('/hr-compliance')) {
      return CACHE_TIERS.employees;
    }
    if (
      norm.startsWith('/master/') ||
      norm.startsWith('/customer/indus/') ||
      norm.startsWith('/companies') ||
      norm.startsWith('/transport')
    ) {
      return CACHE_TIERS.master;
    }
    if (norm.startsWith('/purchase/inventory') || norm.startsWith('/purchase/min') || norm.startsWith('/purchase/mrn') ||
        norm.startsWith('/commercial/wh/') || norm.startsWith('/commercial/infra/') ||
        norm.startsWith('/commercial/stn') || norm.startsWith('/commercial/srn')) {
      return CACHE_TIERS.inventory;
    }
    if (norm.startsWith('/purchase/')) {
      return CACHE_TIERS.purchase;
    }
    if (norm.startsWith('/accounts/') || norm.startsWith('/commercial/invoice') || norm.startsWith('/commercial/receivable')) {
      return CACHE_TIERS.accounts;
    }
    if (norm.startsWith('/commercial/')) {
      return CACHE_TIERS.projects;
    }
    return CACHE_TIERS.default;
  }

  function getUserPartition() {
    try {
      if (typeof window !== 'undefined' && window.sessionStorage) {
        const raw = window.sessionStorage.getItem('nexus_user');
        const role = window.sessionStorage.getItem('nexus_role') || '';
        if (raw) {
          const parsed = JSON.parse(raw);
          const uid = parsed.user_uid || parsed.id || parsed.email || parsed.username || 'anon';
          const effectiveRole = parsed.role || role || 'user';
          const org = parsed.company_name || parsed.organization || 'default';
          const partition = `u:${uid}|r:${effectiveRole}|o:${org}`;
          if (_activeUserPartition && _activeUserPartition !== partition) {
            // Authenticated user changed in this tab: immediately purge previous user's cache
            _memoryCache.clear();
            _viewStateStore.clear();
          }
          _activeUserPartition = partition;
          return partition;
        }
      }
    } catch (_) {}
    return _activeUserPartition || 'u:anon|r:none|o:default';
  }

  function buildCacheKey(method, urlOrEndpoint, kind) {
    const partition = getUserPartition();
    const norm = _normalizeEndpoint(urlOrEndpoint);
    const m = String(method || 'GET').toUpperCase();
    const k = kind ? `${kind}:` : '';
    return `${partition}::${k}${m}:${norm}`;
  }

  // ---------------------------------------------------------------------------
  // Optional IndexedDB persistence (strictly for non-sensitive Master ref data)
  // ---------------------------------------------------------------------------
  function _openIdb() {
    if (_idbPromise) return _idbPromise;
    if (typeof window === 'undefined' || !window.indexedDB) {
      return Promise.resolve(null);
    }
    _idbPromise = new Promise((resolve) => {
      try {
        const req = window.indexedDB.open(IDB_NAME, 1);
        req.onupgradeneeded = (e) => {
          const db = e.target.result;
          if (!db.objectStoreNames.contains(IDB_STORE)) {
            db.createObjectStore(IDB_STORE, { keyPath: 'key' });
          }
        };
        req.onsuccess = (e) => resolve(e.target.result);
        req.onerror = () => resolve(null);
      } catch (_) {
        resolve(null);
      }
    });
    return _idbPromise;
  }

  async function _idbPut(key, entry) {
    try {
      const serialized = JSON.stringify(entry.data);
      if (!serialized || serialized.length > IDB_MAX_BYTES_PER_ENTRY) return;
      const db = await _openIdb();
      if (!db) return;
      const tx = db.transaction(IDB_STORE, 'readwrite');
      tx.objectStore(IDB_STORE).put({
        key,
        partition: entry.partition,
        endpoint: entry.endpoint,
        tierName: entry.tierName,
        cachedAt: entry.cachedAt,
        data: entry.data
      });
    } catch (_) {}
  }

  async function _idbGet(key) {
    try {
      const db = await _openIdb();
      if (!db) return null;
      return await new Promise((resolve) => {
        const tx = db.transaction(IDB_STORE, 'readonly');
        const req = tx.objectStore(IDB_STORE).get(key);
        req.onsuccess = () => resolve(req.result || null);
        req.onerror = () => resolve(null);
      });
    } catch (_) {
      return null;
    }
  }

  async function _idbDeleteByPredicate(predicateFn) {
    try {
      const db = await _openIdb();
      if (!db) return;
      const tx = db.transaction(IDB_STORE, 'readwrite');
      const store = tx.objectStore(IDB_STORE);
      const req = store.openCursor();
      req.onsuccess = (e) => {
        const cursor = e.target.result;
        if (!cursor) return;
        if (predicateFn(cursor.value)) {
          cursor.delete();
        }
        cursor.continue();
      };
    } catch (_) {}
  }

  async function _idbClearAll() {
    try {
      const db = await _openIdb();
      if (!db) return;
      const tx = db.transaction(IDB_STORE, 'readwrite');
      tx.objectStore(IDB_STORE).clear();
    } catch (_) {}
  }

  // ---------------------------------------------------------------------------
  // Core Memory Cache Operations
  // ---------------------------------------------------------------------------
  function _evictIfNeeded() {
    while (_memoryCache.size > MAX_MEMORY_ENTRIES) {
      const oldestKey = _memoryCache.keys().next().value;
      if (oldestKey === undefined) break;
      _memoryCache.delete(oldestKey);
    }
  }

  function get(urlOrEndpoint, options = {}) {
    if (!isCacheableEndpoint(urlOrEndpoint)) {
      return { status: 'miss', data: null, tier: CACHE_TIERS.default };
    }
    const method = options.method || 'GET';
    const kind = options.kind || 'api';
    const key = buildCacheKey(method, urlOrEndpoint, kind);
    const tier = resolveTier(urlOrEndpoint);
    const entry = _memoryCache.get(key);

    if (!entry) {
      return { status: 'miss', data: null, key, tier };
    }

    const ageMs = Date.now() - entry.cachedAt;
    if (ageMs > tier.staleMs) {
      _memoryCache.delete(key);
      return { status: 'miss', data: null, key, tier };
    }

    // Touch LRU order
    _memoryCache.delete(key);
    _memoryCache.set(key, entry);

    const status = (ageMs <= tier.freshMs && !entry.forceStale) ? 'fresh' : 'stale';
    return {
      status,
      data: options.raw ? entry.data : _clone(entry.data),
      cachedAt: entry.cachedAt,
      ageMs,
      key,
      tier
    };
  }

  async function getWithPersistentFallback(urlOrEndpoint, options = {}) {
    const mem = get(urlOrEndpoint, options);
    if (mem.status !== 'miss') return mem;
    const tier = resolveTier(urlOrEndpoint);
    if (!tier.persistIdb) return mem;

    const method = options.method || 'GET';
    const kind = options.kind || 'api';
    const key = buildCacheKey(method, urlOrEndpoint, kind);
    const persisted = await _idbGet(key);
    if (!persisted) return mem;

    const ageMs = Date.now() - (persisted.cachedAt || 0);
    if (ageMs > tier.staleMs) {
      return mem;
    }

    // Hydrate into memory as stale so UI renders immediately and revalidates in background
    const entry = {
      key,
      partition: persisted.partition,
      endpoint: persisted.endpoint,
      tierName: tier.name,
      cachedAt: persisted.cachedAt,
      forceStale: true,
      data: persisted.data
    };
    _memoryCache.set(key, entry);
    _evictIfNeeded();
    return {
      status: 'stale',
      data: options.raw ? entry.data : _clone(entry.data),
      cachedAt: entry.cachedAt,
      ageMs,
      key,
      tier
    };
  }

  function set(urlOrEndpoint, data, options = {}) {
    if (!isCacheableEndpoint(urlOrEndpoint) || data === undefined) return false;
    // Prevent stale in-flight GET / SWR background refresh from overwriting newer mutations
    if (options.expectedEpoch !== undefined && getMutationEpoch(urlOrEndpoint) !== options.expectedEpoch) {
      return false;
    }
    const method = options.method || 'GET';
    const kind = options.kind || 'api';
    const key = buildCacheKey(method, urlOrEndpoint, kind);
    const norm = _normalizeEndpoint(urlOrEndpoint);
    const tier = resolveTier(norm);
    const entry = {
      key,
      partition: getUserPartition(),
      endpoint: norm,
      tierName: tier.name,
      cachedAt: Date.now(),
      forceStale: false,
      data: options.raw ? data : _clone(data)
    };
    if (_memoryCache.has(key)) _memoryCache.delete(key);
    _memoryCache.set(key, entry);
    _evictIfNeeded();

    if (tier.persistIdb && kind === 'api') {
      _idbPut(key, entry);
    }
    return true;
  }

  function invalidatePrefix(prefix, options = {}) {
    bumpMutationEpoch(prefix);
    if (!prefix) {
      clearAll(options.clearIdb !== false);
      return 0;
    }
    const target = _normalizeEndpoint(prefix).toLowerCase();
    let count = 0;
    for (const [k, entry] of _memoryCache.entries()) {
      const ep = (entry.endpoint || '').toLowerCase();
      if (ep.startsWith(target) || ep.includes(target)) {
        if (options.markStaleOnly) {
          entry.forceStale = true;
        } else {
          _memoryCache.delete(k);
        }
        count++;
      }
    }
    if (!options.markStaleOnly) {
      _idbDeleteByPredicate((val) => {
        const ep = String((val && val.endpoint) || '').toLowerCase();
        return ep.startsWith(target) || ep.includes(target);
      });
    }
    return count;
  }

  function forEachMatching(prefix, callback) {
    const target = _normalizeEndpoint(prefix).toLowerCase();
    for (const [k, entry] of _memoryCache.entries()) {
      const ep = (entry.endpoint || '').toLowerCase();
      if (ep.startsWith(target) || ep.includes(target)) {
        callback(entry, k);
      }
    }
  }

  function clearAll(clearIdb = true) {
    _globalMutationEpoch += 1;
    _prefixEpochs.clear();
    _memoryCache.clear();
    _viewStateStore.clear();
    _activeUserPartition = null;
    if (clearIdb) {
      _idbClearAll();
    }
  }

  // ---------------------------------------------------------------------------
  // Module View State Preservation (filters, search, sort, pagination)
  // ---------------------------------------------------------------------------
  function saveViewState(moduleKey, state) {
    if (!moduleKey || !state) return;
    const partition = getUserPartition();
    _viewStateStore.set(`${partition}::view::${moduleKey}`, {
      savedAt: Date.now(),
      state: _clone(state)
    });
  }

  function getViewState(moduleKey) {
    if (!moduleKey) return null;
    const partition = getUserPartition();
    const entry = _viewStateStore.get(`${partition}::view::${moduleKey}`);
    return entry ? _clone(entry.state) : null;
  }

  function getStats() {
    const byTier = {};
    for (const entry of _memoryCache.values()) {
      byTier[entry.tierName] = (byTier[entry.tierName] || 0) + 1;
    }
    return {
      entries: _memoryCache.size,
      maxEntries: MAX_MEMORY_ENTRIES,
      partition: getUserPartition(),
      byTier,
      savedViews: _viewStateStore.size
    };
  }

  window.NexusCache = {
    CACHE_TIERS,
    isCacheableEndpoint,
    resolveTier,
    getUserPartition,
    buildCacheKey,
    normalizeEndpoint: _normalizeEndpoint,
    get,
    getWithPersistentFallback,
    set,
    getMutationEpoch,
    bumpMutationEpoch,
    invalidatePrefix,
    forEachMatching,
    clearAll,
    saveViewState,
    getViewState,
    getStats
  };
})(window);
