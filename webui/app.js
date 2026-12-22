"use strict";
/* Pharos — Start: Sprache, Farbschema, Navigation, regelmäßige Abfragen. */
(function () {
  const P = window.P;
  P.data = {
    snap: null, inventory: null, history: null, online: false, everOnline: false,
    topology: null, topoSample: false, nodes: {}, nodesSample: false,
    modHist: {}, modHistApi: null,
  };
  const VIEWS = ["modules", "setup", "diag", "settings"];
  const TITLES = { modules: "nav.modules", setup: "nav.setup", diag: "nav.diag", settings: "nav.settings" };
  let current = null, currentSub = null, booted = false;

  function configured() {
    const inv = P.data.inventory;
    const hasInv = inv && Array.isArray(inv.mppts) && inv.mppts.some(m => (m.strings || []).some(s => (s.modules || []).length));
    return !!hasInv || P.store.get("skipSetup") === "1";
  }
  P.configured = configured;

  /* ---------------- Navigation ---------------- */
  function route() {
    const h = location.hash.replace(/^#\/?/, "");
    let [view, sub] = h.split("/");
    if (view === "system") { location.replace("#settings/-net"); return; }
    if (!VIEWS.includes(view)) {
      view = configured() ? "modules" : "setup";
      history.replaceState(null, "", "#" + view);
    }
    show(view, sub || null);
  }
  function show(view, sub) {
    const changed = current !== view;
    if ($("#sheet").open && changed) $("#sheet").close();
    P.closeTip(false);
    $$(".view").forEach(v => { v.hidden = v.dataset.view !== view; });
    $$(".nav-item").forEach(a => { if (a.dataset.view === view) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
    $('.nav-item[data-view="setup"]').hidden = configured() && view !== "setup";
    current = view;
    currentSub = sub;
    document.title = window.t(TITLES[view]) + " – Pharos";
    if (view === "modules") {
      P.modules.render(true);
      P.modules.renderChart();
      // Direktlink #modules/A4 öffnet das Detail-Blatt dieses Moduls
      let lbl = null;
      try { lbl = sub ? decodeURIComponent(sub) : null; } catch (err) { lbl = null; }
      if (lbl && P.modules.layout().order.includes(lbl)) P.modules.open(lbl);
    }
    if (view === "setup") P.setup.enter(sub);
    if (view === "diag") { loadNodes().then(() => P.emit("nodes")); P.diag.enter(); }
    if (view === "settings") P.settings.enter(sub);
    P.settings.updateSavebar();
    if (changed && booted) {
      window.scrollTo(0, 0);
      $("#main").focus({ preventScroll: true });
    }
  }

  /* ---------------- Verbindung ---------------- */
  function updateConn() {
    const s = P.data.snap;
    const dot = $("#conn-dot"), txt = $("#conn-txt"), pill = $("#conn");
    let label;
    if (!P.data.online) { dot.className = "dot bad"; label = window.t("conn.offline"); }
    else if (s && s.connected) { dot.className = "dot ok live"; label = window.t("conn.ok"); }
    else { dot.className = "dot warn"; label = window.t(s && s.mode === "gateway" ? "conn.no_gateway" : "conn.no_gw"); }
    txt.textContent = label;
    pill.setAttribute("aria-label", window.t("conn.aria", { state: label }));
    pill.title = label;
    $("#demo-band").hidden = !(P.data.online && s && s.mode === "demo");
  }

  /* ---------------- Daten ---------------- */
  async function pollState() {
    try {
      const s = await P.api("/api/state", { timeout: 6000 });
      const fresh = !P.data.snap || s.last_poll !== P.data.snap.last_poll;
      P.data.snap = s;
      P.data.online = true;
      P.data.everOnline = true;
      if (fresh && P.fmt.isNum(s.last_poll)) {
        Object.keys(s.modules || {}).forEach(l => {
          const m = s.modules[l];
          if (!P.fmt.isNum(m.pin)) return;
          if (P.data.modHistApi && P.data.modHist[l] && P.data.modHist[l].length > 2) return;
          const a = P.data.modHist[l] = P.data.modHist[l] || [];
          a.push([s.last_poll, +m.pin]);
          if (a.length > 720) a.splice(0, a.length - 720);
        });
      }
    } catch (err) {
      P.data.online = false;
    }
    updateConn();
    P.emit("state", P.data.snap);
  }
  async function loadInventory() {
    try { P.data.inventory = await P.api("/api/inventory"); } catch (err) { /* bleibt wie es ist */ }
  }
  async function loadHistory() {
    try {
      P.data.history = await P.api("/api/history");
      if (current === "modules") P.modules.renderChart();
    } catch (err) { /* nächster Versuch folgt */ }
  }
  async function loadTopology() {
    try {
      const r = await P.api("/api/mesh/topology", { timeout: 6000 });
      // {"gateway_mac": "...", "parents": {label: parent | "@MAC" | ""}}
      const topo = r && typeof r.parents === "object" ? r.parents : (r && typeof r.topology === "object" ? r.topology : r);
      if (topo && typeof topo === "object") { P.data.topology = topo; P.data.topoSample = false; }
    } catch (err) { /* nächster Versuch folgt */ }
    P.emit("topology");
  }
  async function loadMeshStatus() {
    try {
      P.data.meshStatus = await P.api("/api/mesh/status", { timeout: 6000 });
    } catch (err) {
      if (err.status === 404) P.data.meshStatus = null;
    }
    P.emit("meshstatus");
  }
  async function loadNodes() {
    P.data.nodesLoaded = true;
    try {
      const r = await P.api("/api/mesh/nodes", { timeout: 6000 });
      P.data.nodes = (r && typeof r.nodes === "object" ? r.nodes : r) || {};
      P.data.nodesSample = false;
    } catch (err) { /* nächster Versuch folgt */ }
  }

  /* ---------------- Farbschema ---------------- */
  const THEMES = ["auto", "light", "dark"];
  const THEME_KEYS = { auto: "theme.auto", light: "theme.light", dark: "theme.dark" };
  const THEME_ICON = { auto: "contrast", light: "sun", dark: "moon" };
  function theme() { const v = P.store.get("theme", "auto"); return THEMES.includes(v) ? v : "auto"; }
  function applyTheme(th) {
    if (th === "auto") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", th);
    const b = $("#theme-btn");
    const next = THEMES[(THEMES.indexOf(th) + 1) % THEMES.length];
    b.innerHTML = P.icon(THEME_ICON[th]);
    b.setAttribute("aria-label", window.t("theme.label", { now: window.t(THEME_KEYS[th]), next: window.t(THEME_KEYS[next]) }));
    b.title = window.t(THEME_KEYS[th]);
  }

  /* ---------------- Start ---------------- */
  async function boot() {
    P.hydrateIcons(document);
    await P.i18n.set(P.i18n.initial(), { persist: false });
    applyTheme(theme());
    $("#theme-btn").addEventListener("click", () => {
      const next = THEMES[(THEMES.indexOf(theme()) + 1) % THEMES.length];
      P.store.set("theme", next);
      applyTheme(next);
    });
    $$("[data-lang]").forEach(b => b.addEventListener("click", () => { if (b.dataset.lang !== P.i18n.lang) P.i18n.set(b.dataset.lang); }));

    P.modules.init();
    P.setup.init();
    P.settings.init();
    P.diag.init();

    P.on("state", () => { if (current === "modules") P.modules.render(); });
    P.on("topology", () => { if (current === "modules" && $("#sheet").open) P.modules.render(); });
    P.on("refresh", pollState);
    P.on("refresh-mesh", () => { loadMeshStatus(); pollState(); });
    P.on("meshstatus", () => { if (current === "modules") P.modules.render(); });
    P.on("inventory", async () => {
      await loadInventory();
      $('.nav-item[data-view="setup"]').hidden = configured() && current !== "setup";
      if (current === "modules") P.modules.render(true);
    });
    P.on("lang", () => {
      if (!booted) return;
      P.hydrateIcons(document);
      applyTheme(theme());
      updateConn();
      show(current, currentSub);
    });

    await Promise.all([loadInventory(), pollState()]);
    route();
    booted = true;
    window.addEventListener("hashchange", route);
    loadHistory();
    loadTopology();
    loadMeshStatus();

    setInterval(() => { if (!document.hidden) pollState(); }, 3000);
    setInterval(() => { if (!document.hidden) loadHistory(); }, 30000);
    setInterval(() => { if (!document.hidden) loadTopology(); }, 60000);
    setInterval(() => { if (!document.hidden) loadMeshStatus(); }, 30000);
    setInterval(() => { if (!document.hidden && current === "diag") loadNodes().then(() => P.emit("nodes")); }, 15000);
    setInterval(() => { if (!document.hidden && !P.data.inventory) loadInventory(); }, 15000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) { pollState(); loadHistory(); } });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
