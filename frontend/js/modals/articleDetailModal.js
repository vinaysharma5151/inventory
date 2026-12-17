/**
 * articleDetailModal.js — Full Garment Details, WhatsApp Bill & Actions Modal
 * 
 * WHY:
 * Provides the central command view for a single bridal piece. Staff can inspect
 * customer details, send instant automated WhatsApp e-bills,
 * clear remaining balance dues, or delete obsolete pieces.
 */

import { openModal, closeModal } from '../modal.js';
import { renderIcon } from '../icons.js';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { openClearoutModal } from './clearoutModal.js';
import { openEditArticleModal } from './editArticleModal.js?v=8';
import { openWhatsAppBillModal } from './whatsappModal.js';
import { escapeHtml, formatINR } from '../utils.js';

/**
 * Opens the article detail modal.
 * @param {object} article - Full article object
 * @param {string} [shopName='Bhavi'] - Boutique name
 * @param {object} [callbacks] - { onUpdate, onDelete }
 */
export function openArticleDetailModal(article, shopName = 'Bhavi', { onUpdate, onDelete, currentUser } = {}) {
  if (!article) return;

  const numPrice = Number(article.price) || 0;
  const numAdvance = Number(article.advance_amount) || 0;
  const numBalance = article.balance_amount !== undefined && article.balance_amount !== null
    ? Number(article.balance_amount)
    : Math.max(0, numPrice - numAdvance);

  const stage = (article.status || 'booked').toLowerCase();
  const isBooked = stage === 'booked';
  const isPickedUp = stage === 'picked_up';
  const isReturned = stage === 'returned';

  let stageBadgeLabel = '📌 Stage 1: Booked';
  let stageBadgeClass = 'badge-stage-booked';
  if (isReturned) {
    stageBadgeLabel = '✅ Stage 3: Returned (Back in Shop)';
    stageBadgeClass = 'badge-stage-returned';
  } else if (isPickedUp) {
    stageBadgeLabel = '🛍️ Stage 2: Picked Up (Taken by Customer)';
    stageBadgeClass = 'badge-stage-picked';
  }

  const isFullyPaid = numPrice > 0 && (numBalance === 0 || isPickedUp || isReturned);
  const hasJewel = Number(article.has_jewellery || 0) === 1 || Boolean(article.jewellery_image_path);

  const displayTitle = (article.title && !article.title.startsWith('Booking –') && !article.title.startsWith('Booking -') && article.title !== article.customer_name)
    ? article.title
    : (article.category || 'Bridal');

  const modalEl = document.createElement('div');
  modalEl.className = 'modal-backdrop';

  modalEl.innerHTML = `
    <div class="modal-dialog article-detail-dialog" style="max-width: 900px; width: 94vw;">
      <!-- Header -->
      <div class="modal-header">
        <div class="modal-title">
          <span>Lehenga Booking Details</span>
          <span class="badge badge-gold font-mono">${escapeHtml(article.article_id)}</span>
          <span class="badge ${stageBadgeClass}" style="margin-left: 6px;">${stageBadgeLabel}</span>
        </div>
        <button type="button" class="btn btn-ghost btn-icon-only close-btn">
          ${renderIcon('x', { size: 18 })}
        </button>
      </div>

      <!-- Body -->
      <div class="modal-body detail-modal-grid">
        <!-- Left: Photo -->
        <div class="detail-photo-wrapper">
          <img
            src="${escapeHtml(article.image_path)}"
            alt="${escapeHtml(displayTitle)}"
            class="detail-photo"
            onerror="this.src='/uploads/sample_LH1001.jpg'"
          />
          <div class="detail-photo-badge">
            ${article.source === 'phone' ? '📱 Mobile Capture' : '💻 Studio Entry'}
          </div>
        </div>

        <!-- Right: Information -->
        <div class="detail-info-col">
          <div>
            <div class="detail-tags-row">
              <span class="badge badge-gold">${escapeHtml(article.category || 'Bridal')}</span>
              ${hasJewel ? `
                <span class="badge" style="background: rgba(184, 134, 11, 0.15); color: #8C6A2A; border: 1px solid rgba(184, 134, 11, 0.4); font-weight: 600;">
                  💍 Matching Jewellery
                </span>
              ` : ''}
            </div>
            ${displayTitle.trim().toLowerCase() !== (article.category || 'Bridal').trim().toLowerCase() ? `
              <h2 class="detail-main-title">
                ${escapeHtml(displayTitle)}
              </h2>
            ` : ''}

            ${(hasJewel && article.jewellery_image_path) ? `
              <div style="margin: 10px 0 14px; padding: 10px 14px; background: #FFFDF5; border: 1px solid #E6D5A8; border-radius: 8px;">
                <span style="font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.5px; color: #8C6A2A; font-weight: 700; display: block; margin-bottom: 6px;">💍 Paired Jewellery Photo</span>
                <a href="${escapeHtml(article.jewellery_image_path)}" target="_blank" rel="noopener noreferrer" title="Click to view full jewellery photo">
                  <img src="${escapeHtml(article.jewellery_image_path)}" alt="Matching Jewellery" style="max-width: 100%; max-height: 160px; object-fit: contain; border-radius: 6px; border: 1px solid var(--border-light, #E5E7EB); background: #fff;" />
                </a>
              </div>
            ` : ''}
          </div>

          <!-- 3-STAGE WORKFLOW & ACTION BUTTONS IN DETAIL SECTION -->
          <div class="detail-stage-tracker-card">
            <div class="stage-tracker-top">
              <div class="stage-tracker-header">
                <span class="stage-tracker-title">Showroom 3-Stage Progress</span>
                <span class="stage-tracker-subtitle">Control garment lifecycle directly</span>
              </div>
            </div>

            <!-- Visual 3-Stage Stepper -->
            <div class="stage-stepper-row">
              <div class="stepper-step ${isBooked ? 'active' : 'completed'}">
                <div class="stepper-circle">${isBooked ? '1' : '✓'}</div>
                <div class="stepper-text">
                  <span class="stepper-title">1. Booked</span>
                  <span class="stepper-sub">Advance Given</span>
                </div>
              </div>
              <div class="stepper-connector ${isPickedUp || isReturned ? 'completed' : ''}"></div>
              <div class="stepper-step ${isPickedUp ? 'active' : (isReturned ? 'completed' : '')}">
                <div class="stepper-circle">${isReturned ? '✓' : '2'}</div>
                <div class="stepper-text">
                  <span class="stepper-title">2. Picked Up</span>
                  <span class="stepper-sub">Customer Taken</span>
                </div>
              </div>
              <div class="stepper-connector ${isReturned ? 'completed' : ''}"></div>
              <div class="stepper-step ${isReturned ? 'active completed' : ''}">
                <div class="stepper-circle">${isReturned ? '✓' : '3'}</div>
                <div class="stepper-text">
                  <span class="stepper-title">3. Returned</span>
                  <span class="stepper-sub">Back in Shop</span>
                </div>
              </div>
            </div>

            <!-- Detail Section Action Buttons: Pick Up & Return -->
            <div class="stage-actions-button-grid">
              <button
                type="button"
                class="btn btn-stage-action btn-stage-pickup-action ${isPickedUp ? 'is-current-stage' : ''}"
                id="btn-detail-pickup-action"
                title="Stage 2: Customer pays remaining dues and takes garment"
              >
                ${renderIcon('shoppingBag', { size: 18 })}
                <div class="btn-stage-label-group">
                  <span class="btn-stage-title">${isPickedUp ? '✓ Picked Up' : 'Pick Up'}</span>
                  <span class="btn-stage-desc">${isPickedUp ? 'Taken by Customer' : (numBalance > 0 ? `Clear Due ₹${formatINR(numBalance)} &amp; Deliver` : 'Deliver to Customer')}</span>
                </div>
              </button>

              <button
                type="button"
                class="btn btn-stage-action btn-stage-return-action ${isReturned ? 'is-current-stage' : ''}"
                id="btn-detail-return-action"
                title="Stage 3: Customer returned article back to shop"
              >
                ${renderIcon('rotateCcw', { size: 18 })}
                <div class="btn-stage-label-group">
                  <span class="btn-stage-title">Return (Stage 3)</span>
                  <span class="btn-stage-desc">Garment Back in Shop (Complete &amp; Clear)</span>
                </div>
              </button>
            </div>
          </div>

          <!-- Payment Breakdown -->
          <div class="detail-payment-card">
            <div class="payment-card-top">
              <span class="stat-label">Financial Breakdown</span>
              ${isFullyPaid ? `
                <span class="badge badge-success">${renderIcon('checkCircle', { size: 12 })} Paid in Full</span>
              ` : `
                <span class="badge badge-warning">${renderIcon('clock', { size: 12 })} Balance Due at Pickup</span>
              `}
            </div>

            <div class="payment-stats-grid">
              <div class="payment-stat-box">
                <span class="stat-label">Total Price</span>
                <span class="stat-val-price font-mono">₹${formatINR(numPrice)}</span>
              </div>
              <div class="payment-stat-box">
                <span class="stat-label">Advance Paid</span>
                <span class="stat-val-advance font-mono">₹${formatINR(numAdvance)}</span>
              </div>
              <div class="payment-stat-box balance-highlight">
                <span class="stat-label">Amount Left to Pay</span>
                <span class="stat-val-balance font-mono ${isFullyPaid ? 'paid' : 'due'}">
                  ₹${formatINR(numBalance)}
                </span>
              </div>
            </div>
          </div>

          <!-- Customer & Booking Info -->
          <div class="detail-booking-card">
            <div class="booking-card-row">
              <div class="booking-field">
                <span class="stat-label">Customer Name</span>
                <span class="field-bold-val">
                  ${renderIcon('user', { size: 14 })} ${escapeHtml(article.customer_name || 'N/A')}
                </span>
              </div>

              <div class="booking-field">
                <span class="stat-label">Customer Phone</span>
                <span class="field-bold-val">
                  ${renderIcon('phone', { size: 14 })}
                  ${article.customer_phone ? `
                    <a href="tel:${escapeHtml(article.customer_phone)}" style="color: #8C6A2A; text-decoration: none; font-weight: 600;">
                      ${escapeHtml(article.customer_phone)}
                    </a>
                  ` : (article.customer_alt_phone ? `
                    <a href="tel:${escapeHtml(article.customer_alt_phone)}" style="color: #8C6A2A; text-decoration: none; font-weight: 600;">
                      ${escapeHtml(article.customer_alt_phone)}
                    </a>
                  ` : 'N/A')}
                  ${article.customer_phone && article.customer_alt_phone ? `
                    <span style="font-size: 0.8rem; color: var(--text-muted, #71717A); font-weight: normal; margin-left: 6px;">
                      | Alt: <a href="tel:${escapeHtml(article.customer_alt_phone)}" style="color: #8C6A2A; text-decoration: none; font-weight: 600;">${escapeHtml(article.customer_alt_phone)}</a>
                    </span>
                  ` : ''}
                </span>
              </div>
            </div>

            <div class="booking-card-row">
              <div class="booking-field">
                <span class="stat-label">Pickup / Delivery Date</span>
                <span class="field-date-val">${renderIcon('calendar', { size: 14 })} ${escapeHtml(article.pickup_date || 'N/A')}</span>
              </div>
              <div class="booking-field">
                <span class="stat-label">Return Date (Back to Shop)</span>
                <span class="field-date-val field-return-val">${renderIcon('rotateCcw', { size: 14 })} ${escapeHtml(article.return_date || 'Not specified')}</span>
              </div>
            </div>

            ${article.customer_address ? `
              <div class="booking-address-box">
                <div class="address-icon">${renderIcon('mapPin', { size: 14 })}</div>
                <span>${escapeHtml(article.customer_address)}</span>
              </div>
            ` : ''}

            ${(article.aadhaar_number || article.aadhaar_image_path || article.aadhaar_back_image_path) ? `
              <div class="booking-address-box" style="flex-direction: column; align-items: flex-start; gap: 8px; margin-top: 8px;">
                ${article.aadhaar_number ? `
                  <div style="display: flex; align-items: center; gap: 6px;">
                    ${renderIcon('idCard', { size: 14 })}
                    <span class="stat-label" style="margin: 0;">Aadhaar No:</span>
                    <span class="font-mono" style="font-weight: 600;">${escapeHtml(String(article.aadhaar_number).replace(/(\d{4})(?=\d)/g, '$1 '))}</span>
                  </div>
                ` : ''}
                ${article.aadhaar_image_path ? `
                  <div style="width: 100%;">
                    <span class="stat-label" style="display: block; margin-bottom: 4px;">Aadhaar Card Photo (Front)</span>
                    <a href="${escapeHtml(article.aadhaar_image_path)}" target="_blank" rel="noopener noreferrer" title="Click to view full Aadhaar front photo">
                      <img src="${escapeHtml(article.aadhaar_image_path)}" alt="Customer Aadhaar Card Front" style="max-width: 100%; max-height: 160px; object-fit: contain; border-radius: 6px; border: 1px solid var(--border-light, #E5E7EB); background: #fff;" />
                    </a>
                  </div>
                ` : ''}
                ${article.aadhaar_back_image_path ? `
                  <div style="width: 100%;">
                    <span class="stat-label" style="display: block; margin-bottom: 4px;">Aadhaar Card Photo (Back)</span>
                    <a href="${escapeHtml(article.aadhaar_back_image_path)}" target="_blank" rel="noopener noreferrer" title="Click to view full Aadhaar back photo">
                      <img src="${escapeHtml(article.aadhaar_back_image_path)}" alt="Customer Aadhaar Card Back" style="max-width: 100%; max-height: 160px; object-fit: contain; border-radius: 6px; border: 1px solid var(--border-light, #E5E7EB); background: #fff;" />
                    </a>
                  </div>
                ` : ''}
              </div>
            ` : ''}
          </div>

          ${article.notes ? `
            <div class="detail-notes-box">
              <span class="stat-label">Garment Notes</span>
              <p>${escapeHtml(article.notes)}</p>
            </div>
          ` : ''}
        </div>
      </div>


      <!-- Footer -->
      <div class="modal-footer detail-modal-footer">
        <div class="footer-actions-left">
          <button type="button" class="btn btn-danger btn-sm btn-delete-article" title="Permanently Delete Piece">
            ${renderIcon('trash', { size: 14 })} Delete Piece
          </button>
          <button type="button" class="btn btn-outline btn-sm btn-edit-detail-article" title="Edit Article Data / Fix Errors">
            ${renderIcon('edit', { size: 14 })} Edit Details
          </button>
        </div>

        <div class="footer-actions-right">
          ${article.customer_phone ? `
            <button type="button" class="btn btn-outline btn-sm btn-send-pickup-reminder" title="Send 1-Day Pickup Reminder to Customer">
              ${renderIcon('bell', { size: 14 })} Pickup Reminder
            </button>
            <button type="button" class="btn btn-outline btn-sm btn-send-return-reminder" title="Send 1-Day Return Reminder with Late Fee Notice">
              ${renderIcon('clock', { size: 14 })} Return Reminder
            </button>
            <button type="button" class="btn btn-whatsapp btn-sm btn-send-wa" title="Send WhatsApp Bill">
              ${renderIcon('messageCircle', { size: 15 })} WhatsApp Bill
            </button>
          ` : ''}

          <button type="button" class="btn btn-outline btn-sm btn-close-modal">Close</button>
        </div>
      </div>
    </div>
  `;

  // Attach handlers
  const closeBtn = modalEl.querySelector('.close-btn');
  const btnCloseModal = modalEl.querySelector('.btn-close-modal');
  closeBtn.addEventListener('click', closeModal);
  btnCloseModal.addEventListener('click', closeModal);

  // Edit article trigger
  const editDetailBtn = modalEl.querySelector('.btn-edit-detail-article');
  if (editDetailBtn) {
    editDetailBtn.addEventListener('click', () => {
      closeModal();
      openEditArticleModal(article, {
        onUpdate: (updatedArticle) => {
          if (onUpdate) onUpdate(updatedArticle);
          openArticleDetailModal(updatedArticle, shopName, { onUpdate, onDelete, currentUser });
        }
      });
    });
  }

  // Pick Up handlers (Stage 2: Customer takes garment & pays remaining balance)
  const handlePickup = async () => {
    if (isPickedUp) {
      showToast(`Article ${article.article_id} is already marked as Picked Up.`, 'neutral');
      return;
    }
    if (isReturned) {
      if (!window.confirm(`Article ${article.article_id} was marked Returned. Revert to Stage 2: Picked Up?`)) {
        return;
      }
      try {
        const res = await api.updateArticle(article.id, { status: 'picked_up' });
        if (res.success && res.article) {
          showToast(`Article ${article.article_id} status set to Picked Up.`, 'success');
          closeModal();
          if (onUpdate) onUpdate(res.article);
          openArticleDetailModal(res.article, shopName, { onUpdate, onDelete, currentUser });
        }
      } catch (err) {
        alert('Error: ' + err.message);
      }
      return;
    }

    if (numBalance > 0) {
      openClearoutModal(article, (updatedArticle) => {
        closeModal();
        if (onUpdate) onUpdate(updatedArticle);
        openArticleDetailModal(updatedArticle, shopName, { onUpdate, onDelete, currentUser });
      });
    } else {
      try {
        const res = await api.pickupArticle(article.id);
        if (res.success && res.article) {
          showToast(`Article ${article.article_id} marked as Picked Up!`, 'success');
          closeModal();
          if (onUpdate) onUpdate(res.article);
          openArticleDetailModal(res.article, shopName, { onUpdate, onDelete, currentUser });
        }
      } catch (err) {
        alert('Error marking as picked up: ' + err.message);
      }
    }
  };

  const pickupTriggers = modalEl.querySelectorAll(
    '#btn-detail-pickup-action, .btn-clear-dues-trigger'
  );
  pickupTriggers.forEach((btn) => {
    btn.addEventListener('click', handlePickup);
  });

  // Return handlers (Stage 3: Customer Returned Article Back to Shop)
  const handleReturn = async () => {
    if (!window.confirm(`Confirm garment ${article.article_id} has been returned back to shop?\n\nThis will remove its photo and remove its record from the database.`)) {
      return;
    }
    try {
      const res = await api.returnArticle(article.id);
      if (res.success) {
        showToast(`Article ${article.article_id} returned. Photo and database record removed.`, 'success');
        closeModal();
        if (onDelete) onDelete(article.id);
      } else {
        alert(res.message || 'Failed to mark article as returned.');
      }
    } catch (err) {
      alert('Error marking as returned: ' + err.message);
    }
  };

  const returnTriggers = modalEl.querySelectorAll('#btn-detail-return-action');
  returnTriggers.forEach((btn) => {
    btn.addEventListener('click', handleReturn);
  });

  // Delete article trigger (sends approval request to Owner Dashboard)
  const deleteBtn = modalEl.querySelector('.btn-delete-article');
  deleteBtn.addEventListener('click', async () => {
    if (!window.confirm(`Send a delete request to the Owner Dashboard for article ${article.article_id}?\n\nIt will only be deleted after the Owner approves it.`)) {
      return;
    }
    const origHtml = deleteBtn.innerHTML;
    deleteBtn.disabled = true;
    deleteBtn.innerHTML = `${renderIcon('loader', { size: 15, className: 'spinner-icon' })} Sending Request...`;
    try {
      const res = await api.deleteArticle(article.id);
      if (res && res.pending_approval) {
        showToast(res.message || `Delete request sent to Owner Dashboard for ${article.article_id}. Waiting for approval.`, 'info', 4500);
        deleteBtn.innerHTML = `⏳ Pending Owner Approval`;
      } else {
        showToast(`Article ${article.article_id} removed from catalog`, 'neutral');
        closeModal();
        if (onDelete) onDelete(article.id);
      }
    } catch (err) {
      deleteBtn.disabled = false;
      deleteBtn.innerHTML = origHtml;
      alert('Delete request failed: ' + err.message);
    }
  });

  // WhatsApp bill trigger: Open WhatsApp E-Bill Dispatcher
  const waBtn = modalEl.querySelector('.btn-send-wa');
  if (waBtn) {
    waBtn.addEventListener('click', () => {
      openWhatsAppBillModal(article, shopName);
    });
  }

  // 1-Day Pickup Reminder trigger
  const btnPickupReminder = modalEl.querySelector('.btn-send-pickup-reminder');
  if (btnPickupReminder) {
    btnPickupReminder.addEventListener('click', async () => {
      btnPickupReminder.disabled = true;
      btnPickupReminder.innerHTML = `${renderIcon('refreshCw', { size: 14 })} Sending...`;
      try {
        const res = await api.sendPickupReminder(article.id);
        if (res && res.success) {
          showToast(`✅ Pickup reminder sent to ${article.customer_name || 'Customer'} via WhatsApp!`, 'success');
        } else {
          showToast(res.message || res.error || 'Could not send pickup reminder', 'warning');
        }
      } catch (e) {
        showToast('Error sending pickup reminder', 'warning');
      } finally {
        btnPickupReminder.disabled = false;
        btnPickupReminder.innerHTML = `${renderIcon('bell', { size: 14 })} Pickup Reminder`;
      }
    });
  }

  // 1-Day Return Reminder trigger
  const btnReturnReminder = modalEl.querySelector('.btn-send-return-reminder');
  if (btnReturnReminder) {
    btnReturnReminder.addEventListener('click', async () => {
      btnReturnReminder.disabled = true;
      btnReturnReminder.innerHTML = `${renderIcon('refreshCw', { size: 14 })} Sending...`;
      try {
        const res = await api.sendReturnReminder(article.id);
        if (res && res.success) {
          showToast(`✅ Return reminder sent to ${article.customer_name || 'Customer'} via WhatsApp!`, 'success');
        } else {
          showToast(res.message || res.error || 'Could not send return reminder', 'warning');
        }
      } catch (e) {
        showToast('Error sending return reminder', 'warning');
      } finally {
        btnReturnReminder.disabled = false;
        btnReturnReminder.innerHTML = `${renderIcon('clock', { size: 14 })} Return Reminder`;
      }
    });
  }

  openModal(modalEl);
}
