/**
 * ownerSyncModal.js — Set Owner Dashboard Password & View Shop Login Info.
 *
 * Shows the Shop Name as the Owner Portal Username and sends password updates
 * directly to the backend -> Owner Dashboard server.
 */

import { API_BASE } from '../api.js?v=12';
import { openModal } from '../modal.js';
import { showToast } from '../toast.js';

async function apiJson(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (HTTP ${res.status})`);
  }
  return data;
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
      <div style="font-size:0.8rem; color:#6b7280; text-transform:uppercase; font-weight:600; margin-bottom:4px;">Username (Shop Name)</div>
      <div id="os-shop-name" style="font-size:1.1rem; font-weight:700; color:#111827;">Loading...</div>
      <div id="os-portal-url" style="font-size:0.78rem; color:#6b7280; margin-top:4px;"></div>
    </div>

    <div style="border: 1px solid #e5e7eb; border-radius: 10px; padding: 12px;">
      <strong style="font-size:0.95rem; display:block; margin-bottom:6px;">Change Owner Dashboard Password</strong>
      <p id="os-pw-hint" style="font-size:0.82rem; color:#6b7280; margin-bottom:10px;"></p>
      <form id="os-pw-form" style="display:flex; gap:8px;">
        <input type="password" id="os-pw-input" minlength="6" placeholder="New Password (min 6 chars)" required
          style="flex:1; padding:8px 10px; border:1px solid #d1d5db; border-radius:8px; font-size:0.9rem;" />
        <button type="submit" id="os-pw-save-btn" class="btn btn-gold btn-sm">Update Password</button>
      </form>
      <p id="os-pw-status" style="font-size:0.82rem; margin-top:8px; display:none;"></p>
    </div>
  `;

  openModal(content, { title: 'Owner Password & Portal Access' });

  const shopNameEl = content.querySelector('#os-shop-name');
  const portalUrlEl = content.querySelector('#os-portal-url');
  const pwHintEl = content.querySelector('#os-pw-hint');
  const pwForm = content.querySelector('#os-pw-form');
  const pwInput = content.querySelector('#os-pw-input');
  const pwSaveBtn = content.querySelector('#os-pw-save-btn');
  const pwStatusEl = content.querySelector('#os-pw-status');

  async function loadConfig() {
    try {
      const cfg = await apiJson('/owner-sync/config');
      shopNameEl.textContent = cfg.shop_name || '(Shop Name not set yet)';
      portalUrlEl.textContent = `Owner Portal: ${cfg.dashboard_url}`;
      if (cfg.password_customized) {
        pwHintEl.textContent = 'Custom Owner Password is active. Enter a new password below to change it.';
      } else {
        pwHintEl.textContent = `Default password "${cfg.default_password_hint || 'owner123'}" is active. Set a custom password below.`;
      }
    } catch (err) {
      shopNameEl.textContent = err.message || 'Unable to load config.';
    }
  }

  pwForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    pwSaveBtn.disabled = true;
    pwStatusEl.style.display = 'block';
    pwStatusEl.style.color = '#6b7280';
    pwStatusEl.textContent = 'Sending new password to Owner Dashboard server...';
    try {
      await apiJson('/owner-sync/password', {
        method: 'POST',
        body: JSON.stringify({ password: pwInput.value }),
      });
      pwInput.value = '';
      pwStatusEl.style.color = '#15803d';
      pwStatusEl.textContent = 'Password updated on server! Old password is now disabled.';
      showToast('Owner password updated & synced to server!', 'success');
      await loadConfig();
    } catch (err) {
      pwStatusEl.style.color = '#dc2626';
      pwStatusEl.textContent = err.message || 'Failed to update password.';
      showToast(err.message || 'Failed to update password', 'error');
    } finally {
      pwSaveBtn.disabled = false;
    }
  });

  await loadConfig();
}
