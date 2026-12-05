/**
 * Nexus ERP Real-Time Multi-User Synchronization Manager
 *
 * Connects to the authenticated FastAPI SSE stream (/api/v1/realtime/stream) using
 * fetch() + ReadableStream (sends both HttpOnly cookies and Bearer JWT, handles
 * 401 refresh, works through Vercel rewrites and local dev).
 *
 * Features:
 * - Real-time INSERT / UPDATE / DELETE propagation across concurrent users
 * - Strict event deduplication by monotonically increasing event ID
 * - Automatic exponential-backoff reconnection with `Last-Event-ID` replay
 * - Targeted cache patching/invalidation via NexusCacheInvalidation
 * - Live visible table refresh without page reload when active module is affected
 * - Clean disconnect on logout
 */
(function (window) {
  'use strict';

  const MAX_SEEN_IDS = 500;
  const BASE_RECONNECT_MS = 1500;
  const MAX_RECONNECT_MS = 15000;

  let _connected = false;
  let _shouldRun = false;
  let _abortController = null;
  let _reconnectTimer = null;
  let _pollFallbackTimer = null;
  let _reconnectAttempts = 0;
  let _lastEventId = 0;
  let _disconnectedAt = 0;
  const _seenEventIds = new Set();
  const _listeners = new Set();
  let _liveRefreshTimer = null;

  function _getCurrentUserId() {
    try {
      const raw = window.sessionStorage ? window.sessionStorage.getItem('nexus_user') : null;
      if (!raw) return null;
      const u = JSON.parse(raw);
      return u && (u.id !== undefined ? Number(u.id) : null);
    } catch (_) {
      return null;
    }
  }

  function _getApiBase() {
    if (window.NexusApi && window.NexusApi.baseUrl) return window.NexusApi.baseUrl;
    return '/api/v1';
  }

  function _getAccessToken() {
    try {
      return window.sessionStorage ? window.sessionStorage.getItem('nexus_token') : null;
    } catch (_) {
      return null;
    }
  }

  function _isLoginPage() {
    if (typeof window === 'undefined' || !window.location) return true;
    const p = (window.location.pathname || '').toLowerCase();
    return p === '/' || p.endsWith('/index.html') || p.endsWith('index.html');
  }

  function _recordSeenId(id) {
    const num = Number(id);
    if (!Number.isFinite(num) || num <= 0) return false;
    if (_seenEventIds.has(num)) return false;
    _seenEventIds.add(num);
    if (_seenEventIds.size > MAX_SEEN_IDS) {
      const first = _seenEventIds.values().next().value;
      if (first !== undefined) _seenEventIds.delete(first);
    }
    if (num > _lastEventId) _lastEventId = num;
    return true;
  }

  function _eventAffectsActiveModule(evt) {
    const activeMod = (typeof window.currentModule === 'string') ? window.currentModule.toLowerCase() : '';
    const evtMod = String(evt.module || '').toLowerCase();
    if (!activeMod || !evtMod) return false;
    if (activeMod === evtMod) return true;
    // Cross-module visibility (e.g., Worklist shows PR/PO/Payments/Projects/MIN/MRN)
    if (activeMod === 'worklist') return true;
    if (activeMod === 'inventory' && (evtMod === 'warehouse' || evtMod === 'purchase')) return true;
    if (activeMod === 'infra_wh' && (evtMod === 'warehouse' || evtMod === 'inventory')) return true;
    if (activeMod === 'projects' && evtMod === 'commercial') return true;
    return false;
  }

  function _scheduleActiveModuleLiveRefresh(evt) {
    if (_liveRefreshTimer) clearTimeout(_liveRefreshTimer);
    _liveRefreshTimer = setTimeout(async () => {
      _liveRefreshTimer = null;
      const reqMgr = window.NexusRequestManager;
      if (reqMgr) reqMgr.beginBackgroundRefresh('Live update...');
      try {
        // Use home.js's centralized view-data loader (forceRefresh=false preserves untouched caches
        // while re-hydrating the active module's invalidated/patched datasets & table without page reload)
        if (typeof window.loadCurrentViewDataFromApi === 'function') {
          await window.loadCurrentViewDataFromApi(false);
        } else if (typeof window.renderApp === 'function') {
          window.renderApp();
        }
      } catch (err) {
        if (!err || err.name !== 'AbortError') {
          console.warn('Realtime live refresh skipped:', err);
        }
      } finally {
        if (reqMgr) reqMgr.endBackgroundRefresh();
      }
    }, 350);
  }

  function _handleIncomingEvent(eventType, rawData, sseId) {
    if (!rawData) return;
    let parsed = null;
    try {
      parsed = JSON.parse(rawData);
    } catch (_) {
      return;
    }

    if (eventType === 'connected') {
      if (parsed && typeof parsed.latest_id === 'number' && parsed.latest_id > _lastEventId) {
        _lastEventId = parsed.latest_id;
      }
      return;
    }

    const eid = (parsed && parsed.id) || (sseId ? Number(sseId) : 0);
    if (eid && !_recordSeenId(eid)) {
      return; // Deduplicate already processed event
    }

    // Validate event structure before touching local state
    if (!parsed || typeof parsed !== 'object' || !parsed.endpoint || !parsed.module) {
      return;
    }

    if (window.NexusRequestManager) {
      window.NexusRequestManager.recordRealtimeUpdate();
    }

    // Apply surgical cache patch / targeted invalidation
    if (window.NexusCacheInvalidation) {
      window.NexusCacheInvalidation.applyRealtimeEvent(parsed);
    }

    // Notify custom subscribers
    for (const fn of _listeners) {
      try { fn(parsed); } catch (_) {}
    }

    window.dispatchEvent(new CustomEvent('nexus:realtime-event', { detail: parsed }));

    // Skip redundant table refresh if this user was the actor who just mutated it locally
    const myUserId = _getCurrentUserId();
    const isRemoteActor = !myUserId || !parsed.actor_user_id || Number(parsed.actor_user_id) !== myUserId;

    if (isRemoteActor && _eventAffectsActiveModule(parsed)) {
      _scheduleActiveModuleLiveRefresh(parsed);
    }
  }

  async function _openStream() {
    if (!_shouldRun || _isLoginPage()) return;

    // Abort any stale stream before opening a new one
    if (_abortController) {
      try { _abortController.abort(); } catch (_) {}
    }
    _abortController = (typeof AbortController !== 'undefined') ? new AbortController() : null;

    const base = _getApiBase();
    const qs = _lastEventId > 0 ? `?since_id=${encodeURIComponent(_lastEventId)}` : '';
    const url = `${base}/realtime/stream${qs}`;
    const headers = { 'Accept': 'text/event-stream' };
    const token = _getAccessToken();
    if (token) headers['Authorization'] = `Bearer ${token}`;
    if (_lastEventId > 0) headers['Last-Event-ID'] = String(_lastEventId);

    try {
      const res = await window.fetch(url, {
        method: 'GET',
        credentials: 'include',
        headers,
        skipLoader: true,
        bypassCache: true,
        signal: _abortController ? _abortController.signal : undefined
      });

      if (!res.ok || !res.body) {
        if (res.status === 401 || res.status === 403) {
          // Stop retrying if unauthenticated; login flow will reconnect
          _connected = false;
          _shouldRun = false;
          return;
        }
        throw new Error(`SSE HTTP ${res.status}`);
      }

      const wasOfflineMs = _disconnectedAt ? (Date.now() - _disconnectedAt) : 0;
      _connected = true;
      _reconnectAttempts = 0;
      _disconnectedAt = 0;

      // If we recovered from a network drop > 5s, softly revalidate active module to avoid stale views
      if (wasOfflineMs > 5000 && typeof window.currentModule === 'string' && window.currentModule) {
        if (window.NexusCache) {
          window.NexusCache.invalidatePrefix('/', { markStaleOnly: true });
        }
        _scheduleActiveModuleLiveRefresh({ module: window.currentModule, endpoint: '/' });
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';
      let receivedHandshake = false;

      // Safety fallback: if an intermediate proxy buffers SSE > 6s without flushing `connected`,
      // switch seamlessly to lightweight /realtime/events cursor polling so multi-user sync never stalls.
      const handshakeTimer = setTimeout(() => {
        if (!receivedHandshake && _shouldRun) {
          try { if (_abortController) _abortController.abort(); } catch (_) {}
          _startPollFallback();
        }
      }, 6000);

      try {
      while (_shouldRun) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        let sepIdx;
        while ((sepIdx = buffer.indexOf('\n\n')) !== -1) {
          const block = buffer.slice(0, sepIdx);
          buffer = buffer.slice(sepIdx + 2);
          if (!block || block.startsWith(':')) continue;

          let evtType = 'message';
          let evtId = null;
          const dataLines = [];
          for (const line of block.split(/\r?\n/)) {
            if (line.startsWith('event:')) evtType = line.slice(6).trim();
            else if (line.startsWith('id:')) evtId = line.slice(3).trim();
            else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
          }
          if (dataLines.length > 0) {
            if (evtType === 'connected') receivedHandshake = true;
            _handleIncomingEvent(evtType, dataLines.join('\n'), evtId);
          }
        }
      }
      } finally {
        clearTimeout(handshakeTimer);
      }
    } catch (err) {
      if (err && err.name === 'AbortError') return;
    } finally {
      _connected = false;
      if (!_disconnectedAt) _disconnectedAt = Date.now();
      if (_shouldRun) {
        _scheduleReconnect();
      }
    }
  }

  function _startPollFallback() {
    if (!_shouldRun || _pollFallbackTimer) return;
    _connected = true;
    const tick = async () => {
      if (!_shouldRun) return;
      try {
        const base = _getApiBase();
        const url = _lastEventId > 0
          ? `${base}/realtime/events?since_id=${encodeURIComponent(_lastEventId)}`
          : `${base}/realtime/events`;
        const headers = { 'Accept': 'application/json' };
        const token = _getAccessToken();
        if (token) headers['Authorization'] = `Bearer ${token}`;
        const res = await window.fetch(url, {
          method: 'GET',
          credentials: 'include',
          headers,
          skipLoader: true,
          bypassCache: true
        });
        if (res.status === 401 || res.status === 403) {
          disconnect();
          return;
        }
        if (res.ok) {
          const json = await res.json();
          if (json && typeof json.latest_id === 'number' && json.latest_id > _lastEventId && (!json.events || json.events.length === 0)) {
            _lastEventId = json.latest_id;
          }
          if (json && Array.isArray(json.events)) {
            for (const ev of json.events) {
              _handleIncomingEvent('mutation', JSON.stringify(ev), ev.id);
            }
          }
        }
      } catch (_) {}
      if (_shouldRun) {
        _pollFallbackTimer = setTimeout(tick, 3000);
      }
    };
    _pollFallbackTimer = setTimeout(tick, 1000);
  }

  function _scheduleReconnect() {
    if (!_shouldRun || _pollFallbackTimer) return;
    if (_reconnectTimer) clearTimeout(_reconnectTimer);
    const delay = Math.min(MAX_RECONNECT_MS, BASE_RECONNECT_MS * Math.pow(2, Math.min(_reconnectAttempts, 4)));
    _reconnectAttempts += 1;
    _reconnectTimer = setTimeout(() => {
      _reconnectTimer = null;
      _openStream();
    }, delay);
  }

  function connect() {
    if (_isLoginPage()) return;
    if (_shouldRun && _connected) return;
    _shouldRun = true;
    _openStream();
  }

  function disconnect() {
    _shouldRun = false;
    _connected = false;
    if (_reconnectTimer) {
      clearTimeout(_reconnectTimer);
      _reconnectTimer = null;
    }
    if (_pollFallbackTimer) {
      clearTimeout(_pollFallbackTimer);
      _pollFallbackTimer = null;
    }
    if (_liveRefreshTimer) {
      clearTimeout(_liveRefreshTimer);
      _liveRefreshTimer = null;
    }
    if (_abortController) {
      try { _abortController.abort(); } catch (_) {}
      _abortController = null;
    }
    _seenEventIds.clear();
    _lastEventId = 0;
  }

  function subscribe(callback) {
    if (typeof callback === 'function') _listeners.add(callback);
    return () => _listeners.delete(callback);
  }

  function getStatus() {
    return {
      connected: _connected,
      lastEventId: _lastEventId,
      reconnectAttempts: _reconnectAttempts
    };
  }

  // Reconnect promptly when browser regains network connectivity or tab becomes visible
  if (typeof window !== 'undefined') {
    window.addEventListener('nexus:cache-revalidated', (e) => {
      const detail = (e && e.detail) || {};
      const ep = String(detail.endpoint || '').toLowerCase();
      if (!ep || _isLoginPage()) return;
      const mod = (typeof window.currentModule === 'string') ? window.currentModule.toLowerCase() : '';
      if (
        (mod === 'purchase' && ep.includes('/purchase/')) ||
        (mod === 'accounts' && ep.includes('/accounts/')) ||
        (mod === 'master' && (ep.includes('/master/') || ep.includes('/companies'))) ||
        (mod === 'projects' && ep.includes('/commercial/')) ||
        (mod === 'inventory' && (ep.includes('/inventory') || ep.includes('/min') || ep.includes('/mrn'))) ||
        (mod === 'worklist')
      ) {
        _scheduleActiveModuleLiveRefresh({ module: mod, endpoint: ep });
      }
    });
    window.addEventListener('online', () => {
      if (_shouldRun && !_connected) {
        _reconnectAttempts = 0;
        _openStream();
      }
    });
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', () => {
        if (!document.hidden && _shouldRun && !_connected) {
          _reconnectAttempts = 0;
          _openStream();
        }
      });
      // Auto-connect on ERP workspace load (home.html) once DOM is ready
      if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', () => {
          if (!_isLoginPage()) setTimeout(connect, 600);
        });
      } else if (!_isLoginPage()) {
        setTimeout(connect, 600);
      }
    }
  }

  window.NexusRealtime = {
    connect,
    disconnect,
    subscribe,
    getStatus
  };
})(window);
