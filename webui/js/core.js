"use strict";
/* Pharos — Grundbausteine: DOM-Helfer, API, Symbole, Hinweise, Dialoge, Info-Blasen. */
(function () {
  const P = window.P = window.P || {};

  window.$ = (s, r) => (r || document).querySelector(s);
  window.$$ = (s, r) => Array.from((r || document).querySelectorAll(s));

  P.esc = function (v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[c]));
  };
  P.clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  /* ---------------- Ereignisse ---------------- */
  const handlers = {};
  P.on = (evt, fn) => { (handlers[evt] = handlers[evt] || []).push(fn); };
  P.emit = (evt, data) => { (handlers[evt] || []).forEach(fn => { try { fn(data); } catch (e) { console.error(e); } }); };

  /* ---------------- Speicher (localStorage, abgesichert) ---------------- */
  P.store = {
    get(k, d) {
      try { const v = localStorage.getItem("pharos." + k); return v == null ? d : v; } catch (e) { return d; }
    },
    set(k, v) {
      try { localStorage.setItem("pharos." + k, String(v)); } catch (e) { /* privat/gesperrt */ }
    },
    del(k) {
      try { localStorage.removeItem("pharos." + k); } catch (e) { /* ignorieren */ }
    },
  };

  /* ---------------- API ---------------- */
  // Direkt aus dem Dateisystem geöffnet -> lokalen Pharos ansprechen.
  P.API = location.protocol === "file:" ? "http://localhost:8788" : "";

  P.api = async function (path, opts) {
    opts = opts || {};
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), opts.timeout || 10000);
    const init = { method: opts.method || "GET", cache: "no-store", signal: ctl.signal };
    if (opts.body !== undefined) {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(opts.body);
    }
    try {
      const r = await fetch(P.API + path, init);
      const txt = await r.text();
      let data = null;
      try { data = txt ? JSON.parse(txt) : null; } catch (e) { data = txt; }
      if (!r.ok) {
        const err = new Error((data && data.error) ? String(data.error) : "HTTP " + r.status);
        err.status = r.status;
        err.data = data;
        throw err;
      }
      return data;
    } catch (e) {
      if (e.name === "AbortError") {
        const err = new Error(window.t("err.timeout"));
        err.status = 0;
        throw err;
      }
      if (e.status === undefined) e.status = 0;
      throw e;
    } finally {
      clearTimeout(timer);
    }
  };
  P.post = (path, body, opts) => P.api(path, Object.assign({ method: "POST", body: body || {} }, opts || {}));
  P.errText = function (e) {
    if (!e) return window.t("err.unknown");
    if (e.status === 0 && !/timeout|Zeit/i.test(e.message)) return window.t("err.offline");
    if (e.status === 404) return window.t("err.not_available");
    return e.message || window.t("err.unknown");
  };

  /* ---------------- Symbole (handgezeichnet, 24er Raster) ---------------- */
  const I = {
    modules: '<rect x="3" y="4" width="8" height="7" rx="1.3"/><rect x="13" y="4" width="8" height="7" rx="1.3"/><rect x="3" y="13" width="8" height="7" rx="1.3"/><rect x="13" y="13" width="8" height="7" rx="1.3"/>',
    panel: '<rect x="4" y="3" width="16" height="18" rx="1.5"/><path d="M4 9h16M4 15h16M9.3 3v18M14.7 3v18"/>',
    pulse: '<path d="M3 12h4l2.5-6 5 12 2.5-6H21"/>',
    plug: '<path d="M9 3v5M15 3v5"/><path d="M6.5 8h11v3.5a5.5 5.5 0 0 1-11 0z"/><path d="M12 17v4"/>',
    sliders: '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
    flag: '<path d="M5 21V4"/><path d="M5 4h11l-2 4 2 4H5"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5.5"/><path d="M12 7.7v.1"/>',
    close: '<path d="M6 6l12 12M18 6 6 18"/>',
    "chev-left": '<path d="M15 5l-7 7 7 7"/>',
    "chev-right": '<path d="M9 5l7 7-7 7"/>',
    "chev-down": '<path d="M5 9l7 7 7-7"/>',
    check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    alert: '<path d="M12 3.8 2.8 19.6h18.4z"/><path d="M12 10v4.6"/><path d="M12 17.3v.1"/>',
    shield: '<path d="M12 3 4.5 6v5.5c0 4.6 3.2 8.2 7.5 9.5 4.3-1.3 7.5-4.9 7.5-9.5V6z"/><path d="M12 8.5v4.5"/><path d="M12 16v.1"/>',
    eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
    "eye-off": '<path d="M2.5 12S6 5.5 12 5.5c2 0 3.7.7 5.1 1.7M21.5 12s-3.5 6.5-9.5 6.5c-2 0-3.7-.7-5.1-1.7"/><path d="M4 4l16 16"/>',
    refresh: '<path d="M20 11a8 8 0 0 0-14.6-4.5L4 8"/><path d="M4 3.5V8h4.5"/><path d="M4 13a8 8 0 0 0 14.6 4.5L20 16"/><path d="M20 20.5V16h-4.5"/>',
    reset: '<path d="M4 4.5v5h5"/><path d="M4.8 9.5A8 8 0 1 1 4 13"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>',
    moon: '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
    contrast: '<circle cx="12" cy="12" r="8.5"/><path d="M12 3.5v17a8.5 8.5 0 0 0 0-17z" fill="currentColor" stroke="none"/>',
    search: '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>',
    antenna: '<path d="M12 11v10M8.5 21h7"/><circle cx="12" cy="9" r="2"/><path d="M8 5.5a5.5 5.5 0 0 0 0 7M16 5.5a5.5 5.5 0 0 1 0 7M5.2 3a9.5 9.5 0 0 0 0 12M18.8 3a9.5 9.5 0 0 1 0 12"/>',
    wifi: '<path d="M2.5 9a14 14 0 0 1 19 0M5.5 12.5a9.5 9.5 0 0 1 13 0M8.6 16a5 5 0 0 1 6.8 0"/><path d="M12 19.3v.1"/>',
    ethernet: '<rect x="4" y="5" width="16" height="11" rx="1.5"/><path d="M8 16v3h8v-3M8 9v2M11 9v2M14 9v2M17 9v2"/>',
    mesh: '<circle cx="6" cy="6" r="2.3"/><circle cx="18" cy="7" r="2.3"/><circle cx="12" cy="18" r="2.3"/><path d="M8.3 6.3l7.4.5M7.1 8.1l3.8 7.8M16.9 9.1l-3.8 6.9"/>',
    inverter: '<rect x="3.5" y="4" width="17" height="16" rx="2"/><path d="M7 13c1.4-2.6 3.1-2.6 4.5 0s3.1 2.6 4.5 0"/><path d="M7 8h3"/>',
    meter: '<rect x="4" y="3" width="16" height="18" rx="2"/><rect x="7" y="6" width="10" height="4.5" rx=".8"/><path d="M8 15.5h.01M12 15.5h.01M16 15.5h.01"/>',
    clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    bolt: '<path d="M13 2.5 5 13.5h6l-1 8 8-11h-6z"/>',
    thermo: '<path d="M10 14.5V5a2 2 0 0 1 4 0v9.5a4 4 0 1 1-4 0z"/><path d="M12 11v5"/>',
    database: '<ellipse cx="12" cy="6" rx="7" ry="2.8"/><path d="M5 6v12c0 1.5 3.1 2.8 7 2.8s7-1.3 7-2.8V6M5 12c0 1.5 3.1 2.8 7 2.8s7-1.3 7-2.8"/>',
    chip: '<rect x="6.5" y="6.5" width="11" height="11" rx="1.5"/><path d="M9.5 3v3.5M14.5 3v3.5M9.5 17.5V21M14.5 17.5V21M3 9.5h3.5M3 14.5h3.5M17.5 9.5H21M17.5 14.5H21"/>',
    lock: '<rect x="5" y="10.5" width="14" height="10" rx="2"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5"/>',
    key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l8-8M16 7l2 2M14 9l2 2"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    trash: '<path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 13h9l1-13"/>',
    play: '<path d="M7 4.5v15l12-7.5z"/>',
    list: '<path d="M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01"/>',
    globe: '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.5 2.6 3.6 5.4 3.6 8.5s-1.1 5.9-3.6 8.5c-2.5-2.6-3.6-5.4-3.6-8.5S9.5 6.1 12 3.5z"/>',
    home: '<path d="M4 11 12 4l8 7v9h-5.5v-5.5h-5V20H4z"/>',
    "cloud-off": '<path d="M7 18h10.5a3.5 3.5 0 0 0 .6-6.95A6 6 0 0 0 7 9.5 4.25 4.25 0 0 0 7 18z"/><path d="M4 4l16 16"/>',
    battery: '<rect x="3" y="7.5" width="16" height="9" rx="2"/><path d="M21 10.5v3M6.5 10.5v3M9.5 10.5v3"/>',
    wrench: '<path d="M14.5 4.2a4.5 4.5 0 0 0 5.3 5.3L11 18.3a2.1 2.1 0 1 1-3-3l8.8-8.8a4.5 4.5 0 0 1-2.3-2.3z"/>',
    user: '<circle cx="12" cy="8" r="3.6"/><path d="M5 20a7 7 0 0 1 14 0"/>',
    file: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4M9 12h6M9 16h6"/>',
    route: '<circle cx="6" cy="18" r="2.2"/><circle cx="18" cy="6" r="2.2"/><path d="M8 18h6.5a3.5 3.5 0 0 0 0-7h-5a3.5 3.5 0 0 1 0-7H16"/>',
    gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2.8v2.4M12 18.8v2.4M2.8 12h2.4M18.8 12h2.4M5.5 5.5l1.7 1.7M16.8 16.8l1.7 1.7M5.5 18.5l1.7-1.7M16.8 7.2l1.7-1.7"/>',
    gauge: '<path d="M4.2 17.5a8.5 8.5 0 1 1 15.6 0"/><path d="M12 13.5l4.2-4.2"/><circle cx="12" cy="13.5" r="1.4"/><path d="M7 17.5h10"/>',
    grip: '<circle cx="9" cy="6" r="1.2"/><circle cx="15" cy="6" r="1.2"/><circle cx="9" cy="12" r="1.2"/><circle cx="15" cy="12" r="1.2"/><circle cx="9" cy="18" r="1.2"/><circle cx="15" cy="18" r="1.2"/>',
  };
  const ALIAS = {
    radio: "antenna", gateway: "antenna", rf: "antenna", network: "mesh", topology: "mesh", nodes: "mesh",
    inverters: "inverter", meters: "meter", energy: "bolt", power: "bolt", time: "clock", ntp: "clock",
    safety: "shield", security: "shield", data: "database", storage: "database", logging: "database", logs: "file",
    system: "chip", server: "chip", hardware: "chip", settings: "gear", config: "gear", tools: "wrench",
    service: "wrench", services: "wrench", devices: "plug", diagnostics: "pulse", diag: "pulse", solar: "panel",
    pv: "panel", optimizer: "panel", optimizers: "panel", modules: "modules", site: "home", cloud: "cloud-off",
    remote: "globe", internet: "globe", wlan: "wifi", lan: "ethernet", password: "key", access: "lock", setup: "flag",
    discovery: "search", scan: "search", dashboard: "gauge", overview: "gauge", stethoscope: "pulse", firmware: "chip", repeater: "route", routing: "route", star: "mesh",
  };
  P.icon = function (name, cls) {
    const n = I[name] ? name : (I[ALIAS[name]] ? ALIAS[name] : "sliders");
    return '<svg class="ico' + (cls ? " " + cls : "") + '" viewBox="0 0 24 24" aria-hidden="true" focusable="false">' + I[n] + "</svg>";
  };
  P.hydrateIcons = function (root) {
    $$("[data-icon]", root).forEach(el => {
      if (el.dataset.iconDone === el.dataset.icon) return;
      el.innerHTML = P.icon(el.dataset.icon);
      el.dataset.iconDone = el.dataset.icon;
      el.style.display = "inline-flex";
    });
  };

  /* ---------------- Info-Blase (antippen, Tastatur, Maus) ---------------- */
  /** Erzeugt einen Info-Knopf. Text erscheint beim Antippen/Enter, Esc schließt. */
  P.tip = function (text, about) {
    if (!text) return "";
    return '<button type="button" class="tip" aria-expanded="false" aria-controls="tip-bubble" data-tip="' + P.esc(text) +
      '" data-tip-title="' + P.esc(about || "") + '" aria-label="' + P.esc(window.t("common.info_about", { name: about || "" })) + '">' +
      P.icon("info") + "</button>";
  };
  let tipOwner = null;
  let tipPinned = false;
  let hoverTimer = null;
  function placeTip(btn) {
    const b = $("#tip-bubble");
    const r = btn.getBoundingClientRect();
    b.style.left = "0px"; b.style.top = "0px";
    const bw = b.offsetWidth, bh = b.offsetHeight;
    const vw = document.documentElement.clientWidth, vh = window.innerHeight;
    let left = r.left + r.width / 2 - 24;
    left = P.clamp(left, 12, vw - bw - 12);
    let top = r.bottom + 10;
    let above = false;
    if (top + bh > vh - 12 && r.top - bh - 10 > 12) { top = r.top - bh - 10; above = true; }
    b.classList.toggle("above", above);
    b.style.left = left + "px";
    b.style.top = top + "px";
    b.style.setProperty("--ax", P.clamp(r.left + r.width / 2 - left - 6, 10, bw - 22) + "px");
  }
  function openTip(btn, pinned) {
    const b = $("#tip-bubble");
    if (tipOwner && tipOwner !== btn) tipOwner.setAttribute("aria-expanded", "false");
    tipOwner = btn;
    tipPinned = !!pinned;
    const title = btn.dataset.tipTitle;
    b.innerHTML = (title ? "<b>" + P.esc(title) + "</b>" : "") + P.esc(btn.dataset.tip);
    b.hidden = false;
    btn.setAttribute("aria-expanded", "true");
    placeTip(btn);
  }
  function closeTip(focusBack) {
    const b = $("#tip-bubble");
    if (!b || b.hidden) return;
    b.hidden = true;
    if (tipOwner) {
      tipOwner.setAttribute("aria-expanded", "false");
      if (focusBack) tipOwner.focus();
    }
    tipOwner = null;
    tipPinned = false;
  }
  P.closeTip = closeTip;
  document.addEventListener("click", e => {
    const btn = e.target.closest && e.target.closest(".tip");
    if (btn) {
      e.preventDefault();
      e.stopPropagation();
      if (tipOwner === btn && tipPinned) closeTip(false);
      else openTip(btn, true);
      return;
    }
    if (!e.target.closest("#tip-bubble")) closeTip(false);
  }, true);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && tipOwner) { e.stopPropagation(); closeTip(true); }
  }, true);
  const canHover = window.matchMedia && window.matchMedia("(hover: hover) and (pointer: fine)").matches;
  if (canHover) {
    document.addEventListener("mouseover", e => {
      const btn = e.target.closest && e.target.closest(".tip");
      if (!btn || tipPinned) return;
      clearTimeout(hoverTimer);
      hoverTimer = setTimeout(() => openTip(btn, false), 250);
    });
    document.addEventListener("mouseout", e => {
      const btn = e.target.closest && e.target.closest(".tip");
      if (!btn) return;
      clearTimeout(hoverTimer);
      if (!tipPinned && tipOwner === btn) closeTip(false);
    });
  }
  window.addEventListener("scroll", () => { if (tipOwner) closeTip(false); }, { passive: true, capture: true });
  window.addEventListener("resize", () => { if (tipOwner) closeTip(false); });

  /* ---------------- Meldungen ---------------- */
  P.toast = function (msg, tone, ms) {
    const box = $("#toasts");
    if (!box) return;
    const el = document.createElement("div");
    el.className = "toast " + (tone || "");
    const ic = tone === "good" ? "check" : tone === "bad" ? "alert" : tone === "warn" ? "alert" : "info";
    el.innerHTML = P.icon(ic) + "<span>" + P.esc(msg) + "</span>";
    box.appendChild(el);
    setTimeout(() => el.remove(), ms || (tone === "bad" ? 7000 : 4200));
  };

  /* ---------------- Bestätigung ---------------- */
  /** opts: {title, html, confirm, cancel, tone: neutral|caution|danger, ack} -> Promise<boolean> */
  P.confirm = function (opts) {
    return new Promise(resolve => {
      const d = $("#dlg");
      const tone = opts.tone || "neutral";
      const ic = tone === "danger" ? "shield" : tone === "caution" ? "alert" : "info";
      d.className = "dlg tone-" + tone;
      d.setAttribute("aria-labelledby", "dlg-title");
      d.setAttribute("aria-describedby", "dlg-text");
      d.innerHTML =
        '<form method="dialog" class="dlg-body">' +
        '<div class="dlg-icon">' + P.icon(ic) + "</div>" +
        '<h2 class="dlg-title" id="dlg-title">' + P.esc(opts.title) + "</h2>" +
        '<div class="dlg-text" id="dlg-text">' + (opts.html || "") + "</div>" +
        (opts.ack ? '<label class="ack"><input type="checkbox" id="dlg-ack"><span>' + P.esc(opts.ack) + "</span></label>" : "") +
        '<div class="dlg-actions">' +
        '<button type="submit" value="cancel" class="btn secondary" id="dlg-cancel">' + P.esc(opts.cancel || window.t("common.cancel")) + "</button>" +
        '<button type="submit" value="ok" class="btn ' + (tone === "danger" ? "danger" : "") + '" id="dlg-ok"' + (opts.ack ? " disabled" : "") + ">" +
        P.esc(opts.confirm || window.t("common.continue")) + "</button>" +
        "</div></form>";
      if (opts.ack) {
        $("#dlg-ack", d).addEventListener("change", e => { $("#dlg-ok", d).disabled = !e.target.checked; });
      }
      d.returnValue = "";
      const done = () => { d.removeEventListener("close", done); resolve(d.returnValue === "ok"); };
      d.addEventListener("close", done);
      d.showModal();
      // Bei Gefahr ist "Abbrechen" vorausgewählt.
      (tone === "danger" || opts.ack ? $("#dlg-cancel", d) : $("#dlg-ok", d)).focus();
    });
  };

  /* ---------------- Kleinteile ---------------- */
  P.busy = function (btn, on) {
    if (!btn) return;
    if (on) {
      btn.dataset.label = btn.innerHTML;
      btn.disabled = true;
      btn.setAttribute("aria-busy", "true");
      btn.innerHTML = '<span class="spin" aria-hidden="true"></span><span>' + P.esc(window.t("common.working")) + "</span>";
    } else {
      btn.disabled = false;
      btn.removeAttribute("aria-busy");
      if (btn.dataset.label) btn.innerHTML = btn.dataset.label;
    }
  };
  /** Kennung der Stick-Firmware ohne den eingebauten Zusatz in Klammern: "(Senden gesperrt bis Freigabe)" beschreibt
   *  nur, wie die Firmware startet, nicht ob sie gerade sendet; das zeigt die Zeile „Senden“. */
  P.fwText = v => (v == null ? v : String(v).replace(/\s*\([^)]*\)\s*$/, ""));
  P.notice = function (tone, html, icon) {
    const ic = icon || (tone === "danger" ? "shield" : tone === "caution" ? "alert" : "info");
    return '<div class="notice ' + tone + '">' + P.icon(ic) + "<div>" + html + "</div></div>";
  };
  /** Signal-Balken 0..4 */
  P.bars = function (n, weak) {
    let s = '<span class="bars' + (weak ? " weak" : "") + '" aria-hidden="true">';
    for (let i = 1; i <= 4; i++) s += '<i class="' + (i <= n ? "on" : "") + '"></i>';
    return s + "</span>";
  };
  /** Kurze Ergebnisanzeige einer Aktion als Schlüssel/Wert-Liste. */
  P.resultView = function (r) {
    if (r == null) return "";
    if (typeof r !== "object") return '<div class="res-kv"><span>' + P.esc(r) + "</span></div>";
    const flat = Object.keys(r).filter(k => r[k] === null || typeof r[k] !== "object");
    let html = flat.length ? '<div class="res-kv">' + flat.map(k => "<span>" + P.esc(k) + ": <b>" + P.esc(r[k] === null ? "–" : r[k]) + "</b></span>").join("") + "</div>" : "";
    html += '<details class="raw-d"><summary>' + P.esc(window.t("common.raw")) + '</summary><pre class="raw">' + P.esc(JSON.stringify(r, null, 2)) + "</pre></details>";
    return html;
  };
})();
