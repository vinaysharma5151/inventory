/**
 * desktopFilters.js — Search, Collection, Payment & Date Filtering Logic.
 * 
 * WHY:
 * Isolates inventory search and multi-condition filtering (collection, payment status,
 * pickup/return/booking date presets and custom date ranges) into a dedicated module.
 */

import { renderIcon } from '../../icons.js';

// Pre-instantiated collator (10-50x faster than per-comparison localeCompare with options)
import { getTodayISO } from '../../utils.js';
export { getTodayISO };

const LEXICAL_COLLATOR = new Intl.Collator(undefined, { sensitivity: 'base', numeric: true });

/**
 * Returns a display string used for alphabetical / lexical ordering.
 * Prefers customer name, then outfit title, then article ID.
 * @param {object} item
 * @returns {string}
 */
export function getArticleLexicalKey(item) {
  if (!item) return '';
  const customer = (item.customer_name || '').trim();
  if (customer) return customer;
  const title = (item.title || '').trim();
  if (
    title &&
    !title.startsWith('Booking –') &&
    !title.startsWith('Booking -') &&
    title.toLowerCase() !== (item.category || '').toLowerCase()
  ) {
    return title;
  }
  return (item.article_id || '').trim();
}

/**
 * Compares two article objects for lexical (alphabetical A-Z) sorting.
 * @param {object} a
 * @param {object} b
 * @returns {number}
 */
export function compareArticlesLexically(a, b) {
  const keyA = getArticleLexicalKey(a);
  const keyB = getArticleLexicalKey(b);
  const cmp = LEXICAL_COLLATOR.compare(keyA, keyB);
  if (cmp !== 0) return cmp;
  const idA = (a.article_id || '').trim();
  const idB = (b.article_id || '').trim();
  const idCmp = LEXICAL_COLLATOR.compare(idA, idB);
  if (idCmp !== 0) return idCmp;
  return (b.id || 0) - (a.id || 0);
}

/**
 * Filters the list of articles according to the current filter state,
 * returning results in lexical (A-Z) order by default.
 * @param {Array} articles
 * @param {object} [state={}] - Current filter criteria
 * @returns {Array}
 */
export function filterArticles(articles, state = {}) {
  const {
    searchQuery,
    selectedCategory,
    stageFilter,
    paymentFilter,
    dateField,
    datePreset,
    filterMonth,
    filterSpecificDate,
    filterRangeStart,
    filterRangeEnd,
    sortBy = 'lexical',
  } = state;

  // Hoist invariant computations outside the O(N) filter loop
  const q = (searchQuery || '').toLowerCase().trim();
  const stFilter = (stageFilter || '').toLowerCase();
  const selCat = (selectedCategory || '').toLowerCase();
  const hasStageFilter = Boolean(stageFilter && stageFilter !== 'all');
  const hasCatFilter = Boolean(selectedCategory && selectedCategory !== 'all');
  const hasJewelFilter = state.jewelleryFilter === 'only';
  const hasDateFilter = Boolean(datePreset && datePreset !== 'all');

  const today = (stFilter === 'not_returned' || stFilter === 'overdue' || stFilter === 'not_picked_up' || hasDateFilter) ? getTodayISO(0) : '';
  const tomorrow = (hasDateFilter && datePreset === 'tomorrow') ? getTodayISO(1) : '';
  const next7Days = (hasDateFilter && datePreset === 'this_week') ? getTodayISO(7) : '';
  const curMonth = (hasDateFilter && datePreset === 'this_month') ? today.slice(0, 7) : '';

  const filtered = articles.filter((item) => {
    // 1. Text Search Matching
    if (q) {
      const matchId = (item.article_id || '').toLowerCase().includes(q);
      const matchTitle = (item.title || '').toLowerCase().includes(q);
      const matchCustomer = (item.customer_name || '').toLowerCase().includes(q);
      const matchPhone = (item.customer_phone || '').toLowerCase().includes(q) || (item.customer_alt_phone || '').toLowerCase().includes(q);
      const matchJewellery = Boolean((item.has_jewellery || item.jewellery_image_path) && 'jewellery'.includes(q));
      if (!matchId && !matchTitle && !matchCustomer && !matchPhone && !matchJewellery) {
        return false;
      }
    }

    // 2. Stage Filter (1: Booked, 2: Picked Up, 3: Returned, Not Returned on Date)
    if (hasStageFilter) {
      const itemStage = (item.status || 'booked').toLowerCase();
      if (stFilter === 'not_returned' || stFilter === 'overdue') {
        const hasReturnDate = Boolean(item.return_date && item.return_date.trim());
        const isNotReturned = itemStage !== 'returned';
        const isPastOrToday = hasReturnDate && item.return_date.trim() <= today;
        if (!isNotReturned || !isPastOrToday) {
          return false;
        }
      } else if (stFilter === 'not_picked_up') {
        const pickupDate = item.pickup_date ? item.pickup_date.trim() : '';
        const isNotPickedUp = itemStage === 'booked';
        const isPastOrToday = Boolean(pickupDate) && pickupDate <= today;
        if (!isNotPickedUp || !isPastOrToday) {
          return false;
        }
      } else if (itemStage !== stFilter) {
        return false;
      }
    }

    // 3. Category / Collection Filter
    if (hasCatFilter) {
      const itemCat = (item.category || '').toLowerCase();
      if (selCat === 'bridal') {
        if (!itemCat.includes('bridal')) return false;
      } else if (!itemCat.includes(selCat)) {
        return false;
      }
    }

    // 3b. Matching Jewellery Filter
    if (hasJewelFilter && Number(item.has_jewellery || 0) !== 1) {
      return false;
    }

    // 3. Payment Status Filter
    if (paymentFilter === 'due' || paymentFilter === 'paid') {
      const p = Number(item.price) || 0;
      const adv = Number(item.advance_amount) || 0;
      const bal = item.balance_amount !== undefined && item.balance_amount !== null
        ? Number(item.balance_amount)
        : Math.max(0, p - adv);

      if (paymentFilter === 'due' && bal <= 0) return false;
      if (paymentFilter === 'paid' && bal > 0) return false;
    }

    // 4. Date Filtering
    if (hasDateFilter) {
      let targetDates;
      if (dateField === 'pickup_date') targetDates = [item.pickup_date];
      else if (dateField === 'return_date') targetDates = [item.return_date];
      else if (dateField === 'booking_date') targetDates = [item.booking_date];
      else targetDates = [item.pickup_date, item.return_date, item.booking_date].filter(Boolean);

      if (datePreset === 'today') {
        if (!targetDates.some((d) => d === today)) return false;
      } else if (datePreset === 'tomorrow') {
        if (!targetDates.some((d) => d === tomorrow)) return false;
      } else if (datePreset === 'this_week') {
        if (!targetDates.some((d) => d && d >= today && d <= next7Days)) return false;
      } else if (datePreset === 'this_month') {
        if (!targetDates.some((d) => d && d.startsWith(curMonth))) return false;
      } else if (datePreset === 'by_month') {
        if (filterMonth && !targetDates.some((d) => d && d.startsWith(filterMonth))) return false;
      } else if (datePreset === 'by_date') {
        if (filterSpecificDate && !targetDates.some((d) => d === filterSpecificDate)) return false;
      } else if (datePreset === 'range') {
        const matchesRange = targetDates.some((d) => {
          if (filterRangeStart && d < filterRangeStart) return false;
          if (filterRangeEnd && d > filterRangeEnd) return false;
          return true;
        });
        if (!matchesRange) return false;
      }
    }

    return true;
  });

  if (sortBy === 'newest') {
    filtered.sort((a, b) => (b.id || 0) - (a.id || 0));
  } else {
    // Default: Lexical order (A-Z) by customer name & details
    filtered.sort(compareArticlesLexically);
  }

  return filtered;
}
