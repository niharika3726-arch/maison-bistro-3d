(function () {
  function resolveDiningSessionFromUrl() {
    const params = new URLSearchParams(window.location.search);
    const sessionParam = (params.get("session") || "").trim();
    const tableParam = (params.get("table") || "").trim().toLowerCase();
    const sig = (params.get("sig") || "").trim();

    if (sessionParam && sig) {
      return {
        hasSession: true,
        sessionId: sessionParam,
        tableSlug: tableParam || "",
        sig,
      };
    }
    if (tableParam && sig) {
      const slug = tableParam.startsWith("table-") ? tableParam : `table-${tableParam}`;
      return {
        hasSession: true,
        sessionId: slug,
        tableSlug: slug,
        sig,
      };
    }
    // Ordinary website visitors start in Menu Browse Mode (no shared table-14 session)
    return {
      hasSession: false,
      sessionId: "",
      tableSlug: "",
      sig: "",
    };
  }

  const URL_SESSION = resolveDiningSessionFromUrl();

  const state = {
    hasDiningSession: URL_SESSION.hasSession,
    sessionInvalid: false,
    sessionId: URL_SESSION.sessionId,
    tableSlug: URL_SESSION.tableSlug,
    tableLabel: URL_SESSION.hasSession ? "Active Table" : "Browse Mode",
    tableSig: URL_SESSION.sig,
    tables: [],
    categories: [],
    activeCatIndex: 0,
    isFlipping: false,
    cart: { items: [], subtotal: 0, tax: 0, item_count: 0, check_number: null },
    tipPercent: 0,
    currencySymbol: "₹",
    taxLabel: "Tax (GST 5%)",
    whatsappConfigured: false,
    whatsappNumber: "",
    brandName: "Maison Bistro",
    activeOrderNumber: null,
    pollTimer: null,
  };

  let hero3d = null;
  let cartMutationChain = Promise.resolve();
  let lastFocusedEl = null;
  let activeModalEl = null;

  function escapeHtml(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatMoney(amount) {
    return `${state.currencySymbol}${Number(amount || 0).toFixed(2)}`;
  }

  function idemStorageKey() {
    return `maison_checkout_idem_${state.sessionId || "none"}`;
  }

  function activeOrderStorageKey() {
    return `maison_active_order_${state.sessionId || "none"}`;
  }

  function getOrCreateCheckoutIdempotencyKey() {
    try {
      const existing = window.sessionStorage.getItem(idemStorageKey());
      if (existing) return existing;
      const fresh =
        window.crypto && typeof window.crypto.randomUUID === "function"
          ? window.crypto.randomUUID()
          : `ord-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
      window.sessionStorage.setItem(idemStorageKey(), fresh);
      return fresh;
    } catch (_) {
      return `ord-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    }
  }

  function clearCheckoutIdempotencyKey() {
    try {
      window.sessionStorage.removeItem(idemStorageKey());
    } catch (_) {}
  }

  function saveActiveOrderNumber(orderNumber) {
    state.activeOrderNumber = orderNumber;
    try {
      if (orderNumber) {
        window.sessionStorage.setItem(activeOrderStorageKey(), orderNumber);
      } else {
        window.sessionStorage.removeItem(activeOrderStorageKey());
      }
    } catch (_) {}
  }

  function loadSavedActiveOrderNumber() {
    if (!state.hasDiningSession) return null;
    try {
      return window.sessionStorage.getItem(activeOrderStorageKey()) || null;
    } catch (_) {
      return null;
    }
  }

  function apiHeaders(extra = {}) {
    const headers = { ...extra };
    if (state.tableSig) {
      headers["X-Table-Sig"] = state.tableSig;
    }
    return headers;
  }

  async function fetchWithTimeout(url, options = {}, timeoutMs = 8000) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs);
    try {
      return await fetch(url, { ...options, signal: ctrl.signal });
    } finally {
      clearTimeout(timer);
    }
  }

  function updateSessionUI() {
    const heroBadge = document.getElementById("hero-table-badge");
    const eyebrow = document.getElementById("cart-table-eyebrow");
    const checkTable = document.getElementById("check-table-label");
    const banner = document.getElementById("dine-in-session-banner");
    const bannerText = document.getElementById("dine-in-banner-text");
    const emptyDesc = document.getElementById("table-empty-desc");
    const clearBtn = document.getElementById("btn-clear-table");

    if (state.hasDiningSession && !state.sessionInvalid) {
      if (heroBadge) heroBadge.textContent = `${state.tableLabel} Active`;
      if (eyebrow) eyebrow.textContent = `${state.tableLabel} • Live Order Surface`;
      if (checkTable) checkTable.textContent = state.tableLabel.toUpperCase();
      if (banner) banner.classList.add("hidden");
      if (emptyDesc) emptyDesc.textContent = "Add dishes from the E-Menu Book above to see them plated here.";
      if (clearBtn) clearBtn.disabled = false;
    } else if (state.sessionInvalid) {
      if (heroBadge) heroBadge.textContent = "QR Session Expired";
      if (eyebrow) eyebrow.textContent = "Session Expired • Re-Scan Table QR";
      if (checkTable) checkTable.textContent = "SESSION EXPIRED";
      if (banner) {
        banner.classList.remove("hidden");
        banner.classList.add("error");
      }
      if (bannerText) {
        bannerText.textContent =
          "This table QR session is invalid or has expired. Scan the current QR code at your table or select a table below.";
      }
      if (clearBtn) clearBtn.disabled = true;
    } else {
      if (heroBadge) heroBadge.textContent = "Menu Browse Mode";
      if (eyebrow) eyebrow.textContent = "Dine-In Ordering • QR Table Session";
      if (checkTable) checkTable.textContent = "BROWSE MODE";
      if (banner) {
        banner.classList.remove("hidden");
        banner.classList.remove("error");
      }
      if (bannerText) {
        bannerText.textContent =
          "You are browsing the menu. Scan your table's QR code (or select an active table) to start an isolated dine-in order session.";
      }
      if (emptyDesc) emptyDesc.textContent = "Scan your table's QR code to start ordering from the E-Menu Book.";
      if (clearBtn) clearBtn.disabled = true;
    }
  }

  // =========================================================
  // ACCESSIBLE MODAL FOCUS MANAGEMENT
  // =========================================================
  function getFocusable(container) {
    return Array.from(
      container.querySelectorAll(
        'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
      )
    ).filter((el) => el.offsetParent !== null);
  }

  function openModal(modalEl, triggerEl) {
    if (!modalEl) return;
    lastFocusedEl = triggerEl || document.activeElement;
    activeModalEl = modalEl;
    modalEl.classList.remove("hidden");
    const focusables = getFocusable(modalEl);
    if (focusables.length) {
      focusables[0].focus();
    }
  }

  function closeModal(modalEl) {
    if (!modalEl) return;
    modalEl.classList.add("hidden");
    if (activeModalEl === modalEl) {
      activeModalEl = null;
    }
    if (lastFocusedEl && typeof lastFocusedEl.focus === "function") {
      lastFocusedEl.focus();
      lastFocusedEl = null;
    }
  }

  function bindGlobalModalKeyboard() {
    window.addEventListener("keydown", (e) => {
      if (!activeModalEl) return;
      if (e.key === "Escape") {
        e.preventDefault();
        closeModal(activeModalEl);
        return;
      }
      if (e.key === "Tab") {
        const focusables = getFocusable(activeModalEl);
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    });
  }

  // =========================================================
  // 1. SUNSET SCROLL CONTROLLER
  // =========================================================
  const SUNSET_STOPS = [
    { at: 0.0, top: [248, 242, 232], bot: [239, 226, 207], sun: [255, 214, 140] },
    { at: 0.35, top: [244, 224, 194], bot: [228, 186, 140], sun: [248, 178, 96] },
    { at: 0.68, top: [216, 129, 86], bot: [118, 59, 45], sun: [245, 118, 62] },
    { at: 1.0, top: [46, 26, 20], bot: [22, 13, 10], sun: [226, 108, 56] },
  ];

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function lerpRgb(c1, c2, t) {
    return `rgb(${Math.round(lerp(c1[0], c2[0], t))}, ${Math.round(lerp(c1[1], c2[1], t))}, ${Math.round(lerp(c1[2], c2[2], t))})`;
  }

  function updateSunsetScroll() {
    const docHeight = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
    const scrollTop = window.scrollY || document.documentElement.scrollTop || 0;
    const progress = Math.max(0, Math.min(1, scrollTop / docHeight));

    let s0 = SUNSET_STOPS[0];
    let s1 = SUNSET_STOPS[SUNSET_STOPS.length - 1];
    for (let i = 0; i < SUNSET_STOPS.length - 1; i++) {
      if (progress >= SUNSET_STOPS[i].at && progress <= SUNSET_STOPS[i + 1].at) {
        s0 = SUNSET_STOPS[i];
        s1 = SUNSET_STOPS[i + 1];
        break;
      }
    }

    const span = Math.max(0.0001, s1.at - s0.at);
    const localT = (progress - s0.at) / span;

    const topColor = lerpRgb(s0.top, s1.top, localT);
    const botColor = lerpRgb(s0.bot, s1.bot, localT);

    const root = document.documentElement.style;
    root.setProperty("--bg-top", topColor);
    root.setProperty("--bg-bottom", botColor);
    root.setProperty("--sun-y", `${16 + progress * 68}%`);

    const atmo = document.getElementById("sunset-atmosphere");
    if (atmo) {
      atmo.style.background = `linear-gradient(180deg, ${topColor} 0%, ${botColor} 100%)`;
    }

    const sunRgb = [
      Math.round(lerp(s0.sun[0], s1.sun[0], localT)),
      Math.round(lerp(s0.sun[1], s1.sun[1], localT)),
      Math.round(lerp(s0.sun[2], s1.sun[2], localT)),
    ];
    root.setProperty("--sun-color", `rgba(${sunRgb[0]}, ${sunRgb[1]}, ${sunRgb[2]}, 0.62)`);

    const useDarkText = progress < 0.52;
    root.setProperty("--text-main", useDarkText ? "#241914" : "#fbf2e6");
    root.setProperty("--text-muted", useDarkText ? "#5d4a3f" : "#dfd0be");
    root.setProperty(
      "--glass-bg",
      useDarkText ? "rgba(255, 250, 243, 0.74)" : "rgba(29, 17, 13, 0.68)"
    );
    root.setProperty(
      "--glass-border",
      useDarkText ? "rgba(145, 108, 72, 0.24)" : "rgba(235, 185, 128, 0.25)"
    );

    document.querySelectorAll(".checkpoint").forEach((el) => {
      const target = parseFloat(el.dataset.scroll || "0");
      el.classList.toggle("active", Math.abs(progress - target) < 0.22);
    });

    if (hero3d) {
      hero3d.setSunsetProgress(progress);
    }

    const tint = document.getElementById("hero-sunset-tint");
    if (tint) {
      const alpha = 0.08 + progress * 0.42;
      tint.style.background = `linear-gradient(145deg, rgba(255, 166, 92, ${alpha * 0.6}) 0%, rgba(74, 28, 16, ${alpha}) 100%)`;
    }
  }

  function bindSunsetControls() {
    window.addEventListener("scroll", updateSunsetScroll, { passive: true });
    document.querySelectorAll(".checkpoint").forEach((el) => {
      el.addEventListener("click", () => {
        const ratio = parseFloat(el.dataset.scroll || "0");
        const docHeight = document.documentElement.scrollHeight - window.innerHeight;
        window.scrollTo({ top: ratio * docHeight, behavior: "smooth" });
      });
    });

    const stage = document.getElementById("hero-3d-stage");
    const feastImg = document.getElementById("hero-feast-img");
    if (stage && feastImg) {
      stage.addEventListener("mousemove", (e) => {
        const r = stage.getBoundingClientRect();
        const rx = ((e.clientY - r.top) / r.height - 0.5) * -8;
        const ry = ((e.clientX - r.left) / r.width - 0.5) * 10;
        feastImg.style.transform = `scale(1.06) rotateX(${rx}deg) rotateY(${ry}deg)`;
      });
      stage.addEventListener("mouseleave", () => {
        feastImg.style.transform = "scale(1.04) rotateX(0deg) rotateY(0deg)";
      });
    }
  }

  // =========================================================
  // 2. BOOK-FLIP MENU WITH CSS PAGE CURL + MOBILE SWIPE
  // =========================================================
  function vegBadgeHtml(isVeg) {
    return `<span class="veg-indicator ${isVeg ? "" : "non-veg"}" title="${isVeg ? "Vegetarian" : "Non-Vegetarian"}" aria-label="${isVeg ? "Vegetarian" : "Non-Vegetarian"}"></span>`;
  }

  function renderCategoryTabs() {
    const tabsEl = document.getElementById("category-tabs");
    tabsEl.innerHTML = state.categories
      .map(
        (cat, idx) => `
        <button
          type="button"
          class="cat-tab ${idx === state.activeCatIndex ? "active" : ""}"
          data-index="${idx}"
          role="tab"
          aria-selected="${idx === state.activeCatIndex ? "true" : "false"}"
        >
          ${escapeHtml(cat.name)} (${cat.items.length})
        </button>
      `
      )
      .join("");

    tabsEl.querySelectorAll(".cat-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextIdx = parseInt(btn.dataset.index, 10);
        if (nextIdx !== state.activeCatIndex) {
          flipToCategory(nextIdx);
        }
      });
    });
  }

  function renderBookSpread(cat) {
    const featured = cat.items[0];
    const leftEl = document.getElementById("left-page-content");
    const rightEl = document.getElementById("right-page-content");

    leftEl.innerHTML = `
      <span class="chapter-badge">Chapter 0${Number(cat.sort_order)}</span>
      <h3 class="chapter-title">${escapeHtml(cat.name)}</h3>
      <div class="chapter-subtitle">${escapeHtml(cat.subtitle)}</div>
      <p class="chapter-desc">${escapeHtml(cat.description)}</p>
      ${
        featured
          ? `
        <div class="featured-dish-box">
          <div class="featured-label">Chef's Highlight</div>
          <h4>${vegBadgeHtml(featured.is_veg)}${escapeHtml(featured.name)}</h4>
          <p>${escapeHtml(featured.description)}</p>
          <div class="featured-footer">
            <strong>${formatMoney(featured.price)}</strong>
            <button type="button" class="btn btn-primary btn-sm add-dish-btn" data-id="${Number(featured.id)}">
              ${state.hasDiningSession ? "+ Add to Table" : "Order at Table"}
            </button>
          </div>
        </div>
      `
          : "<p class='chapter-desc'>No dishes currently available in this chapter.</p>"
      }
    `;

    rightEl.innerHTML = cat.items.length
      ? `
      <div class="dish-list">
        ${cat.items
          .map(
            (item) => `
          <div class="dish-row">
            <img src="${escapeHtml(item.image_url)}" alt="${escapeHtml(item.name)}" class="dish-thumb" loading="lazy" />
            <div class="dish-info">
              <h4>${vegBadgeHtml(item.is_veg)}${escapeHtml(item.name)}</h4>
              <p>${escapeHtml(item.description)}</p>
              <div class="dish-meta">
                ${item.dietary_tag ? `<span class="dish-tag">${escapeHtml(item.dietary_tag)}</span>` : ""}
                ${item.allergens ? `<span class="allergen-tag">Allergens: ${escapeHtml(item.allergens)}</span>` : ""}
              </div>
            </div>
            <div class="dish-actions">
              <span class="dish-price">${formatMoney(item.price)}</span>
              <button type="button" class="btn btn-primary btn-sm add-dish-btn" data-id="${Number(item.id)}">
                + Add
              </button>
            </div>
          </div>
        `
          )
          .join("")}
      </div>
    `
      : "<p class='chapter-desc'>Items in this chapter are currently unavailable.</p>";

    document.querySelectorAll(".add-dish-btn").forEach((btn) => {
      btn.addEventListener("click", () => addToCart(parseInt(btn.dataset.id, 10), btn));
    });
  }

  function applyMenuTheme(cat) {
    const menuSec = document.getElementById("menu");
    menuSec.classList.remove("theme-starters", "theme-wood-fired", "theme-bakery", "theme-desserts");
    if (cat.theme_class) menuSec.classList.add(cat.theme_class);
  }

  function flipToCategory(nextIdx) {
    if (state.isFlipping || !state.categories.length) return;
    const total = state.categories.length;
    const normalized = ((nextIdx % total) + total) % total;
    const direction = normalized > state.activeCatIndex ? "next" : "prev";

    const currentCat = state.categories[state.activeCatIndex];
    const nextCat = state.categories[normalized];

    const leaf = document.getElementById("flip-leaf");
    const wrapper = document.getElementById("book-wrapper");
    document.getElementById("flip-front-preview").innerHTML = `
      <span class="chapter-badge">${escapeHtml(currentCat.name)}</span>
      <h3 class="chapter-title">${escapeHtml(currentCat.name)}</h3>
    `;
    document.getElementById("flip-back-preview").innerHTML = `
      <span class="chapter-badge">${escapeHtml(nextCat.name)}</span>
      <h3 class="chapter-title">${escapeHtml(nextCat.name)}</h3>
    `;

    state.isFlipping = true;
    leaf.classList.remove("flipping-next", "flipping-prev");
    wrapper.classList.remove("mobile-flip-next", "mobile-flip-prev");
    void leaf.offsetWidth;
    leaf.classList.add(direction === "next" ? "flipping-next" : "flipping-prev");
    wrapper.classList.add(direction === "next" ? "mobile-flip-next" : "mobile-flip-prev");

    state.activeCatIndex = normalized;
    applyMenuTheme(nextCat);
    renderCategoryTabs();

    setTimeout(() => {
      renderBookSpread(nextCat);
    }, 280);

    setTimeout(() => {
      leaf.classList.remove("flipping-next", "flipping-prev");
      wrapper.classList.remove("mobile-flip-next", "mobile-flip-prev");
      state.isFlipping = false;
    }, 780);
  }

  function bindMobileBookSwipe() {
    const wrapper = document.getElementById("book-wrapper");
    if (!wrapper) return;
    let startX = 0;
    wrapper.addEventListener("touchstart", (e) => {
      startX = e.changedTouches[0].clientX;
    }, { passive: true });
    wrapper.addEventListener("touchend", (e) => {
      const dx = e.changedTouches[0].clientX - startX;
      if (Math.abs(dx) > 48) {
        flipToCategory(dx < 0 ? state.activeCatIndex + 1 : state.activeCatIndex - 1);
      }
    }, { passive: true });
  }

  // =========================================================
  // 3. DYNAMIC COLLISION-FREE OAK TABLE PLATES & PAPER CHECK
  // =========================================================
  function computeTableSlot(idx, total) {
    if (total <= 1) return { x: 50, y: 50 };
    const cols = total <= 4 ? 2 : 3;
    const rows = Math.ceil(total / cols);
    const col = idx % cols;
    const row = Math.floor(idx / cols);
    const xMin = cols === 2 ? 36 : 28;
    const xMax = cols === 2 ? 64 : 72;
    const yMin = rows === 1 ? 50 : 38;
    const yMax = rows === 1 ? 50 : 68;
    const x = cols === 1 ? 50 : xMin + (col / (cols - 1)) * (xMax - xMin);
    const y = rows === 1 ? 50 : yMin + (row / (rows - 1)) * (yMax - yMin);
    return { x, y };
  }

  function bindTable3DTilt() {
    const stage = document.getElementById("table-3d-stage");
    const plane = document.getElementById("table-perspective-plane");
    if (!stage || !plane) return;

    let dragging = false;
    let startX = 0;
    let startY = 0;
    let rotX = 0;
    let rotY = 0;

    stage.addEventListener("pointerdown", (e) => {
      if (e.target.closest(".stepper-btn") || e.target.closest(".note-btn")) return;
      dragging = true;
      startX = e.clientX;
      startY = e.clientY;
    });

    window.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const dx = e.clientX - startX;
      const dy = e.clientY - startY;
      startX = e.clientX;
      startY = e.clientY;
      rotY = Math.max(-10, Math.min(10, rotY + dx * 0.08));
      rotX = Math.max(-8, Math.min(8, rotX - dy * 0.08));
      plane.style.transform = `rotateX(${rotX}deg) rotateY(${rotY}deg)`;
    });

    window.addEventListener("pointerup", () => {
      dragging = false;
    });
  }

  function renderOakTablePlates(items) {
    const layer = document.getElementById("table-plates-layer");
    if (!layer) return;

    if (!items.length) {
      layer.innerHTML = "";
      return;
    }

    const sizeClass = items.length >= 7 ? "dense" : items.length >= 5 ? "compact" : "";

    layer.innerHTML = items
      .map((item, idx) => {
        const slot = computeTableSlot(idx, items.length);
        return `
          <div
            class="table-plate-item ${sizeClass}"
            data-cart-item-id="${Number(item.cart_item_id)}"
            style="left: ${slot.x}%; top: ${slot.y}%;"
          >
            <div class="table-dish-pill">
              <button type="button" class="stepper-btn" data-action="dec" aria-label="Decrease quantity">&minus;</button>
              <span>${Number(item.quantity)}&times; ${escapeHtml(item.name)}</span>
              <button type="button" class="stepper-btn" data-action="inc" aria-label="Increase quantity">+</button>
              <button type="button" class="note-btn" data-action="note" title="Add kitchen note" aria-label="Add kitchen note">&#9998;</button>
            </div>
            <img src="${escapeHtml(item.image_url)}" alt="${escapeHtml(item.name)}" class="table-plate-img" />
          </div>
        `;
      })
      .join("");
  }

  async function loadAppConfig() {
    try {
      const res = await fetchWithTimeout("/api/config");
      if (!res.ok) return;
      const cfg = await res.json();
      state.brandName = cfg.brand_name || state.brandName;
      state.currencySymbol = cfg.currency_symbol || "₹";
      state.taxLabel = cfg.tax_label || "Tax";
      state.whatsappConfigured = Boolean(cfg.whatsapp_configured);
      state.whatsappNumber = cfg.whatsapp_number || "";

      const hoursPill = document.getElementById("hero-hours-pill");
      if (hoursPill && cfg.opening_hours) hoursPill.textContent = cfg.opening_hours;

      const payPill = document.getElementById("hero-payment-pill");
      if (payPill) payPill.textContent = "Pay at Table";

      const taxLabelEl = document.getElementById("check-tax-label");
      if (taxLabelEl) taxLabelEl.textContent = state.taxLabel;

      const payNote = document.getElementById("check-payment-note");
      if (payNote) {
        payNote.textContent = "Payment is settled at the table with your server.";
      }

      const addrEl = document.getElementById("contact-address");
      if (addrEl && cfg.address) addrEl.textContent = cfg.address;

      const hrsEl = document.getElementById("contact-hours");
      if (hrsEl && cfg.opening_hours) hrsEl.textContent = cfg.opening_hours;

      const tzEl = document.getElementById("contact-timezone");
      if (tzEl && cfg.timezone) tzEl.textContent = `Timezone: ${cfg.timezone}`;

      const phoneEl = document.getElementById("contact-phone");
      if (phoneEl && cfg.phone_display) phoneEl.textContent = cfg.phone_display;

      const timeInput = document.getElementById("reserve-time-input");
      if (timeInput) {
        if (cfg.open_time) timeInput.min = cfg.open_time;
        if (cfg.close_time) timeInput.max = cfg.close_time;
      }

      const fab = document.getElementById("whatsapp-fab");
      const contactWa = document.getElementById("contact-whatsapp-link");
      if (cfg.whatsapp_configured && cfg.whatsapp_url) {
        if (fab) {
          fab.href = cfg.whatsapp_url;
          fab.classList.remove("hidden");
        }
        if (contactWa) {
          contactWa.href = cfg.whatsapp_url;
          contactWa.classList.remove("hidden");
        }
      } else {
        if (fab) fab.classList.add("hidden");
        if (contactWa) contactWa.classList.add("hidden");
      }

      const dateInput = document.getElementById("reserve-date-input");
      if (dateInput) {
        const today = new Date().toISOString().split("T")[0];
        dateInput.min = today;
      }
    } catch (err) {
      console.warn("Config fetch failed (using server-rendered values):", err);
    }
  }

  async function loadTables() {
    try {
      const res = await fetchWithTimeout("/api/tables");
      if (!res.ok) return;
      const data = await res.json();
      state.tables = data.tables || [];
      const qrSelect = document.getElementById("qr-table-select");
      if (qrSelect && state.tables.length) {
        qrSelect.innerHTML = state.tables
          .map(
            (t) =>
              `<option value="${escapeHtml((t.table_slug || t.slug))}">${escapeHtml(t.label)} (${Number(t.capacity)} seats &bull; ${escapeHtml(t.seating_area)})</option>`
          )
          .join("");
        if (state.tableSlug && state.tables.some((t) => (t.table_slug || t.slug) === state.tableSlug)) {
          qrSelect.value = state.tableSlug;
        }
      }
    } catch (_) {}
  }

  async function loadMenu() {
    try {
      const res = await fetchWithTimeout("/api/menu");
      if (!res.ok) throw new Error("Failed to load menu");
      const data = await res.json();
      if (data.currency_symbol) state.currencySymbol = data.currency_symbol;
      state.categories = data.categories || [];
      const totalDishes = state.categories.reduce((acc, c) => acc + (c.items ? c.items.length : 0), 0);
      const countEl = document.getElementById("about-dish-count");
      if (countEl && totalDishes) countEl.textContent = String(totalDishes);

      if (state.categories.length) {
        applyMenuTheme(state.categories[0]);
        renderCategoryTabs();
        renderBookSpread(state.categories[0]);
      }
    } catch (err) {
      console.error(err);
      const rightEl = document.getElementById("right-page-content");
      if (rightEl) {
        rightEl.innerHTML = `<p class="chapter-desc">Unable to load the menu right now.</p><button type="button" class="btn btn-primary btn-sm" id="btn-retry-menu">Retry Loading Menu</button>`;
        const retryBtn = document.getElementById("btn-retry-menu");
        if (retryBtn) retryBtn.addEventListener("click", loadMenu);
      }
      showToast("Could not load menu. Please retry.");
    }
  }

  function handleInvalidSession(detail) {
    state.sessionInvalid = true;
    state.hasDiningSession = false;
    state.cart = { items: [], subtotal: 0, tax: 0, item_count: 0, check_number: null };
    updateSessionUI();
    renderCart();
    showToast(detail || "Table QR session is invalid or expired. Please scan a fresh table QR.");
  }

  async function loadCart() {
    if (!state.hasDiningSession) {
      updateSessionUI();
      renderCart();
      return;
    }
    try {
      const res = await fetchWithTimeout(`/api/cart?session_id=${encodeURIComponent(state.sessionId)}`, {
        headers: apiHeaders(),
      });
      if (res.status === 403 || res.status === 404 || res.status === 410) {
        const d = await res.json().catch(() => ({}));
        handleInvalidSession(d.detail);
        return;
      }
      if (!res.ok) throw new Error("Failed to load cart");
      const data = await res.json();
      state.cart = data;
      if (data.table_label) state.tableLabel = data.table_label;
      if (data.currency_symbol) state.currencySymbol = data.currency_symbol;
      state.sessionInvalid = false;
      updateSessionUI();
      renderCart();
    } catch (err) {
      console.error(err);
      showToast("Could not load your table cart. Please refresh.");
    }
  }

  function enqueueCartOp(fn) {
    cartMutationChain = cartMutationChain.then(fn, fn);
    return cartMutationChain;
  }

  function addToCart(menuItemId, triggerBtn) {
    if (!state.hasDiningSession || state.sessionInvalid) {
      showToast("Select your table QR first to start dine-in ordering");
      const qrModal = document.getElementById("qr-modal");
      const qrSelect = document.getElementById("qr-table-select");
      openModal(qrModal, triggerBtn);
      if (qrSelect) renderQRCode(qrSelect.value);
      return;
    }
    enqueueCartOp(async () => {
      try {
        const res = await fetchWithTimeout("/api/cart", {
          method: "POST",
          headers: apiHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ session_id: state.sessionId, menu_item_id: menuItemId, quantity: 1 }),
        });
        const d = await res.json().catch(() => ({}));
        if (res.status === 403 || res.status === 404 || res.status === 410) {
          handleInvalidSession(d.detail);
          return;
        }
        if (res.status === 409) {
          showToast(d.detail || "This dish is currently unavailable");
          return;
        }
        if (!res.ok) throw new Error(d.detail || "Failed to add item");
        state.cart = d;
        if (d.table_label) state.tableLabel = d.table_label;
        clearCheckoutIdempotencyKey();
        renderCart();
        showToast(`Plated onto ${state.tableLabel}`);
      } catch (err) {
        console.error(err);
        showToast(err.message || "Error adding dish to table");
      }
    });
  }

  function updateCartQty(cartItemId, newQty) {
    if (!state.hasDiningSession || state.sessionInvalid) return;
    enqueueCartOp(async () => {
      try {
        const res = await fetchWithTimeout(`/api/cart/${cartItemId}`, {
          method: "PATCH",
          headers: apiHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ quantity: Math.max(0, newQty) }),
        });
        const d = await res.json().catch(() => ({}));
        if (res.status === 403 || res.status === 410) {
          handleInvalidSession(d.detail);
          return;
        }
        if (!res.ok) throw new Error(d.detail || "Could not update dish quantity");
        state.cart = d;
        clearCheckoutIdempotencyKey();
        renderCart();
      } catch (err) {
        console.error(err);
        showToast(err.message || "Failed to update quantity");
      }
    });
  }

  function clearTable() {
    if (!state.hasDiningSession || state.sessionInvalid || !state.cart.items.length) return;
    if (!window.confirm("Remove all dishes from your table cart?")) return;
    enqueueCartOp(async () => {
      try {
        const res = await fetchWithTimeout(`/api/cart?session_id=${encodeURIComponent(state.sessionId)}`, {
          method: "DELETE",
          headers: apiHeaders(),
        });
        const d = await res.json().catch(() => ({}));
        if (res.status === 403 || res.status === 410) {
          handleInvalidSession(d.detail);
          return;
        }
        if (!res.ok) throw new Error(d.detail || "Could not clear table");
        state.cart = d;
        clearCheckoutIdempotencyKey();
        renderCart();
        showToast("Table cleared");
      } catch (err) {
        console.error(err);
        showToast(err.message || "Failed to clear table");
      }
    });
  }

  function renderCart() {
    const { items, subtotal, tax, item_count, check_number } = state.cart;
    document.getElementById("nav-cart-count").textContent = item_count || 0;
    const checkNumEl = document.getElementById("check-number");
    if (checkNumEl) checkNumEl.textContent = check_number ? String(check_number) : "—";

    const emptyEl = document.getElementById("table-empty-state");
    emptyEl.classList.toggle("hidden", items.length > 0);

    renderOakTablePlates(items);
    renderPairingSuggestion(items);

    const checkItemsEl = document.getElementById("check-items");
    if (!items.length) {
      checkItemsEl.innerHTML = `<div class="check-item-qty">${
        state.hasDiningSession ? "No dishes on the table yet." : "Scan a table QR code to start an order."
      }</div>`;
    } else {
      checkItemsEl.innerHTML = items
        .map(
          (item) => `
        <div class="check-item-row">
          <div>
            <div class="check-item-name">${Number(item.quantity)}&times; ${escapeHtml(item.name)}</div>
            <div class="check-item-qty">${formatMoney(item.price)} each${item.is_available === 0 ? " (Unavailable — remove before checkout)" : ""}</div>
            ${item.notes ? `<div class="dish-note-text">Note: ${escapeHtml(item.notes)}</div>` : ""}
            <div class="check-qty-controls">
              <button type="button" class="check-qty-btn" data-check-dec="${Number(item.cart_item_id)}" aria-label="Decrease ${escapeHtml(item.name)}">&minus;</button>
              <button type="button" class="check-qty-btn" data-check-inc="${Number(item.cart_item_id)}" aria-label="Increase ${escapeHtml(item.name)}">+</button>
              <button type="button" class="check-qty-btn remove" data-check-rem="${Number(item.cart_item_id)}" aria-label="Remove ${escapeHtml(item.name)}">Remove</button>
            </div>
          </div>
          <strong>${formatMoney(item.line_total != null ? item.line_total : item.price * item.quantity)}</strong>
        </div>
      `
        )
        .join("");
      checkItemsEl.querySelectorAll("[data-check-dec]").forEach((b) => {
        b.addEventListener("click", () => {
          const it = state.cart.items.find((x) => x.cart_item_id === Number(b.dataset.checkDec));
          if (it) updateCartQty(it.cart_item_id, it.quantity - 1);
        });
      });
      checkItemsEl.querySelectorAll("[data-check-inc]").forEach((b) => {
        b.addEventListener("click", () => {
          const it = state.cart.items.find((x) => x.cart_item_id === Number(b.dataset.checkInc));
          if (it) updateCartQty(it.cart_item_id, it.quantity + 1);
        });
      });
      checkItemsEl.querySelectorAll("[data-check-rem]").forEach((b) => {
        b.addEventListener("click", () => updateCartQty(Number(b.dataset.checkRem), 0));
      });
    }

    const subtotalMinor = Math.round(Number(subtotal || 0) * 100);
    const taxMinor = Math.round(Number(tax || 0) * 100);
    const tipMinor = Math.round((subtotalMinor * state.tipPercent) / 100);
    const total = (subtotalMinor + taxMinor + tipMinor) / 100;

    document.getElementById("check-subtotal").textContent = formatMoney(subtotal);
    document.getElementById("check-tax").textContent = formatMoney(tax);
    document.getElementById("check-total").textContent = formatMoney(total);
    const placeBtn = document.getElementById("btn-place-order");
    if (placeBtn) placeBtn.disabled = !state.hasDiningSession || state.sessionInvalid || items.length === 0;
  }

  function bindTableFloatingSteppers() {
    const layer = document.getElementById("table-plates-layer");
    if (!layer) return;
    layer.addEventListener("click", (e) => {
      const noteBtn = e.target.closest(".note-btn");
      if (noteBtn) {
        const plate = noteBtn.closest(".table-plate-item");
        const id = parseInt(plate.dataset.cartItemId, 10);
        const current = state.cart.items.find((i) => i.cart_item_id === id);
        if (!current) return;
        const note = window.prompt(`Kitchen note for ${current.name}:`, current.notes || "");
        if (note !== null) {
          enqueueCartOp(async () => {
            try {
              const res = await fetchWithTimeout(`/api/cart/${id}`, {
                method: "PATCH",
                headers: apiHeaders({ "Content-Type": "application/json" }),
                body: JSON.stringify({ quantity: current.quantity, notes: note.trim().slice(0, 200) }),
              });
              const d = await res.json().catch(() => ({}));
              if (!res.ok) throw new Error(d.detail || "Could not save kitchen note");
              state.cart = d;
              renderCart();
              showToast("Kitchen note saved");
            } catch (err) {
              showToast(err.message || "Failed to save kitchen note");
            }
          });
        }
        return;
      }

      const btn = e.target.closest(".stepper-btn");
      if (!btn) return;
      const plate = btn.closest(".table-plate-item");
      const id = parseInt(plate.dataset.cartItemId, 10);
      const current = state.cart.items.find((i) => i.cart_item_id === id);
      if (!current) return;
      const nextQty = btn.dataset.action === "inc" ? current.quantity + 1 : current.quantity - 1;
      updateCartQty(id, nextQty);
    });
  }

  async function refreshActiveOrderStatus() {
    if (!state.activeOrderNumber || !state.hasDiningSession) return;
    try {
      const res = await fetchWithTimeout(
        `/api/orders/${encodeURIComponent(state.activeOrderNumber)}/status?session_id=${encodeURIComponent(state.sessionId)}`,
        { headers: apiHeaders() }
      );
      if (!res.ok) return;
      const info = await res.json();
      const statusEl = document.getElementById("check-status");
      if (!statusEl) return;
      const labels = {
        PENDING: "Order received",
        CONFIRMED: "Order confirmed & sent to Kitchen",
        PREPARING: "Kitchen is preparing your dishes",
        READY: "Your order is ready!",
        COMPLETED: "Order completed — thank you for dining!",
        CANCELLED: "Order was cancelled",
      };
      statusEl.textContent = `${info.order_number}: ${labels[info.status] || info.status} (${info.payment_status})`;
      statusEl.classList.remove("hidden");
      document.getElementById("btn-print-check").classList.remove("hidden");
      if (info.status === "COMPLETED" || info.status === "CANCELLED") {
        if (state.pollTimer) {
          clearInterval(state.pollTimer);
          state.pollTimer = null;
        }
      }
    } catch (_) {}
  }

  function startGuestOrderPolling(orderNumber) {
    saveActiveOrderNumber(orderNumber);
    if (state.pollTimer) clearInterval(state.pollTimer);
    refreshActiveOrderStatus();
    state.pollTimer = setInterval(refreshActiveOrderStatus, 15000);
  }

  async function openPersistedReceipt(orderNumber, triggerEl) {
    if (!orderNumber) return;
    const bodyEl = document.getElementById("receipt-body");
    const modalEl = document.getElementById("receipt-modal");
    bodyEl.innerHTML = "<p>Loading official persisted receipt...</p>";
    openModal(modalEl, triggerEl);
    try {
      const res = await fetchWithTimeout(
        `/api/orders/${encodeURIComponent(orderNumber)}?session_id=${encodeURIComponent(state.sessionId)}`,
        { headers: apiHeaders() }
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.receipt) {
        bodyEl.innerHTML = `<p>${escapeHtml(data.detail || "Could not load receipt.")}</p>`;
        return;
      }
      const r = data.receipt;
      const sym = r.currency_symbol || state.currencySymbol;
      bodyEl.innerHTML = `
        <div class="receipt-sheet">
          <div class="receipt-head">
            <strong>${escapeHtml(r.brand_name || state.brandName)}</strong>
            <div>Order <strong>${escapeHtml(r.order_number)}</strong> &bull; ${escapeHtml(r.table_number)}</div>
            <div class="muted-small">Status: ${escapeHtml(r.status)} &bull; Payment: ${escapeHtml(r.payment_status)}</div>
            <div class="muted-small">Recorded: ${escapeHtml(r.created_at || "")}</div>
          </div>
          <div class="check-divider"></div>
          ${(r.items || [])
            .map(
              (i) => `
            <div class="check-row">
              <span>${Number(i.quantity)}&times; ${escapeHtml(i.item_name)}</span>
              <span>${escapeHtml(sym)}${Number(i.line_total || i.unit_price * i.quantity).toFixed(2)}</span>
            </div>
          `
            )
            .join("")}
          <div class="check-divider"></div>
          <div class="check-row"><span>Subtotal</span><span>${escapeHtml(sym)}${Number(r.subtotal || 0).toFixed(2)}</span></div>
          <div class="check-row"><span>${escapeHtml(r.tax_label || state.taxLabel)}</span><span>${escapeHtml(sym)}${Number(r.tax || 0).toFixed(2)}</span></div>
          <div class="check-row"><span>Gratuity</span><span>${escapeHtml(sym)}${Number(r.tip_amount != null ? r.tip_amount : (r.tip || 0)).toFixed(2)}</span></div>
          <div class="check-row"><strong>TOTAL</strong><strong>${escapeHtml(sym)}${Number(r.total || 0).toFixed(2)}</strong></div>
          <p class="muted-small" style="margin-top:10px;">
            ${r.payment_status === "PAID" ? "Payment settled — thank you!" : "Payment is settled at the table with your server."}
          </p>
        </div>
      `;
    } catch (_) {
      bodyEl.innerHTML = "<p>Network error while loading persisted receipt.</p>";
    }
  }

  function bindCheckControls() {
    document.querySelectorAll(".tip-pill").forEach((pill) => {
      pill.addEventListener("click", () => {
        document.querySelectorAll(".tip-pill").forEach((p) => p.classList.remove("active"));
        pill.classList.add("active");
        const val = pill.dataset.tip;
        const customRow = document.getElementById("custom-tip-row");
        if (val === "custom") {
          customRow.classList.remove("hidden");
          state.tipPercent = Math.max(0, Math.min(50, parseFloat(document.getElementById("custom-tip-input").value || "0")));
        } else {
          customRow.classList.add("hidden");
          state.tipPercent = parseFloat(val);
        }
        renderCart();
      });
    });

    document.getElementById("custom-tip-input").addEventListener("input", (e) => {
      state.tipPercent = Math.max(0, Math.min(50, parseFloat(e.target.value || "0")));
      renderCart();
    });

    document.getElementById("btn-clear-table").addEventListener("click", clearTable);

    const placeBtn = document.getElementById("btn-place-order");
    placeBtn.addEventListener("click", async () => {
      if (!state.hasDiningSession || state.sessionInvalid) {
        showToast("Please scan your table QR code first");
        return;
      }
      if (!state.cart.items.length) {
        showToast("Add at least one dish to your table first");
        return;
      }
      placeBtn.disabled = true;
      placeBtn.textContent = "Placing Order...";
      const idempotencyKey = getOrCreateCheckoutIdempotencyKey();
      try {
        const res = await fetchWithTimeout("/api/orders", {
          method: "POST",
          headers: apiHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({
            session_id: state.sessionId,
            table_number: state.tableLabel,
            tip_percent: state.tipPercent,
            idempotency_key: idempotencyKey,
          }),
        });
        const data = await res.json().catch(() => ({}));
        if (res.ok && data.order) {
          clearCheckoutIdempotencyKey();
          state.cart = data.cart;
          renderCart();
          const statusEl = document.getElementById("check-status");
          statusEl.textContent = `Order ${data.order.order_number} confirmed! Total: ${formatMoney(data.order.total)} (${data.order.payment_status})`;
          statusEl.classList.remove("hidden");
          document.getElementById("btn-print-check").classList.remove("hidden");
          const waOrderBtn = document.getElementById("btn-whatsapp-order");
          if (waOrderBtn && state.whatsappConfigured && state.whatsappNumber) {
            const itemLines = (data.order.items || [])
              .map((i) => `${i.quantity}x ${i.item_name}`)
              .join(", ");
            const msg = encodeURIComponent(
              `Hello ${state.brandName}! Order ${data.order.order_number} (${data.order.table_number}): ${itemLines}. Total: ${formatMoney(data.order.total)}`
            );
            waOrderBtn.href = `https://wa.me/${state.whatsappNumber}?text=${msg}`;
            waOrderBtn.classList.remove("hidden");
          }
          startGuestOrderPolling(data.order.order_number);
          showToast(`Order ${data.order.order_number} sent to live Kitchen`);
        } else if (res.status === 403 || res.status === 410) {
          handleInvalidSession(data.detail);
        } else {
          showToast(data.detail || "Could not place order");
        }
      } catch (err) {
        // Keep idempotencyKey intact in sessionStorage so retry is deduplicated!
        showToast("Network error while placing order — retrying will not double-charge");
      } finally {
        placeBtn.disabled = !state.hasDiningSession || !state.cart.items.length;
        placeBtn.textContent = "Place Order →";
      }
    });
  }

  // =========================================================
  // 4. SIGNED QR E-MENU & MODALS
  // =========================================================
  async function renderQRCode(tableSlug) {
    const container = document.getElementById("qr-code-container");
    const preview = document.getElementById("qr-url-preview");
    const svgBtn = document.getElementById("btn-download-qr-svg");
    if (!container || !preview) return;

    preview.textContent = "Generating signed session link...";
    try {
      const res = await fetchWithTimeout(`/api/qr-info/${encodeURIComponent(tableSlug)}`);
      const info = await res.json().catch(() => ({}));
      if (!res.ok) {
        preview.textContent = info.detail || "Table unavailable.";
        container.innerHTML = "";
        return;
      }
      const qrUrl = info.signed_url;
      preview.textContent = qrUrl;
      container.innerHTML = "";
      container.dataset.signedUrl = qrUrl;

      if (svgBtn) {
        svgBtn.href = `/api/qr/${encodeURIComponent(tableSlug)}`;
      }

      if (typeof QRCode !== "undefined") {
        new QRCode(container, {
          text: qrUrl,
          width: 180,
          height: 180,
          colorDark: "#241812",
          colorLight: "#ffffff",
        });
      } else {
        container.innerHTML = `<p style="font-size:12px;">Signed QR link: ${escapeHtml(qrUrl)}</p>`;
      }
    } catch (_) {
      preview.textContent = "Could not fetch QR link. Please try again.";
    }
  }

  function bindModals() {
    const reserveModal = document.getElementById("reserve-modal");
    const ordersModal = document.getElementById("orders-modal");
    const qrModal = document.getElementById("qr-modal");
    const receiptModal = document.getElementById("receipt-modal");

    const openReserve = (e) => openModal(reserveModal, e && e.currentTarget);
    document.getElementById("btn-open-reserve").addEventListener("click", openReserve);
    document.getElementById("btn-hero-reserve").addEventListener("click", openReserve);
    const secReserve = document.getElementById("btn-section-reserve");
    if (secReserve) secReserve.addEventListener("click", openReserve);
    document.getElementById("btn-close-reserve").addEventListener("click", () => closeModal(reserveModal));

    const qrSelect = document.getElementById("qr-table-select");
    const openQr = (e) => {
      openModal(qrModal, e && e.currentTarget);
      renderQRCode(qrSelect.value);
    };
    document.getElementById("btn-open-qr").addEventListener("click", openQr);
    const bannerQrBtn = document.getElementById("btn-banner-open-qr");
    if (bannerQrBtn) bannerQrBtn.addEventListener("click", openQr);
    document.getElementById("btn-close-qr").addEventListener("click", () => closeModal(qrModal));
    qrSelect.addEventListener("change", () => renderQRCode(qrSelect.value));

    document.getElementById("btn-copy-qr-url").addEventListener("click", async () => {
      const url = document.getElementById("qr-url-preview").textContent;
      if (navigator.clipboard && url) {
        await navigator.clipboard.writeText(url);
        showToast("Signed E-Menu QR link copied!");
      }
    });

    document.getElementById("btn-switch-table").addEventListener("click", () => {
      const url = document.getElementById("qr-code-container").dataset.signedUrl;
      if (url) window.location.href = url;
    });

    document.getElementById("btn-close-receipt").addEventListener("click", () => closeModal(receiptModal));
    document.getElementById("btn-dismiss-receipt").addEventListener("click", () => closeModal(receiptModal));
    document.getElementById("btn-print-persisted-receipt").addEventListener("click", () => window.print());

    document.getElementById("reserve-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const submitBtn = document.getElementById("btn-submit-reserve");
      const fb = document.getElementById("reserve-feedback");
      submitBtn.disabled = true;
      submitBtn.textContent = "Checking Availability...";
      fb.classList.add("hidden");

      const formData = new FormData(e.target);
      const payload = Object.fromEntries(formData.entries());
      payload.party_size = parseInt(payload.party_size, 10);

      try {
        const res = await fetchWithTimeout("/api/reservations", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        const data = await res.json().catch(() => ({}));
        if (res.ok && data.reservation) {
          const waHtml = data.whatsapp_url
            ? `<br/><a class="wa-inline-link" href="${escapeHtml(data.whatsapp_url)}" target="_blank" rel="noopener noreferrer">Send Confirmation on WhatsApp &rarr;</a>`
            : "";
          fb.innerHTML = `Confirmed! Code <strong>${escapeHtml(data.reservation.confirmation_code)}</strong> for ${escapeHtml(data.reservation.guest_name)} (${escapeHtml(data.reservation.guest_phone)}).${waHtml}`;
          fb.classList.remove("hidden");
          e.target.reset();
        } else {
          const errMsg = Array.isArray(data.detail)
            ? data.detail.map((d) => d.msg).join(", ")
            : data.detail || "Could not complete reservation.";
          fb.textContent = errMsg;
          fb.classList.remove("hidden");
        }
      } catch (_) {
        fb.textContent = "Network error. Please try again.";
        fb.classList.remove("hidden");
      } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = "Confirm Reservation";
      }
    });

    const cancelForm = document.getElementById("cancel-reserve-form");
    if (cancelForm) {
      cancelForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const code = document.getElementById("cancel-code-input").value.trim().toUpperCase();
        const phone = document.getElementById("cancel-phone-input").value.trim();
        const fb = document.getElementById("cancel-feedback");
        if (!code || !phone) return;
        try {
          const res = await fetchWithTimeout(`/api/reservations/${encodeURIComponent(code)}/cancel`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ guest_phone: phone }),
          });
          const data = await res.json().catch(() => ({}));
          fb.textContent = res.ok
            ? `Reservation ${data.confirmation_code || code} has been cancelled.`
            : data.detail || "Could not cancel reservation.";
          fb.classList.remove("hidden");
        } catch (_) {
          fb.textContent = "Network error while cancelling reservation.";
          fb.classList.remove("hidden");
        }
      });
    }

    document.getElementById("btn-view-orders").addEventListener("click", async (e) => {
      const listEl = document.getElementById("orders-list");
      if (!state.hasDiningSession || state.sessionInvalid) {
        listEl.innerHTML = "<p>Open your table's QR E-Menu to view orders for your current dining session.</p>";
        openModal(ordersModal, e.currentTarget);
        return;
      }
      listEl.innerHTML = "<p>Loading table orders...</p>";
      openModal(ordersModal, e.currentTarget);
      try {
        const res = await fetchWithTimeout(`/api/orders?session_id=${encodeURIComponent(state.sessionId)}`, {
          headers: apiHeaders(),
        });
        const data = await res.json().catch(() => ({ orders: [] }));
        if (!res.ok) {
          listEl.innerHTML = `<p>${escapeHtml(data.detail || "Could not load orders.")}</p>`;
          return;
        }
        listEl.innerHTML =
          data.orders && data.orders.length
            ? data.orders
                .map(
                  (o) => `
                <div class="order-history-card">
                  <div><strong>${escapeHtml(o.order_number)}</strong> &bull; ${escapeHtml(o.table_number)} &bull; <strong>${formatMoney(o.total)}</strong> &bull; <em>${escapeHtml(o.status)}</em> (${escapeHtml(o.payment_status)})</div>
                  <div>${(o.items || []).map((i) => `${Number(i.quantity)}x ${escapeHtml(i.item_name)}`).join(", ")}</div>
                  <button type="button" class="btn btn-outline btn-sm" style="margin-top:6px;" data-view-receipt="${escapeHtml(o.order_number)}">View Receipt</button>
                </div>
              `
                )
                .join("")
            : "<p>No confirmed orders yet for this dining session.</p>";

        listEl.querySelectorAll("[data-view-receipt]").forEach((btn) => {
          btn.addEventListener("click", () => {
            closeModal(ordersModal);
            openPersistedReceipt(btn.dataset.viewReceipt, btn);
          });
        });
      } catch (_) {
        listEl.innerHTML = "<p>Network error loading order history.</p>";
      }
    });

    document.getElementById("btn-close-orders").addEventListener("click", () => closeModal(ordersModal));
    bindGlobalModalKeyboard();
  }

  function renderPairingSuggestion(items) {
    const bar = document.getElementById("pairing-bar");
    if (!bar) return;
    if (!items.length || !state.categories.length) {
      bar.classList.add("hidden");
      return;
    }
    const allDishes = state.categories.flatMap((c) => c.items);
    const inCartIds = new Set(items.map((i) => i.menu_item_id));
    const pairing = allDishes.find((d) => !inCartIds.has(d.id) && (d.model_type === "espresso_cup" || d.model_type === "chocolate_tart"));
    if (!pairing) {
      bar.classList.add("hidden");
      return;
    }
    bar.innerHTML = `
      <span>Chef's Pairing: <strong>${escapeHtml(pairing.name)}</strong> (${formatMoney(pairing.price)})</span>
      <button type="button" class="btn btn-primary btn-sm" id="btn-add-pairing">+ Pair</button>
    `;
    bar.classList.remove("hidden");
    document.getElementById("btn-add-pairing").addEventListener("click", (e) => addToCart(pairing.id, e.currentTarget));
  }

  function showToast(msg) {
    const t = document.getElementById("toast");
    t.textContent = msg;
    t.classList.remove("hidden");
    clearTimeout(window.__toastTimer);
    window.__toastTimer = setTimeout(() => t.classList.add("hidden"), 3000);
  }

  document.addEventListener("DOMContentLoaded", async () => {
    updateSessionUI();

    if (window.Maison3D && window.Maison3D.Hero3DScene) {
      hero3d = new window.Maison3D.Hero3DScene("hero-3d-canvas");
    }

    bindSunsetControls();
    updateSunsetScroll();
    bindTable3DTilt();
    bindMobileBookSwipe();

    document.getElementById("btn-prev-page").addEventListener("click", () => {
      flipToCategory(state.activeCatIndex - 1);
    });
    document.getElementById("btn-next-page").addEventListener("click", () => {
      flipToCategory(state.activeCatIndex + 1);
    });

    bindTableFloatingSteppers();
    bindCheckControls();
    const printBtn = document.getElementById("btn-print-check");
    if (printBtn) {
      printBtn.addEventListener("click", (e) => {
        if (state.activeOrderNumber) {
          openPersistedReceipt(state.activeOrderNumber, e.currentTarget);
        } else {
          showToast("Place an order first to view its persisted receipt");
        }
      });
    }
    bindModals();

    const menuSection = document.getElementById("menu");
    if (menuSection) {
      menuSection.addEventListener("keydown", (e) => {
        if (e.key === "ArrowRight") flipToCategory(state.activeCatIndex + 1);
        if (e.key === "ArrowLeft") flipToCategory(state.activeCatIndex - 1);
      });
    }

    await Promise.allSettled([
      loadAppConfig(),
      loadTables(),
      loadMenu(),
      loadCart(),
    ]);

    // Restore active order tracking after page refresh
    const savedOrder = loadSavedActiveOrderNumber();
    if (savedOrder && state.hasDiningSession && !state.sessionInvalid) {
      startGuestOrderPolling(savedOrder);
    }
  });
})();
