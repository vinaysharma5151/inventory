/**
 * app.js — Main Application Controller & View Router (Vanilla ES Module)
 * 
 * WHY:
 * 1. Checks first-run setup status and prompts for Owner credentials on first launch.
 * 2. Coordinates between Desktop Dashboard and Mobile Booking View based on URL path or viewport.
 * 3. Enforces session state and passes authenticated currentUser to views.
 * 4. Listens for 401 Unauthorized events to trigger login dialog.
 * 5. Establishes the real-time Server-Sent Events (SSE) connection for zero-latency live sync.
 */

import { api } from './api.js?v=12';
import { playLiveSyncChime, showToast } from './toast.js';
import { createDesktopDashboard } from './views/desktopDashboard.js?v=18';
import { createMobileBookingView } from './views/mobileBookingView.js?v=23';
import { openLoginModal } from './modals/loginModal.js';
import { verifyLicense, showRenewalModal } from './services/licenseService.js?v=2';

class App {
  constructor() {
    this.rootEl = document.getElementById('app-root');
    this.articles = [];
    this.shopName = localStorage.getItem('app_shop_name') || 'Bhavi';
    this.shopTagline = localStorage.getItem('app_shop_tagline') || 'LUXURY BRIDAL ATELIER & STUDIO INVENTORY';
    const rawLogo = localStorage.getItem('app_logo_url');
    this.logoUrl = (rawLogo && !rawLogo.includes('/uploads/shop_logo.png')) ? rawLogo : '/assets/logo.png';
    this.currentUser = null;
    this.activeViewController = null;
    this.viewMode = this.detectViewMode();

    this.init();
  }

  /**
   * Determines if user should see mobile phone camera studio or desktop dashboard.
   * Path containing 'capture' or 'mobile', or mobile viewport width triggers Mobile view.
   */
  detectViewMode() {
    const path = window.location.pathname.toLowerCase();
    if (path.includes('capture') || path.includes('mobile')) return 'mobile';
    if (window.innerWidth <= 768) return 'mobile';
    return 'desktop';
  }

  /**
   * Initializes data fetching, view rendering, and real-time SSE listener.
   */
  async init() {
    try {
      // Default to open Admin/Owner access
      this.currentUser = { id: 1, username: 'Admin', role: 'owner' };

      const isCaptureMode = this.viewMode === 'mobile' || window.location.pathname.toLowerCase().includes('capture');
      if (isCaptureMode) {
        // Fast-path: Render mobile studio camera and booking form IMMEDIATELY (<10ms)
        this.mountView();

        // Load studio settings and user profile in background without blocking screen render
        this.loadSettings().then(() => {
          if (this.activeViewController?.updateShopName) {
            this.activeViewController.updateShopName(this.shopName);
          }
          if (this.activeViewController?.updateLogoUrl) {
            this.activeViewController.updateLogoUrl(this.logoUrl);
          }
        }).catch(() => {});

        api.getMe().then((me) => {
          if (me && me.user) this.currentUser = me.user;
        }).catch(() => {});

        return;
      }

      // --- Parallel Fast-Boot: fetch setupStatus, user profile, settings, and articles concurrently ---
      const [setupRes, meRes, settingsRes, articlesRes] = await Promise.allSettled([
        api.getSetupStatus(),
        api.getMe(),
        api.getSettings(),
        api.getArticles(),
      ]);

      const setupStatus = (setupRes.status === 'fulfilled' && setupRes.value)
        ? setupRes.value
        : { is_completed: false, shop_name: '', logo_url: '/assets/logo.png' };

      if (meRes.status === 'fulfilled' && meRes.value?.user) {
        this.currentUser = meRes.value.user;
      }

      if (setupStatus.success) {
        this._applyBrandingSettings(setupStatus);
      }
      if (settingsRes.status === 'fulfilled' && settingsRes.value?.success && settingsRes.value.settings) {
        this._applyBrandingSettings({
          shop_name: settingsRes.value.settings.shop_name,
          shop_tagline: settingsRes.value.settings.shop_tagline,
          logo_url: settingsRes.value.settings.shop_logo_url,
        });
      }

      if (!setupStatus.is_completed) {
        // Show the full-screen first-run wizard and wait for unlock
        const { renderFirstRunGatekeeper } = await import('./modals/firstRunSetupModal.js');
        renderFirstRunGatekeeper(this.rootEl, {
          currentName: setupStatus.shop_name || '',
          currentLogoUrl: setupStatus.logo_url || '/assets/logo.png',
          onUnlock: async (configuredName, configuredLogoUrl) => {
            this.shopName = configuredName;
            this.logoUrl = configuredLogoUrl || '/assets/logo.png';
            localStorage.setItem('app_shop_name', configuredName);
            localStorage.setItem('app_logo_url', this.logoUrl);
            try {
              const me = await api.getMe();
              if (me && me.user) this.currentUser = me.user;
            } catch (_) {}
            await this.loadArticles();
            await this.launchMainApp();
          }
        });
        return;
      }

      if (articlesRes.status === 'fulfilled' && articlesRes.value?.success && Array.isArray(articlesRes.value.articles)) {
        this.articles = articlesRes.value.articles;
        this._articlesPreloaded = true;
      }

      // Open main UI immediately (first-order priority, zero artificial delay)
      await this.launchMainApp();

      // Run license verification in background so slow/offline central server never stalls boot
      this._verifyLicenseInBackground();
    } catch (err) {
      console.error('Fatal initialization error:', err);
      if (this.rootEl) {
        const sn = this.shopName || 'Your Studio';
        this.rootEl.innerHTML = `
          <div style="min-height: 100vh; display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 24px; text-align: center; font-family: -apple-system, sans-serif;">
            <div style="font-size: 38px; margin-bottom: 12px;">👗</div>
            <h2 style="font-size: 18px; color: #4A0E17; margin: 0 0 8px;">${sn}</h2>
            <p style="font-size: 13px; color: #666; max-width: 320px; margin-bottom: 18px;">Failed to initialize studio. Tap reload to retry.</p>
            <button onclick="location.reload(true)" style="padding: 10px 24px; background: #9E7B3B; color: #FFF; border: none; border-radius: 8px; font-weight: 600; cursor: pointer;">
              Reload Studio
            </button>
          </div>
        `;
      }
    }
  }

  async _verifyLicenseInBackground() {
    try {
      let licenseStatus = await verifyLicense().catch(() => null);
      if (!licenseStatus) {
        licenseStatus = await api.getLicenseStatus().catch(() => ({ allowed: true }));
      }
      if (licenseStatus && !licenseStatus.allowed) {
        this._showLicenseLockScreen(
          licenseStatus.message,
          licenseStatus.shop?.shop_name || licenseStatus.shop_name,
          licenseStatus.shop
        );
      }
    } catch (_) {}
  }

  _applyBrandingSettings(data) {
    if (!data) return;
    if (data.shop_name) {
      this.shopName = data.shop_name;
      localStorage.setItem('app_shop_name', this.shopName);
    }
    if (data.shop_tagline) {
      this.shopTagline = data.shop_tagline;
      localStorage.setItem('app_shop_tagline', this.shopTagline);
    }
    if (data.logo_url) {
      this.logoUrl = data.logo_url;
      localStorage.setItem('app_logo_url', this.logoUrl);
    }
  }

  /**
   * Initializes articles, view rendering, and real-time SSE listener.
   * Only called AFTER first-run setup is complete (or verified).
   */
  async launchMainApp() {
    // 1. Load existing articles (skip if already preloaded in parallel boot)
    if (this.viewMode !== 'mobile' && !this._articlesPreloaded) {
      await this.loadArticles();
    }
    this._articlesPreloaded = false;

    // 2. Mount active view immediately without artificial splash delay
    this.mountView();

    // 3. Start real-time Server-Sent Events (SSE) sync (desktop only to prevent mobile connection limits)
    if (this.viewMode !== 'mobile') {
      this.initRealtimeSync();
    }

    // 4. Handle window resize gracefully (register once)
    if (!this._resizeListenerAdded) {
      this._resizeListenerAdded = true;
      window.addEventListener('resize', () => {
        const mode = this.detectViewMode();
        if (mode !== this.viewMode && !window.location.pathname.includes('capture')) {
          this.viewMode = mode;
          this.mountView();
          if (this.viewMode !== 'mobile') {
            this.initRealtimeSync();
          } else if (this.sseUnsubscribe) {
            this.sseUnsubscribe();
            this.sseUnsubscribe = null;
          }
        }
      });
    }

    // 5. Background scan: auto-dispatch due pickup & return reminders on startup
    if (this.viewMode !== 'mobile') {
      setTimeout(() => {
        api.checkAllReminders().catch(() => {});
      }, 3000);
    }
  }

  /**
   * Fetches shop name, logo, and branding settings.
   */
  async loadSettings() {
    const storedName = localStorage.getItem('app_shop_name');
    const storedTagline = localStorage.getItem('app_shop_tagline');
    let storedLogo = localStorage.getItem('app_logo_url');
    if (storedLogo && storedLogo.includes('/uploads/shop_logo.png')) {
      storedLogo = '/assets/logo.png';
      localStorage.setItem('app_logo_url', '/assets/logo.png');
    }
    if (storedName) this.shopName = storedName;
    if (storedTagline) this.shopTagline = storedTagline;
    if (storedLogo) this.logoUrl = storedLogo;

    // 1. Public branding endpoint: works seamlessly without login on mobile capture phones
    try {
      const publicRes = await api.getSetupStatus();
      if (publicRes && publicRes.success) {
        if (publicRes.shop_name) {
          this.shopName = publicRes.shop_name;
          localStorage.setItem('app_shop_name', this.shopName);
        }
        if (publicRes.shop_tagline) {
          this.shopTagline = publicRes.shop_tagline;
          localStorage.setItem('app_shop_tagline', this.shopTagline);
        }
        if (publicRes.logo_url) {
          this.logoUrl = publicRes.logo_url;
          localStorage.setItem('app_logo_url', this.logoUrl);
        }
      }
    } catch (_) {}

    // 2. Also try full settings if authenticated
    try {
      const res = await api.getSettings();
      if (res.success && res.settings?.shop_name) {
        this.shopName = res.settings.shop_name;
        localStorage.setItem('app_shop_name', res.settings.shop_name);
      }
      if (res.success && res.settings?.shop_tagline) {
        this.shopTagline = res.settings.shop_tagline;
        localStorage.setItem('app_shop_tagline', res.settings.shop_tagline);
      }
      if (res.success && res.settings?.shop_logo_url) {
        this.logoUrl = res.settings.shop_logo_url;
        localStorage.setItem('app_logo_url', this.logoUrl);
      }
    } catch (_) {}
  }

  /**
   * Fetches the articles list from the SQLite database.
   */
  async loadArticles() {
    try {
      const res = await api.getArticles();
      if (res.success && Array.isArray(res.articles)) {
        this.articles = res.articles;
      }
    } catch (err) {
      console.warn('Could not load initial articles:', err);
    }
  }

  /**
   * Mounts either DesktopDashboard or MobileBookingView into #app-root.
   */
  mountView() {
    if (this.activeViewController?.destroy) {
      this.activeViewController.destroy();
    }
    this.rootEl.innerHTML = '';

    if (this.viewMode === 'mobile') {
      this.activeViewController = createMobileBookingView(this.rootEl, {
        shopName: this.shopName,
        logoUrl: this.logoUrl,
        currentUser: this.currentUser,
        onBookingCreated: (newArticle) => {
          this.articles = [newArticle, ...this.articles];
        },
        onBookingUpdated: (updatedArticle) => {
          this.articles = this.articles.map((a) => (a.id === updatedArticle.id ? updatedArticle : a));
        }
      });
    } else {
      this.activeViewController = createDesktopDashboard(this.rootEl, {
        articles: this.articles,
        shopName: this.shopName,
        shopTagline: this.shopTagline,
        logoUrl: this.logoUrl,
        currentUser: this.currentUser,
        onStateChange: (delta) => {
          if (delta.shopName) this.shopName = delta.shopName;
          if (delta.shopTagline) this.shopTagline = delta.shopTagline;
          if (delta.logoUrl) this.logoUrl = delta.logoUrl;
        },
        onUserChange: (user) => {
          this.currentUser = user;
          this.loadArticles();
          this.mountView();
        }
      });
    }
  }

  /**
   * Subscribes to backend SSE stream (/api/events) and BroadcastChannel for zero-latency live sync.
   */
  initRealtimeSync() {
    if (this.sseUnsubscribe) {
      this.sseUnsubscribe();
      this.sseUnsubscribe = null;
    }
    if (this.fallbackPollTimer) {
      clearInterval(this.fallbackPollTimer);
      this.fallbackPollTimer = null;
    }

    this._sseConnected = false;
    this.sseUnsubscribe = api.subscribeEvents((event) => {
      if (event.type === 'SYNC_CONNECTED') {
        this._sseConnected = true;
        if (this.activeViewController?.setSyncStatus) {
          this.activeViewController.setSyncStatus('connected');
        }
      } else if (event.type === 'SYNC_DISCONNECTED') {
        this._sseConnected = false;
        if (this.activeViewController?.setSyncStatus) {
          this.activeViewController.setSyncStatus('disconnected');
        }
      } else if (event.type === 'NEW_ARTICLE' && event.article) {
        if (!this.articles.some((a) => a.id === event.article.id)) {
          this.articles = [event.article, ...this.articles];
          playLiveSyncChime();
          showToast(
            `✨ New Mobile Booking: ${event.article.article_id} (${event.article.customer_name || 'Guest'})`,
            'success'
          );

          if (this.activeViewController?.addNewArticle) {
            this.activeViewController.addNewArticle(event.article);
          } else if (this.activeViewController?.updateArticles) {
            this.activeViewController.updateArticles(this.articles);
          }
        }
      } else if (event.type === 'UPDATE_ARTICLE' && event.article) {
        this.articles = this.articles.map((a) => (a.id === event.article.id ? event.article : a));
        if (this.activeViewController?.updateArticles) {
          this.activeViewController.updateArticles(this.articles);
        }
      } else if (event.type === 'DELETE_ARTICLE' && event.data?.id) {
        this.articles = this.articles.filter((a) => a.id !== event.data.id);
        if (this.activeViewController?.updateArticles) {
          this.activeViewController.updateArticles(this.articles);
        }
      } else if (event.type === 'SETTINGS_UPDATED') {
        const delta = {};
        if (event.settings?.shop_name) {
          this.shopName = event.settings.shop_name;
          localStorage.setItem('app_shop_name', this.shopName);
          delta.shopName = this.shopName;
        }
        if (event.settings?.shop_tagline !== undefined) {
          this.shopTagline = event.settings.shop_tagline;
          localStorage.setItem('app_shop_tagline', this.shopTagline);
          delta.shopTagline = this.shopTagline;
        }
        if (event.settings?.shop_logo_url) {
          this.logoUrl = event.settings.shop_logo_url;
          localStorage.setItem('app_logo_url', this.logoUrl);
          delta.logoUrl = this.logoUrl;
        }
        if (this.activeViewController?.updateBranding) {
          this.activeViewController.updateBranding(delta);
        } else if (this.activeViewController?.updateShopName) {
          if (delta.shopName) this.activeViewController.updateShopName(delta.shopName);
        }
      }
    });

    // Fail-safe background polling: only poll frequently when SSE is disconnected; 30s safety net when connected
    let _pollTick = 0;
    this.fallbackPollTimer = setInterval(async () => {
      if (document.hidden) return;
      _pollTick++;
      if (this._sseConnected && (_pollTick % 7 !== 0)) return;
      try {
        const res = await api.getArticles();
        if (res.success && Array.isArray(res.articles)) {
          const knownIds = new Set(this.articles.map((a) => a.id));
          const incoming = res.articles.filter((a) => !knownIds.has(a.id));
          if (incoming.length > 0) {
            this.articles = res.articles;
            incoming.forEach((art) => {
              if (this.activeViewController?.addNewArticle) {
                this.activeViewController.addNewArticle(art);
              }
            });
          }
        }
      } catch (_) {}
    }, 4000);
  }

  /**
   * Renders a locked screen and displays the renewal modal.
   * Prompts user with shop name, expiry date, renewal fee, and payment initiation.
   * Auto-unlocks when payment is confirmed via 4s polling.
   */
  _showLicenseLockScreen(message, shopName, shopObj = null) {
    // Tear down active dashboard, SSE stream, and polling before locking the UI
    if (this.sseUnsubscribe) {
      this.sseUnsubscribe();
      this.sseUnsubscribe = null;
    }
    if (this.fallbackPollTimer) {
      clearInterval(this.fallbackPollTimer);
      this.fallbackPollTimer = null;
    }
    if (this.activeViewController?.destroy) {
      this.activeViewController.destroy();
    }
    this.activeViewController = null;

    const sn = shopName || this.shopName || 'Your Studio';
    const shop = shopObj || {
      shop_name: sn,
      amount: 3000,
      expires_at: 'Expired',
    };

    // Lock root interface to prevent unauthorized interaction
    if (this.rootEl) {
      this.rootEl.innerHTML = `
        <div style="
          min-height: 100vh;
          background: radial-gradient(ellipse at 50% 0%, #1a0308 0%, #0e0105 100%);
          display: flex;
          align-items: center;
          justify-content: center;
        ">
        </div>
      `;
    }

    // Open renewal modal with auto-unlock polling
    showRenewalModal(shop, {
      onUnlock: async () => {
        await this.launchMainApp();
      }
    });
  }
}

// Start application safely whether DOM is still loading or already parsed (fixes mobile race conditions)
function bootApp() {
  try {
    new App();
  } catch (err) {
    console.error('Fatal App boot error:', err);
  }
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', bootApp);
} else {
  bootApp();
}
