/**
 * Nexus ERP Centralized Request Manager
 *
 * Responsibilities:
 * - In-flight GET request deduplication
 * - Navigation-scoped AbortController (aborts obsolete module GETs when user navigates away)
 * - Subtle non-blocking background refresh indicator (used during SWR revalidation when cached data is already visible)
 * - Real P50 / P95 / P99 performance telemetry
 */
(function (window) {
  'use strict';

  const _inflightGets = new Map();
  let _navAbortController = null;
  let _activeNavModule = null;
  let _bgRefreshCount = 0;
  let _bgHideTimer = null;

  const _counters = {
    dedupedRequests: 0,
    abortedRequests: 0,
    swrRevalidations: 0,
    realtimeUpdates: 0
  };

  function _percentile(values, p) {
    if (!values || values.length === 0) return 0;
    const sorted = values.slice().sort((a, b) => a - b);
    const idx = (sorted.length - 1) * (p / 100);
    const lo = Math.floor(idx);
    const hi = Math.min(lo + 1, sorted.length - 1);
    if (lo === hi) return Number(sorted[lo].toFixed(1));
    return Number((sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo)).toFixed(1));
  }

  // ---------------------------------------------------------------------------
  // Navigation-scoped AbortController
  // ---------------------------------------------------------------------------
  function onModuleNavigate(moduleName) {
    if (_activeNavModule && _activeNavModule !== moduleName && _navAbortController) {
      try {
        _navAbortController.abort('module_navigation');
        _counters.abortedRequests += 1;
      } catch (_) {}
      _navAbortController = null;
    }
    _activeNavModule = moduleName;
    if (typeof AbortController !== 'undefined') {
      _navAbortController = new AbortController();
    }
  }

  function getNavigationSignal() {
    if (!_navAbortController && typeof AbortController !== 'undefined') {
      _navAbortController = new AbortController();
    }
    return _navAbortController ? _navAbortController.signal : undefined;
  }

  // ---------------------------------------------------------------------------
  // In-flight GET Deduplication
  // ---------------------------------------------------------------------------
  function getInflight(key) {
    if (_inflightGets.has(key)) {
      _counters.dedupedRequests += 1;
      return _inflightGets.get(key);
    }
    return null;
  }

  function trackInflight(key, promise) {
    _inflightGets.set(key, promise);
    const cleanup = () => {
      if (_inflightGets.get(key) === promise) {
        _inflightGets.delete(key);
      }
    };
    promise.then(cleanup, cleanup);
    return promise;
  }

  function clearInflight() {
    _inflightGets.clear();
  }

  // ---------------------------------------------------------------------------
  // Non-Blocking Background Refresh Indicator (tiny unobtrusive corner pill)
  // ---------------------------------------------------------------------------
  function _ensureBgIndicatorDom() {
    if (typeof document === 'undefined' || !document.body) return null;
    let pill = document.getElementById('nexusBgRefreshPill');
    if (!pill) {
      if (!document.getElementById('nexusBgRefreshStyle')) {
        const style = document.createElement('style');
        style.id = 'nexusBgRefreshStyle';
        style.textContent = `
          #nexusBgRefreshPill {
            position: fixed;
            top: 72px;
            right: 18px;
            z-index: 9998;
            display: none;
            align-items: center;
            gap: 7px;
            padding: 5px 12px;
            border-radius: 999px;
            background: rgba(15, 23, 42, 0.86);
            color: #ffffff;
            font-size: 12px;
            font-weight: 600;
            letter-spacing: 0.2px;
            box-shadow: 0 4px 12px rgba(15, 23, 42, 0.2);
            pointer-events: none;
            transition: opacity 0.18s ease, transform 0.18s ease;
          }
          #nexusBgRefreshPill.active {
            display: inline-flex;
          }
          .nexus-bg-dot-spin {
            width: 12px;
            height: 12px;
            border-radius: 50%;
            border: 2px solid rgba(255, 255, 255, 0.35);
            border-top-color: var(--banner-green, #00cba0);
            animation: nexusBgSpin 0.7s linear infinite;
          }
          @keyframes nexusBgSpin {
            to { transform: rotate(360deg); }
          }
        `;
        (document.head || document.documentElement).appendChild(style);
      }
      pill = document.createElement('div');
      pill.id = 'nexusBgRefreshPill';
      pill.setAttribute('role', 'status');
      pill.setAttribute('aria-live', 'polite');
      pill.innerHTML = `<span class="nexus-bg-dot-spin"></span><span id="nexusBgRefreshLabel">Syncing...</span>`;
      document.body.appendChild(pill);
    }
    return pill;
  }

  function beginBackgroundRefresh(label = 'Syncing...') {
    _bgRefreshCount += 1;
    _counters.swrRevalidations += 1;
    if (_bgHideTimer) {
      clearTimeout(_bgHideTimer);
      _bgHideTimer = null;
    }
    const pill = _ensureBgIndicatorDom();
    if (pill) {
      const lbl = document.getElementById('nexusBgRefreshLabel');
      if (lbl && label) lbl.textContent = label;
      pill.classList.add('active');
    }
  }

  function endBackgroundRefresh() {
    _bgRefreshCount = Math.max(0, _bgRefreshCount - 1);
    if (_bgRefreshCount === 0) {
      if (_bgHideTimer) clearTimeout(_bgHideTimer);
      _bgHideTimer = setTimeout(() => {
        _bgHideTimer = null;
        if (_bgRefreshCount === 0) {
          const pill = (typeof document !== 'undefined') ? document.getElementById('nexusBgRefreshPill') : null;
          if (pill) pill.classList.remove('active');
        }
      }, 220);
    }
  }

  function recordRealtimeUpdate() {
    _counters.realtimeUpdates += 1;
  }

  function computeLatencyPercentiles(requests) {
    const allMs = requests.map((r) => Number(r.durationMs || 0));
    const netMs = requests.filter((r) => !r.cacheHit).map((r) => Number(r.durationMs || 0));
    const hitCount = requests.filter((r) => r.cacheHit).length;
    return {
      totalRequests: requests.length,
      cacheHits: hitCount,
      cacheHitRatePct: requests.length ? Number(((hitCount / requests.length) * 100).toFixed(1)) : 0,
      p50Ms: _percentile(allMs, 50),
      p95Ms: _percentile(allMs, 95),
      p99Ms: _percentile(allMs, 99),
      networkP50Ms: _percentile(netMs, 50),
      networkP95Ms: _percentile(netMs, 95),
      networkP99Ms: _percentile(netMs, 99),
      ..._counters
    };
  }

  window.NexusRequestManager = {
    onModuleNavigate,
    getNavigationSignal,
    getInflight,
    trackInflight,
    clearInflight,
    beginBackgroundRefresh,
    endBackgroundRefresh,
    recordRealtimeUpdate,
    computeLatencyPercentiles,
    counters: _counters
  };
})(window);
