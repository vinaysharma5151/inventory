/**
 * ownerSyncModal.js — Set Owner Dashboard Password & View Shop Login Info.
 *
 * Replaces manual API-key configuration with Shop Name (username) + Owner Password.
 */

import { request } from '../api.js?v=12';
import { openModal } from '../modal.js';
import { showToast } from '../toast.js';

function formatMoney(val) {
  const num = Number(val || 0);
  return '₹' + num.toLocaleString('en-IN', { maximumFractionDigits: 2 });
}

export async function openOwnerSyncModal() {
  const content = document.createElement('div');
  content.style.maxWidth = '500px';
  content.style.padding = '16px 20px';
  content.style.display = 'flex';
  content.style.flexDirection = 'column';
  content.style.gap = '16px';

  content.innerHTML = `
    <div style="border: 1px solid #e5e7eb; border-radius: 10px; padding: 12px; background: #fafafa;">
      <div style="font-size:0.82rem; color:#6b7280; margin-bottom:4px;">Owner Portal Login Username (Shop Name)</div>
      <div id="os-shop-name" style="font-size:1.05rem; font-weight:700; color:#111827;">Loading...</div>
      <div id="os-portal-url" style="font-size:0.78rem; color:#6b7280; margin-top:4px;"></div>
    </div>

    <div style="border: 1px solid #e5e7eb; border-radius: 10px; padding: 12px;">
      <strong style="font-size:0.95rem; display:block; margin-bottom:6px;">Owner Dashboard Password</strong>
      <p id="os-pw-hint" style="font-size:0.82rem; color:#6b7280; margin-bottom:10px;"></p>
      <form id="os-pw-form" style="display:flex; gap:8px;">
        <input type="password" id="os-pw-input" minlength="6" placeholder="New Owner Password (min 6 chars)" required
          style="flex:1; padding:8px 10px; border:1px solid #d1d5db; border-radius:8px; font-size:0.9rem;" />
        <button type="submit" id="os-pw-save-btn" class="btn btn-gold btn-sm">Save &amp; Sync</button>
      </form>
    </div>

    <div style="border: 1px solid #e5e7eb; border-radius: 10px; padding: 12px;">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
        <strong style="font-size:0.95rem;">Live Shop &amp; Cash Summary</strong>
        <button type="button" id="os-sync-stats-btn" class="btn btn-outline btn-sm">Sync Now</button>
      </div>
      <div id="os-preview-stats" style="display:grid; grid-template-columns:1fr 1fr; gap:8px; font-size:0.86rem;"></div>
      <p id="os-sync-result" style="font-size:0.82rem; color:#15803d; margin-top:8px; display:none;"></p>
    </div>
  `;

  openModal(content, { title: 'Owner Password & Portal Access' });

  const shopNameEl = content.querySelector('#os-shop-name');
  const portalUrlEl = content.querySelector('#os-portal-url');
  const pwHintEl = content.querySelector('#os-pw-hint');
  const pwForm = content.querySelector('#os-pw-form');
  const pwInput = content.querySelector('#os-pw-input');
  const pwSaveBtn = content.querySelector('#os-pw-save-btn');
  const syncStatsBtn = content.querySelector('#os-sync-stats-btn');
  const previewEl = content.querySelector('#os-preview-stats');
  const syncResultEl = content.querySelector('#os-sync-result');

  function renderPreview(s) {
    previewEl.replaceChildren();
    if (!s) return;
    const rows = [
      ['Cash Collected', formatMoney(s.total_advance_collected)],
      ['Balance Due', formatMoney(s.pending_balance)],
      ['Today Pickups', String(s.todays_pickups ?? 0)],
      ['Today Returns', String(s.todays_returns ?? 0)],
    ];
    for (const [label, val] of rows) {
      const box = document.createElement('div');
      box.style.cssText = 'background:#f9fafb; border:1px solid #e5e7eb; border-radius:8px; padding:8px 10px;';
      const l = document.createElement('div');
      l.style.cssText = 'font-size:0.76rem; color:#6b7280;';
      l.textContent = label;
      const v = document.createElement('div');
      v.style.cssText = 'font-weight:700; color:#111827;';
      v.textContent = val;
      box.append(l, v);
      previewEl.appendChild(box);
    }
  }

  async function loadConfig() {
    try {
      const cfg = await request('/owner-sync/config');
      shopNameEl.textContent = cfg.shop_name || '(Shop Name not set yet)';
      portalUrlEl.textContent = `Owner Portal: ${cfg.dashboard_url}`;
      if (cfg.password_customized) {
        pwHintEl.textContent = 'Your custom Owner Password is active. Enter a new one below to change it.';
      } else {
        pwHintEl.textContent = `Default password "${cfg.default_password_hint || 'owner123'}" is active. Set a custom password below.`;
      }
      renderPreview(cfg.preview_stats);
    } catch (err) {
      shopNameEl.textContent = err.message || 'Unable to load config.';
    }
  }

  pwForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    pwSaveBtn.disabled = true;
    try {
      await request('/owner-sync/password', {
        method: 'POST',
        body: JSON.stringify({ password: pwInput.value }),
      });
      pwInput.value = '';
      showToast('Owner password updated & shop synced!', 'success');
      await loadConfig();
    } catch (err) {
      showToast(err.message || 'Failed to update password', 'error');
    } finally {
      pwSaveBtn.disabled = false;
    }
  });

  syncStatsBtn.addEventListener('click', async () => {
    syncStatsBtn.disabled = true;
    syncResultEl.style.display = 'none';
    try {
      const res = await request('/owner-sync/stats', { method: 'POST' });
      showToast('Synced to Owner Dashboard!', 'success');
      syncResultEl.textContent = `Synced ${res.synced_bookings ?? 0} booking(s) for "${res.shop_name}".`;
      syncResultEl.style.display = 'block';
      await loadConfig();
    } catch (err) {
      showToast(err.message || 'Sync failed', 'error');
    } finally {
      syncStatsBtn.disabled = false;
    }
  });

  await loadConfig();
}
