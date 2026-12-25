"use strict";
/* Pharos — Diagnose: Funknetz, Rohwerte aller Module, Funk je Modul, Funkstick, Verbindung. */
(function () {
  const P = window.P;
  const e = v => P.esc(v);
  const natural = (a, b) => String(a).localeCompare(String(b), undefined, { numeric: true });
  const G = { built: false, topoSig: "", mode: P.store.get("diag_mesh", "graph"), sortKey: "label", sortDir: 1 };

  const COLS = [
    ["label", "diag.c_module", false], ["string", "diag.c_string", false], ["pin", "val.pin", true, "W", 1], ["vin", "val.vin", true, "V", 2],
    ["iin", "val.iin", true, "A", 2], ["vout", "val.vout", true, "V", 2], ["temp", "val.temp", true, "°C", 1], ["pwm", "val.pwm", true, "", 0],
    ["rssi", "val.rssi", true, "", 0], ["status", "val.stat", true, "", 0], ["flags", "val.flags", true, "", 0],
  ];

  function shell() {
    return '<section class="panel" aria-labelledby="dg-mesh-h"><div class="panel-head"><div><h2 class="sec-title" id="dg-mesh-h">' + e(window.t("mesh.title")) + "</h2>" +
      '<p class="sec-sub">' + e(window.t("mesh.sub")) + '</p></div><div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap"><span id="dg-mesh-badge"></span>' +
      '<div class="seg" role="radiogroup" aria-label="' + e(window.t("mesh.mode_label")) + '">' +
      '<label><input type="radio" name="dg-mode" value="graph"' + (G.mode === "graph" ? " checked" : "") + "><span>" + P.icon("mesh", "sm") + e(window.t("mesh.mode_graph")) + "</span></label>" +
      '<label><input type="radio" name="dg-mode" value="list"' + (G.mode === "list" ? " checked" : "") + "><span>" + P.icon("list", "sm") + e(window.t("mesh.mode_list")) + "</span></label></div></div></div>" +
      '<div class="mesh-wrap"><div id="dg-mesh"></div><aside class="mesh-side" id="dg-mesh-side"></aside></div><p class="sec-sub mesh-hint" id="dg-mesh-hint">' + e(window.t("mesh.zoomhint")) + '</p></section>' +
      '<section class="panel" aria-labelledby="dg-tbl-h"><div class="panel-head"><div><h2 class="sec-title" id="dg-tbl-h">' + e(window.t("diag.values")) + '</h2><p class="sec-sub">' + e(window.t("diag.values_sub")) + "</p></div></div>" +
      '<div class="table-wrap" id="dg-tbl"></div></section>' +
      '<section class="panel" aria-labelledby="dg-nodes-h"><div class="panel-head"><div><h2 class="sec-title" id="dg-nodes-h">' + e(window.t("diag.nodes")) + '</h2><p class="sec-sub">' + e(window.t("diag.nodes_sub")) + "</p></div></div>" +
      '<div class="table-wrap" id="dg-nodes"></div></section>' +
      '<div class="two-col">' +
      '<section class="panel" aria-labelledby="dg-gw-h"><div class="panel-head"><div><h2 class="sec-title" id="dg-gw-h">' + e(window.t("gw.title")) + '</h2><p class="sec-sub">' + e(window.t("diag.gw_sub")) + "</p></div></div>" +
      '<dl class="kv" id="dg-gw"></dl><details class="raw-d" style="margin-top:12px"><summary>' + e(window.t("common.raw")) + '</summary><pre class="raw" id="dg-gw-raw"></pre></details></section>' +
      '<section class="panel" aria-labelledby="dg-conn-h"><div class="panel-head"><div><h2 class="sec-title" id="dg-conn-h">' + e(window.t("diag.conn")) + '</h2><p class="sec-sub">' + e(window.t("diag.conn_sub")) + "</p></div></div>" +
      '<dl class="kv" id="dg-conn"></dl><div style="margin-top:14px"><button type="button" class="btn secondary sm" id="dg-ping">' + P.icon("pulse", "sm") + "<span>" + e(window.t("diag.ping")) + '</span></button></div><div class="result" id="dg-ping-res" aria-live="polite"></div></section>' +
      "</div>";
  }

  function colorOf(label) {
    const r = P.modules.rec(label);
    if (!r.live) return { fill: "var(--navy)", ink: "#C9D2E3" };
    const peak = Math.max(100, Math.ceil((+P.store.get("mods_peak", 0) || 0) / 50) * 50);
    const f = P.fmt.isNum(r.pin) ? P.clamp(+r.pin / peak, 0, 1) : 0;
    return { fill: P.modules.faceColor(f), ink: P.modules.faceInk(f) };
  }

  function renderMesh() {
    const topo = P.data.topology || {};
    const box = $("#dg-mesh");
    if (!box) return;
    const hint = $("#dg-mesh-hint"); if (hint) hint.hidden = G.mode !== "graph";
    $("#dg-mesh-badge").innerHTML = P.data.topoSample ? '<span class="pill sample">' + e(window.t("common.sample")) + "</span>" : "";
    const T = P.mesh.tree(topo);
    const sig = G.mode + JSON.stringify(topo) + P.i18n.lang;
    if (sig !== G.topoSig) {
      G.topoSig = sig;
      if (G.mode === "graph") {
        P.mesh.render(box, topo, { colorOf, onOpen: (l, el) => P.modules.open(l, el) });
      } else {
        const rows = T.labels.slice().sort(natural).map(l => {
          const p = topo[l];
          const via = !p ? window.t("mesh.unknown") : String(p).startsWith("@") ? window.t("mesh.direct") : window.t("mesh.via", { p });
          const d = T.depth[l];
          return "<tr><td><button type=\"button\" class=\"row-link\" data-open=\"" + e(l) + "\">" + e(l) + "</button></td><td>" + e(via) + '</td><td class="num">' + e(d == null ? "–" : d) + "</td></tr>";
        }).join("");
        box.innerHTML = rows ? '<div class="table-wrap"><table class="tbl"><thead><tr><th scope="col">' + e(window.t("diag.c_module")) + '</th><th scope="col">' + e(window.t("val.parent")) + '</th><th scope="col" class="num">' + e(window.t("mesh.c_hops")) + "</th></tr></thead><tbody>" + rows + "</tbody></table></div>"
          : '<div class="chart-empty">' + e(window.t("mesh.empty")) + "</div>";
      }
    } else if (G.mode === "graph") {
      $$(".mesh-node", box).forEach(n => {
        const c = colorOf(n.dataset.node);
        n.querySelector("circle").style.fill = c.fill;
        n.querySelector("text").style.fill = c.ink;
      });
    }
    const direct = T.labels.filter(l => T.depth[l] === 1).length;
    const stat = (k, v) => '<div class="mesh-stat"><span>' + e(window.t(k)) + "</span><b>" + e(v) + "</b></div>";
    $("#dg-mesh-side").innerHTML = T.labels.length
      ? "<div>" + stat("mesh.s_nodes", T.labels.length) + stat("mesh.s_direct", direct) + stat("mesh.s_max", T.maxDepth) + stat("mesh.s_gw", T.gws.length) + (T.orphans.length ? stat("mesh.s_orphans", T.orphans.length) : "") + "</div>" +
        '<p class="muted" style="font-size:14px">' + e(window.t("mesh.explain")) + "</p>"
      : "";
  }

  function renderTable() {
    const box = $("#dg-tbl");
    if (!box) return;
    const lay = P.modules.layout();
    const labels = lay.order;
    if (!labels.length) { box.innerHTML = '<p class="muted" style="padding:16px">' + e(window.t("diag.no_modules")) + "</p>"; return; }
    const rows = labels.map(l => { const r = P.modules.rec(l); r.string = r.where ? r.where.string : ""; return r; });
    const k = G.sortKey, dir = G.sortDir;
    rows.sort((a, b) => {
      const x = a[k], y = b[k];
      if (P.fmt.isNum(x) && P.fmt.isNum(y)) return (x - y) * dir;
      if (x == null || x === "") return 1;
      if (y == null || y === "") return -1;
      return natural(x, y) * dir;
    });
    const head = COLS.map(c => {
      const sorted = c[0] === k;
      return '<th scope="col"' + (c[2] ? ' class="num"' : "") + (sorted ? ' aria-sort="' + (dir > 0 ? "ascending" : "descending") + '"' : "") + '><button type="button" class="sort-btn" data-sort="' + c[0] + '">' + e(window.t(c[1])) + (c[3] ? " (" + e(c[3]) + ")" : "") +
        (sorted ? P.icon(dir > 0 ? "chev-down" : "chev-down", "sm").replace("<svg", dir > 0 ? "<svg" : '<svg style="transform:rotate(180deg)"') : "") + "</button></th>";
    }).join("");
    const body = rows.map(r => "<tr>" + COLS.map(c => {
      if (c[0] === "label") return '<td><button type="button" class="row-link" data-open="' + e(r.label) + '">' + e(r.label) + "</button></td>";
      if (!c[2]) return "<td>" + e(r[c[0]] || "–") + "</td>";
      const v = r[c[0]];
      return '<td class="num">' + e(r.live && P.fmt.isNum(v) ? P.fmt.num(v, c[4]) : "–") + "</td>";
    }).join("") + "</tr>").join("");
    box.innerHTML = '<table class="tbl"><thead><tr>' + head + "</tr></thead><tbody>" + body + "</tbody></table>";
  }

  function renderGw() {
    const snap = P.data.snap || {}, gw = snap.gateway || {}, ms = P.data.meshStatus || {};
    const row = (k, v) => "<div><dt>" + e(window.t(k)) + "</dt><dd>" + e(v == null || v === "" ? "–" : v) + "</dd></div>";
    const pv = P.modules.pvState();
    $("#dg-gw").innerHTML = row("gw.state", !P.data.online ? window.t("conn.offline") : snap.connected ? window.t("gw.connected") : window.t("gw.disconnected")) +
      row("gw.version", P.fwText(gw.version)) + row("gw.channel", gw.channel) +
      row("gw.sending", gw.sending ? window.t("gw.sending_on") : gw.armed ? window.t("gw.sending_armed") : window.t("gw.sending_off")) +
      row("gw.pv", pv === true ? window.t("pv.is_on") : pv === false ? window.t("pv.is_off") : window.t("pv.unknown")) +
      row("diag.seated", ms.seated) + (gw.error ? row("gw.error", gw.error) : "");
    $("#dg-gw-raw").textContent = JSON.stringify({ gateway: gw, network: ms }, null, 2);
    const base = (P.API || location.origin) + "/api";
    $("#dg-conn").innerHTML = row("diag.api", base) + row("diag.last_poll", P.fmt.isNum(snap.last_poll) ? P.fmt.timeSec(snap.last_poll) + " (" + P.fmt.ago(snap.last_poll) + ")" : null) +
      row("diag.modules_n", snap.module_count) + row("diag.history_n", P.data.history && P.data.history.history ? P.data.history.history.length : null);
  }

  /* Funk je Modul: Kurznummer, Platz im Netz, Empfang am Stick, letzte Meldung, Firmware. */
  const NODE_COLS = [["label", "diag.c_module"], ["short_id", "diag.n_short"], ["depth", "diag.n_depth"], ["heard_dbm", "diag.n_dbm"], ["age_s", "diag.n_age"], ["version", "diag.n_version"]];
  function renderNodes() {
    const box = $("#dg-nodes");
    if (!box) return;
    const nodes = P.data.nodes || {};
    const keys = Object.keys(nodes).sort(natural);
    if (!keys.length) { box.innerHTML = '<p class="muted" style="padding:16px">' + e(window.t("diag.nodes_none")) + "</p>"; return; }
    const cell = (n, k, key) => k === "label" ? (n.assigned ? key : window.t("diag.n_unassigned") + " " + (n.serial || "")) :
      k === "age_s" ? (P.fmt.isNum(n.age_s) ? window.t("diag.n_age_v", { s: Math.round(n.age_s) }) : "–") :
      k === "depth" ? (n.depth == null ? window.t("diag.n_not_joined") : n.depth === 1 ? window.t("mesh.direct") : window.t("diag.n_hops", { n: n.depth })) :
      (n[k] == null || n[k] === "" ? "–" : String(n[k]));
    box.innerHTML = '<table class="tbl"><thead><tr>' + NODE_COLS.map(c => '<th scope="col">' + e(window.t(c[1])) + "</th>").join("") + "</tr></thead><tbody>" +
      keys.map(key => "<tr>" + NODE_COLS.map(c => "<td>" + e(cell(nodes[key], c[0], key)) + "</td>").join("") + "</tr>").join("") + "</tbody></table>";
  }

  function build() {
    const root = $("#diag");
    root.innerHTML = shell();
    G.built = true;
    G.topoSig = "";
  }

  function refresh() {
    if ($("#view-diag").hidden) return;
    if (!G.built) build();
    renderMesh();
    renderTable();
    renderNodes();
    renderGw();
  }

  function init() {
    const root = $("#diag");
    root.addEventListener("change", ev => {
      if (ev.target.name === "dg-mode") { G.mode = ev.target.value; P.store.set("diag_mesh", G.mode); G.topoSig = ""; renderMesh(); }
    });
    root.addEventListener("click", async ev => {
      const o = ev.target.closest("[data-open]");
      if (o) { P.modules.open(o.dataset.open, o); return; }
      const s = ev.target.closest("[data-sort]");
      if (s) {
        if (G.sortKey === s.dataset.sort) G.sortDir *= -1; else { G.sortKey = s.dataset.sort; G.sortDir = s.dataset.sort === "label" || s.dataset.sort === "string" ? 1 : -1; }
        renderTable();
        const nb = root.querySelector('[data-sort="' + G.sortKey + '"]');
        if (nb) nb.focus();
        return;
      }
      const p = ev.target.closest("#dg-ping");
      if (p) {
        const t0 = performance.now();
        P.busy(p, true);
        try {
          await P.api("/api/health", { timeout: 5000 });
          $("#dg-ping-res").innerHTML = '<p class="ok-txt">' + P.icon("check", "sm") + " " + e(window.t("diag.ping_ok", { ms: Math.round(performance.now() - t0) })) + "</p>";
        } catch (err) {
          $("#dg-ping-res").innerHTML = '<p class="err-txt">' + e(P.errText(err)) + "</p>";
        }
        P.busy(p, false);
      }
    });
    P.on("state", refresh);
    P.on("meshstatus", () => { if (G.built && !$("#view-diag").hidden) renderGw(); });
    P.on("nodes", () => { if (G.built && !$("#view-diag").hidden) renderNodes(); });
    P.on("topology", () => { G.topoSig = ""; refresh(); });
    P.on("lang", () => { G.built = false; refresh(); });
  }

  P.diag = { init, enter() { refresh(); } };
})();
