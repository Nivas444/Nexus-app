/**
 * Indus Towers Domain Module
 * Extracted from home.js
 * Handles Indus Towers sites, GBPA (products), Infra, Projects, and ESH datasets,
 * navigation, dataset loading, and form persistence.
 */
(function(window) {
  'use strict';

  window.currentIndusSubpage = window.currentIndusSubpage || 'site';
  window.currentIndusProductSubpage = window.currentIndusProductSubpage || 'materials';
  window.selectedProductName = window.selectedProductName || 'Product Name';
  window.indusSiteData = window.indusSiteData || [];
  window.indusProductsData = window.indusProductsData || [];
  window.indusInfraData = window.indusInfraData || [];
  window.indusProjectsData = window.indusProjectsData || [];
  window.indusEshData = window.indusEshData || [];
  window.indusProductMaterialsData = window.indusProductMaterialsData || [];
  window.indusProductExpensesData = window.indusProductExpensesData || [];
  window.indusProductInfraData = window.indusProductInfraData || [];
  window.indusProjectTransportData = window.indusProjectTransportData || [];
  window.indusProjectSurveyData = window.indusProjectSurveyData || [];

  let _customerFetchGeneration = 0;

  function getActiveCustomerId() {
    const raw = (window.currentCustomerId !== undefined && window.currentCustomerId !== null && String(window.currentCustomerId).trim() !== '')
      ? window.currentCustomerId
      : (window.currentCustomerContext && (window.currentCustomerContext.customer_id || window.currentCustomerContext.id))
      || (function() { try { return sessionStorage.getItem('nexus_active_customer_id'); } catch (e) { return null; } })();
    if (raw !== undefined && raw !== null && /^\d+$/.test(String(raw).trim())) {
      return Number(String(raw).trim());
    }
    return null;
  }
  window.getActiveCustomerId = getActiveCustomerId;

  function _buildCustomerQueryParams(extra = {}) {
    const cid = getActiveCustomerId();
    const cname = getActiveGbpaCustomerName();
    const params = { page: 1, page_size: 500, ...extra };
    if (cid !== null) params.customer_id = cid;
    if (cname) params.customer_name = cname;
    return { cid, cname, params };
  }

  async function fetchIndusProjects(renderAfter = true, bypassCache = false) {
    if (typeof NexusApi === 'undefined' || !NexusApi.indusProjects) return [];
    const reqGen = _customerFetchGeneration;
    const { cid, cname, params } = _buildCustomerQueryParams();
    if (cid === null && !cname) {
      indusProjectsData = [];
      window.indusProjectsData = [];
      if (currentIndusSubpage === 'projects') {
        currentDataset = [];
        if (renderAfter && typeof applyFiltersAndRender === 'function') applyFiltersAndRender();
      }
      return [];
    }
    if (bypassCache) params.bypassCache = true;
    try {
      const resp = await NexusApi.indusProjects.getAll(params);
      if (reqGen !== _customerFetchGeneration || getActiveCustomerId() !== cid) return [];
      const items = (resp && (resp.items || resp)) || [];
      indusProjectsData = items.map(item => ({
        id: item.project_type_id || item.id,
        customer_id: item.customer_id || cid,
        projectType: item.project_type || '',
        subProjectType: item.sub_project_type || '',
        upgradationType: item.upgradation_type || 'Major',
        tat: item.tat || '',
        indusPm: item.indus_pm || '',
        indusScm: item.indus_scm || '',
        pm: item.pm || '',
        survey: item.survey || 'Yes',
        additionalTransport: item.additional_transport || 'Yes',
        status: item.status || 'Active'
      }));
      window.indusProjectsData = indusProjectsData;
      if (currentIndusSubpage === 'projects') {
        currentDataset = [...indusProjectsData];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
      return indusProjectsData;
    } catch (err) {
      if (err && err.name === 'AbortError') return [];
      console.error('Error fetching customer projects:', err);
      if (reqGen === _customerFetchGeneration && getActiveCustomerId() === cid) {
        indusProjectsData = [];
        window.indusProjectsData = [];
        if (currentIndusSubpage === 'projects') {
          currentDataset = [];
          if (renderAfter && typeof applyFiltersAndRender === 'function') applyFiltersAndRender();
        }
        if (typeof showSvgErrorPopup === 'function') {
          showSvgErrorPopup(err.message || 'Failed to retrieve project records from database.', 'Database Error');
        }
      }
      return [];
    }
  }
  
  function getActiveGbpaCustomerName() {
    if (window.currentCustomerName && String(window.currentCustomerName).trim()) {
      return String(window.currentCustomerName).trim();
    }
    if (window.currentCustomerContext) {
      const c = window.currentCustomerContext;
      const name = c.customerName || c.customer_name || c.legalName || c.name;
      if (name && String(name).trim()) return String(name).trim();
    }
    try {
      const stored = sessionStorage.getItem('nexus_active_customer_name');
      if (stored && stored.trim()) return stored.trim();
    } catch (e) {}
    return '';
  }
  window.getActiveGbpaCustomerName = getActiveGbpaCustomerName;
  
  function getActiveGbpaItemFilter() {
    const rawName = (typeof selectedProductName !== 'undefined' && selectedProductName && selectedProductName !== 'Product Name')
      ? String(selectedProductName).trim()
      : '';
    const rawCode = (rawName && typeof window.getActiveGbpaItemCode === 'function')
      ? String(window.getActiveGbpaItemCode(rawName) || '').trim()
      : '';
    const filter = {};
    if (rawName) filter.item_name = rawName;
    if (rawCode) filter.item_code = rawCode;
    return filter;
  }

  async function fetchGbpaMaterials(renderAfter = true) {
    const reqGen = _customerFetchGeneration;
    const { cid, params } = _buildCustomerQueryParams(getActiveGbpaItemFilter());
    try {
      if (typeof NexusApi !== 'undefined' && NexusApi.indusGbpaMaterials) {
        const resp = await NexusApi.indusGbpaMaterials.getAll(params);
        if (reqGen !== _customerFetchGeneration || getActiveCustomerId() !== cid) return [];
        indusProductMaterialsData = (resp && resp.items) ? resp.items : [];
      }
      if (currentModule === 'indus_towers' && currentIndusSubpage === 'product_details' && currentIndusProductSubpage === 'materials') {
        currentDataset = [...indusProductMaterialsData];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
      return indusProductMaterialsData;
    } catch (err) {
      console.error('Failed to fetch GBPA materials:', err);
      indusProductMaterialsData = [];
      if (currentModule === 'indus_towers' && currentIndusSubpage === 'product_details' && currentIndusProductSubpage === 'materials') {
        currentDataset = [];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
      if (typeof showSvgErrorPopup === 'function') {
        showSvgErrorPopup(err.message || 'Failed to retrieve GBPA materials from database.', 'Database Error');
      }
      return [];
    }
  }
  window.fetchGbpaMaterials = fetchGbpaMaterials;
  
  async function fetchGbpaExpenses(renderAfter = true) {
    const reqGen = _customerFetchGeneration;
    const { cid, params } = _buildCustomerQueryParams(getActiveGbpaItemFilter());
    try {
      if (typeof NexusApi !== 'undefined' && NexusApi.indusGbpaExpenses) {
        const resp = await NexusApi.indusGbpaExpenses.getAll(params);
        if (reqGen !== _customerFetchGeneration || getActiveCustomerId() !== cid) return [];
        indusProductExpensesData = (resp && resp.items) ? resp.items : [];
      }
      if (currentModule === 'indus_towers' && currentIndusSubpage === 'product_details' && currentIndusProductSubpage === 'expenses') {
        currentDataset = [...indusProductExpensesData];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
      return indusProductExpensesData;
    } catch (err) {
      console.error('Failed to fetch GBPA expenses:', err);
      indusProductExpensesData = [];
      if (currentModule === 'indus_towers' && currentIndusSubpage === 'product_details' && currentIndusProductSubpage === 'expenses') {
        currentDataset = [];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
      if (typeof showSvgErrorPopup === 'function') {
        showSvgErrorPopup(err.message || 'Failed to retrieve GBPA expenses from database.', 'Database Error');
      }
      return [];
    }
  }
  window.fetchGbpaExpenses = fetchGbpaExpenses;
  
  async function fetchGbpaInfra(renderAfter = true) {
    const reqGen = _customerFetchGeneration;
    const { cid, params } = _buildCustomerQueryParams(getActiveGbpaItemFilter());
    try {
      if (typeof NexusApi !== 'undefined' && NexusApi.indusGbpaInfra) {
        const resp = await NexusApi.indusGbpaInfra.getAll(params);
        if (reqGen !== _customerFetchGeneration || getActiveCustomerId() !== cid) return [];
        indusProductInfraData = (resp && resp.items) ? resp.items : [];
      }
      if (currentModule === 'indus_towers' && currentIndusSubpage === 'product_details' && currentIndusProductSubpage === 'infra') {
        currentDataset = [...indusProductInfraData];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
      return indusProductInfraData;
    } catch (err) {
      console.error('Failed to fetch GBPA infrastructure:', err);
      indusProductInfraData = [];
      if (currentModule === 'indus_towers' && currentIndusSubpage === 'product_details' && currentIndusProductSubpage === 'infra') {
        currentDataset = [];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
      if (typeof showSvgErrorPopup === 'function') {
        showSvgErrorPopup(err.message || 'Failed to retrieve GBPA infrastructure from database.', 'Database Error');
      }
      return [];
    }
  }
  window.fetchGbpaInfra = fetchGbpaInfra;
  


  async function fetchIndusSites(renderAfter = true, forceRefresh = false) {
    const reqGen = _customerFetchGeneration;
    const { cid, params } = _buildCustomerQueryParams({ page: 1, page_size: 500 });
    if (forceRefresh) params.bypassCache = true;
    // Immediately clear stale sites belonging to a different customer before fetching
    if (window._lastFetchedSitesCustomerId !== cid) {
      indusSiteData = [];
      window.indusSiteData = [];
      if (currentIndusSubpage === 'site') {
        currentDataset = [];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
    }
    try {
      const resp = await NexusApi.indusSites.getAll(params);
      if (reqGen !== _customerFetchGeneration || getActiveCustomerId() !== cid) return [];
      window._lastFetchedSitesCustomerId = cid;
      let allItems = (resp && Array.isArray(resp.items)) ? [...resp.items] : [];
      const total = Number(resp && resp.total) || allItems.length;
      let nextPage = 2;
      while (allItems.length < total && nextPage <= 20) {
        const nextResp = await NexusApi.indusSites.getAll({ ...params, page: nextPage });
        if (reqGen !== _customerFetchGeneration || getActiveCustomerId() !== cid) return [];
        const batch = (nextResp && Array.isArray(nextResp.items)) ? nextResp.items : [];
        if (batch.length === 0) break;
        allItems.push(...batch);
        nextPage++;
      }
      indusSiteData = allItems;
      window.indusSiteData = indusSiteData;
      if (currentIndusSubpage === 'site') {
        currentDataset = [...indusSiteData];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
      return indusSiteData;
    } catch (err) {
      if (err && err.name === 'AbortError') return [];
      console.error('Failed to fetch Indus sites:', err);
      if (reqGen !== _customerFetchGeneration || getActiveCustomerId() !== cid) return [];
      indusSiteData = [];
      if (currentIndusSubpage === 'site') {
        currentDataset = [];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
      if (typeof showSvgErrorPopup === 'function') {
        showSvgErrorPopup(err.message || 'Failed to retrieve site details from database.', 'Database Error');
      }
      return [];
    }
  }
  window.fetchIndusSites = fetchIndusSites;
  
  async function fetchIndusGbpa(renderAfter = true) {
    const reqGen = _customerFetchGeneration;
    const { cid, params } = _buildCustomerQueryParams();
    try {
      if (typeof NexusApi !== 'undefined' && NexusApi.indusGbpa) {
        const resp = await NexusApi.indusGbpa.getAll(params);
        if (reqGen !== _customerFetchGeneration || getActiveCustomerId() !== cid) return [];
        const rawItems = (resp && resp.items) ? resp.items : [];
        indusProductsData = rawItems.map(item => {
          const isNsActive = Boolean(item.non_standard === true || item.nonStandard === true || String(item.non_standard).toLowerCase() === 'true' || String(item.non_standard).toLowerCase() === 'active');
          return {
            ...item,
            non_standard: isNsActive ? 'Active' : 'In - Active',
            nonStandard: isNsActive
          };
        });
      }
      if (currentIndusSubpage === 'products') {
        currentDataset = [...indusProductsData];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
      return indusProductsData;
    } catch (err) {
      if (err && err.name === 'AbortError') return [];
      console.error('Failed to fetch Indus GBPA items:', err);
      if (reqGen !== _customerFetchGeneration || getActiveCustomerId() !== cid) return [];
      indusProductsData = [];
      if (currentIndusSubpage === 'products') {
        currentDataset = [];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
      if (typeof showSvgErrorPopup === 'function') {
        showSvgErrorPopup(err.message || 'Failed to retrieve GBPA records from database.', 'Database Error');
      }
      return [];
    }
  }
  window.fetchIndusGbpa = fetchIndusGbpa;
  
  async function fetchIndusInfra(renderAfter = true, bypassCache = false) {
    const reqGen = _customerFetchGeneration;
    const { cid, params } = _buildCustomerQueryParams();
    if (bypassCache) params.bypassCache = true;
    try {
      if (typeof NexusApi !== 'undefined' && NexusApi.indusInfra) {
        const resp = await NexusApi.indusInfra.getAll(params);
        if (reqGen !== _customerFetchGeneration || getActiveCustomerId() !== cid) return [];
        indusInfraData = (resp && resp.items) ? resp.items : [];
        window.indusInfraData = indusInfraData;
      }
      if (currentIndusSubpage === 'infra') {
        currentDataset = [...indusInfraData];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
      return indusInfraData;
    } catch (err) {
      if (err && err.name === 'AbortError') return [];
      console.error('Failed to fetch Indus Infra items:', err);
      if (reqGen !== _customerFetchGeneration || getActiveCustomerId() !== cid) return [];
      indusInfraData = [];
      if (currentIndusSubpage === 'infra') {
        currentDataset = [];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
      if (typeof showSvgErrorPopup === 'function') {
        showSvgErrorPopup(err.message || 'Failed to retrieve infrastructure details from database.', 'Database Error');
      }
      return [];
    }
  }
  window.fetchIndusInfra = fetchIndusInfra;
  
  async function fetchIndusEsh(renderAfter = true) {
    const reqGen = _customerFetchGeneration;
    const { cid, cname } = _buildCustomerQueryParams();
    const eshParams = { page: 1, page_size: 500 };
    if (cid !== null) eshParams.customer_id = cid;
    if (cname) eshParams.company_name = cname;
    try {
      if (typeof NexusApi !== 'undefined' && NexusApi.indusEsh) {
        const resp = await NexusApi.indusEsh.getAll(eshParams);
        if (reqGen !== _customerFetchGeneration || getActiveCustomerId() !== cid) return [];
        indusEshData = (resp && resp.items) ? resp.items : [];
      }
      if (currentIndusSubpage === 'esh') {
        currentDataset = [...indusEshData];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
      return indusEshData;
    } catch (err) {
      if (err && err.name === 'AbortError') return [];
      console.error('Failed to fetch Indus ESH items:', err);
      if (reqGen !== _customerFetchGeneration || getActiveCustomerId() !== cid) return [];
      indusEshData = [];
      if (currentIndusSubpage === 'esh') {
        currentDataset = [];
        if (renderAfter && typeof applyFiltersAndRender === 'function') {
          applyFiltersAndRender();
        }
      }
      if (typeof showSvgErrorPopup === 'function') {
        showSvgErrorPopup(err.message || 'Failed to retrieve ESH records from database.', 'Database Error');
      }
      return [];
    }
  }
  window.fetchIndusEsh = fetchIndusEsh;
  
  function openIndusTowersPage(customerId, customerName) {
    const prevCustId = getActiveCustomerId();
    const isSwitchingCustomer = (customerId !== undefined && customerId !== null && String(customerId).trim() !== '' && String(prevCustId || '') !== String(customerId).trim());

    _customerFetchGeneration += 1;
    if (typeof window.NexusRequestManager !== 'undefined') {
      window.NexusRequestManager.onModuleNavigate(`indus_towers_${customerId || customerName || 'active'}`);
    }

    if (customerName && String(customerName).trim()) {
      window.currentCustomerName = String(customerName).trim();
      try { sessionStorage.setItem('nexus_active_customer_name', window.currentCustomerName); } catch (e) {}
    }
    if (customerId !== undefined && customerId !== null && String(customerId).trim() !== '') {
      window.currentCustomerId = customerId;
      try { sessionStorage.setItem('nexus_active_customer_id', String(customerId)); } catch (e) {}
      if (typeof masterCustomerData !== 'undefined' && Array.isArray(masterCustomerData)) {
        const matched = masterCustomerData.find(c => String(c.customer_id || c.id) === String(customerId));
        if (matched) window.currentCustomerContext = matched;
      }
    } else if (customerName && String(customerName).trim()) {
      let resolvedId = null;
      if (typeof masterCustomerData !== 'undefined' && Array.isArray(masterCustomerData)) {
        const cleanLow = String(customerName).trim().toLowerCase();
        const matched = masterCustomerData.find(c =>
          String(c.customerName || c.customer_name || c.legalName || '').trim().toLowerCase() === cleanLow
        );
        if (matched) {
          resolvedId = matched.customer_id || matched.id || null;
          window.currentCustomerContext = matched;
        }
      }
      if (resolvedId !== null) {
        window.currentCustomerId = resolvedId;
        try { sessionStorage.setItem('nexus_active_customer_id', String(resolvedId)); } catch (e) {}
      } else {
        window.currentCustomerId = null;
        window.currentCustomerContext = null;
        try { sessionStorage.removeItem('nexus_active_customer_id'); } catch (e) {}
      }
    }
    const displayName = window.currentCustomerName || (function() {
      try { return sessionStorage.getItem('nexus_active_customer_name') || ''; } catch (e) { return ''; }
    })() || 'Customer';
    currentModule = 'indus_towers';
    if (isSwitchingCustomer || !currentIndusSubpage) {
      currentIndusSubpage = 'site';
      activeColumnFilters = {};
    }
    // Always clear previous customer's in-memory arrays & project context before rendering
    window.currentViewedProjectId = null;
    window.currentViewedProjectType = '';
    window.currentViewedSubProjectType = '';
    indusSiteData = [];
    indusProductsData = [];
    indusInfraData = [];
    indusProjectsData = [];
    window.indusProjectsData = [];
    indusEshData = [];
    indusProductMaterialsData = [];
    indusProductExpensesData = [];
    indusProductInfraData = [];
    indusProjectTransportData = [];
    indusProjectSurveyData = [];
    window._siteContactCustomerPool = [];
    updateURL();
    renderApp();
    showToast(`Navigated to ${displayName}`);
  }
  
  function loadIndusDataset() {
    if (currentIndusSubpage === 'site') {
      currentDataset = [...indusSiteData];
      fetchIndusSites(true, true);
    } else if (currentIndusSubpage === 'products') {
      currentDataset = [...indusProductsData];
      fetchIndusGbpa(true);
    } else if (currentIndusSubpage === 'infra') {
      currentDataset = [...indusInfraData];
      fetchIndusInfra(true, true);
    } else if (currentIndusSubpage === 'projects') {
      currentDataset = [...indusProjectsData];
      fetchIndusProjects(true, true);
    } else if (currentIndusSubpage === 'esh') {
      currentDataset = [...indusEshData];
      fetchIndusEsh(true);
    } else if (currentIndusSubpage === 'project_type_details') {
      if (currentIndusProjectTypeSubpage === 'transport') {
        currentDataset = [...indusProjectTransportData];
      } else {
        currentDataset = [...indusProjectSurveyData];
      }
    } else if (currentIndusSubpage === 'product_details') {
      const activeCust = getActiveGbpaCustomerName();
      const activeCid = getActiveCustomerId();
      const custParams = { ...(activeCid ? { customer_id: activeCid } : {}), ...(activeCust ? { customer_name: activeCust } : {}) };
      const itemFilter = getActiveGbpaItemFilter();
      if (currentIndusProductSubpage === 'materials') {
        currentDataset = [...indusProductMaterialsData];
        if (typeof NexusApi !== 'undefined' && NexusApi.indusGbpaMaterials) {
          NexusApi.indusGbpaMaterials.getAll({ ...custParams, ...itemFilter, page: 1, page_size: 500 }).then(resp => {
            if (resp && resp.items) {
              indusProductMaterialsData = resp.items;
              if (currentIndusSubpage === 'product_details' && currentIndusProductSubpage === 'materials') {
                currentDataset = [...indusProductMaterialsData];
                if (typeof applyFiltersAndRender === 'function') applyFiltersAndRender();
              }
            }
          }).catch(err => console.warn('Async loadIndusDataset Materials fetch error:', err));
        }
      } else if (currentIndusProductSubpage === 'expenses') {
        currentDataset = [...indusProductExpensesData];
        if (typeof NexusApi !== 'undefined' && NexusApi.indusGbpaExpenses) {
          NexusApi.indusGbpaExpenses.getAll({ ...custParams, ...itemFilter, page: 1, page_size: 500 }).then(resp => {
            if (resp && resp.items) {
              indusProductExpensesData = resp.items;
              if (currentIndusSubpage === 'product_details' && currentIndusProductSubpage === 'expenses') {
                currentDataset = [...indusProductExpensesData];
                if (typeof applyFiltersAndRender === 'function') applyFiltersAndRender();
              }
            }
          }).catch(err => console.warn('Async loadIndusDataset Expenses fetch error:', err));
        }
      } else if (currentIndusProductSubpage === 'infra') {
        currentDataset = [...indusProductInfraData];
        if (typeof NexusApi !== 'undefined' && NexusApi.indusGbpaInfra) {
          NexusApi.indusGbpaInfra.getAll({ ...custParams, ...itemFilter, page: 1, page_size: 500 }).then(resp => {
            if (resp && resp.items) {
              indusProductInfraData = resp.items;
              if (currentIndusSubpage === 'product_details' && currentIndusProductSubpage === 'infra') {
                currentDataset = [...indusProductInfraData];
                if (typeof applyFiltersAndRender === 'function') applyFiltersAndRender();
              }
            }
          }).catch(err => console.warn('Async loadIndusDataset Infra fetch error:', err));
        }
      } else if (currentIndusProductSubpage === 'rate') {
        currentDataset = [...indusProductRateData];
      }
    }
  }
  


  // Save Indus Towers Form Record
  window.saveIndusTowersRecord = async function() {
        // Direct Add Sites save path (works both from Master -> Customer -> Site and Commercial -> New Project -> Edit)
        const addSiteCardEl = document.getElementById('addSiteCard');
        const isAddSiteOpen = Boolean(
          (addSiteCardEl && addSiteCardEl.style.display === 'block') ||
          window._commercialNewProjectSiteTargetRow
        );
        if (isAddSiteOpen) {
          const siteCodeVal = document.getElementById('inpSiteId')?.value?.trim() || '';
          const whIdVal = document.getElementById('inpSiteWhId')?.value?.trim() || '';
          const siteNameVal = document.getElementById('inpSiteName')?.value?.trim() || '';
          const towerTypeVal = document.getElementById('inpSiteTowerType')?.value?.trim() || 'GBT';
          const districtVal = document.getElementById('inpSiteDistrict')?.value?.trim() || '';
          const townVal = document.getElementById('inpSiteTown')?.value?.trim() || '';
          const addressVal = document.getElementById('inpSiteAddress')?.value?.trim() || '';
          const latVal = document.getElementById('inpSiteLattitude')?.value?.trim() || '';
          const longVal = document.getElementById('inpSiteLongtitude')?.value?.trim() || '';
          const transportZoneVal = document.getElementById('inpSiteTransportZone')?.value?.trim() || '';
          const siteStatusToggle = document.getElementById('inpSiteStatusToggle');
          const statusVal = (siteStatusToggle && siteStatusToggle.checked) ? 'Active' : 'In - Active';

          if (!siteCodeVal) {
            if (typeof showSvgErrorPopup === 'function') showSvgErrorPopup('Please enter Site ID.', 'Error Message!');
            else showToast('Please enter Site ID');
            return;
          }
          if (!siteNameVal) {
            if (typeof showSvgErrorPopup === 'function') showSvgErrorPopup('Please enter Site Name.', 'Error Message!');
            else showToast('Please enter Site Name');
            return;
          }

          const commCtx = window._commercialAddSiteCustomer || null;
          const effCustomerId = (commCtx && commCtx.customer_id) ? commCtx.customer_id : getActiveCustomerId();
          const effCustomerName = (commCtx && commCtx.customer_name) ? commCtx.customer_name : getActiveGbpaCustomerName();
          const payload = {
            customer_id: effCustomerId || null,
            customer_name: effCustomerName || null,
            site_code: siteCodeVal,
            site_name: siteNameVal,
            wh_id: whIdVal || null,
            tower_type: towerTypeVal || 'GBT',
            district: districtVal || null,
            town: townVal || null,
            address: addressVal || null,
            latitude: latVal || null,
            longitude: longVal || null,
            transport_zone: transportZoneVal || null,
            status: statusVal,
            contacts: (typeof draftSiteContacts !== 'undefined' && draftSiteContacts.length > 0) ? draftSiteContacts : []
          };

          if (typeof NexusApi !== 'undefined' && NexusApi.indusSites) {
            try {
              const existingSiteId = window._commercialExistingMasterSiteId || null;
              if (existingSiteId && typeof NexusApi.indusSites.update === 'function') {
                await NexusApi.indusSites.update(existingSiteId, payload);
              } else {
                await NexusApi.indusSites.create(payload);
              }
              const targetRow = window._commercialNewProjectSiteTargetRow || null;
              window._commercialNewProjectSiteTargetRow = null;
              window._commercialAddSiteCustomer = null;
              window._commercialExistingMasterSiteId = null;

              if (targetRow) {
                try {
                  await fetch('/api/v1/commercial/projects/save-new-project-details', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                      id: targetRow.id,
                      poNo: targetRow.poNo || '',
                      siteId: siteCodeVal,
                      siteName: siteNameVal,
                      submitToPm: false
                    })
                  });
                } catch (e) {}
                const normSid = siteCodeVal.trim().toLowerCase();
                [
                  typeof commercialWorklistData !== 'undefined' ? commercialWorklistData : null,
                  typeof currentDataset !== 'undefined' ? currentDataset : null,
                  typeof filteredDataset !== 'undefined' ? filteredDataset : null
                ].forEach(arr => {
                  if (!Array.isArray(arr)) return;
                  arr.forEach(r => {
                    if (String(r.id) === String(targetRow.id) || (normSid && String(r.siteId || '').trim().toLowerCase() === normSid)) {
                      r.siteName = siteNameVal;
                      if (districtVal) r.district = districtVal;
                      if (townVal) r.town = townVal;
                    }
                  });
                });
                if (typeof draftSiteContacts !== 'undefined') draftSiteContacts = [];
                closeSideForm();
                if (typeof applyFiltersAndRender === 'function') applyFiltersAndRender();
                if (typeof showSvgSuccessPopup === 'function') showSvgSuccessPopup('Site saved successfully!', 'Task Completed');
                else showToast('Site saved successfully!');
                return;
              }

              await fetchIndusSites(true);
              if (typeof draftSiteContacts !== 'undefined') draftSiteContacts = [];
              closeSideForm();
              if (typeof showSvgSuccessPopup === 'function') showSvgSuccessPopup('Site added successfully!', 'Task Completed');
              else showToast('Site added successfully!');
            } catch (err) {
              console.error('Failed to save site:', err);
              const errMsg = err.detail || err.message || 'Failed to save site details.';
              if (typeof showSvgErrorPopup === 'function') showSvgErrorPopup(errMsg, 'Error Message!');
              else showToast(errMsg);
            }
          }
          return;
        }

        const activeCustomerId = getActiveCustomerId();
        if (!activeCustomerId) {
          const msg = 'No active customer selected. Please select a customer first.';
          if (typeof showSvgErrorPopup === 'function') {
            showSvgErrorPopup(msg, 'Validation Error');
          } else if (typeof showToast === 'function') {
            showToast(msg);
          }
          return;
        }
        if (currentIndusSubpage === 'projects') {
          const projectType = document.getElementById('inpProjectType')?.value?.trim();
          const subProjectType = document.getElementById('inpSubProjectType')?.value?.trim();
          const upgradationType = document.getElementById('inpProjectUpgradationType')?.value?.trim() || "Major";
          const tat = document.getElementById('inpProjectTat')?.value?.trim() || "30 Days";
          const indusPm = document.getElementById('inpIndusPm')?.value?.trim() || "";
          const indusScm = document.getElementById('inpIndusScm')?.value?.trim() || "";
          const pm = document.getElementById('inpProjectPm')?.value?.trim() || "";
          const surveyToggle = document.getElementById('inpProjectSurveyToggle');
          const survey = (surveyToggle && surveyToggle.checked) ? "Yes" : "No";
          const transportToggle = document.getElementById('inpProjectTransportToggle');
          const additionalTransport = (transportToggle && transportToggle.checked) ? "Yes" : "No";
          const statusToggle = document.getElementById('inpProjectStatusToggle');
          const status = (statusToggle && statusToggle.checked) ? "Active" : "In - Active";
  
          if (!projectType) {
            if (typeof showSvgErrorPopup === 'function') {
              showSvgErrorPopup('Please select Project Type', 'Validation Error');
            } else {
              showToast('Please select Project Type');
            }
            return;
          }
  
          if (!subProjectType) {
            if (typeof showSvgErrorPopup === 'function') {
              showSvgErrorPopup('Please enter Sub - Project Type', 'Validation Error');
            } else {
              showToast('Please enter Sub - Project Type');
            }
            return;
          }

          const normPT = projectType.trim().toLowerCase();
          const normSubPT = subProjectType.trim().toLowerCase();
          const isDupProject = Array.isArray(indusProjectsData) && indusProjectsData.some(p =>
            String(p.projectType || p.project_type || '').trim().toLowerCase() === normPT &&
            String(p.subProjectType || p.sub_project_type || '').trim().toLowerCase() === normSubPT
          );
          if (isDupProject) {
            const dupMsg = `Project Type "${projectType}" with Sub-Project Type "${subProjectType}" already exists.`;
            if (typeof showSvgErrorPopup === 'function') {
              showSvgErrorPopup(dupMsg, 'Duplicate Entry');
            } else {
              showToast(dupMsg);
            }
            return;
          }
  
          const activeCustName = getActiveGbpaCustomerName();
          const payload = {
            customer_id: activeCustomerId,
            company_name: activeCustName,
            customer_name: activeCustName,
            project_type: projectType,
            sub_project_type: subProjectType,
            upgradation_type: upgradationType,
            tat: tat,
            indus_pm: indusPm,
            indus_scm: indusScm,
            pm: pm,
            survey: survey,
            additional_transport: additionalTransport,
            status: status
          };
  
          if (typeof NexusApi !== 'undefined' && NexusApi.indusProjects) {
            try {
              await NexusApi.indusProjects.create(payload);
              await fetchIndusProjects(true);
              closeSideForm();
              if (typeof showSvgSuccessPopup === 'function') {
                showSvgSuccessPopup('Project added successfully!', 'Task Completed');
              } else {
                showToast(`Project ${projectType} successfully saved & added to table!`);
              }
            } catch (err) {
              console.error('Failed to save project:', err);
              if (typeof showSvgErrorPopup === 'function') {
                showSvgErrorPopup(err.message || 'Failed to save project', 'Error');
              } else {
                showToast('Failed to save project');
              }
            }
          } else {
            const newRecord = {
              id: `indus-proj-${Date.now()}`,
              ...payload,
              projectType,
              subProjectType,
              upgradationType,
              additionalTransport
            };
            indusProjectsData.unshift(newRecord);
            loadIndusDataset();
            applyFiltersAndRender();
            closeSideForm();
            showToast(`Project ${projectType} successfully saved & added to table!`);
          }
          return;
        }
  
        if (currentIndusSubpage === 'project_type_details') {
          if (currentIndusProjectTypeSubpage === 'transport') {
            const itemCode = document.getElementById('inpProjectTransItemCode')?.value || "KTN";
            const itemDescription = document.getElementById('inpProjectTransItemDesc')?.value || "KTN";
            const zoneSelect = document.getElementById('inpProjectTransZone');
            const transportZone = zoneSelect ? zoneSelect.value : "Zone 1";
            const qty = document.getElementById('inpProjectTransQty')?.value || "1";
            const statusToggle = document.getElementById('inpProjectTransStatusToggle');
            const status = (statusToggle && statusToggle.checked) ? "Active" : "In - Active";
  
            const newRecord = {
              id: `transport-${Date.now()}`,
              itemCode,
              itemDescription,
              transportZone,
              qty,
              status
            };
            indusProjectTransportData.push(newRecord);
            loadIndusDataset();
            applyFiltersAndRender();
            closeSideForm();
            showToast(`Transport item ${itemCode} successfully saved!`);
            return;
          }
  
          const descriptionInput = document.getElementById('inpProjectTypeDescription')?.value || "KTN";
          const newRecord = {
            id: `proj-desc-${Date.now()}`,
            description: descriptionInput
          };
          indusProjectSurveyData.push(newRecord);
          loadIndusDataset();
          applyFiltersAndRender();
          closeSideForm();
          showToast(`Record ${descriptionInput} successfully saved!`);
          return;
        }
  
        if (currentIndusSubpage === 'product_details') {
          if (currentIndusProductSubpage === 'rate') {
            const from = document.getElementById('inpProdRateFrom')?.value || "230510678";
            const to = document.getElementById('inpProdRateTo')?.value || "230510678";
            const gbpa = document.getElementById('inpProdRateGbpa')?.value || "230510678";
            const rate = document.getElementById('inpProdRateType')?.value || "Parent";
            const prodRateStatusToggle = document.getElementById('inpProdRateStatusToggle');
            const status = (prodRateStatusToggle && prodRateStatusToggle.checked) ? "Active" : "In - Active";
  
            const newRecord = {
              id: `prod-rate-${Date.now()}`,
              from,
              to,
              gbpa,
              rate,
              status
            };
  
            indusProductRateData.push(newRecord);
            loadIndusDataset();
            applyFiltersAndRender();
            closeSideForm();
            showToast(`Rate record successfully saved & added to table!`);
            return;
          }
  
          if (currentIndusProductSubpage === 'infra') {
            const infraCategory = document.getElementById('inpProdInfraCategory')?.value?.trim() || '';
            const infraDescription = document.getElementById('inpProdInfraDescription')?.value?.trim() || '';
            const typeSelect = document.getElementById('inpProdInfraType');
            const type = (typeSelect && typeSelect.value !== "Parent / Child") ? typeSelect.value : "Parent";
            const prodInfraStatusToggle = document.getElementById('inpProdInfraStatusToggle');
            const status = (prodInfraStatusToggle && prodInfraStatusToggle.checked) ? "Active" : "In - Active";

            if (!infraCategory) {
              if (typeof showSvgErrorPopup === 'function') {
                showSvgErrorPopup('Please select Infra Category.', 'Validation Error');
              } else {
                showToast('Please select Infra Category');
              }
              return;
            }

            if (!infraDescription) {
              if (typeof showSvgErrorPopup === 'function') {
                showSvgErrorPopup('Please select Infra Description.', 'Validation Error');
              } else {
                showToast('Please select Infra Description');
              }
              return;
            }

            const normDesc = infraDescription.trim().replace(/\s+/g, ' ').toLowerCase();
            const existingDupInfra = (Array.isArray(window.indusProductInfraData) ? window.indusProductInfraData : []).find(i =>
              String(i.infra_description || i.infraDescription || '').trim().replace(/\s+/g, ' ').toLowerCase() === normDesc
            );
            if (existingDupInfra) {
              if (typeof showSvgErrorPopup === 'function') {
                showSvgErrorPopup('This Infra Description already exists. Please select a unique Infra Description.', 'Duplicate Error');
              } else {
                showToast('This Infra Description already exists.');
              }
              return;
            }

            const matchedInfra = (Array.isArray(window.indusInfraData) ? window.indusInfraData : []).find(i =>
              (i.infra_category || i.infraCategory || '') === infraCategory &&
              (!infraDescription || (i.infra_description || i.infraDescription || '') === infraDescription)
            );
            const infraCode = (matchedInfra && (matchedInfra.infra_code || matchedInfra.infraCode)) || `INF-${Date.now().toString().slice(-6)}`;

            const resolvedGbpaItemCode = (typeof window.getActiveGbpaItemCode === 'function' ? window.getActiveGbpaItemCode(selectedProductName) : '') || null;
            const payload = {
              customer_id: activeCustomerId,
              customer_name: getActiveGbpaCustomerName(),
              infra_code: infraCode,
              infra_category: infraCategory,
              infra_description: infraDescription,
              infra_type: type,
              status: status,
              item_name: selectedProductName || null,
              item_code: resolvedGbpaItemCode
            };
  
            try {
              if (typeof NexusApi !== 'undefined' && NexusApi.indusGbpaInfra) {
                await NexusApi.indusGbpaInfra.create(payload);
              }
              await fetchGbpaInfra(true);
              closeSideForm();
              if (typeof showSvgSuccessPopup === 'function') {
                showSvgSuccessPopup('GBPA infrastructure added successfully!', 'Task Completed');
              } else {
                showToast('GBPA infrastructure added successfully!');
              }
            } catch (err) {
              console.error('Failed to create GBPA infrastructure:', err);
              const isConflict = err.isConflict || (err.statusCode === 409) || (err.message && err.message.toLowerCase().includes('already exists'));
              const errMsg = err.detail || err.message || (isConflict
                ? 'This Infra record already exists.'
                : 'Failed to save GBPA infrastructure.');
              if (typeof showSvgErrorPopup === 'function') {
                showSvgErrorPopup(errMsg, isConflict ? 'Duplicate Error' : 'Database Error');
              } else {
                showToast(errMsg);
              }
            }
            return;
          }
  
          if (currentIndusProductSubpage === 'expenses') {
            const expenseHead = document.getElementById('inpProdExpenseHead')?.value?.trim() || '';
            const expenseCategory = document.getElementById('inpProdExpenseCategory')?.value?.trim() || '';
            const expenseDescription = document.getElementById('inpProdExpenseDescription')?.value?.trim() || '';
            const typeSelect = document.getElementById('inpProdExpenseType');
            const type = (typeSelect && typeSelect.value !== "Parent / Child") ? typeSelect.value : "Parent";
            const prodExpenseStatusToggle = document.getElementById('inpProdExpenseStatusToggle');
            const status = (prodExpenseStatusToggle && prodExpenseStatusToggle.checked) ? "Active" : "In - Active";
  
            if (!expenseHead) {
              if (typeof showSvgErrorPopup === 'function') {
                showSvgErrorPopup('Please select Expense Head.', 'Validation Error');
              } else {
                showToast('Please select Expense Head');
              }
              return;
            }
  
            if (!expenseCategory) {
              if (typeof showSvgErrorPopup === 'function') {
                showSvgErrorPopup('Please select Expense Type.', 'Validation Error');
              } else {
                showToast('Please select Expense Type');
              }
              return;
            }
  
            const resolvedGbpaItemCode = (typeof window.getActiveGbpaItemCode === 'function' ? window.getActiveGbpaItemCode(selectedProductName) : '') || null;
            const payload = {
              customer_id: activeCustomerId,
              customer_name: getActiveGbpaCustomerName(),
              expense_head: expenseHead,
              expense_category: expenseCategory,
              expense_description: expenseDescription,
              expense_type: type,
              status: status,
              item_name: selectedProductName || null,
              item_code: resolvedGbpaItemCode,
              expense_code: expenseHead
            };
  
            try {
              if (typeof NexusApi !== 'undefined' && NexusApi.indusGbpaExpenses) {
                await NexusApi.indusGbpaExpenses.create(payload);
              }
              await fetchGbpaExpenses(true);
              closeSideForm();
              if (typeof showSvgSuccessPopup === 'function') {
                showSvgSuccessPopup('GBPA expense added successfully!', 'Task Completed');
              } else {
                showToast('GBPA expense added successfully!');
              }
            } catch (err) {
              console.error('Failed to create GBPA expense:', err);
              const errMsg = err.detail || err.message || 'Failed to save GBPA expense.';
              if (typeof showSvgErrorPopup === 'function') {
                showSvgErrorPopup(errMsg, 'Database Error');
              } else {
                showToast(errMsg);
              }
            }
            return;
          }
  
          const materialHead = document.getElementById('inpMaterialHead')?.value?.trim() || '';
          const materialCategory = document.getElementById('inpMaterialCategory')?.value?.trim() || '';
          const materialDescription = document.getElementById('inpMaterialDescription')?.value?.trim() || '';
          const make = document.getElementById('inpMaterialMake')?.value?.trim() || '';
          const typeSelect = document.getElementById('inpMaterialType');
          const type = (typeSelect && typeSelect.value !== "Parent / Child") ? typeSelect.value : "Parent";
          const ucf = document.getElementById('inpMaterialUcf')?.value?.trim() || '';
          const materialStatusToggle = document.getElementById('inpMaterialStatusToggle');
          const status = (materialStatusToggle && materialStatusToggle.checked) ? "Active" : "In - Active";
  
          if (!materialHead) {
            if (typeof showSvgErrorPopup === 'function') {
              showSvgErrorPopup('Please enter Material Head.', 'Validation Error');
            } else {
              showToast('Please enter Material Head');
            }
            return;
          }
  
          if (!materialCategory) {
            if (typeof showSvgErrorPopup === 'function') {
              showSvgErrorPopup('Please enter Material Category.', 'Validation Error');
            } else {
              showToast('Please enter Material Category');
            }
            return;
          }
  
          const resolvedGbpaItemCode = (typeof window.getActiveGbpaItemCode === 'function' ? window.getActiveGbpaItemCode(selectedProductName) : '') || null;
          const payload = {
            customer_id: activeCustomerId,
            customer_name: getActiveGbpaCustomerName(),
            material_head: materialHead,
            material_category: materialCategory,
            material_description: materialDescription,
            material_type: type,
            uom: ucf,
            status: status,
            company_name: make || null,
            item_name: selectedProductName || null,
            item_code: resolvedGbpaItemCode,
            material_code: materialHead
          };
  
          try {
            if (typeof NexusApi !== 'undefined' && NexusApi.indusGbpaMaterials) {
              await NexusApi.indusGbpaMaterials.create(payload);
            }
            await fetchGbpaMaterials(true);
            closeSideForm();
            if (typeof showSvgSuccessPopup === 'function') {
              showSvgSuccessPopup('GBPA material added successfully!', 'Task Completed');
            } else {
              showToast('GBPA material added successfully!');
            }
          } catch (err) {
            console.error('Failed to create GBPA material:', err);
            const errMsg = err.detail || err.message || 'Failed to save GBPA material.';
            if (typeof showSvgErrorPopup === 'function') {
              showSvgErrorPopup(errMsg, 'Database Error');
            } else {
              showToast(errMsg);
            }
          }
          return;
        }
  
        if (currentIndusSubpage === 'infra') {
          const infraCategory = document.getElementById('inpInfraCategory')?.value?.trim() || "";
          const infraDescription = document.getElementById('inpInfraDescription')?.value?.trim() || "";
          const uom = document.getElementById('inpInfraUom')?.value?.trim() || "";
          const commissioningToggle = document.getElementById('inpInfraCommissioningToggle');
          const commissioning = (commissioningToggle && commissioningToggle.checked) ? "Yes" : "No";
          const iMapToggle = document.getElementById('inpInfraIMapToggle');
          const iMap = (iMapToggle && iMapToggle.checked) ? "Yes" : "No";
          const infraStatusToggle = document.getElementById('inpInfraStatusToggle');
          const status = (infraStatusToggle && infraStatusToggle.checked) ? "Active" : "In - Active";
  
          if (!infraCategory) {
            if (typeof showSvgErrorPopup === 'function') {
              showSvgErrorPopup('Infra Category is required.', 'Validation Error');
            } else {
              showToast('Infra Category is required.');
            }
            return;
          }

          if (infraDescription) {
            const normTarget = infraDescription.trim().toLowerCase();
            const isDupDesc = Array.isArray(indusInfraData) && indusInfraData.some(item =>
              String(item.infraDescription || item.infra_description || '').trim().toLowerCase() === normTarget
            );
            if (isDupDesc) {
              const dupMsg = `Infra Description "${infraDescription}" already exists. Duplicates are not allowed.`;
              if (typeof showSvgErrorPopup === 'function') {
                showSvgErrorPopup(dupMsg, 'Duplicate Entry');
              } else {
                showToast(dupMsg);
              }
              return;
            }
          }
  
          const payload = {
            customer_id: getActiveCustomerId(),
            customerName: getActiveGbpaCustomerName(),
            companyName: 'Nexus',
            infraCategory,
            infraDescription,
            uom,
            commissioning,
            iMap,
            status
          };
  
          try {
            if (typeof NexusApi !== 'undefined' && NexusApi.indusInfra) {
              const created = await NexusApi.indusInfra.create(payload);
              await fetchIndusInfra(true);
              closeSideForm();
              const frm = document.getElementById('frmAddInfra');
              if (frm) frm.reset();
              if (typeof showSvgSuccessPopup === 'function') {
                showSvgSuccessPopup('Infrastructure details added successfully!', 'Task Completed');
              } else {
                showToast('Infrastructure details added successfully!');
              }
            } else {
              throw new Error('API client not available');
            }
          } catch (err) {
            console.error('Failed to create infra record:', err);
            const errMsg = err.detail || err.message || 'Failed to add infrastructure details. Please try again.';
            if (typeof showSvgErrorPopup === 'function') {
              showSvgErrorPopup(errMsg, 'Database Error');
            } else {
              showToast(errMsg);
            }
          }
          return;
        }
  
        if (currentIndusSubpage === 'products') {
          const itemCode = document.getElementById('inpGbpaItemCode')?.value?.trim() || '';
          const productName = document.getElementById('inpGbpaProductName')?.value?.trim() || '';
          const productType = document.getElementById('inpGbpaProductType')?.value?.trim() || 'Capex';
          const productDescription = document.getElementById('inpGbpaProductDescription')?.value?.trim() || '';
          const uom = document.getElementById('inpGbpaUom')?.value?.trim() || 'Pcs';
          const rate = document.getElementById('inpGbpaRate')?.value?.trim() || '0.00';
          const hsnSacType = document.getElementById('inpGbpaHsnSac')?.value?.trim() || 'HSN';
          const hsnSacCode = document.getElementById('inpGbpaHsnSacCode')?.value?.trim() || '';
          const gstRate = document.getElementById('inpGbpaGst')?.value?.trim() || '';
          const budgetPercent = document.getElementById('inpGbpaBudgetPercent')?.value?.trim() || '';
          const budgetAmount = document.getElementById('inpGbpaBudgetAmount')?.value?.trim() || '';
          const nonStandardToggle = document.getElementById('inpGbpaNonStandardToggle');
          const nonStandard = Boolean(nonStandardToggle && nonStandardToggle.checked);
          const materialsToggle = document.getElementById('inpGbpaMaterialsToggle');
          const expensesToggle = document.getElementById('inpGbpaExpensesToggle');
          const infraToggle = document.getElementById('inpGbpaInfraToggle');
          const infraTypeVal = (infraToggle && infraToggle.checked) ? (document.getElementById('inpGbpaInfraType')?.value?.trim() || '') : '';
          const statusToggle = document.getElementById('inpGbpaStatusToggle');
          const status = (statusToggle && statusToggle.checked) ? 'Active' : 'In - Active';
  
          if (!itemCode) {
            if (typeof showSvgErrorPopup === 'function') {
              showSvgErrorPopup('Please enter Item Code.', 'Validation Error');
            } else {
              showToast('Please enter Item Code');
            }
            return;
          }
  
          if (!productName) {
            if (typeof showSvgErrorPopup === 'function') {
              showSvgErrorPopup('Please enter Item Name.', 'Validation Error');
            } else {
              showToast('Please enter Item Name');
            }
            return;
          }
  
          const payload = {
            company_name: 'Nexus',
            customer_id: getActiveCustomerId(),
            customer_name: getActiveGbpaCustomerName(),
            item_code: itemCode,
            item_name: productName,
            item_description: productDescription,
            item_type: productType,
            hsn_sac: hsnSacType,
            hsn_sac_code: hsnSacCode,
            gst_rate: gstRate || null,
            uom: uom,
            rate: rate,
            budget_percentage: budgetPercent,
            budget_amount: budgetAmount,
            non_standard: nonStandard,
            nonStandard: nonStandard,
            materials_enabled: Boolean(materialsToggle && materialsToggle.checked),
            expenses_enabled: Boolean(expensesToggle && expensesToggle.checked),
            infra_enabled: Boolean(infraToggle && infraToggle.checked),
            infra_type: infraTypeVal || null,
            status: status
          };
  
          try {
            if (typeof NexusApi !== 'undefined' && NexusApi.indusGbpa) {
              await NexusApi.indusGbpa.create(payload);
            }
            await fetchIndusGbpa(true);
            closeSideForm();
            if (typeof showSvgSuccessPopup === 'function') {
              showSvgSuccessPopup('GBPA record added successfully!', 'Task Completed');
            } else {
              showToast('GBPA record added successfully!');
            }
          } catch (err) {
            console.error('Failed to create GBPA item:', err);
            const errMsg = err.detail || err.message || 'Failed to save GBPA item.';
            if (typeof showSvgErrorPopup === 'function') {
              showSvgErrorPopup(errMsg, 'Error Message!');
            } else {
              showToast(errMsg);
            }
          }
          return;
        }
  
  
        const siteCodeVal = document.getElementById('inpSiteId')?.value?.trim() || '';
        const whIdVal = document.getElementById('inpSiteWhId')?.value?.trim() || '';
        const siteNameVal = document.getElementById('inpSiteName')?.value?.trim() || '';
        const towerTypeVal = document.getElementById('inpSiteTowerType')?.value?.trim() || 'GBT';
        const districtVal = document.getElementById('inpSiteDistrict')?.value?.trim() || '';
        const townVal = document.getElementById('inpSiteTown')?.value?.trim() || '';
        const addressVal = document.getElementById('inpSiteAddress')?.value?.trim() || '';
        const latVal = document.getElementById('inpSiteLattitude')?.value?.trim() || '';
        const longVal = document.getElementById('inpSiteLongtitude')?.value?.trim() || '';
        const transportZoneVal = document.getElementById('inpSiteTransportZone')?.value?.trim() || '';
        const siteStatusToggle = document.getElementById('inpSiteStatusToggle');
        const statusVal = (siteStatusToggle && siteStatusToggle.checked) ? 'Active' : 'In - Active';
  
        if (!siteCodeVal) {
          if (typeof showSvgErrorPopup === 'function') {
            showSvgErrorPopup('Please enter Site ID.', 'Error Message!');
          } else {
            showToast('Please enter Site ID');
          }
          return;
        }
        if (!siteNameVal) {
          if (typeof showSvgErrorPopup === 'function') {
            showSvgErrorPopup('Please enter Site Name.', 'Error Message!');
          } else {
            showToast('Please enter Site Name');
          }
          return;
        }
  
        const commCtx = window._commercialAddSiteCustomer || null;
        const payload = {
          customer_id: (commCtx && commCtx.customer_id) ? commCtx.customer_id : getActiveCustomerId(),
          customer_name: (commCtx && commCtx.customer_name) ? commCtx.customer_name : getActiveGbpaCustomerName(),
          site_code: siteCodeVal,
          site_name: siteNameVal,
          wh_id: whIdVal || null,
          tower_type: towerTypeVal || 'GBT',
          district: districtVal || null,
          town: townVal || null,
          address: addressVal || null,
          latitude: latVal || null,
          longitude: longVal || null,
          transport_zone: transportZoneVal || null,
          status: statusVal,
          contacts: (typeof draftSiteContacts !== 'undefined' && draftSiteContacts.length > 0) ? draftSiteContacts : []
        };
  
        if (typeof NexusApi !== 'undefined' && NexusApi.indusSites) {
          try {
            const existingSiteId = window._commercialExistingMasterSiteId || null;
            const savedSite = (existingSiteId && typeof NexusApi.indusSites.update === 'function')
              ? await NexusApi.indusSites.update(existingSiteId, payload)
              : await NexusApi.indusSites.create(payload);
            const targetRow = window._commercialNewProjectSiteTargetRow || null;
            window._commercialNewProjectSiteTargetRow = null;
            window._commercialAddSiteCustomer = null;
            window._commercialExistingMasterSiteId = null;
            if (targetRow) {
              // Update respective Commercial New Project row(s) matching this Site ID in DB and UI
              try {
                await fetch('/api/v1/commercial/projects/save-new-project-details', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({
                    id: targetRow.id,
                    poNo: targetRow.poNo || '',
                    siteId: siteCodeVal,
                    siteName: siteNameVal,
                    submitToPm: false
                  })
                });
              } catch (e) {}
              const normSid = siteCodeVal.trim().toLowerCase();
              [
                typeof commercialWorklistData !== 'undefined' ? commercialWorklistData : null,
                typeof currentDataset !== 'undefined' ? currentDataset : null,
                typeof filteredDataset !== 'undefined' ? filteredDataset : null
              ].forEach(arr => {
                if (!Array.isArray(arr)) return;
                arr.forEach(r => {
                  if (String(r.id) === String(targetRow.id) || (normSid && String(r.siteId || '').trim().toLowerCase() === normSid)) {
                    r.siteName = siteNameVal;
                    if (districtVal) r.district = districtVal;
                    if (townVal) r.town = townVal;
                  }
                });
              });
              if (typeof draftSiteContacts !== 'undefined') draftSiteContacts = [];
              closeSideForm();
              if (typeof applyFiltersAndRender === 'function') applyFiltersAndRender();
              if (typeof showSvgSuccessPopup === 'function') {
                showSvgSuccessPopup('Site added successfully!', 'Task Completed');
              } else {
                showToast('Site added successfully!');
              }
              return;
            }
            await fetchIndusSites(true);
            if (typeof draftSiteContacts !== 'undefined') draftSiteContacts = [];
            closeSideForm();
            if (typeof showSvgSuccessPopup === 'function') {
              showSvgSuccessPopup('Site added successfully!', 'Task Completed');
            } else {
              showToast('Site added successfully!');
            }
          } catch (err) {
            console.error('Failed to create site:', err);
            const errMsg = err.detail || err.message || 'Failed to save site details.';
            if (typeof showSvgErrorPopup === 'function') {
              showSvgErrorPopup(errMsg, 'Error Message!');
            } else {
              showToast(errMsg);
            }
          }
        }
        return;

  };

  window.fetchIndusSites = typeof fetchIndusSites !== 'undefined' ? fetchIndusSites : window.fetchIndusSites;
  window.fetchIndusGbpa = typeof fetchIndusGbpa !== 'undefined' ? fetchIndusGbpa : window.fetchIndusGbpa;
  window.fetchIndusInfra = typeof fetchIndusInfra !== 'undefined' ? fetchIndusInfra : window.fetchIndusInfra;
  window.fetchIndusEsh = typeof fetchIndusEsh !== 'undefined' ? fetchIndusEsh : window.fetchIndusEsh;
  window.fetchIndusProjects = typeof fetchIndusProjects !== 'undefined' ? fetchIndusProjects : window.fetchIndusProjects;
  window.fetchGbpaMaterials = typeof fetchGbpaMaterials !== 'undefined' ? fetchGbpaMaterials : window.fetchGbpaMaterials;
  window.fetchGbpaExpenses = typeof fetchGbpaExpenses !== 'undefined' ? fetchGbpaExpenses : window.fetchGbpaExpenses;
  window.fetchGbpaInfra = typeof fetchGbpaInfra !== 'undefined' ? fetchGbpaInfra : window.fetchGbpaInfra;
  window.openIndusTowersPage = typeof openIndusTowersPage !== 'undefined' ? openIndusTowersPage : window.openIndusTowersPage;
  window.loadIndusDataset = typeof loadIndusDataset !== 'undefined' ? loadIndusDataset : window.loadIndusDataset;
  window.getActiveCustomerId = typeof getActiveCustomerId !== 'undefined' ? getActiveCustomerId : window.getActiveCustomerId;
  window.getActiveGbpaCustomerName = typeof getActiveGbpaCustomerName !== 'undefined' ? getActiveGbpaCustomerName : window.getActiveGbpaCustomerName;
})(window);
