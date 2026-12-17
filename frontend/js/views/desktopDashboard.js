/**
 * desktopDashboard.js — Desktop Studio Dashboard View Controller (Vanilla JS)
 * 
 * WHY:
 * Orchestrates the Desktop Dashboard by assembling modular components:
 * - ./desktop/desktopHeader.js: Studio branding, sync status, and admin action dialogs
 * - ./desktop/desktopFilters.js: Real-time collection search and timeline query engine
 * - ./desktop/articleCard.js: Garment cards with photo, pricing math, status controls, and WhatsApp e-bills
 */

import { renderIcon } from '../icons.js';
import { openAddArticleModal } from '../modals/addArticleModal.js';
import { openQrPairingModal } from '../modals/qrPairingModal.js';
import { renderHeaderHTML, bindHeaderEvents } from './desktop/desktopHeader.js?v=12';
import { filterArticles, getTodayISO } from './desktop/desktopFilters.js?v=10';
import { createArticleCard } from './desktop/articleCard.js?v=15';
import { formatINR } from '../utils.js';

export function createDesktopDashboard(containerEl, state) {
  let articles = state.articles || [];
  let shopName = state.shopName || localStorage.getItem('app_shop_name') || 'Bhavi';
  let shopTagline = state.shopTagline || localStorage.getItem('app_shop_tagline') || 'LUXURY BRIDAL ATELIER & STUDIO INVENTORY';
  let currentUser = state.currentUser || null;

  // Filters State
  const filterState = {
    searchQuery: '',
    stageFilter: 'all',
    selectedCategory: 'all',
    paymentFilter: 'all',
    jewelleryFilter: 'all',
    dateField: 'pickup_date',
    datePreset: 'all',
    filterMonth: '',
    filterSpecificDate: '',
    filterRangeStart: '',
    filterRangeEnd: '',
    sortBy: 'lexical',
  };

  let logoUrl = state.logoUrl || localStorage.getItem('app_logo_url') || '/assets/logo.png';

  // Mount Base Layout
  containerEl.innerHTML = `
    <div class="desktop-dashboard-wrapper">
      ${renderHeaderHTML(shopName, currentUser, logoUrl, shopTagline)}

      <main class="dashboard-main-content">
        <!-- Search & Filter Card -->
        <section class="search-filter-card">
          <!-- Summary Metrics Toggle Header -->
          <div class="dashboard-metrics-header" id="dashboard-metrics-header">
            <div class="metrics-header-info">
              <span class="metrics-header-icon">${renderIcon('layers', { size: 15, color: 'var(--gold)' })}</span>
              <span class="metrics-header-title">Showroom Summary</span>
            </div>
            <button type="button" id="btn-toggle-metrics" class="metrics-toggle-btn" title="Click to view total items and payment details">
              <span id="metrics-toggle-icon">${renderIcon('eye', { size: 14 })}</span>
              <span id="metrics-toggle-label">Show Amount &amp; Items</span>
            </button>
          </div>

          <!-- Summary Metrics Strip (Hidden by default, shown on button click) -->
          <div class="dashboard-metrics-summary is-hidden" id="dashboard-metrics-summary">
            <div class="summary-metric-card metric-card-items" title="Total pieces currently matching active filters">
              <div class="summary-metric-icon">
                ${renderIcon('layers', { size: 18, color: 'var(--gold)' })}
              </div>
              <div class="summary-metric-info">
                <span class="summary-metric-label">Total Items</span>
                <span class="summary-metric-val font-mono" id="metric-total-items">0</span>
              </div>
            </div>

            <div class="summary-metric-card metric-card-amount" title="Total booking value of items shown below">
              <div class="summary-metric-icon">
                ${renderIcon('indianRupee', { size: 18, color: '#FFFFFF' })}
              </div>
              <div class="summary-metric-info">
                <span class="summary-metric-label">Total Amount</span>
                <span class="summary-metric-val font-mono" id="metric-total-amount">₹0</span>
              </div>
            </div>

            <div class="summary-metric-card metric-card-paid" title="Total advance and payments collected for items shown below">
              <div class="summary-metric-icon">
                ${renderIcon('checkCircle', { size: 18, color: 'var(--success)' })}
              </div>
              <div class="summary-metric-info">
                <span class="summary-metric-label">Payment Done</span>
                <span class="summary-metric-val font-mono text-success" id="metric-payment-done">₹0</span>
              </div>
            </div>

            <div class="summary-metric-card metric-card-left" title="Pending balance dues for items shown below">
              <div class="summary-metric-icon">
                ${renderIcon('clock', { size: 18, color: 'var(--warning)' })}
              </div>
              <div class="summary-metric-info">
                <span class="summary-metric-label">Payment Left</span>
                <span class="summary-metric-val font-mono text-warning" id="metric-payment-left">₹0</span>
              </div>
            </div>
          </div>

          <div class="search-input-wrap">
            <div class="search-icon">${renderIcon('search', { size: 18, color: 'var(--text-muted)' })}</div>
            <input
              type="text"
              id="dashboard-search-input"
              class="search-input"
              placeholder="Search by Article ID (e.g. 0001), Customer, or Phone..."
            />
          </div>

          <!-- 3-Stage Workflow Chips Row -->
          <div class="filter-chips-row stage-chips-row">
            <div class="chips-group stage-chips-group" id="stage-chips-container">
              <span class="chips-label">Showroom Stage:</span>
              <button type="button" class="filter-chip active" data-stage="all">All Stages</button>
              <button type="button" class="filter-chip stage-chip-booked" data-stage="booked" title="Stage 1: Article booked with advance amount given">📌 1. Booked (Advance)</button>
              <button type="button" class="filter-chip stage-chip-picked" data-stage="picked_up" title="Stage 2: Customer picked up article & paid all amount">🛍️ 2. Picked Up (Taken)</button>
              <button type="button" class="filter-chip stage-chip-returned" data-stage="returned" title="Stage 3: Customer returned article back to shop">✅ 3. Returned (Back in Shop)</button>
              <div class="stage-alert-chips">
                <button type="button" class="filter-chip stage-chip-not-picked-up" data-stage="not_picked_up" title="Articles with scheduled pickup date arrived or passed that have not been picked up">⏳ Not Picked Up <span class="not-returned-count-badge not-picked-up-count-badge" id="not-picked-up-badge" style="display: none;">0</span></button>
                <button type="button" class="filter-chip stage-chip-not-returned" data-stage="not_returned" title="Articles with scheduled return date arrived or passed that have not been returned">⚠️ Not Returned on Date <span class="not-returned-count-badge" id="not-returned-badge" style="display: none;">0</span></button>
              </div>
            </div>
          </div>

          <div class="filter-chips-row">
            <div class="chips-group" id="category-chips-container">
              <span class="chips-label">Collection:</span>
              <button type="button" class="filter-chip active" data-cat="all">All Pieces</button>
              <button type="button" class="filter-chip" data-cat="Bridal">Bridal</button>
              <button type="button" class="filter-chip" data-cat="Reception">Reception</button>
              <button type="button" class="filter-chip" data-cat="Sherwani">Sherwani</button>
              <button type="button" class="filter-chip" data-cat="Casual">Casual</button>
            </div>

            <div class="chips-group" id="payment-chips-container">
              <span class="chips-label">Payment:</span>
              <button type="button" class="filter-chip active" data-pay="all">All</button>
              <button type="button" class="filter-chip" data-pay="due">Balance Due</button>
              <button type="button" class="filter-chip" data-pay="paid">Fully Paid</button>
            </div>

            <div class="chips-group" id="sort-chips-container">
              <span class="chips-label">Order:</span>
              <button type="button" class="filter-chip active" data-sort="lexical" title="Lexical order (A to Z by customer name &amp; details)">A–Z Lexical</button>
              <button type="button" class="filter-chip" data-sort="newest" title="Newest bookings first">Newest</button>
            </div>

            <div class="chips-group" id="jewellery-chips-container">
              <span class="chips-label">Add-ons:</span>
              <button type="button" class="filter-chip" id="chip-filter-jewellery">💍 With Jewellery</button>
            </div>
          </div>

          <!-- Date Filter Row -->
          <div class="filter-date-row">
            <div class="date-field-group">
              <span class="chips-label">
                ${renderIcon('calendar', { size: 13, color: 'var(--gold)', className: 'inline-icon-label' })}
                Filter By:
              </span>
              <select id="date-field-select" class="date-select-dropdown">
                <option value="pickup_date">Pickup Date</option>
                <option value="return_date">Return Date</option>
                <option value="booking_date">Booking Date</option>
                <option value="any">Any Date</option>
              </select>
            </div>

            <div class="chips-group date-presets-group" id="date-presets-container">
              <span class="chips-label">Timeline:</span>
              <button type="button" class="filter-chip active" data-preset="all">All Dates</button>
              <button type="button" class="filter-chip" data-preset="today">Today</button>
              <button type="button" class="filter-chip" data-preset="tomorrow">Tomorrow</button>
              <button type="button" class="filter-chip" data-preset="this_week">Next 7 Days</button>
              <button type="button" class="filter-chip" data-preset="this_month">This Month</button>
              <button type="button" class="filter-chip" data-preset="by_month">Select Month</button>
              <button type="button" class="filter-chip" data-preset="by_date">Specific Date</button>
              <button type="button" class="filter-chip" data-preset="range">Date Range</button>
              <button type="button" id="btn-clear-date-filter" class="filter-chip clear-date-btn" style="display: none;">
                ${renderIcon('rotateCcw', { size: 12 })} Clear
              </button>
            </div>
          </div>

          <!-- Dynamic Date Picker Subbar -->
          <div id="date-picker-subbar" class="date-picker-subbar" style="display: none;"></div>
        </section>

        <!-- Live Sync Alert Slot -->
        <div id="live-sync-alert-slot"></div>

        <!-- Grid Container -->
        <section id="articles-grid-container" class="articles-cards-grid"></section>
      </main>

      <!-- App Footer -->
      <footer class="desktop-app-footer">
        <p class="copyright-text">© 2026 Silent Routing. All rights reserved.</p>
      </footer>
    </div>
  `;

  // Attach Header Controls
  bindHeaderEvents(containerEl, {
    onBrandingChange: (branding) => {
      if (branding.shopName) shopName = branding.shopName;
      if (branding.shopTagline) shopTagline = branding.shopTagline;
      if (branding.logoUrl) logoUrl = branding.logoUrl;
      if (state.onStateChange) state.onStateChange(branding);
    },
    onShopNameChange: (newName) => {
      shopName = newName;
      if (state.onStateChange) state.onStateChange({ shopName: newName });
    },
    onUserChange: (user) => {
      currentUser = user;
      if (state.onUserChange) state.onUserChange(user);
    },
    onArticleAdded: (newArt) => {
      articles = [newArt, ...articles];
      renderGrid();
    }
  });

  // DOM Elements for Filters
  const searchInput = containerEl.querySelector('#dashboard-search-input');
  const stageChips = containerEl.querySelectorAll('#stage-chips-container .filter-chip');
  const catChips = containerEl.querySelectorAll('#category-chips-container .filter-chip');
  const payChips = containerEl.querySelectorAll('#payment-chips-container .filter-chip');
  const sortChips = containerEl.querySelectorAll('#sort-chips-container .filter-chip');
  const dateFieldSelect = containerEl.querySelector('#date-field-select');
  const datePresets = containerEl.querySelectorAll('#date-presets-container .filter-chip:not(.clear-date-btn)');
  const btnClearDate = containerEl.querySelector('#btn-clear-date-filter');
  const dateSubbar = containerEl.querySelector('#date-picker-subbar');
  const gridContainer = containerEl.querySelector('#articles-grid-container');

  // Dynamic Date Subbar Renderer
  const renderDateSubbar = () => {
    if (filterState.datePreset === 'by_month') {
      dateSubbar.style.display = 'flex';
      dateSubbar.innerHTML = `
        <span class="picker-label">Select Month:</span>
        <input type="month" id="picker-month-input" class="date-input-picker" value="${filterState.filterMonth || getTodayISO(0).slice(0, 7)}" />
      `;
      dateSubbar.querySelector('#picker-month-input').addEventListener('change', (e) => {
        filterState.filterMonth = e.target.value;
        renderGrid();
      });
    } else if (filterState.datePreset === 'by_date') {
      dateSubbar.style.display = 'flex';
      dateSubbar.innerHTML = `
        <span class="picker-label">Specific Date:</span>
        <input type="date" id="picker-specific-input" class="date-input-picker" value="${filterState.filterSpecificDate || getTodayISO(0)}" />
      `;
      dateSubbar.querySelector('#picker-specific-input').addEventListener('change', (e) => {
        filterState.filterSpecificDate = e.target.value;
        renderGrid();
      });
    } else if (filterState.datePreset === 'range') {
      dateSubbar.style.display = 'flex';
      dateSubbar.innerHTML = `
        <span class="picker-label">From:</span>
        <input type="date" id="picker-range-start" class="date-input-picker" value="${filterState.filterRangeStart}" />
        <span class="picker-label">To:</span>
        <input type="date" id="picker-range-end" class="date-input-picker" value="${filterState.filterRangeEnd}" />
      `;
      dateSubbar.querySelector('#picker-range-start').addEventListener('change', (e) => {
        filterState.filterRangeStart = e.target.value;
        renderGrid();
      });
      dateSubbar.querySelector('#picker-range-end').addEventListener('change', (e) => {
        filterState.filterRangeEnd = e.target.value;
        renderGrid();
      });
    } else {
      dateSubbar.style.display = 'none';
      dateSubbar.innerHTML = '';
    }
  };

  // Live Metrics Calculator for visible/filtered items
  const updateMetrics = (filteredList) => {
    let totalItems = filteredList.length;
    let totalAmount = 0;
    let paymentDone = 0;
    let paymentLeft = 0;

    for (let i = 0; i < filteredList.length; i++) {
      const item = filteredList[i];
      const price = Number(item.price) || 0;
      const advance = Number(item.advance_amount) || 0;
      const st = (item.status || 'booked').toLowerCase();

      let balance = 0;
      let done = 0;

      // In Stage 2 (picked_up) and Stage 3 (returned), customer paid full price
      // In Stage 1 (booked), advance is collected, balance is pending
      if (st === 'picked_up' || st === 'returned') {
        done = price;
        balance = 0;
      } else {
        balance = (item.balance_amount !== undefined && item.balance_amount !== null)
          ? Math.max(0, Number(item.balance_amount))
          : Math.max(0, price - advance);
        done = (balance === 0) ? price : Math.min(price, Math.max(0, advance));
      }

      totalAmount += price;
      paymentDone += done;
      paymentLeft += balance;
    }

    const elItems = containerEl.querySelector('#metric-total-items');
    const elAmount = containerEl.querySelector('#metric-total-amount');
    const elDone = containerEl.querySelector('#metric-payment-done');
    const elLeft = containerEl.querySelector('#metric-payment-left');

    if (elItems) elItems.textContent = totalItems.toLocaleString('en-IN');
    if (elAmount) elAmount.textContent = `₹${formatINR(totalAmount)}`;
    if (elDone) elDone.textContent = `₹${formatINR(paymentDone)}`;
    if (elLeft) elLeft.textContent = `₹${formatINR(paymentLeft)}`;
  };

  // Live Counters for unpicked-up and unreturned articles past or on scheduled date (single O(N) pass)
  const updateNotReturnedBadge = () => {
    const today = getTodayISO(0);
    let overdueReturnCount = 0;
    let overduePickupCount = 0;
    for (let i = 0; i < articles.length; i++) {
      const item = articles[i];
      const st = (item.status || 'booked').toLowerCase();
      const rd = item.return_date ? item.return_date.trim() : '';
      const pd = item.pickup_date ? item.pickup_date.trim() : '';
      if (st !== 'returned' && rd && rd <= today) {
        overdueReturnCount++;
      }
      if (st === 'booked' && pd && pd <= today) {
        overduePickupCount++;
      }
    }
    const retBadge = containerEl.querySelector('#not-returned-badge');
    if (retBadge) {
      if (overdueReturnCount > 0) {
        retBadge.textContent = overdueReturnCount;
        retBadge.style.display = 'inline-flex';
      } else {
        retBadge.style.display = 'none';
      }
    }
    const pickBadge = containerEl.querySelector('#not-picked-up-badge');
    if (pickBadge) {
      if (overduePickupCount > 0) {
        pickBadge.textContent = overduePickupCount;
        pickBadge.style.display = 'inline-flex';
      } else {
        pickBadge.style.display = 'none';
      }
    }
  };

  // Render Grid
  const renderGrid = () => {
    updateNotReturnedBadge();
    const filteredList = filterArticles(articles, filterState);
    updateMetrics(filteredList);

    if (filteredList.length === 0) {
      gridContainer.className = '';
      const isNotReturnedFilter = filterState.stageFilter === 'not_returned' || filterState.stageFilter === 'overdue';
      const isNotPickedUpFilter = filterState.stageFilter === 'not_picked_up';
      const emptyIcon = (isNotReturnedFilter || isNotPickedUpFilter) ? '✅' : '👗';
      const emptyTitle = isNotReturnedFilter
        ? 'No Overdue Returns'
        : (isNotPickedUpFilter ? 'No Pending Pickups' : 'No Lehengas Found');
      const emptySub = isNotReturnedFilter
        ? 'Great! All garments have been returned back on time, or have scheduled return dates in the future.'
        : (isNotPickedUpFilter
          ? 'Great! All scheduled pickups for today or earlier have been picked up.'
          : (articles.length === 0
            ? 'Scan the QR code with a studio phone to photograph and register new bookings!'
            : 'No articles match your current search, date, or filter criteria.'));
      gridContainer.innerHTML = `
        <div class="empty-catalog-card">
          <div class="empty-icon">${emptyIcon}</div>
          <h3 class="empty-title">${emptyTitle}</h3>
          <p class="empty-sub">
            ${emptySub}
          </p>
          <div style="display: flex; gap: 10px; margin-top: 16px; flex-wrap: wrap;">
            <button type="button" id="btn-empty-qr" class="btn btn-gold btn-sm">
              ${renderIcon('qrcode', { size: 16 })} Open Phone Pairing QR
            </button>
            <button type="button" id="btn-empty-add" class="btn btn-outline btn-sm">
              ${renderIcon('plus', { size: 16 })} Add Garment Manually
            </button>
          </div>
        </div>
      `;

      containerEl.querySelector('#btn-empty-qr')?.addEventListener('click', openQrPairingModal);
      containerEl.querySelector('#btn-empty-add')?.addEventListener('click', () => {
        openAddArticleModal((newArt) => {
          articles = [newArt, ...articles];
          renderGrid();
        });
      });
      return;
    }

    gridContainer.className = 'articles-cards-grid';
    gridContainer.innerHTML = '';

    const frag = document.createDocumentFragment();
    for (let i = 0; i < filteredList.length; i++) {
      const item = filteredList[i];
      const card = createArticleCard(item, {
        shopName,
        currentUser,
        onUpdate: (updated) => {
          articles = articles.map((a) => (a.id === updated.id ? updated : a));
          renderGrid();
        },
        onDelete: (id) => {
          articles = articles.filter((a) => a.id !== id);
          renderGrid();
        }
      });
      frag.appendChild(card);
    }
    gridContainer.appendChild(frag);
  };

  // Toggle Details of Amount & Items
  const btnToggleMetrics = containerEl.querySelector('#btn-toggle-metrics');
  const metricsSummary = containerEl.querySelector('#dashboard-metrics-summary');
  const metricsIcon = containerEl.querySelector('#metrics-toggle-icon');
  const metricsLabel = containerEl.querySelector('#metrics-toggle-label');

  if (btnToggleMetrics && metricsSummary) {
    btnToggleMetrics.addEventListener('click', () => {
      const isHidden = metricsSummary.classList.toggle('is-hidden');
      if (isHidden) {
        if (metricsIcon) metricsIcon.innerHTML = renderIcon('eye', { size: 14 });
        if (metricsLabel) metricsLabel.textContent = 'Show Amount & Items';
        btnToggleMetrics.classList.remove('active');
        btnToggleMetrics.title = 'Click to view total items and payment details';
      } else {
        if (metricsIcon) metricsIcon.innerHTML = renderIcon('eyeOff', { size: 14 });
        if (metricsLabel) metricsLabel.textContent = 'Hide Amount & Items';
        btnToggleMetrics.classList.add('active');
        btnToggleMetrics.title = 'Click to hide total items and payment details';
      }
    });
  }

  // Wire Filter Events (debounced search for lag-free typing)
  let _searchDebounceTimer = null;
  searchInput.addEventListener('input', (e) => {
    filterState.searchQuery = e.target.value;
    clearTimeout(_searchDebounceTimer);
    _searchDebounceTimer = setTimeout(renderGrid, 100);
  });

  stageChips.forEach((btn) => {
    btn.addEventListener('click', () => {
      stageChips.forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      filterState.stageFilter = btn.dataset.stage;
      renderGrid();
    });
  });

  catChips.forEach((btn) => {
    btn.addEventListener('click', () => {
      catChips.forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      filterState.selectedCategory = btn.dataset.cat;
      renderGrid();
    });
  });

  payChips.forEach((btn) => {
    btn.addEventListener('click', () => {
      payChips.forEach((b) => {
        b.classList.remove('active');
        b.classList.remove('due');
        b.classList.remove('paid');
      });
      btn.classList.add('active');
      if (btn.dataset.pay === 'due') btn.classList.add('due');
      if (btn.dataset.pay === 'paid') btn.classList.add('paid');
      filterState.paymentFilter = btn.dataset.pay;
      renderGrid();
    });
  });

  sortChips.forEach((btn) => {
    btn.addEventListener('click', () => {
      sortChips.forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      filterState.sortBy = btn.dataset.sort;
      renderGrid();
    });
  });

  const jewelChip = containerEl.querySelector('#chip-filter-jewellery');
  jewelChip?.addEventListener('click', () => {
    const isActive = jewelChip.classList.toggle('active');
    filterState.jewelleryFilter = isActive ? 'only' : 'all';
    renderGrid();
  });

  dateFieldSelect.addEventListener('change', (e) => {
    filterState.dateField = e.target.value;
    renderGrid();
  });

  datePresets.forEach((btn) => {
    btn.addEventListener('click', () => {
      datePresets.forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      filterState.datePreset = btn.dataset.preset;

      if (filterState.datePreset === 'by_month' && !filterState.filterMonth) {
        filterState.filterMonth = getTodayISO(0).slice(0, 7);
      }
      if (filterState.datePreset === 'by_date' && !filterState.filterSpecificDate) {
        filterState.filterSpecificDate = getTodayISO(0);
      }

      btnClearDate.style.display = filterState.datePreset === 'all' ? 'none' : 'inline-flex';
      renderDateSubbar();
      renderGrid();
    });
  });

  btnClearDate.addEventListener('click', () => {
    filterState.datePreset = 'all';
    filterState.filterMonth = '';
    filterState.filterSpecificDate = '';
    filterState.filterRangeStart = '';
    filterState.filterRangeEnd = '';
    datePresets.forEach((b) => b.classList.remove('active'));
    containerEl.querySelector('[data-preset="all"]').classList.add('active');
    btnClearDate.style.display = 'none';
    renderDateSubbar();
    renderGrid();
  });

  // Helper to visually highlight a newly arrived article card
  const highlightCard = (articleId) => {
    const cardMedia = gridContainer.querySelector(`.article-card-media[data-id="${articleId}"]`);
    if (!cardMedia) return;
    const cardEl = cardMedia.closest('.article-studio-card');
    if (!cardEl) return;

    cardEl.classList.remove('just-arrived');
    // Force reflow
    void cardEl.offsetWidth;
    cardEl.classList.add('just-arrived');

    cardEl.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  };

  // Helper to clear filters and show all articles
  const resetAllFilters = () => {
    filterState.searchQuery = '';
    filterState.selectedCategory = 'all';
    filterState.paymentFilter = 'all';
    filterState.datePreset = 'all';
    filterState.filterMonth = '';
    filterState.filterSpecificDate = '';
    filterState.filterRangeStart = '';
    filterState.filterRangeEnd = '';
    filterState.sortBy = 'lexical';

    if (searchInput) searchInput.value = '';
    catChips.forEach((b) => b.classList.toggle('active', b.dataset.cat === 'all'));
    payChips.forEach((b) => {
      b.classList.toggle('active', b.dataset.pay === 'all');
      b.classList.remove('due', 'paid');
    });
    sortChips.forEach((b) => b.classList.toggle('active', b.dataset.sort === 'lexical'));
    datePresets.forEach((b) => b.classList.toggle('active', b.dataset.preset === 'all'));
    if (btnClearDate) btnClearDate.style.display = 'none';

    renderDateSubbar();
    renderGrid();
  };

  // Initial Grid Render
  renderGrid();

  return {
    addNewArticle(newArt) {
      if (!newArt || !newArt.id) return;
      if (articles.some((a) => a.id === newArt.id)) return;

      articles = [newArt, ...articles];

      // Check if new article matches active filter
      const matches = filterArticles([newArt], filterState).length > 0;
      const alertSlot = containerEl.querySelector('#live-sync-alert-slot');

      if (matches) {
        if (alertSlot) alertSlot.innerHTML = '';
        renderGrid();
        highlightCard(newArt.id);
      } else if (alertSlot) {
        alertSlot.innerHTML = `
          <div class="new-article-sync-banner">
            <div style="display: flex; align-items: center; gap: 8px;">
              <span class="live-pulse-dot"></span>
              <span><strong>⚡ New Mobile Capture:</strong> ${newArt.article_id} (${newArt.customer_name || 'Guest'}) in ${newArt.category || 'Collection'}</span>
            </div>
            <button type="button" class="btn btn-gold btn-sm" id="btn-show-live-art" style="padding: 4px 12px; font-size: 0.8rem;">
              Show Now
            </button>
          </div>
        `;
        alertSlot.querySelector('#btn-show-live-art')?.addEventListener('click', () => {
          alertSlot.innerHTML = '';
          resetAllFilters();
          highlightCard(newArt.id);
        });
      }
    },
    updateArticles(newArticles) {
      articles = newArticles;
      renderGrid();
    },
    updateBranding(branding = {}) {
      if (branding.shopName) {
        shopName = branding.shopName;
        const brandTitle = containerEl.querySelector('#brand-shop-name');
        if (brandTitle) brandTitle.textContent = branding.shopName;
      }
      if (branding.shopTagline) {
        shopTagline = branding.shopTagline;
        const brandTag = containerEl.querySelector('#brand-shop-tagline');
        if (brandTag) brandTag.textContent = branding.shopTagline;
      }
      if (branding.logoUrl) {
        logoUrl = branding.logoUrl;
        const brandLogo = containerEl.querySelector('#brand-header-logo');
        if (brandLogo) brandLogo.src = branding.logoUrl;
      }
    },
    updateShopName(newName) {
      this.updateBranding({ shopName: newName });
    },
    updateLogoUrl(newLogo) {
      this.updateBranding({ logoUrl: newLogo });
    },
    setSyncStatus(status) {
      const syncEl = containerEl.querySelector('.live-sync-indicator');
      const pulseDot = containerEl.querySelector('.live-pulse-dot');
      if (!syncEl || !pulseDot) return;
      if (status === 'connected') {
        syncEl.classList.remove('sync-warning');
        syncEl.title = 'Connected to studio real-time event bus';
        const label = syncEl.querySelector('span:not(.live-pulse-dot)');
        if (label) label.textContent = 'Studio Live Sync';
      } else if (status === 'disconnected') {
        syncEl.classList.add('sync-warning');
        syncEl.title = 'Reconnecting to server...';
        const label = syncEl.querySelector('span:not(.live-pulse-dot)');
        if (label) label.textContent = 'Reconnecting...';
      }
    },
    destroy() {
      clearTimeout(_searchDebounceTimer);
    }
  };
}
