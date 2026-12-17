(() => {
  const loginView = document.getElementById("login-view");
  const dashboardView = document.getElementById("dashboard-view");
  const loginForm = document.getElementById("login-form");
  const loginError = document.getElementById("login-error");
  const shopNameHeading = document.getElementById("shop-name-heading");
  const syncStatus = document.getElementById("sync-status");

  const kpiCash = document.getElementById("kpi-cash");
  const kpiDue = document.getElementById("kpi-due");
  const kpiPickups = document.getElementById("kpi-pickups");
  const kpiReturns = document.getElementById("kpi-returns");
  const kpiTotal = document.getElementById("kpi-total");
  const kpiActive = document.getElementById("kpi-active");

  const searchInput = document.getElementById("search-input");
  const overdueBadge = document.getElementById("overdue-badge");
  const bookingsList = document.getElementById("bookings-list");
  const bookingsEmpty = document.getElementById("bookings-empty");
  const refreshBtn = document.getElementById("refresh-btn");
  const logoutBtn = document.getElementById("logout-btn");
  const deleteRequestsPanel = document.getElementById("delete-requests-panel");
  const deleteRequestsList = document.getElementById("delete-requests-list");
  const deleteRequestsCount = document.getElementById("delete-requests-count");

  let allBookings = [];
  let activeFilter = "all";
  let searchQuery = "";
  let pollTimer = null;

  function getTodayISO() {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }

  function formatMoney(val) {
    return "₹" + Number(val || 0).toLocaleString("en-IN", { maximumFractionDigits: 2 });
  }

  function formatDate(iso) {
    if (!iso) return "Never";
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  async function api(url, options = {}) {
    const res = await fetch(url, {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(data.detail || "Request failed");
      err.status = res.status;
      throw err;
    }
    return data;
  }

  function renderList() {
    const today = getTodayISO();
    const q = searchQuery.toLowerCase().trim();

    const overdueCount = allBookings.filter((b) => {
      const st = (b.status || "booked").toLowerCase();
      return st !== "returned" && b.return_date && b.return_date.trim() <= today;
    }).length;
    overdueBadge.textContent = String(overdueCount);
    overdueBadge.classList.toggle("hidden", overdueCount === 0);

    const filtered = allBookings.filter((b) => {
      if (q) {
        const hay = `${b.article_id} ${b.customer_name} ${b.customer_phone}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      const st = (b.status || "booked").toLowerCase();
      if (activeFilter === "due") return Number(b.balance_amount || 0) > 0;
      if (activeFilter === "today_pickup") return b.pickup_date === today;
      if (activeFilter === "overdue") return st !== "returned" && b.return_date && b.return_date.trim() <= today;
      return true;
    });

    bookingsList.replaceChildren();
    bookingsEmpty.classList.toggle("hidden", filtered.length > 0);

    for (const b of filtered) {
      const card = document.createElement("article");
      card.className = "booking-card";

      const top = document.createElement("div");
      top.className = "card-top";

      const wrap = document.createElement("div");
      wrap.className = "card-title-wrap";
      const idPill = document.createElement("span");
      idPill.className = "id-pill";
      idPill.textContent = `#${b.article_id}`;
      const nameEl = document.createElement("span");
      nameEl.className = "cust-name";
      nameEl.textContent = b.customer_name || "Walk-in";
      wrap.append(idPill, nameEl);

      const st = (b.status || "booked").toLowerCase();
      const badge = document.createElement("span");
      badge.className = `badge badge-${st}`;
      badge.textContent = st.replace("_", " ");
      top.append(wrap, badge);

      const mid = document.createElement("div");
      mid.className = "card-mid";
      if (b.customer_phone) {
        const phoneLink = document.createElement("a");
        phoneLink.className = "phone-link";
        phoneLink.href = `tel:${b.customer_phone}`;
        phoneLink.textContent = b.customer_phone;
        mid.appendChild(phoneLink);
      } else {
        const noPhone = document.createElement("span");
        noPhone.textContent = "No phone";
        mid.appendChild(noPhone);
      }
      const dates = document.createElement("span");
      dates.textContent = `P: ${b.pickup_date || "-"} · R: ${b.return_date || "-"}`;
      mid.appendChild(dates);

      const cash = document.createElement("div");
      cash.className = "card-cash";
      const paidEl = document.createElement("span");
      paidEl.className = "text-success";
      paidEl.textContent = `Paid: ${formatMoney(b.advance_amount)}`;
      const due = Number(b.balance_amount || 0);
      const dueEl = document.createElement("span");
      dueEl.className = due > 0 ? "text-danger" : "text-success";
      dueEl.textContent = `Due: ${formatMoney(due)}`;
      cash.append(paidEl, dueEl);

      card.append(top, mid, cash);
      bookingsList.appendChild(card);
    }
  }

  function renderDeleteRequests(items) {
    if (!deleteRequestsPanel || !deleteRequestsList || !deleteRequestsCount) return;
    if (!items || items.length === 0) {
      deleteRequestsPanel.classList.add("hidden");
      deleteRequestsList.innerHTML = "";
      return;
    }

    deleteRequestsPanel.classList.remove("hidden");
    deleteRequestsCount.textContent = String(items.length);
    deleteRequestsList.innerHTML = "";

    for (const req of items) {
      const itemEl = document.createElement("div");
      itemEl.className = "delete-request-card";

      const info = document.createElement("div");
      info.className = "delete-request-info";

      const title = document.createElement("div");
      title.className = "delete-request-title";
      title.textContent = `#${req.article_id} · ${req.customer_name || req.title || "Booking"} (${formatMoney(req.price)})`;

      const meta = document.createElement("div");
      meta.className = "delete-request-meta";
      meta.textContent = `Requested by ${req.requested_by || "Staff"}${req.reason ? ` · "${req.reason}"` : ""}`;

      info.append(title, meta);

      const actions = document.createElement("div");
      actions.className = "delete-request-actions";

      const approveBtn = document.createElement("button");
      approveBtn.type = "button";
      approveBtn.className = "btn btn-danger btn-sm";
      approveBtn.textContent = "Approve Delete";
      approveBtn.addEventListener("click", async () => {
        approveBtn.disabled = true;
        rejectBtn.disabled = true;
        try {
          await api(`/api/dashboard/delete-requests/${req.id}/approve`, { method: "POST" });
          await loadDashboard();
        } catch (err) {
          alert(err.message || "Failed to approve");
          approveBtn.disabled = false;
          rejectBtn.disabled = false;
        }
      });

      const rejectBtn = document.createElement("button");
      rejectBtn.type = "button";
      rejectBtn.className = "btn btn-outline btn-sm";
      rejectBtn.textContent = "Reject";
      rejectBtn.addEventListener("click", async () => {
        approveBtn.disabled = true;
        rejectBtn.disabled = true;
        try {
          await api(`/api/dashboard/delete-requests/${req.id}/reject`, { method: "POST" });
          await loadDashboard();
        } catch (err) {
          alert(err.message || "Failed to reject");
          approveBtn.disabled = false;
          rejectBtn.disabled = false;
        }
      });

      actions.append(approveBtn, rejectBtn);
      itemEl.append(info, actions);
      deleteRequestsList.appendChild(itemEl);
    }
  }

  async function loadDashboard() {
    try {
      const [overview, bookingsData, deleteReqData] = await Promise.all([
        api("/api/dashboard/overview"),
        api("/api/dashboard/bookings?filter=all"),
        api("/api/dashboard/delete-requests").catch(() => ({ items: [] })),
      ]);
      shopNameHeading.textContent = overview.shop_name || "Owner Dashboard";
      document.title = `${overview.shop_name || "Owner"} — Dashboard`;
      syncStatus.textContent = overview.synced_at
        ? `Synced at ${formatDate(overview.synced_at)}`
        : "Waiting for sync...";

      const s = overview.stats || {};
      kpiCash.textContent = formatMoney(s.total_advance_collected);
      kpiDue.textContent = formatMoney(s.pending_balance);
      kpiPickups.textContent = String(s.todays_pickups ?? 0);
      kpiReturns.textContent = String(s.todays_returns ?? 0);
      kpiTotal.textContent = formatMoney(s.total_booking_value);
      kpiActive.textContent = String(s.active_bookings ?? 0);

      allBookings = bookingsData.items || [];
      renderDeleteRequests(deleteReqData.items || []);
      renderList();
    } catch (err) {
      if (err.status === 401) showLogin();
    }
  }

  function showLogin() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
    dashboardView.classList.add("hidden");
    loginView.classList.remove("hidden");
  }

  function showDashboard() {
    loginView.classList.add("hidden");
    dashboardView.classList.remove("hidden");
    loadDashboard();
    if (!pollTimer) pollTimer = setInterval(loadDashboard, 15000);
  }

  searchInput.addEventListener("input", () => {
    searchQuery = searchInput.value;
    renderList();
  });

  document.querySelectorAll(".pill-row .filter-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".pill-row .filter-chip").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      activeFilter = btn.dataset.filter || "all";
      renderList();
    });
  });

  loginForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    loginError.classList.add("hidden");
    try {
      await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          shop_name: document.getElementById("login-username").value.trim(),
          password: document.getElementById("login-password").value,
        }),
      });
      loginForm.reset();
      showDashboard();
    } catch (err) {
      loginError.textContent = err.message;
      loginError.classList.remove("hidden");
    }
  });

  logoutBtn.addEventListener("click", async () => {
    await api("/api/auth/logout", { method: "POST" }).catch(() => {});
    showLogin();
  });

  refreshBtn.addEventListener("click", loadDashboard);

  api("/api/auth/me").then(() => showDashboard()).catch(() => showLogin());
})();
