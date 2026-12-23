"use strict";
/* Pharos — Raspberry Pi: WLAN/Netzwerk und Uhrzeit (über nmcli / timedatectl). */
(function () {
  const P = window.P;
  const e = v => P.esc(v);
  const Y = { networks: null, picked: "" };

  function netIcon(type) {
    return P.icon(/wifi|wireless/i.test(type) ? "wifi" : /ether/i.test(type) ? "ethernet" : "globe");
  }
  function stateTone(s) {
    if (/^connected|verbunden/i.test(s)) return "ok";
    if (/unavailable|disconnected|unmanaged/i.test(s)) return "";
    return "warn";
  }
  function sigBars(p) { return p >= 75 ? 4 : p >= 50 ? 3 : p >= 25 ? 2 : p > 0 ? 1 : 0; }

  function html() {
    return '<div class="grp-head"><span class="gi">' + P.icon("wifi") + '</span><div><h2 id="grp-title" tabindex="-1">' + e(window.t("sys.title")) + "</h2><p>" + e(window.t("sys.lead")) + "</p></div></div>" +
      '<section class="panel" id="sys-sw" aria-labelledby="sys-sw-h" style="margin-bottom:18px"><div class="panel-head"><div><h3 class="sec-title" id="sys-sw-h">' + e(window.t("sw.title")) + '</h3><p class="sec-sub">' + e(window.t("sw.sub")) + "</p></div><div id=\"sys-sw-band\"></div></div>" +
      '<div id="sys-sw-body"><p class="muted">' + e(window.t("common.loading")) + "</p></div>" +
      '<div style="margin-top:14px;display:flex;gap:16px;flex-wrap:wrap;align-items:flex-end">' +
      '<div class="field" style="min-width:150px;margin:0"><label for="sys-sw-ch">' + e(window.t("sw.channel")) + P.tip(window.t("sw.channel_tip"), window.t("sw.channel")) + '</label><select class="input" id="sys-sw-ch"><option value="stable">' + e(window.t("sw.ch_stable")) + '</option><option value="nightly">' + e(window.t("sw.ch_nightly")) + '</option><option value="off">' + e(window.t("sw.ch_off")) + "</option></select></div>" +
      '<label class="switch"><input type="checkbox" role="switch" id="sys-sw-auto"><span class="switch-ui" aria-hidden="true"></span><span class="switch-txt">' + e(window.t("sw.auto")) + "</span></label>" + P.tip(window.t("sw.auto_tip"), window.t("sw.auto")) +
      '<button type="button" class="btn secondary" id="sys-sw-check" style="margin-left:auto">' + P.icon("search") + "<span>" + e(window.t("sw.check")) + "</span></button></div>" +
      '<div class="result" id="sys-sw-res" aria-live="polite"></div></section>' +
      '<div class="two-col">' +
      '<section class="panel" aria-labelledby="sys-net-h"><div class="panel-head"><div><h3 class="sec-title" id="sys-net-h">' + e(window.t("sys.net")) + '</h3><p class="sec-sub">' + e(window.t("sys.net_sub")) + "</p></div></div>" +
      '<ul class="net-list" id="sys-net"><li class="muted">' + e(window.t("common.loading")) + "</li></ul>" +
      '<div style="margin-top:18px;display:flex;gap:10px;flex-wrap:wrap"><button type="button" class="btn secondary" id="sys-wscan">' + P.icon("search") + "<span>" + e(window.t("sys.wifi_scan")) + "</span></button></div>" +
      '<ul class="wifi-list" id="sys-wifi" style="margin-top:10px"></ul>' +
      '<form class="form-grid" id="sys-wform" style="margin-top:16px" novalidate>' +
      '<div class="field"><label for="sys-ssid">' + e(window.t("sys.ssid")) + P.tip(window.t("sys.ssid_tip"), window.t("sys.ssid")) + '</label><input class="input" id="sys-ssid" autocomplete="off" spellcheck="false" value="' + e(Y.picked) + '"></div>' +
      '<div class="field"><label for="sys-psk">' + e(window.t("sys.psk")) + P.tip(window.t("sys.psk_tip"), window.t("sys.psk")) + '</label><div class="pw-wrap"><input class="input" id="sys-psk" type="password" autocomplete="new-password"><button type="button" class="icon-btn" id="sys-psk-eye" aria-pressed="false" aria-label="' + e(window.t("set.pw_show")) + '">' + P.icon("eye") + "</button></div></div>" +
      '<div><button type="submit" class="btn" id="sys-wconn">' + P.icon("wifi") + "<span>" + e(window.t("sys.connect")) + "</span></button></div></form>" +
      '<div class="result" id="sys-wres" aria-live="polite"></div></section>' +
      '<section class="panel" aria-labelledby="sys-time-h"><div class="panel-head"><div><h3 class="sec-title" id="sys-time-h">' + e(window.t("sys.time")) + '</h3><p class="sec-sub">' + e(window.t("sys.time_sub")) + "</p></div></div>" +
      '<dl class="kv" id="sys-tkv"><div><dt>' + e(window.t("common.loading")) + "</dt><dd></dd></div></dl>" +
      '<form class="form-grid" id="sys-tzform" style="margin-top:18px" novalidate><div class="field"><label for="sys-tz">' + e(window.t("sys.tz")) + P.tip(window.t("sys.tz_tip"), window.t("sys.tz")) + "</label>" +
      '<input class="input" id="sys-tz" list="sys-tz-dl" autocomplete="off" spellcheck="false" placeholder="Europe/Berlin"><datalist id="sys-tz-dl"></datalist></div>' +
      '<div><button type="submit" class="btn secondary" id="sys-tzset">' + e(window.t("sys.tz_set")) + "</button></div></form>" +
      '<div style="display:flex;align-items:center;gap:6px;margin-top:18px"><label class="switch"><input type="checkbox" role="switch" id="sys-ntp"><span class="switch-ui" aria-hidden="true"></span><span class="switch-txt">' + e(window.t("sys.ntp")) + "</span></label>" + P.tip(window.t("sys.ntp_tip"), window.t("sys.ntp")) + "</div>" +
      '<div class="result" id="sys-tres" aria-live="polite"></div></section>' +
      "</div>";
  }

  async function loadNet() {
    const ul = $("#sys-net");
    if (!ul) return;
    try {
      const n = await P.api("/api/system/network");
      if (!n.available) { ul.innerHTML = "<li>" + P.notice("info", e(window.t("sys.nmcli_na"))) + "</li>"; $("#sys-wscan").disabled = true; return; }
      const devs = (n.devices || []).filter(d => !/^(lo|loopback)$/i.test(d.type) && d.device !== "lo");
      ul.innerHTML = devs.length ? devs.map(d =>
        "<li>" + netIcon(d.type) + '<span class="svc-name">' + e(d.device) + "<small>" + e(d.connection || window.t("sys.no_conn")) + "</small></span>" +
        '<span class="pill ' + stateTone(d.state) + '">' + e(d.state) + "</span></li>").join("")
        : '<li class="muted">' + e(window.t("sys.no_devices")) + "</li>";
    } catch (err) {
      ul.innerHTML = '<li class="err-txt">' + e(P.errText(err)) + "</li>";
    }
  }
  function renderWifi() {
    const ul = $("#sys-wifi");
    if (!ul || !Y.networks) return;
    ul.innerHTML = Y.networks.length ? Y.networks.map(n =>
      '<li><button type="button" data-ssid="' + e(n.ssid) + '" aria-pressed="' + (n.ssid === Y.picked) + '">' + P.bars(sigBars(n.signal), sigBars(n.signal) === 1) +
      '<span class="ssid">' + e(n.ssid) + "</span>" +
      (n.in_use ? '<span class="pill ok">' + e(window.t("sys.in_use")) + "</span>" : "") +
      '<span class="sec">' + (n.security && n.security !== "--" ? P.icon("lock", "sm") + e(n.security) : e(window.t("sys.open"))) + "</span></button></li>").join("")
      : '<li class="muted" style="padding:10px 0">' + e(window.t("sys.no_wifi")) + "</li>";
  }
  async function wifiScan(btn) {
    P.busy(btn, true);
    try {
      const r = await P.post("/api/action/wifi_scan", {}, { timeout: 40000 });
      if (!r.available) { $("#sys-wifi").innerHTML = "<li>" + P.notice("info", e(window.t("sys.nmcli_na"))) + "</li>"; }
      else { Y.networks = r.networks || []; renderWifi(); if (r.error) $("#sys-wres").innerHTML = '<p class="err-txt">' + e(r.error) + "</p>"; }
    } catch (err) {
      $("#sys-wifi").innerHTML = '<li class="err-txt">' + e(P.errText(err)) + "</li>";
    }
    P.busy(btn, false);
  }
  async function wifiConnect() {
    const ssid = $("#sys-ssid").value.trim();
    const res = $("#sys-wres");
    if (!ssid) { res.innerHTML = '<p class="err-txt">' + e(window.t("sys.ssid_missing")) + "</p>"; $("#sys-ssid").focus(); return; }
    const ok = await P.confirm({ tone: "caution", title: window.t("sys.connect_t", { ssid }), html: "<p>" + e(window.t("sys.connect_warn")) + "</p>", confirm: window.t("sys.connect") });
    if (!ok) return;
    const btn = $("#sys-wconn");
    P.busy(btn, true);
    try {
      const r = await P.post("/api/action/wifi_connect", { ssid, psk: $("#sys-psk").value }, { timeout: 60000 });
      res.innerHTML = r.ok ? '<p class="ok-txt">' + P.icon("check", "sm") + " " + e(window.t("sys.connected", { ssid: r.ssid || ssid })) + "</p>"
        : '<p class="err-txt">' + e(r.error || r.output || window.t("sys.connect_fail")) + "</p>";
      loadNet();
    } catch (err) {
      res.innerHTML = '<p class="err-txt">' + e(P.errText(err)) + "</p>";
    }
    P.busy(btn, false);
  }

  async function loadTime() {
    const kv = $("#sys-tkv");
    if (!kv) return;
    try {
      const tm = await P.api("/api/system/time");
      if (!tm.available) {
        kv.innerHTML = "<div><dt>" + e(window.t("sys.time")) + "</dt><dd>" + e(window.t("sys.timedatectl_na")) + "</dd></div>";
        $("#sys-ntp").disabled = true;
        return;
      }
      const row = (k, v) => "<div><dt>" + e(window.t(k)) + "</dt><dd>" + e(v) + "</dd></div>";
      kv.innerHTML = row("sys.tz", tm.timezone || "–") + row("sys.local", tm.local_time || "–") +
        row("sys.ntp", tm.ntp ? window.t("common.on") : window.t("common.off")) +
        row("sys.synced", tm.ntp_synced ? window.t("common.yes") : window.t("common.no"));
      const tz = $("#sys-tz");
      if (tz && !tz.value && tm.timezone) tz.value = tm.timezone;
      $("#sys-ntp").checked = !!tm.ntp;
    } catch (err) {
      kv.innerHTML = "<div><dt>" + e(window.t("sys.time")) + '</dt><dd class="err-txt">' + e(P.errText(err)) + "</dd></div>";
    }
  }
  function fillZones() {
    const dl = $("#sys-tz-dl");
    if (!dl) return;
    let zones = [];
    try { if (Intl.supportedValuesOf) zones = Intl.supportedValuesOf("timeZone"); } catch (err) { zones = []; }
    if (!zones.length) zones = ["Europe/Berlin", "Europe/Vienna", "Europe/Zurich", "Europe/Amsterdam", "Europe/London", "Europe/Paris", "UTC"];
    dl.innerHTML = zones.map(z => '<option value="' + e(z) + '"></option>').join("");
  }
  async function setTz() {
    const tz = $("#sys-tz").value.trim();
    const res = $("#sys-tres");
    if (!tz) { res.innerHTML = '<p class="err-txt">' + e(window.t("sys.tz_missing")) + "</p>"; return; }
    const btn = $("#sys-tzset");
    P.busy(btn, true);
    try {
      const r = await P.post("/api/action/set_timezone", { timezone: tz });
      res.innerHTML = r.ok ? '<p class="ok-txt">' + P.icon("check", "sm") + " " + e(window.t("sys.tz_done", { tz: r.timezone || tz })) + "</p>" : '<p class="err-txt">' + e(r.error || r.output || window.t("err.unknown")) + "</p>";
      loadTime();
    } catch (err) {
      res.innerHTML = '<p class="err-txt">' + e(P.errText(err)) + "</p>";
    }
    P.busy(btn, false);
  }
  async function setNtp(on) {
    const res = $("#sys-tres");
    try {
      const r = await P.post("/api/action/set_ntp", { enabled: on });
      res.innerHTML = r.ok ? '<p class="ok-txt">' + P.icon("check", "sm") + " " + e(window.t(on ? "sys.ntp_on" : "sys.ntp_off")) + "</p>" : '<p class="err-txt">' + e(r.error || r.output || window.t("err.unknown")) + "</p>";
    } catch (err) {
      res.innerHTML = '<p class="err-txt">' + e(P.errText(err)) + "</p>";
    }
    loadTime();
  }

  // ---- Pharos-Software: Update aus GitHub-Release
  let swPoll = null;
  function swStateText(st) {
    const map = { starting: "sw.st_starting", downloading: "sw.st_downloading", verifying: "sw.st_verifying",
      installing: "sw.st_installing", done: "sw.st_done", failed: "sw.st_failed" };
    return window.t(map[st] || "sw.st_idle");
  }
  function renderUpd(d) {
    const body = $("#sys-sw-body"), band = $("#sys-sw-band");
    if (!body) return;
    const cfg = d.config || {}, chk = d.check || {}, st = d.status || {};
    const ch = $("#sys-sw-ch"), au = $("#sys-sw-auto");
    if (ch && document.activeElement !== ch) ch.value = cfg.channel || "stable";
    if (au) { au.checked = !!cfg.auto && !d.container; au.disabled = !!d.container; }
    const cur = st.current || chk.current || "–";
    let rows = "<dl class=\"kv\"><div><dt>" + e(window.t("sw.current")) + "</dt><dd>" + e(cur) + "</dd></div>";
    if (chk.latest) rows += "<div><dt>" + e(window.t("sw.latest")) + "</dt><dd>" + e(chk.latest) +
      (chk.html_url ? ' <a href="' + e(chk.html_url) + '" target="_blank" rel="noopener">' + e(window.t("sw.changelog")) + "</a>" : "") + "</dd></div>";
    rows += "</dl>";
    // Zustand der laufenden/letzten Installation
    let note = "";
    if (["starting", "downloading", "verifying", "installing"].indexOf(st.state) >= 0)
      note = P.notice("info", '<span class="spin"></span> ' + e(swStateText(st.state)) + (st.tag ? " (" + e(st.tag) + ")" : ""));
    else if (st.state === "done")
      note = P.notice("ok", e(window.t("sw.updated", { v: st.installed || cur })));
    else if (st.state === "failed")
      note = P.notice("warn", e(window.t("sw.failed") + ": " + (st.error || "")));
    // Pruefergebnis / Aktion
    let act = "";
    if (chk.channel === "off") act = '<p class="muted">' + e(window.t("sw.off_hint")) + "</p>";
    else if (chk.error) {
      const msg = chk.error === "private_or_missing" ? window.t("sw.err_private")
        : chk.error === "auth" ? window.t("sw.err_auth")
        : chk.error === "network" ? window.t("sw.err_network") : (chk.detail || window.t("err.unknown"));
      act = P.notice("warn", e(msg));
    } else if (chk.available && d.container) {
      act = P.notice("info", e(window.t("sw.container")) + '<br><code>docker compose pull &amp;&amp; docker compose up -d</code>');
    } else if (chk.available) {
      const busyNow = ["starting", "downloading", "verifying", "installing"].indexOf(st.state) >= 0;
      act = '<button type="button" class="btn" id="sys-sw-apply"' + (busyNow ? " disabled" : "") + ">" + P.icon("refresh") + "<span>" + e(window.t("sw.update")) + "</span></button>";
    } else if (chk.checked_at) act = '<p class="ok-txt">' + P.icon("check", "sm") + " " + e(window.t("sw.uptodate")) + "</p>";
    body.innerHTML = rows + (note ? '<div style="margin-top:10px">' + note + "</div>" : "") + (act ? '<div style="margin-top:12px">' + act + "</div>" : "");
    if (band) band.innerHTML = chk.available ? '<span class="pill warn">' + e(window.t("sw.badge")) + "</span>" : "";
    const ap = $("#sys-sw-apply");
    if (ap) ap.addEventListener("click", applyUpd);
    // Automatisch weiter pollen, solange eine Installation laeuft
    const running = ["starting", "downloading", "verifying", "installing"].indexOf(st.state) >= 0;
    if (running && !swPoll) swPoll = setInterval(loadUpd, 3000);
    if (!running && swPoll) { clearInterval(swPoll); swPoll = null; }
  }
  async function loadUpd() {
    try { renderUpd(await P.api("/api/update", { timeout: 12000 })); }
    catch (err) { const b = $("#sys-sw-body"); if (b) b.innerHTML = '<p class="err-txt">' + e(P.errText(err)) + "</p>"; }
  }
  async function checkUpd(btn) {
    P.busy(btn, true);
    try { await P.post("/api/action/update_check", {}, { timeout: 15000 }); await loadUpd(); }
    catch (err) { $("#sys-sw-res").innerHTML = '<p class="err-txt">' + e(P.errText(err)) + "</p>"; }
    P.busy(btn, false);
  }
  async function applyUpd(ev) {
    const ok = await P.confirm({ tone: "caution", title: window.t("sw.confirm_t"),
      html: "<p>" + e(window.t("sw.confirm_warn")) + "</p>", confirm: window.t("sw.update") });
    if (!ok) return;
    const btn = ev.currentTarget;
    P.busy(btn, true);
    try {
      const r = await P.post("/api/action/update_apply", { confirm: true }, { timeout: 20000 });
      if (!r.ok) $("#sys-sw-res").innerHTML = '<p class="err-txt">' + e(window.t("sw.start_fail") + ": " + (r.detail || r.error || "")) + "</p>";
      else $("#sys-sw-res").innerHTML = "";
      await loadUpd();
    } catch (err) { $("#sys-sw-res").innerHTML = '<p class="err-txt">' + e(P.errText(err)) + "</p>"; }
    P.busy(btn, false);
  }
  async function saveUpdCfg(patch) {
    try { renderUpd({ config: await P.post("/api/update/config", patch), check: {}, status: {} }); await loadUpd(); }
    catch (err) { $("#sys-sw-res").innerHTML = '<p class="err-txt">' + e(P.errText(err)) + "</p>"; }
  }

  function render(box) {
    if (swPoll) { clearInterval(swPoll); swPoll = null; }
    box.innerHTML = html();
    loadUpd();
    $("#sys-sw-check").addEventListener("click", ev => checkUpd(ev.currentTarget));
    $("#sys-sw-ch").addEventListener("change", ev => saveUpdCfg({ channel: ev.target.value }));
    $("#sys-sw-auto").addEventListener("change", ev => saveUpdCfg({ auto: ev.target.checked }));
    fillZones();
    renderWifi();
    loadNet();
    loadTime();
    $("#sys-wscan").addEventListener("click", ev => wifiScan(ev.currentTarget));
    $("#sys-wifi").addEventListener("click", ev => {
      const b = ev.target.closest("[data-ssid]");
      if (!b) return;
      Y.picked = b.dataset.ssid;
      $("#sys-ssid").value = Y.picked;
      renderWifi();
      $("#sys-psk").focus();
    });
    $("#sys-wform").addEventListener("submit", ev => { ev.preventDefault(); wifiConnect(); });
    $("#sys-psk-eye").addEventListener("click", ev => {
      const inp = $("#sys-psk"), b = ev.currentTarget, on = inp.type === "password";
      inp.type = on ? "text" : "password";
      b.setAttribute("aria-pressed", String(on));
      b.setAttribute("aria-label", window.t(on ? "set.pw_hide" : "set.pw_show"));
      b.innerHTML = P.icon(on ? "eye-off" : "eye");
    });
    $("#sys-tzform").addEventListener("submit", ev => { ev.preventDefault(); setTz(); });
    $("#sys-ntp").addEventListener("change", ev => setNtp(ev.target.checked));
  }

  P.system = { render };
})();
