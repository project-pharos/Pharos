"use strict";
/* Pharos — Einrichtung.
 * Neue Anlage:       Weg -> Funkstick -> Netz-Identität -> Module eintragen -> Senden -> Modulsuche -> Zuordnung -> Fertig
 * Ohne Auslesen:     Weg -> Funkstick -> Netz-Identität -> Senden -> Modulsuche (melden, aufnehmen) -> Zuordnung -> Fertig
 * Bestehende Anlage: Weg -> Funkstick -> altes Gateway auslesen -> Zuordnung -> Module prüfen -> Senden -> Fertig
 * Gateway bleibt:    Weg -> Gateway auslesen und weiter benutzen -> Zuordnung -> Module prüfen -> Fertig
 * Alles, was schaltet oder ändert, fragt vorher nach (confirm: true an den Server). */
(function () {
  const P = window.P;
  const natural = (a, b) => String(a).localeCompare(String(b), undefined, { numeric: true });
  const e = s => P.esc(s);
  const t = (k, o) => window.t(k, o);
  const STEP_TITLES = {
    path: "wiz.st_path", stick: "wiz.st_stick", gateway: "wiz.st_gateway", identity: "wiz.st_identity",
    modules: "wiz.st_modules", send: "wiz.st_send", search: "wiz.st_search", assign: "wiz.st_assign", done: "wiz.st_done",
  };
  const PATHS = {
    new: ["path", "stick", "identity", "modules", "send", "search", "assign", "done"],
    relearn: ["path", "stick", "identity", "send", "search", "assign", "done"],
    migrate: ["path", "stick", "gateway", "assign", "modules", "send", "done"],
    keep: ["path", "gateway", "assign", "modules", "done"],
  };
  // Schlüssel-Tabellen (nur vollständige Literale, damit jeder Text auffindbar bleibt)
  const PATH_KEYS = { new: ["wiz.path_new", "wiz.path_new_txt"], migrate: ["wiz.path_migrate", "wiz.path_migrate_txt"],
    relearn: ["wiz.path_relearn", "wiz.path_relearn_txt"], keep: ["wiz.path_keep", "wiz.path_keep_txt"] };
  const SORT_KEYS = { short: "wiz.as_sort_short", signal: "wiz.as_sort_rssi", barcode: "wiz.as_sort_barcode" };
  const AS_LEAD = { mig: "wiz.as_lead_mig", new: "wiz.as_lead_new" };
  const GW_LEAD = { migrate: "wiz.gwr_lead", keep: "wiz.gwk_lead" };
  const GW_TITLE = { migrate: "wiz.gwr_title", keep: "wiz.gwk_title" };
  const GW_STEP = { migrate: "wiz.st_gateway", keep: "wiz.st_gateway_keep" };
  const RADIO_ST = { pharos: "wiz.rs_pharos", bootloader: "wiz.rs_bootloader", foreign: "wiz.rs_foreign", none: "wiz.rs_none", connecting: "wiz.rs_connecting", no_access: "wiz.rs_no_access", error: "wiz.rs_error", serial: "wiz.rs_serial",
    gateway: "wiz.rs_gateway" };
  const FLASH_KEYS = { re: "wiz.rs_reflash", first: "wiz.rs_flash" };
  const TX_ERR = { not_permitted: "wiz.tx_e_permit", no_network: "wiz.rs_tx_e_net", stick_not_ready: "wiz.rs_tx_e_clock", coordinator_present: "wiz.rs_tx_e_gw",
    no_coordinator_heard: "wiz.tx_e_not_heard", no_radio: "wiz.rs_tx_e_run", not_sending: "wiz.tx_e_not_sending",
    gateway_mode: "wiz.e_gateway_mode", "read the gateway first": "wiz.gq_e_read" };
  const tk = (table, k) => (table[k] ? t(table[k]) : String(k));
  const W = { path: "new", step: 0, done: new Set(), ov: null, radio: null, ident: null, read: null, found: null, inv: null, search: null, timer: null, sortBy: "short", dragLabel: null, msg: {}, pick: new Set() };
  function steps() { return PATHS[W.path] || PATHS.new; }
  function cur() { return steps()[W.step]; }
  function setMsg(k, html) { W.msg[k] = html; const el = $("#wz-msg-" + k); if (el) el.innerHTML = html || ""; }
  function msgBox(k) { return '<div class="result" id="wz-msg-' + k + '" aria-live="polite">' + (W.msg[k] || "") + "</div>"; }
  function ok(txt) { return '<p class="ok-txt">' + P.icon("check") + " " + e(txt) + "</p>"; }
  function err(x) { return '<p class="err-txt">' + e(typeof x === "string" ? x : P.errText(x)) + "</p>"; }
  function srvErr(x) { const code = x && x.data && x.data.error; return err(code ? (TX_ERR[code] ? t(TX_ERR[code]) : code) : x); }
  const row = (k, v) => "<div><dt>" + e(t(k)) + "</dt><dd>" + e(v == null || v === "" ? "–" : v) + "</dd></div>";

  /* ---------------- Gerüst ---------------- */
  function renderSteps() {
    $("#wiz-steps").innerHTML = steps().map((id, i) =>
      "<li" + (i === W.step ? ' aria-current="step"' : "") + (W.done.has(id) ? ' class="done"' : "") + ">" +
      '<button type="button" data-step="' + i + '"><span class="num">' + (W.done.has(id) && i !== W.step ? P.icon("check", "sm") : i + 1) + "</span>" +
      "<span>" + e(t(id === "gateway" ? GW_STEP[W.path] || STEP_TITLES[id] : STEP_TITLES[id])) + "</span></button></li>").join("");
  }
  function nav() {
    return '<div class="wiz-nav">' +
      (W.step > 0 ? '<button type="button" class="btn ghost" data-go="-1">' + P.icon("chev-left") + "<span>" + e(t("common.back")) + "</span></button>" : "<span></span>") +
      (W.step < steps().length - 1 ? '<button type="button" class="btn secondary" data-go="1"><span>' + e(t("common.next")) + "</span>" + P.icon("chev-right") + "</button>" : "") +
      "</div>";
  }
  const RENDER = {}, LOAD = {};
  function render() {
    renderSteps();
    stopPoll();
    const id = cur();
    $("#wiz-card").innerHTML = RENDER[id]();
    if (LOAD[id]) LOAD[id]();
  }
  function go(i) {
    W.step = P.clamp(i, 0, steps().length - 1);
    W.msg = {};
    render();
    const h = $("#wiz-card h2");
    if (h) { h.setAttribute("tabindex", "-1"); h.focus({ preventScroll: true }); }
  }
  function redraw() { if ($("#wiz-card")) { $("#wiz-card").innerHTML = RENDER[cur()](); renderSteps(); } }
  function isMig() { return W.path === "migrate" || W.path === "keep"; }
  function isRelearn() { return W.path === "relearn"; }
  function isKeep() { return W.path === "keep"; }
  function stopPoll() { if (W.timer) { clearTimeout(W.timer); W.timer = null; } }
  function demoNote() { return P.data.snap && P.data.snap.mode === "demo" ? P.notice("info", e(t("wiz.demo_note"))) : ""; }

  /* ---------------- Weg ---------------- */
  RENDER.path = function () {
    const card = (id, icon) => '<button type="button" class="wiz-choice' + (W.path === id ? " on" : "") + '" data-path="' + id + '" aria-pressed="' + (W.path === id) + '">' +
      P.icon(icon) + "<b>" + e(t(PATH_KEYS[id][0])) + "</b><span>" + e(t(PATH_KEYS[id][1])) + "</span></button>";
    return "<h2>" + e(t("wiz.path_title")) + "</h2>" + '<p class="lead">' + e(t("wiz.path_lead")) + "</p>" + demoNote() +
      '<div class="wiz-choices">' + card("new", "plus") + card("migrate", "route") + card("relearn", "refresh") + card("keep", "antenna") + "</div>" + nav();
  };
  async function choosePath(id) {
    if (id === "relearn" && !await P.confirm({ tone: "danger", title: t("wiz.path_relearn"),
      html: "<p>" + e(t("wiz.rl_warn_back")) + "</p><p>" + e(t("wiz.rl_warn_off")) + "</p><p>" + e(t("wiz.rl_warn_size")) + "</p>", ack: t("wiz.rl_ack"), confirm: t("wiz.rl_go") })) return;
    W.path = id;
    P.store.set("wizPath", id);
    W.done.add("path");
    go(1);
  }

  /* ---------------- Funkstick ---------------- */
  async function loadRadio() {
    try { W.radio = await P.api("/api/radio/stick", { timeout: 12000 }); } catch (x) { W.radio = { state: "error", error: x.data && x.data.error === "no_radio" ? t("wiz.demo_note") : P.errText(x) }; }
  }
  LOAD.stick = async function () {
    await loadRadio();
    if (cur() !== "stick") return;
    if (W.radio && W.radio.state === "pharos" && W.radio.connected) W.done.add("stick");
    redraw();
    const r = W.radio || {};
    if ((r.scan && r.scan.state === "running") || (r.network && !r.connected && !r.error)) W.timer = setTimeout(LOAD.stick, 2000);
  };
  function networksHTML(scan) {
    if (!scan || scan.state === "idle") return "";
    if (scan.state === "running") return '<p class="muted">' + e(t("wiz.rs_scanning", { ch: scan.channel == null ? "–" : scan.channel })) + "</p>";
    const list = scan.networks || [];
    if (!list.length) return P.notice("info", e(t("wiz.scan_none")));
    return '<div class="table-wrap"><table class="tbl"><thead><tr><th>' + e(t("wiz.id_channel")) + "</th><th>" + e(t("wiz.id_pan")) + "</th><th>" + e(t("wiz.scan_signal")) + "</th><th>" + e(t("wiz.scan_kind")) + "</th></tr></thead><tbody>" +
      list.map(n => '<tr><td class="num">' + e(n.channel) + '</td><td class="mono">' + e(n.pan) + '</td><td class="num">' + e(n.rssi) + " dBm</td><td>" + e(t(n.coordinator ? "wiz.scan_gateway" : "wiz.scan_modules")) + "</td></tr>").join("") + "</tbody></table></div>";
  }
  RENDER.stick = function () {
    let h = "<h2>" + e(t("wiz.stick_title")) + "</h2>" + '<p class="lead">' + e(t("wiz.stick_lead")) + "</p>";
    const r = W.radio;
    if (!r) return h + '<p class="muted">' + e(t("common.loading")) + "</p>" + nav();
    const state = r.connected ? "pharos" : r.state;
    h += '<dl class="kv" style="max-width:560px">' + row("gw.state", tk(RADIO_ST, state)) +
      (r.board_name ? row("wiz.stick_type", t("wiz.rs_board", { name: r.board_name, dbm: r.tx_dbm_max })) : "") +
      (r.version ? row("gw.version", P.fwText(r.version)) : "") +
      (r.bundled ? row("wiz.stick_bundled", r.bundled.version) : "") +
      (r.link ? row("wiz.sn_link", r.link.version + (r.link.bundled && r.link.bundled !== r.link.version ? " → " + r.link.bundled : "")) +
        row("wiz.sn_way", r.link.ethernet ? t("wiz.sn_lan", { ip: r.link.ethernet }) : t("wiz.sn_wifi", { ip: r.link.wifi, dbm: r.link.rssi })) : "") + "</dl>";
    if (r.update) h += P.notice("info", e(t("wiz.sn_update")));
    if (r.error && state !== "pharos" && state !== "none" && state !== "no_access") h += err(r.error);
    if (state === "no_access") h += P.notice("info", e(t("wiz.rs_no_access_hint")));
    if (r.board && r.board_tested === false) h += P.notice("info", e(t("wiz.rs_untested")));
    if (state === "foreign" && !r.flash_without_button) h += P.notice("info", e(t("wiz.rs_button_hint")));
    if (state === "serial") h += P.notice("info", e(t("wiz.rs_foreign_serial")));
    h += '<div class="wiz-acts">' +
      (r.bundled && state !== "none" && state !== "no_access" && state !== "connecting" && state !== "error" ? '<button type="button" class="btn' + (state === "pharos" && !r.update ? " ghost" : "") + '" data-act="radio-flash">' + P.icon("chip", "sm") + "<span>" + e(t(state === "pharos" ? FLASH_KEYS.re : FLASH_KEYS.first)) + "</span></button>" : "") +
      '<button type="button" class="btn ghost" data-act="radio-refresh">' + P.icon("refresh", "sm") + "<span>" + e(t("wiz.rs_refresh")) + "</span></button>" +
      (r.connected && !isRelearn() ? '<button type="button" class="btn ghost" data-act="radio-scan">' + P.icon("search", "sm") + "<span>" + e(t("wiz.rs_scan")) + "</span></button>" : "") + "</div>" +
      msgBox("radio") + (isRelearn() ? "" : networksHTML(r.scan)) + stickWayHTML(r);
    if (state === "none") h += '<details class="adv wiz-sub"><summary>' + e(t("wiz.rs_compat")) + '</summary><ul class="checklist">' +
      (r.compatible || []).map(c => "<li>" + e(c.name + " – " + t("wiz.rs_compat_dbm", { dbm: c.tx_dbm_max }) + ", " + t(c.tested ? "wiz.rs_compat_tested" : "wiz.rs_compat_prepared")) + "</li>").join("") + "</ul></details>";
    return h + nav();
  };
  function stickWayHTML(r) {
    if (r.coordinator && (r.coordinator.active || r.coordinator.armed)) return "";
    const net = W.stickNet == null ? !!r.network : W.stickNet;
    return '<fieldset class="wiz-prop"><legend>' + e(t("wiz.sn_title")) + "</legend>" +
      '<div class="field-row"><div class="field"><label for="wz-sn-kind">' + e(t("wiz.conn_mode")) + '</label><select class="select" id="wz-sn-kind"><option value="usb"' + (net ? "" : " selected") + ">USB</option>" +
      '<option value="net"' + (net ? " selected" : "") + ">" + e(t("wiz.sn_net")) + "</option></select></div>" +
      '<div class="field" data-sn' + (net ? "" : " hidden") + '><label for="wz-sn-host">' + e(t("wiz.sn_host")) + '</label><input class="input mono" id="wz-sn-host" value="' + e(W.stickHost == null ? r.host || "" : W.stickHost) + '" autocomplete="off" spellcheck="false"></div>' +
      '<div class="field" data-sn' + (net ? "" : " hidden") + '><label for="wz-sn-code">' + e(t("wiz.sn_code")) + '</label><input class="input" type="password" id="wz-sn-code" autocomplete="off"></div></div>' +
      '<p class="muted" style="font-size:14px"' + (net ? "" : " hidden") + " data-sn>" + e(t("wiz.sn_hint")) + "</p>" +
      '<div class="wiz-acts"><button type="button" class="btn ghost" data-act="stick-way">' + e(t("wiz.sn_use")) + "</button></div>" + msgBox("way") + "</fieldset>";
  }
  async function stickWay(btn) {
    W.stickNet = $("#wz-sn-kind").value === "net";
    W.stickHost = $("#wz-sn-host").value.trim();
    if (W.stickNet && !W.stickHost) { setMsg("way", err(t("wiz.sn_need_host"))); return; }
    P.busy(btn, true);
    try {
      await P.post("/api/radio/connection", W.stickNet ? { host: W.stickHost, code: $("#wz-sn-code").value } : { host: "" }, { timeout: 30000 });
      W.msg.way = ok(t("wiz.sn_used")); W.stickNet = W.stickHost = null;
      setTimeout(LOAD.stick, 3000);
    } catch (x) { W.msg.way = srvErr(x); }
    await LOAD.stick();
  }
  async function radioFlash(btn) {
    const okd = await P.confirm({ tone: "caution", title: t("wiz.rs_flash"), html: "<p>" + e(t("wiz.rs_flash_confirm")) + "</p>", confirm: t("wiz.rs_flash") });
    if (!okd) return;
    P.busy(btn, true);
    setMsg("radio", '<p class="muted">' + e(t("wiz.rs_flashing")) + "</p>");
    try {
      const r = await P.post("/api/radio/flash", { confirm: true }, { timeout: 120000 });
      W.msg.radio = ok(t("wiz.rs_flashed", { v: P.fwText(r.version) || "?" }));
    } catch (x) { W.msg.radio = srvErr(x); }
    setTimeout(LOAD.stick, 6000);
    await LOAD.stick();
  }
  async function radioScan(btn) {
    P.busy(btn, true);
    try { await P.post("/api/radio/scan", {}); } catch (x) { setMsg("radio", srvErr(x)); }
    await LOAD[cur()]();
  }

  /* ---------------- Altes Gateway auslesen (bestehende Anlage) ---------------- */
  RENDER.gateway = function () {
    let h = "<h2>" + e(t(GW_TITLE[W.path] || GW_TITLE.migrate)) + "</h2>" + '<p class="lead">' + e(t(GW_LEAD[W.path] || GW_LEAD.migrate)) + "</p>";
    const kind = W.gwKind || "serial";
    h += '<fieldset class="wiz-prop"><legend>' + e(t("wiz.gwr_how")) + "</legend>" +
      '<div class="field-row"><div class="field"><label for="wz-gw-kind">' + e(t("wiz.conn_mode")) + '</label><select class="select" id="wz-gw-kind">' +
      '<option value="serial"' + (kind === "serial" ? " selected" : "") + ">" + e(t("wiz.conn_serial")) + '</option><option value="tcp"' + (kind === "tcp" ? " selected" : "") + ">" + e(t("wiz.conn_tcp")) + "</option></select></div>" +
      '<div class="field" data-for="serial"' + (kind === "serial" ? "" : " hidden") + '><label for="wz-gw-dev">' + e(t("wiz.conn_port")) + '</label><input class="input mono" id="wz-gw-dev" value="' + e(W.gwDev || "/dev/ttyUSB1") + '" autocomplete="off" spellcheck="false"></div>' +
      '<div class="field" data-for="tcp"' + (kind === "tcp" ? "" : " hidden") + '><label for="wz-gw-host">' + e(t("wiz.conn_host")) + '</label><input class="input mono" id="wz-gw-host" value="' + e(W.gwHost || "") + '" autocomplete="off" spellcheck="false"></div>' +
      '<div class="field" data-for="tcp"' + (kind === "tcp" ? "" : " hidden") + '><label for="wz-gw-port">' + e(t("wiz.conn_tport")) + '</label><input class="input" id="wz-gw-port" inputmode="numeric" value="' + e(W.gwPort || "2255") + '"></div></div>' +
      '<p class="muted" style="font-size:14px">' + e(t("wiz.gwr_hint")) + "</p>" +
      '<div class="wiz-acts"><button type="button" class="btn" data-act="gw-read">' + P.icon("search", "sm") + "<span>" + e(t("wiz.gwr_read")) + "</span></button></div>" + msgBox("gw") + "</fieldset>";
    const list = (W.read && W.read.gateways) || [];
    if (list.length) {
      h += '<div class="table-wrap" style="margin-top:14px"><table class="tbl"><thead><tr><th>' + e(t("wiz.gw_addr")) + "</th><th>" + e(t("gw.version")) + "</th><th>" + e(t("wiz.id_channel")) + "</th><th>" + e(t("wiz.id_pan")) + "</th><th>" + e(t("wiz.id_key")) + "</th><th>" + e(t("wiz.gwr_modules")) + "</th><th></th></tr></thead><tbody>" +
        list.map(g => '<tr><td class="mono">' + e(g.address) + "</td><td>" + e(g.version) + '</td><td class="num">' + e(g.channel) + '</td><td class="mono">' + e(g.pan) + "</td><td>" + e(t(g.key_set ? "wiz.gwr_key_read" : "common.no")) + '</td><td class="num">' + e(g.joined + " / " + g.modules) + "</td>" +
          '<td><button type="button" class="btn sm" data-adopt="' + e(g.address) + '">' + e(t(isKeep() ? "wiz.gwk_use" : "wiz.gwr_adopt")) + "</button></td></tr>").join("") + "</tbody></table></div>";
    }
    return h + msgBox("adopt") + nav();
  };
  async function gwRead(btn) {
    W.gwKind = $("#wz-gw-kind").value;
    W.gwDev = $("#wz-gw-dev").value.trim();
    W.gwHost = $("#wz-gw-host").value.trim();
    W.gwPort = $("#wz-gw-port").value.trim();
    const body = W.gwKind === "tcp" ? { host: W.gwHost, port: +W.gwPort || 2255 } : { device: W.gwDev };
    P.busy(btn, true);
    setMsg("gw", '<p class="muted">' + e(t("common.working")) + "</p>");
    try {
      W.read = await P.post("/api/setup/gateway/read", body, { timeout: 90000 });
      W.msg.gw = ok(t("wiz.gw_detected", { n: W.read.gateways.length }));
    } catch (x) { W.read = null; W.msg.gw = srvErr(x) + '<ul class="checklist"><li>' + e(t("wiz.gw_check1")) + "</li><li>" + e(t(W.gwKind === "tcp" ? "wiz.gw_check2_tcp" : "wiz.gw_check2")) + "</li></ul>"; }
    redraw();
  }
  async function gwAdopt(address) {
    const keep = isKeep();
    const okd = await P.confirm({ tone: "caution", title: t(keep ? "wiz.gwk_use" : "wiz.gwr_adopt"),
      html: "<p>" + e(t(keep ? "wiz.gwk_use_confirm" : "wiz.gwr_adopt_confirm")) + "</p>", confirm: t(keep ? "wiz.gwk_use" : "wiz.gwr_adopt") });
    if (!okd) return;
    try {
      const r = await P.post(keep ? "/api/setup/gateway/use" : "/api/setup/gateway/adopt", { address, confirm: true }, { timeout: 30000 });
      W.done.add("gateway");
      W.msg.adopt = ok(t(keep ? "wiz.gwk_used" : "wiz.gwr_adopted", { n: r.modules }));
      P.emit("inventory");
    } catch (x) { W.msg.adopt = srvErr(x); }
    redraw();
  }

  /* ---------------- Netz-Identität (neue Anlage) ---------------- */
  LOAD.identity = async function () {
    if (isRelearn()) await loadRadio();
    try { W.ident = await P.api("/api/setup/identity"); } catch (x) { W.ident = { error: x.data && x.data.error === "no_radio" ? t("wiz.demo_note") : P.errText(x) }; }
    if (cur() !== "identity") return;
    if (W.ident.known) W.done.add("identity");
    const scan = (isRelearn() && W.radio && W.radio.scan) || {};
    redraw();
    if (scan.state === "running") W.timer = setTimeout(LOAD.identity, 2000);
  };
  RENDER.identity = function () {
    let h = "<h2>" + e(t("wiz.id_title")) + "</h2>" + '<p class="lead">' + e(t(isRelearn() ? "wiz.rl_id_lead" : "wiz.idn_lead")) + "</p>";
    const i = W.ident;
    if (!i) return h + '<p class="muted">' + e(t("common.loading")) + "</p>" + nav();
    if (i.error) return h + err(i.error) + nav();
    if (i.known) {
      h += '<dl class="kv" style="max-width:520px">' + row("wiz.id_channel", i.channel) + row("wiz.id_pan", i.pan) +
        row("wiz.id_key", W.key || t(i.key_set ? "wiz.idn_key_set" : "wiz.idn_key_missing")) + "</dl>" +
        '<div class="wiz-acts">' + (i.key_set && !W.key ? '<button type="button" class="btn ghost" data-act="id-reveal">' + P.icon("eye", "sm") + "<span>" + e(t("wiz.idn_reveal")) + "</span></button>" : "") + "</div>" +
        P.notice("info", e(t("wiz.idn_keep")));
    }
    const scan = (isRelearn() && W.radio && W.radio.scan) || {};
    const old = (scan.networks || []).find(n => n.coordinator && n.pan !== i.pan);
    if (isRelearn()) {
      h += networksHTML(scan) + (old ? P.notice("info", e(t("wiz.rl_channel", { ch: old.channel }))) : "") +
        (W.radio && W.radio.coordinator && W.radio.coordinator.active ? "" : '<div class="wiz-acts"><button type="button" class="btn' + (old || i.known ? " ghost" : "") + '" data-act="radio-scan"' + (scan.state === "running" ? " disabled" : "") + ">" + P.icon("search", "sm") + "<span>" + e(t("wiz.rl_scan")) + "</span></button></div>") + msgBox("radio");
    }
    const preset = old && !i.known ? old.channel : i.channel || 22;
    h += '<fieldset class="wiz-prop"><legend>' + e(t(i.known ? "wiz.idn_again" : "wiz.id_gen")) + "</legend>" +
      '<div class="field-row"><div class="field"><label for="wz-id-ch">' + e(t("wiz.id_channel")) + '</label><select class="select" id="wz-id-ch">' +
      [11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26].map(c => '<option value="' + c + '"' + (c === preset ? " selected" : "") + ">" + c + "</option>").join("") + "</select></div></div>" +
      '<p class="muted" style="font-size:14px">' + e(t("wiz.idn_channel_hint")) + "</p>" +
      '<div class="wiz-acts"><button type="button" class="btn' + (i.known ? " ghost" : "") + '" data-act="id-new">' + P.icon("plus", "sm") + "<span>" + e(t("wiz.id_gen")) + "</span></button></div>" + msgBox("id") + "</fieldset>";
    return h + nav();
  };
  async function idNew(btn) {
    const known = W.ident && W.ident.known;
    const okd = await P.confirm({ tone: known ? "danger" : "caution", title: t("wiz.id_gen"), html: "<p>" + e(t(known ? "wiz.idn_replace_confirm" : "wiz.idn_new_confirm")) + "</p>",
      ack: known ? t("set.ack") : undefined, confirm: t("wiz.id_gen") });
    if (!okd) return;
    P.busy(btn, true);
    try { await P.post("/api/setup/identity/new", { channel: +$("#wz-id-ch").value, confirm: true }); W.key = null; W.msg.id = ok(t("wiz.idn_created")); } catch (x) { W.msg.id = srvErr(x); }
    await LOAD.identity();
  }
  async function idReveal() {
    const okd = await P.confirm({ tone: "caution", title: t("wiz.idn_reveal"), html: "<p>" + e(t("wiz.idn_reveal_confirm")) + "</p>", confirm: t("wiz.idn_reveal") });
    if (!okd) return;
    try { W.key = (await P.post("/api/setup/identity/reveal", { confirm: true })).key; } catch (x) { setMsg("id", srvErr(x)); }
    redraw();
  }

  /* ---------------- Senden ---------------- */
  LOAD.send = async function () {
    await loadRadio();
    if (cur() !== "send") return;
    const c = (W.radio && W.radio.coordinator) || {};
    if (c.active) W.done.add("send");
    redraw();
    W.timer = setTimeout(LOAD.send, 4000);
  };
  RENDER.send = function () {
    let h = "<h2>" + e(t("wiz.tx_title")) + "</h2>" + '<p class="lead">' + e(t(isMig() ? "wiz.tx_lead_mig" : isRelearn() ? "wiz.rl_tx_lead" : "wiz.tx_lead_new")) + "</p>";
    const r = W.radio;
    if (!r) return h + '<p class="muted">' + e(t("common.loading")) + "</p>" + nav();
    const c = r.coordinator;
    if (!c) return h + err(r.error || t("wiz.rs_tx_e_run")) + nav();
    const state = c.active ? "wiz.tx_is_on" : c.armed ? "wiz.tx_is_armed" : "wiz.tx_is_off";
    h += '<dl class="kv" style="max-width:560px">' + row("wiz.tx_state", t(state)) + row("wiz.id_title", t(c.key_set ? "wiz.idn_key_set" : "wiz.idn_key_missing")) +
      row("wiz.tx_other", t(c.other_coordinator ? "wiz.tx_other_yes" : "wiz.tx_other_no")) + row("wiz.tx_seated", (c.seated || []).length) + "</dl>";
    if (!c.may_send) h += P.notice("caution", e(t("wiz.tx_e_permit")));
    if (isRelearn()) h += (c.foreign_gateways || []).map(g => P.notice("caution", e(t("wiz.rl_heard", { pan: g.pan, dbm: g.rssi })))).join("");
    if (isMig() && !c.active) h += P.notice("info", e(t(c.armed ? "wiz.tx_armed_note" : "wiz.tx_mig_note")));
    h += '<div class="wiz-acts">';
    if (c.active || c.armed) h += '<button type="button" class="btn ghost" data-act="tx-off">' + e(t("wiz.rs_tx_off")) + "</button>";
    else {
      if (c.other_coordinator) h += '<button type="button" class="btn" data-act="tx-takeover">' + e(t("wiz.tx_takeover")) + "</button>";
      h += '<button type="button" class="btn' + (c.other_coordinator ? " ghost" : " danger") + '" data-act="tx-on">' + e(t("wiz.rs_tx_on")) + "</button>";
    }
    h += "</div>";
    if (W.path === "migrate") h += '<p class="muted" style="font-size:14px;margin-top:14px">' + e(t("wiz.gq_hint")) + '</p><div class="wiz-acts">' +
      '<button type="button" class="btn ghost" data-act="gw-quiet">' + e(t("wiz.gq_btn")) + "</button>" +
      '<button type="button" class="link-btn" data-act="gw-wake">' + e(t("wiz.gq_undo")) + "</button></div>";
    return h + msgBox("tx") + nav();
  };
  async function gwPassive(btn, passive) {
    const okd = await P.confirm({ tone: "caution", title: t(passive ? "wiz.gq_btn" : "wiz.gq_undo"),
      html: "<p>" + e(t(passive ? "wiz.gq_confirm" : "wiz.gq_undo_confirm")) + "</p>", confirm: t(passive ? "wiz.gq_btn" : "wiz.gq_undo") });
    if (!okd) return;
    P.busy(btn, true);
    try {
      const r = await P.post("/api/setup/gateway/passive", { passive, confirm: true }, { timeout: 30000 });
      W.msg.tx = ok(t(r.passive ? (r.kept === false ? "wiz.gq_done_unkept" : "wiz.gq_done") : "wiz.gq_undone"));
    } catch (x) { W.msg.tx = srvErr(x); }
    stopPoll();
    await LOAD.send();
  }
  async function txSet(btn, on, takeover) {
    const key = !on ? "wiz.rs_tx_off_confirm" : takeover ? "wiz.tx_takeover_confirm" : "wiz.rs_tx_on_confirm";
    const okd = await P.confirm({ tone: on ? "danger" : "caution", title: t(on ? (takeover ? "wiz.tx_takeover" : "wiz.rs_tx_on") : "wiz.rs_tx_off"), html: "<p>" + e(t(key)) + "</p>",
      ack: on ? t("set.ack") : undefined, confirm: t(on ? (takeover ? "wiz.tx_takeover" : "wiz.rs_tx_on") : "wiz.rs_tx_off") });
    if (!okd) return;
    P.busy(btn, true);
    try {
      const r = await P.post("/api/radio/tx", { on, confirm: true, takeover: !!takeover });
      W.msg.tx = ok(t(r.state === "armed" ? "wiz.tx_is_armed" : on ? "wiz.rs_tx_is_on" : "wiz.rs_tx_is_off"));
    } catch (x) { W.msg.tx = srvErr(x); }
    stopPoll();
    await LOAD.send();
  }

  /* ---------------- Module eintragen ---------------- */
  async function loadInv() {
    try {
      const inv = await P.api("/api/inventory");
      P.data.inventory = inv;
      W.inv = {
        name: inv.name || t("wiz.site_default"),
        mppts: (inv.mppts || []).map((m, i) => ({
          name: m.comments || t("mods.mppt_n", { n: i + 1 }),
          strings: (m.strings || []).map((s, j) => ({ name: s.comments || t("mods.string_n", { n: j + 1 }), modules: (s.modules || []).map(x => ({ label: x.label, id: x.id || "", barcode: x.barcode || "", type: x.type || "" })) })),
        })),
      };
    } catch (x) { W.inv = W.inv || { name: t("wiz.site_default"), mppts: [] }; }
    if (!W.inv.mppts.length) W.inv.mppts = [{ name: t("mods.mppt_n", { n: 1 }), strings: [{ name: t("mods.string_letter", { s: "A" }), modules: [] }] }];
  }
  LOAD.modules = async function () { await loadInv(); if (cur() === "modules") redraw(); };
  function strKeys() { const out = []; W.inv.mppts.forEach((m, mi) => m.strings.forEach((s, si) => out.push({ v: mi + "." + si, l: m.name + " › " + s.name }))); return out; }
  function strAt(key) { const [mi, si] = key.split(".").map(Number); return W.inv.mppts[mi].strings[si]; }
  function allLabels() { const out = new Set(); W.inv.mppts.forEach(m => m.strings.forEach(s => s.modules.forEach(x => out.add(x.label)))); return out; }
  function suggestLabel(key) {
    const keys = strKeys().map(k => k.v);
    const idx = Math.max(0, keys.indexOf(key));
    const letter = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[idx % 26];
    const used = allLabels();
    let n = 1;
    while (used.has(letter + n)) n++;
    return letter + n;
  }
  function invChip(x, key) {
    const opts = strKeys().filter(o => o.v !== key).map(o => '<option value="' + e(o.v) + '">' + e(o.l) + "</option>").join("");
    return '<div class="s-mod" draggable="true" data-lbl="' + e(x.label) + '"><span class="ml">' + e(x.label) + "</span><small>" + e(x.barcode || x.id) + "</small>" +
      (opts ? '<select data-move aria-label="' + e(t("wiz.move_aria", { label: x.label })) + '"><option value="">' + e(t("wiz.move_to")) + "</option>" + opts + "</select>" : "") +
      '<button type="button" class="icon-btn plain" data-del-mod="' + e(x.label) + '" aria-label="' + e(t("wiz.del_mod", { label: x.label })) + '">' + P.icon("trash", "sm") + "</button></div>";
  }
  function invHTML() {
    const s = W.inv;
    let h = '<div class="field" style="max-width:420px"><label for="wz-name">' + e(t("wiz.site_name")) + '</label><input class="input" id="wz-name" value="' + e(s.name) + '" autocomplete="off"></div>';
    h += '<div class="sorter">';
    s.mppts.forEach((m, mi) => {
      h += '<div class="s-mppt"><div class="s-mppt-head"><input class="input" data-mppt-name="' + mi + '" value="' + e(m.name) + '" aria-label="' + e(t("wiz.mppt_name")) + '">' +
        '<button type="button" class="btn ghost sm" data-add-str="' + mi + '">' + P.icon("plus", "sm") + "<span>" + e(t("wiz.add_string")) + "</span></button>" +
        '<button type="button" class="icon-btn plain" data-del-mppt="' + mi + '" aria-label="' + e(t("wiz.del_mppt", { name: m.name })) + '">' + P.icon("trash") + "</button></div>";
      m.strings.forEach((st, si) => {
        const key = mi + "." + si;
        h += '<div class="s-str"><div class="s-str-head"><input class="input" data-str-name="' + key + '" value="' + e(st.name) + '" aria-label="' + e(t("wiz.string_name")) + '">' +
          '<span class="muted">' + e(st.modules.length === 1 ? t("wiz.mods_one") : t("wiz.mods_other", { n: st.modules.length })) + "</span>" +
          '<button type="button" class="link-btn" data-sort-str="' + key + '">' + e(t("wiz.sort_name")) + "</button>" +
          '<button type="button" class="icon-btn plain" data-del-str="' + key + '" aria-label="' + e(t("wiz.del_string", { name: st.name })) + '">' + P.icon("trash") + "</button></div>" +
          '<div class="s-mods" data-drop="' + key + '" data-empty="' + e(t("wiz.drop_here")) + '">' + st.modules.map(x => invChip(x, key)).join("") + "</div></div>";
      });
      h += "</div>";
    });
    h += '<div><button type="button" class="btn secondary sm" data-add-mppt>' + P.icon("plus", "sm") + "<span>" + e(t("wiz.add_mppt")) + "</span></button></div></div>";
    return h;
  }
  RENDER.modules = function () {
    if (!W.inv) return "<h2>" + e(t("wiz.inv_title")) + '</h2><p class="muted">' + e(t("common.loading")) + "</p>" + nav();
    const targets = strKeys();
    const tgt = W.addTarget && targets.some(k => k.v === W.addTarget) ? W.addTarget : (targets[0] || {}).v || "";
    return "<h2>" + e(t("wiz.inv_title")) + "</h2>" + '<p class="lead">' + e(t("wiz.inv_lead")) + "</p>" +
      '<fieldset class="wiz-prop"><legend>' + e(t("wiz.inv_add")) + "</legend>" +
      '<div class="field-row"><div class="field"><label for="wz-add-id">' + e(t("wiz.inv_id")) + '</label><input class="input mono" id="wz-add-id" autocomplete="off" spellcheck="false" placeholder="AABBCC4000000123 / 4-123K" aria-describedby="wz-add-hint"></div>' +
      '<div class="field"><label for="wz-add-label">' + e(t("wiz.inv_label")) + '</label><input class="input" id="wz-add-label" autocomplete="off" value="' + e(tgt ? suggestLabel(tgt) : "A1") + '"></div>' +
      '<div class="field"><label for="wz-add-str">' + e(t("wiz.inv_string")) + '</label><select class="select" id="wz-add-str">' + targets.map(o => '<option value="' + e(o.v) + '"' + (o.v === tgt ? " selected" : "") + ">" + e(o.l) + "</option>").join("") + "</select></div></div>" +
      '<p class="muted" id="wz-add-hint" style="font-size:14px">' + e(t("wiz.inv_id_hint")) + "</p>" +
      '<div class="wiz-acts"><button type="button" class="btn" data-act="inv-add">' + P.icon("plus", "sm") + "<span>" + e(t("wiz.inv_add_btn")) + "</span></button></div>" + msgBox("add") + "</fieldset>" +
      '<div id="wz-sorter">' + invHTML() + "</div>" +
      '<div class="wiz-acts" style="margin-top:22px"><button type="button" class="btn" data-act="inv-save">' + P.icon("check") + "<span>" + e(t("wiz.save")) + "</span></button>" +
      "</div>" + msgBox("inv") +
      '<details class="adv wiz-sub"><summary>' + e(t("wiz.inv_import")) + "</summary><p class=\"muted\">" + e(t("wiz.inv_import_hint")) + '</p><input type="file" id="wz-import" accept=".xml,application/xml,text/xml">' + msgBox("imp") + "</details>" +
      nav();
  };
  function redrawInv(focusLabel) {
    $("#wz-sorter").innerHTML = invHTML();
    if (focusLabel) { const s = $('#wz-sorter .s-mod[data-lbl="' + CSS.escape(focusLabel) + '"] select'); if (s) s.focus(); }
  }
  async function invAdd(btn) {
    const raw = $("#wz-add-id").value.trim(), label = $("#wz-add-label").value.trim(), key = $("#wz-add-str").value;
    if (!raw || !label || !key) { setMsg("add", err(t("wiz.inv_need"))); return; }
    if (allLabels().has(label)) { setMsg("add", err(t("wiz.inv_dup_label", { label }))); return; }
    P.busy(btn, true);
    try {
      const r = await P.post("/api/inventory/check_id", { value: raw });
      P.busy(btn, false);
      if (!r.ok) { setMsg("add", err(t("wiz.inv_bad_id") + " (" + r.error + ")")); return; }
      let dup = null;
      W.inv.mppts.forEach(m => m.strings.forEach(s => s.modules.forEach(x => { if (x.id === r.mac) dup = x.label; })));
      if (dup) { setMsg("add", err(t("wiz.inv_dup_id", { label: dup }))); return; }
      strAt(key).modules.push({ label, id: r.mac, barcode: r.barcode, type: "" });
      W.addTarget = key;
      setMsg("add", ok(t("wiz.inv_added", { label, mac: r.mac, bc: r.barcode })));
      $("#wz-add-id").value = "";
      $("#wz-add-label").value = suggestLabel(key);
      redrawInv();
      $("#wz-add-id").focus();
    } catch (x) { P.busy(btn, false); setMsg("add", srvErr(x)); }
  }
  function invPayload(extra) {
    return Object.assign({
      name: W.inv.name || t("wiz.site_default"),
      mppts: W.inv.mppts.map(m => ({ comments: m.name, strings: m.strings.map(s => ({ comments: s.name, modules: s.modules.map(x => ({ label: x.label, id: x.id, type: x.type || "" })) })) })),
    }, extra || {});
  }
  function invErrors(r) {
    return err(t("wiz.inv_errors")) + '<ul class="checklist">' + (r.errors || []).map(x => "<li>" + e((x.label ? x.label + ": " : "") + (x.field || "") + " – " + x.error) + "</li>").join("") + "</ul>";
  }
  async function invSave(btn, extra) {
    const count = W.inv.mppts.reduce((n, m) => n + m.strings.reduce((k, s) => k + s.modules.length, 0), 0);
    if (!count) { setMsg("inv", err(t("wiz.save_empty"))); return false; }
    P.busy(btn, true);
    try {
      const r = await P.post("/api/inventory", invPayload(extra), { timeout: 60000 });
      P.busy(btn, false);
      P.data.inventory = await P.api("/api/inventory");
      P.store.del("skipSetup");
      W.done.add("modules");
      setMsg("inv", ok(t("wiz.saved", { n: r.module_count })));
      P.emit("inventory");
      renderSteps();
      return true;
    } catch (x) {
      P.busy(btn, false);
      setMsg("inv", x.data && x.data.errors ? invErrors(x.data) : srvErr(x));
      return false;
    }
  }
  async function invImport(file) {
    if (!file) return;
    let xml;
    try { xml = await file.text(); } catch (x) { setMsg("imp", err(x)); return; }
    try {
      const r = await P.post("/api/inventory/import", { xml });
      const okd = await P.confirm({ tone: "caution", title: t("wiz.inv_import"), html: "<p>" + e(t("wiz.inv_import_confirm", { n: r.module_count })) + "</p>", confirm: t("wiz.inv_import") });
      if (!okd) return;
      const r2 = await P.post("/api/inventory/import", { xml, apply: true }, { timeout: 60000 });
      await loadInv();
      W.done.add("modules");
      W.msg.imp = ok(t("wiz.saved", { n: r2.module_count }));
      redraw();
      P.emit("inventory");
    } catch (x) { setMsg("imp", x.data && x.data.errors ? invErrors(x.data) : srvErr(x)); }
  }


  /* ---------------- Modulsuche (neue Anlage) ---------------- */
  LOAD.search = async function () {
    try {
      [W.search, W.found] = await Promise.all([P.api("/api/setup/search"), P.api("/api/setup/modules")]);
    } catch (x) { W.search = { error: x.data && x.data.error === "no_radio" ? t("wiz.demo_note") : P.errText(x) }; }
    if (cur() !== "search") return;
    const focus = document.activeElement && document.activeElement.dataset.pick;
    redraw();
    if (focus) { const b = $('[data-pick="' + CSS.escape(focus) + '"]'); if (b) b.focus(); }
    if (W.search && W.search.running) W.timer = setTimeout(LOAD.search, 3000);
  };
  RENDER.search = function () {
    let h = "<h2>" + e(t("wiz.se_title")) + "</h2>" + '<p class="lead">' + e(t(isRelearn() ? "wiz.rl_se_lead" : "wiz.sen_lead")) + "</p>";
    const s = W.search;
    if (!s) return h + '<p class="muted">' + e(t("common.loading")) + "</p>" + nav();
    if (s.error) return h + err(s.error) + nav();
    const mods = (W.found && W.found.modules) || [];
    const placed = mods.filter(m => m.address != null).length;
    h += '<p class="muted">' + e(t("wiz.sen_counts", { n: placed, all: mods.length })) + "</p>";
    if (s.running) {
      h += P.notice("info", e(t("wiz.sen_running", { m: Math.ceil(s.seconds_left / 60) }))) +
        '<div class="wiz-acts"><button type="button" class="btn ghost" data-act="se-stop">' + e(t("wiz.se_stop")) + "</button></div>";
    } else {
      h += '<fieldset class="wiz-prop"><div class="field-row">' +
        (isRelearn() ? "" : '<div class="field"><label for="wz-se-mode">' + e(t("wiz.se_mode")) + '</label><select class="select" id="wz-se-mode"><option value="listed">' + e(t("wiz.se_mode_wl")) + '</option><option value="all">' + e(t("wiz.se_mode_all")) + "</option></select></div>") +
        '<div class="field"><label for="wz-se-min">' + e(t("wiz.se_minutes")) + '</label><input class="input" id="wz-se-min" inputmode="numeric" value="' + (isRelearn() ? 60 : 15) + '" style="max-width:120px"></div></div>' +
        '<p class="muted" style="font-size:14px">' + e(t("wiz.se_radio_hint")) + "</p>" +
        '<div class="wiz-acts"><button type="button" class="btn" data-act="se-start">' + P.icon("search", "sm") + "<span>" + e(t("wiz.se_start")) + "</span></button></div></fieldset>";
    }
    h += askingHTML((W.found && W.found.asking) || []) + joinedHTML(mods);
    const open = mods.filter(m => !m.assigned).length;
    if (open) h += P.notice("info", e(t("wiz.se_unassigned", { n: open })));
    return h + msgBox("se") + nav();
  };
  async function seStart(btn) {
    const minutes = +$("#wz-se-min").value, all = !!$("#wz-se-mode") && $("#wz-se-mode").value === "all";
    if (!(minutes >= 1 && minutes <= 60)) { setMsg("se", err(t("wiz.se_bad_minutes"))); return; }
    const okd = await P.confirm({ tone: "caution", title: t("wiz.se_start"), html: "<p>" + e(t(all ? "wiz.se_confirm_all" : isRelearn() ? "wiz.rl_se_confirm" : "wiz.sen_confirm")) + "</p>", confirm: t("wiz.se_start") });
    if (!okd) return;
    P.busy(btn, true);
    try { await P.post("/api/setup/search/start", { confirm: true, seconds: Math.round(minutes * 60), everything_in_range: all }); W.done.add("search"); W.msg.se = ""; }
    catch (x) { W.msg.se = srvErr(x); }
    await LOAD.search();
  }
  /* Module, die ein Netz suchen und nicht eingetragen sind: erst nach Vergleich mit dem Aufkleber aufnehmen. */
  function askingHTML(list) {
    const seen = new Set(list.map(a => a.serial));
    W.pick.forEach(s => { if (!seen.has(s)) W.pick.delete(s); });
    if (!list.length) return W.search.running && isRelearn() ? '<p class="muted">' + e(t(((W.found && W.found.modules) || []).length ? "wiz.rl_waiting_more" : "wiz.rl_waiting")) + "</p>" : "";
    return '<h3 class="wiz-h3">' + e(t("wiz.rl_asking", { n: list.length })) + '</h3><p class="muted">' + e(t("wiz.rl_compare")) + "</p>" +
      '<div class="table-wrap"><table class="tbl"><thead><tr><th></th><th>' + e(t("wiz.as_sort_barcode")) + "</th><th>" + e(t("wiz.as_serial")) + "</th></tr></thead><tbody>" +
      list.map(a => '<tr><td><input type="checkbox" data-pick="' + e(a.serial) + '"' + (W.pick.has(a.serial) ? " checked" : "") + ' aria-label="' + e(t("wiz.rl_pick", { code: a.barcode })) + '"></td><td class="mono">' + e(a.barcode) + '</td><td class="mono">' + e(a.serial) + "</td></tr>").join("") +
      '</tbody></table></div><div class="wiz-acts" style="margin-top:12px"><button type="button" class="btn" data-act="se-accept"' + (W.pick.size ? "" : " disabled") + ">" + P.icon("check", "sm") + "<span>" + e(t("wiz.rl_accept")) + "</span></button>" +
      '<button type="button" class="link-btn" data-act="se-pick-all">' + e(t("wiz.rl_pick_all")) + "</button></div>";
  }
  function joinedHTML(mods) {
    if (!isRelearn() || !mods.length) return "";
    return '<h3 class="wiz-h3">' + e(t("wiz.rl_joined")) + '</h3><div class="table-wrap"><table class="tbl"><thead><tr><th>' + e(t("wiz.as_sort_barcode")) + "</th><th>" + e(t("gw.state")) + "</th></tr></thead><tbody>" +
      mods.map(m => '<tr><td class="mono">' + e(m.barcode) + "</td><td>" + e(m.vin != null ? t("wiz.rl_in", { v: P.fmt.num(m.vin, 1) }) : t("wiz.rl_soon")) + "</td></tr>").join("") + "</tbody></table></div><br>";
  }
  async function seAccept(btn) {
    const serials = [...W.pick];
    if (!serials.length) return;
    const okd = await P.confirm({ tone: "caution", title: t("wiz.rl_accept"), html: "<p>" + e(t(isRelearn() ? "wiz.rl_accept_confirm" : "wiz.rl_accept_confirm_new", { n: serials.length })) + "</p>", confirm: t("wiz.rl_accept") });
    if (!okd) return;
    P.busy(btn, true);
    try { const r = await P.post("/api/setup/search/accept", { serials, confirm: true }); W.pick.clear(); W.msg.se = ok(t("wiz.rl_accepted", { n: r.admitted })); }
    catch (x) { W.msg.se = srvErr(x); }
    stopPoll();
    await LOAD.search();
  }
  async function seStop(btn) {
    P.busy(btn, true);
    try { await P.post("/api/setup/search/stop", {}); } catch (x) { W.msg.se = srvErr(x); }
    await LOAD.search();
  }

  /* ---------------- Zuordnung: angemeldete Module ohne Label ---------------- */
  LOAD.assign = async function () {
    if (!W.inv) await loadInv();
    try { W.found = await P.api("/api/setup/modules"); } catch (x) { W.found = { error: x.data && x.data.error === "no_radio" ? t("wiz.demo_note") : P.errText(x) }; }
    if (cur() === "assign") redraw();
  };
  function openModules() {
    const inInv = new Set();
    W.inv.mppts.forEach(m => m.strings.forEach(s => s.modules.forEach(x => inInv.add(x.id))));
    const list = ((W.found && W.found.modules) || []).filter(x => !x.assigned && !inInv.has(x.serial));
    if (W.sortBy === "signal") list.sort((a, b) => (b.heard_dbm == null ? -999 : b.heard_dbm) - (a.heard_dbm == null ? -999 : a.heard_dbm));
    else if (W.sortBy === "barcode") list.sort((a, b) => natural(a.barcode, b.barcode));
    else list.sort((a, b) => a.short_id - b.short_id);
    return list;
  }
  RENDER.assign = function () {
    let h = "<h2>" + e(t("wiz.as_title")) + "</h2>" + '<p class="lead">' + e(t(isMig() ? AS_LEAD.mig : AS_LEAD.new)) + "</p>";
    const f = W.found;
    if (!f || !W.inv) return h + '<p class="muted">' + e(t("common.loading")) + "</p>" + nav();
    if (f.error) return h + err(f.error) + nav();
    const list = openModules();
    const all = (f.modules || []).length;
    h += '<p class="muted">' + e(t("wiz.as_counts", { n: all, open: list.length })) + "</p>";
    h += '<div class="wiz-acts"><label class="flabel" for="wz-sort">' + e(t("wiz.as_sort")) + '</label><select class="select" id="wz-sort" style="max-width:220px">' +
      ["short", "signal", "barcode"].map(k => '<option value="' + k + '"' + (W.sortBy === k ? " selected" : "") + ">" + e(tk(SORT_KEYS, k)) + "</option>").join("") + "</select>" +
      '<button type="button" class="btn ghost" data-act="as-reload">' + P.icon("refresh", "sm") + "<span>" + e(t("common.refresh")) + "</span></button></div>";
    if (!list.length) {
      h += P.notice("info", e(t(all ? "wiz.as_all_done" : "wiz.as_none")));
    } else {
      const targets = strKeys();
      const used = allLabels();
      const sugg = {};
      h += '<div class="table-wrap" style="margin-top:12px"><table class="tbl"><thead><tr><th>' + e(t("wiz.as_sort_short")) + "</th><th>" + e(t("wiz.as_serial")) + "</th><th>" + e(t("wiz.as_sort_barcode")) + "</th><th>" + e(t("wiz.as_values")) + "</th><th>" + e(t("wiz.inv_label")) + "</th><th>" + e(t("wiz.inv_string")) + "</th></tr></thead><tbody>" +
        list.map((x, i) => {
          const key = (targets[0] || {}).v || "0.0";
          let lab = suggestLabel(key);
          let n = 1;
          while (used.has(lab) || Object.values(sugg).includes(lab)) { lab = lab.replace(/\d+$/, "") + (n++ + 1); }
          sugg[i] = lab;
          const vals = [x.vin != null ? P.fmt.num(x.vin, 1) + " V" : null, x.pin != null ? P.fmt.num(x.pin, 0) + " W" : null, x.heard_dbm != null ? x.heard_dbm + " dBm" : null].filter(Boolean).join(" · ") || "–";
          return '<tr><td class="num">' + e(x.short_id) + '</td><td class="mono">' + e(x.serial) + '</td><td class="mono">' + e(x.barcode) + "</td><td>" + e(vals) + "</td>" +
            '<td><input class="input" style="min-width:90px" data-as-label="' + e(x.serial) + '" value="' + e(lab) + '" aria-label="' + e(t("wiz.inv_label") + " " + x.barcode) + '"></td>' +
            '<td><select class="select" data-as-str="' + e(x.serial) + '" aria-label="' + e(t("wiz.inv_string") + " " + x.barcode) + '">' + targets.map(o => '<option value="' + e(o.v) + '">' + e(o.l) + "</option>").join("") + "</select></td></tr>";
        }).join("") + "</tbody></table></div>" +
        '<div class="wiz-acts" style="margin-top:16px"><button type="button" class="btn" data-act="as-save">' + P.icon("check") + "<span>" + e(t("wiz.as_save")) + "</span></button></div>";
    }
    return h + msgBox("inv") + nav();
  };
  async function asSave(btn) {
    const list = openModules();
    const used = allLabels();
    const add = [];
    for (const x of list) {
      const lab = ($('[data-as-label="' + CSS.escape(x.serial) + '"]') || {}).value;
      const key = ($('[data-as-str="' + CSS.escape(x.serial) + '"]') || {}).value;
      if (!lab) continue;
      if (used.has(lab.trim())) { setMsg("inv", err(t("wiz.inv_dup_label", { label: lab }))); return; }
      used.add(lab.trim());
      add.push({ key, m: { label: lab.trim(), id: x.serial, barcode: x.barcode, type: "" } });
    }
    if (!add.length) { setMsg("inv", err(t("wiz.inv_need"))); return; }
    add.forEach(a => strAt(a.key).modules.push(a.m));
    const saved = await invSave(btn);
    if (!saved) { add.forEach(a => { const s = strAt(a.key); s.modules = s.modules.filter(y => y !== a.m); }); return; }
    W.done.add("assign");
    await LOAD.assign();
  }

  /* ---------------- Fertig ---------------- */
  LOAD.done = async function () {
    try { W.ov = await P.api("/api/setup", { timeout: 12000 }); } catch (x) { W.ov = { error: P.errText(x) }; }
    if (cur() === "done") redraw();
  };
  RENDER.done = function () {
    const o = W.ov;
    let h = "<h2>" + e(t("wiz.dn_title")) + "</h2>" + '<p class="lead">' + e(t("wiz.dn_lead")) + "</p>";
    if (!o) return h + '<p class="muted">' + e(t("common.loading")) + "</p>" + nav();
    if (o.error) return h + err(o.error) + nav();
    if (o.demo) h += demoNote();
    else {
      const c = (o.stick && o.stick.coordinator) || {}, m = o.modules || {};
      const head = o.via === "gateway"
        ? row("wiz.dn_via", t("wiz.dn_via_gateway")) + row("gw.state", t(o.stick && o.stick.connected ? "gw.connected" : "gw.disconnected"))
        : row("wiz.dn_via", t("wiz.dn_via_stick")) + row("wiz.st_stick", t(o.stick && o.stick.connected ? "wiz.rs_pharos" : "wiz.rs_none"));
      h += '<dl class="kv" style="max-width:520px">' + head +
        row("wiz.dn_ident", t((o.identity || {}).known ? "common.yes" : "common.no")) +
        row("wiz.dn_mods", (o.inventory || {}).modules || 0) +
        row("wiz.dn_placed", (m.placed || 0) + " / " + (m.registered || 0)) +
        row("wiz.dn_open", m.unassigned || 0) +
        (o.via === "gateway" ? "" : row("wiz.tx_state", t(c.active ? "wiz.tx_is_on" : c.armed ? "wiz.tx_is_armed" : "wiz.tx_is_off"))) + "</dl>";
    }
    return h + '<div class="wiz-acts" style="margin-top:20px"><a class="btn" href="#modules">' + P.icon("modules") + "<span>" + e(t("wiz.dn_go")) + "</span></a></div>" + nav();
  };

  /* ---------------- Ereignisse ---------------- */
  const ACT = {
    "radio-flash": radioFlash, "radio-refresh": () => LOAD.stick(), "radio-scan": radioScan, "stick-way": stickWay, "gw-read": gwRead,
    "id-new": idNew, "id-reveal": idReveal, "tx-on": b => txSet(b, true, false), "tx-takeover": b => txSet(b, true, true), "tx-off": b => txSet(b, false, false),
    "gw-quiet": b => gwPassive(b, true), "gw-wake": b => gwPassive(b, false),
    "inv-add": invAdd, "inv-save": b => invSave(b), "se-start": seStart, "se-stop": seStop, "se-accept": seAccept, "se-pick-all": () => { ((W.found && W.found.asking) || []).forEach(a => W.pick.add(a.serial)); redraw(); }, "as-save": asSave, "as-reload": () => LOAD.assign(),
  };
  function init() {
    $("#wiz-steps").addEventListener("click", ev => { const b = ev.target.closest("[data-step]"); if (b) go(+b.dataset.step); });
    $("#wiz-skip").addEventListener("click", () => { P.store.set("skipSetup", "1"); P.emit("inventory"); location.hash = "#modules"; });
    const c = $("#wiz-card");
    c.addEventListener("click", ev => {
      const b = ev.target.closest("button");
      if (!b) return;
      if (b.dataset.go) return go(W.step + +b.dataset.go);
      if (b.dataset.path) return choosePath(b.dataset.path);
      if (b.dataset.adopt) return gwAdopt(b.dataset.adopt);
      if (b.dataset.act && ACT[b.dataset.act]) return ACT[b.dataset.act](b);
      if (!W.inv) return;
      if (b.dataset.addStr != null) { const m = W.inv.mppts[+b.dataset.addStr]; m.strings.push({ name: t("mods.string_n", { n: m.strings.length + 1 }), modules: [] }); return redraw(); }
      if (b.dataset.addMppt != null) { W.inv.mppts.push({ name: t("mods.mppt_n", { n: W.inv.mppts.length + 1 }), strings: [{ name: t("mods.string_n", { n: 1 }), modules: [] }] }); return redraw(); }
      if (b.dataset.delMppt != null) { if (W.inv.mppts[+b.dataset.delMppt].strings.some(s => s.modules.length)) return setMsg("inv", err(t("wiz.del_not_empty"))); W.inv.mppts.splice(+b.dataset.delMppt, 1); return redraw(); }
      if (b.dataset.delStr) { const s = strAt(b.dataset.delStr); if (s.modules.length) return setMsg("inv", err(t("wiz.del_not_empty"))); const [mi, si] = b.dataset.delStr.split(".").map(Number); W.inv.mppts[mi].strings.splice(si, 1); return redraw(); }
      if (b.dataset.sortStr) { strAt(b.dataset.sortStr).modules.sort((x, y) => natural(x.label, y.label)); return redrawInv(); }
      if (b.dataset.delMod) { W.inv.mppts.forEach(m => m.strings.forEach(s => { s.modules = s.modules.filter(x => x.label !== b.dataset.delMod); })); return redrawInv(); }
    });
    c.addEventListener("change", ev => {
      const tg = ev.target;
      if (tg.id === "wz-sn-kind") { W.stickNet = tg.value === "net"; $$("[data-sn]", c).forEach(x => { x.hidden = !W.stickNet; }); }
      if (tg.id === "wz-gw-kind") $$("[data-for]", c).forEach(x => { x.hidden = x.dataset.for !== tg.value; });
      if (tg.dataset.pick) { W.pick[tg.checked ? "add" : "delete"](tg.dataset.pick); const b = $('[data-act="se-accept"]'); if (b) b.disabled = !W.pick.size; return; }
      if (tg.id === "wz-sort") { W.sortBy = tg.value; return redraw(); }
      if (tg.id === "wz-import") return invImport(tg.files && tg.files[0]);
      if (tg.id === "wz-add-str") { W.addTarget = tg.value; const l = $("#wz-add-label"); if (l) l.value = suggestLabel(tg.value); }
      if (tg.matches("[data-move]") && tg.value) moveMod(tg.closest(".s-mod").dataset.lbl, tg.value);
    });
    c.addEventListener("input", ev => {
      const tg = ev.target;
      if (!W.inv) return;
      if (tg.id === "wz-name") W.inv.name = tg.value;
      if (tg.dataset.mpptName != null) W.inv.mppts[+tg.dataset.mpptName].name = tg.value;
      if (tg.dataset.strName) strAt(tg.dataset.strName).name = tg.value;
    });
    c.addEventListener("dragstart", ev => {
      const m = ev.target.closest && ev.target.closest(".s-mod");
      if (!m) return;
      W.dragLabel = m.dataset.lbl;
      m.classList.add("dragging");
      ev.dataTransfer.effectAllowed = "move";
      try { ev.dataTransfer.setData("text/plain", W.dragLabel); } catch (x) { /* ältere Browser */ }
    });
    c.addEventListener("dragend", ev => { const m = ev.target.closest && ev.target.closest(".s-mod"); if (m) m.classList.remove("dragging"); $$(".s-str.drop", c).forEach(x => x.classList.remove("drop")); });
    c.addEventListener("dragover", ev => {
      const z = ev.target.closest && ev.target.closest("[data-drop]");
      if (!z || !W.dragLabel) return;
      ev.preventDefault();
      $$(".s-str.drop", c).forEach(x => { if (x !== z.parentElement) x.classList.remove("drop"); });
      z.parentElement.classList.add("drop");
    });
    c.addEventListener("drop", ev => {
      const z = ev.target.closest && ev.target.closest("[data-drop]");
      if (!z || !W.dragLabel) return;
      ev.preventDefault();
      const before = ev.target.closest(".s-mod");
      const lbl = W.dragLabel;
      W.dragLabel = null;
      moveMod(lbl, z.dataset.drop, before && before.dataset.lbl !== lbl ? before.dataset.lbl : null);
    });
    P.on("lang", () => { if (!$("#view-setup").hidden) render(); });
  }
  function moveMod(label, key, beforeLabel) {
    let x = null;
    W.inv.mppts.forEach(m => m.strings.forEach(s => { const i = s.modules.findIndex(y => y.label === label); if (i >= 0) x = s.modules.splice(i, 1)[0]; }));
    if (!x) return;
    const l = strAt(key).modules;
    const i = beforeLabel ? l.findIndex(y => y.label === beforeLabel) : -1;
    if (i >= 0) l.splice(i, 0, x); else l.push(x);
    redrawInv(label);
  }

  P.setup = {
    init,
    enter(stepId) {
      W.path = P.store.get("wizPath") || W.path;
      if (stepId && steps().includes(stepId)) W.step = steps().indexOf(stepId);
      if (!W.inv) loadInv();
      render();
    },
  };
})();
