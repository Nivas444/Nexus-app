/**
 * Nexus ERP Centralized Cache Invalidation & Surgical Patching Manager
 *
 * Responsibilities:
 * - Relationship-aware invalidation: mutating a record invalidates ONLY affected
 *   endpoints & dependent summaries (never wipes the entire ERP cache).
 * - Surgical in-place cache patching for real-time INSERT / UPDATE / DELETE events
 *   with record-ID deduplication.
 * - Optimistic concurrency conflict detection helper (HTTP 409 / stale version).
 */
(function (window) {
  'use strict';

  // Module/endpoint relationship graph: mutating key prefix invalidates listed related prefixes
  const INVALIDATION_GRAPH = [
    { match: '/purchase/pr', targets: ['/purchase/pr', '/purchase/rfq'] },
    { match: '/purchase/rfq', targets: ['/purchase/rfq', '/purchase/pr', '/purchase/po'] },
    { match: '/purchase/po', targets: ['/purchase/po', '/purchase/min', '/purchase/mrn', '/accounts/purchase', '/accounts/payments'] },
    { match: '/purchase/inventory', targets: ['/purchase/inventory', '/purchase/min', '/purchase/mrn', '/purchase/po'] },
    { match: '/purchase/min', targets: ['/purchase/min', '/purchase/inventory', '/purchase/po'] },
    { match: '/purchase/mrn', targets: ['/purchase/mrn', '/purchase/inventory', '/purchase/po'] },
    { match: '/purchase/payment', targets: ['/purchase/payment', '/accounts/payments', '/accounts/purchase', '/accounts/bank'] },
    { match: '/purchase/transport-payment', targets: ['/purchase/transport-payment', '/accounts/payments', '/accounts/bank'] },

    { match: '/commercial/projects', targets: ['/commercial/projects', '/commercial/jms', '/commercial/invoice', '/commercial/receivable'] },
    { match: '/commercial/jms', targets: ['/commercial/jms', '/commercial/projects', '/commercial/invoice'] },
    { match: '/commercial/invoice', targets: ['/commercial/invoice', '/commercial/receivable', '/accounts/'] },
    { match: '/commercial/receivable', targets: ['/commercial/receivable', '/commercial/invoice', '/accounts/'] },
    { match: '/commercial/wh', targets: ['/commercial/wh', '/commercial/stn', '/commercial/srn', '/commercial/infra'] },
    { match: '/commercial/infra', targets: ['/commercial/infra', '/commercial/wh', '/commercial/stn', '/commercial/srn'] },
    { match: '/commercial/stn', targets: ['/commercial/stn', '/commercial/wh', '/commercial/projects'] },
    { match: '/commercial/srn', targets: ['/commercial/srn', '/commercial/wh', '/commercial/projects'] },
    { match: '/commercial/dpr', targets: ['/commercial/dpr', '/commercial/projects'] },

    { match: '/accounts/payments', targets: ['/accounts/payments', '/accounts/bank', '/accounts/'] },
    { match: '/accounts/bank', targets: ['/accounts/bank', '/accounts/payments'] },
    { match: '/accounts/', targets: ['/accounts/'] },

    { match: '/master/vendors', targets: ['/master/vendors'] },
    { match: '/master/customers', targets: ['/master/customers'] },
    { match: '/master/products', targets: ['/master/products'] },
    { match: '/master/employees', targets: ['/master/employees', '/employee-subdetails'] },
    { match: '/master/expenses', targets: ['/master/expenses'] },
    { match: '/master/companies', targets: ['/master/companies', '/companies'] },
    { match: '/companies', targets: ['/companies', '/master/companies'] },
    { match: '/customer/indus/projects', targets: ['/customer/indus/projects'] },
    { match: '/customer/indus/', targets: ['/customer/indus/'] },
    { match: '/transport', targets: ['/transport'] },
    { match: '/hr-compliance', targets: ['/hr-compliance'] }
  ];

  function extractResourcePrefix(urlOrEndpoint) {
    if (!urlOrEndpoint) return '';
    let path = window.NexusCache
      ? window.NexusCache.normalizeEndpoint(urlOrEndpoint)
      : String(urlOrEndpoint);
    const qIdx = path.indexOf('?');
    if (qIdx !== -1) path = path.slice(0, qIdx);
    const segs = path.split('/').filter(Boolean);
    if (segs.length === 0) return '';
    const cleanSegs = [];
    for (let i = 0; i < segs.length && cleanSegs.length < 4; i++) {
      const s = segs[i];
      if (/^\d+$/.test(s) || s === 'bulk-upload' || s === 'status' || s === 'toggle' || s === 'submit') break;
      cleanSegs.push(s);
    }
    return '/' + cleanSegs.join('/');
  }

  function resolveAffectedPrefixes(urlOrEndpoint) {
    const prefix = extractResourcePrefix(urlOrEndpoint).toLowerCase();
    if (!prefix || prefix === '/') return [];

    const affected = new Set([prefix]);
    for (const rule of INVALIDATION_GRAPH) {
      if (prefix.startsWith(rule.match)) {
        for (const t of rule.targets) affected.add(t);
        break;
      }
    }
    return Array.from(affected);
  }

  function invalidateForMutation(urlOrEndpoint, options = {}) {
    if (!window.NexusCache) return 0;
    const targets = resolveAffectedPrefixes(urlOrEndpoint);
    if (targets.length === 0) return 0;
    let total = 0;
    for (const t of targets) {
      total += window.NexusCache.invalidatePrefix(t, options);
    }
    return total;
  }

  function _extractRecordId(record) {
    if (!record || typeof record !== 'object') return null;
    const keys = [
      'id', 'pr_id', 'po_id', 'vendor_id', 'customer_id', 'employee_id',
      'product_id', 'expense_id', 'bank_id', 'bankId', 'sales_id', 'payment_id',
      'expense_management_id', 'expenseId', 'material_management_id', 'project_id',
      'project_po_line_item_id', 'item_id', 'site_id'
    ];
    for (const k of keys) {
      if (record[k] !== undefined && record[k] !== null && record[k] !== '') {
        return String(record[k]);
      }
    }
    return null;
  }

  /**
   * Surgically patches cached JSON list responses ({items: [...]} or {data: [...]} or [...])
   * on real-time INSERT / UPDATE / DELETE events so the cache stays immediately up-to-date
   * without duplicate records.
   */
  function patchCachedCollections(endpointPrefix, action, record, entityId) {
    if (!window.NexusCache || !endpointPrefix) return 0;
    const normalizedAction = String(action || '').toUpperCase();
    const targetId = entityId !== undefined && entityId !== null ? String(entityId) : _extractRecordId(record);
    let patchedCount = 0;

    window.NexusCache.forEachMatching(endpointPrefix, (entry) => {
      if (!entry || !entry.data || typeof entry.data !== 'object') return;
      // Only patch API JSON objects (not raw fetch response wrappers)
      if (entry.data.bodyText !== undefined && entry.data.status !== undefined) {
        entry.forceStale = true;
        return;
      }

      let arr = null;
      let containerKey = null;
      if (Array.isArray(entry.data)) {
        arr = entry.data;
      } else if (Array.isArray(entry.data.items)) {
        arr = entry.data.items;
        containerKey = 'items';
      } else if (Array.isArray(entry.data.data)) {
        arr = entry.data.data;
        containerKey = 'data';
      }

      if (!arr) {
        entry.forceStale = true;
        return;
      }

      if (normalizedAction === 'DELETE' && targetId) {
        const beforeLen = arr.length;
        const filtered = arr.filter((r) => _extractRecordId(r) !== targetId);
        if (filtered.length !== beforeLen) {
          if (containerKey) {
            entry.data[containerKey] = filtered;
            if (typeof entry.data.total === 'number') entry.data.total = Math.max(0, entry.data.total - (beforeLen - filtered.length));
            if (typeof entry.data.count === 'number') entry.data.count = Math.max(0, entry.data.count - (beforeLen - filtered.length));
          } else {
            entry.data = filtered;
          }
          patchedCount++;
        }
      } else if ((normalizedAction === 'INSERT' || normalizedAction === 'CREATE') && record && typeof record === 'object') {
        const recId = targetId || _extractRecordId(record);
        const existingIdx = recId ? arr.findIndex((r) => _extractRecordId(r) === recId) : -1;
        if (existingIdx !== -1) {
          arr[existingIdx] = { ...arr[existingIdx], ...record };
        } else {
          arr.unshift(record);
          if (containerKey) {
            if (typeof entry.data.total === 'number') entry.data.total += 1;
            if (typeof entry.data.count === 'number') entry.data.count += 1;
          }
        }
        patchedCount++;
      } else if (normalizedAction === 'UPDATE' && record && typeof record === 'object' && targetId) {
        const idx = arr.findIndex((r) => _extractRecordId(r) === targetId);
        if (idx !== -1) {
          arr[idx] = { ...arr[idx], ...record };
          patchedCount++;
        } else {
          entry.forceStale = true;
        }
      } else {
        entry.forceStale = true;
      }
    });

    return patchedCount;
  }

  /**
   * Handle an incoming real-time event: patch matching list caches if payload is present,
   * otherwise mark/invalidate affected prefixes so the next read or live refresh fetches fresh data.
   */
  function applyRealtimeEvent(evt) {
    if (!evt || typeof evt !== 'object') return [];
    const endpoint = evt.endpoint || evt.resource || '';
    const action = (evt.action || evt.event_type || 'UPDATE').toUpperCase();
    const affected = resolveAffectedPrefixes(endpoint);

    const hasPayload = evt.payload && typeof evt.payload === 'object' && Object.keys(evt.payload).length > 0;
    if (((action === 'DELETE' && evt.entity_id) || hasPayload) && affected.length > 0) {
      patchCachedCollections(affected[0], action, evt.payload || null, evt.entity_id);
      // Invalidate secondary dependent caches so aggregates/summaries stay consistent
      for (let i = 1; i < affected.length; i++) {
        window.NexusCache.invalidatePrefix(affected[i]);
      }
    } else {
      invalidateForMutation(endpoint);
    }
    return affected;
  }

  function handleConcurrencyConflict(err, contextLabel) {
    if (err && (err.status === 409 || err.isConflict)) {
      const msg = (err.detail && String(err.detail).trim()) ||
        `This ${contextLabel || 'record'} was modified by another user. Refreshing with the latest data.`;
      if (typeof window.showToast === 'function') {
        window.showToast(msg, 'warning');
      }
      return true;
    }
    return false;
  }

  window.NexusCacheInvalidation = {
    INVALIDATION_GRAPH,
    extractResourcePrefix,
    resolveAffectedPrefixes,
    invalidateForMutation,
    patchCachedCollections,
    applyRealtimeEvent,
    handleConcurrencyConflict
  };
})(window);
