"use strict";
/* Pharos — Modulansicht: jedes Modul einzeln, angeordnet wie verbaut (MPPT -> String -> Modul). */
(function () {
  const P = window.P;
  const M = P.modules = {};
  const natural = (a, b) => String(a).localeCompare(String(b), undefined, { numeric: true });

  let sortMode = P.store.get("mods_sort", "physical");
  let filter = P.store.get("mods_filter", "");
  let lastSig = "";
  let layout = { derived: false, mppts: [], order: [], where: {} };
  let shownOrder = [];
  let introTimer = null;
  let sheetLabel = null;
  let sheetOpener = null;
  let sortEpoch = 0;

  /* ---------------- Sonnenrampe: Nachtblau -> Bernstein ---------------- */
  const RAMP = [[0, [24, 35, 63]], [0.3, [46, 61, 102]], [0.55, [107, 103, 119]], [0.8, [195, 145, 63]], [1, [247, 183, 51]]];
  function faceColor(f) {
    f = P.clamp(f, 0, 1);
    for (let i = 1; i < RAMP.length; i++) {
      if (f <= RAMP[i][0]) {
        const [a, ca] = RAMP[i - 1], [b, cb] = RAMP[i];
        const k = (f - a) / (b - a);
        return "rgb(" + ca.map((c, j) => Math.round(c + (cb[j] - c) * k)).join(",") + ")";
      }
    }
    return "rgb(247,183,51)";
  }
  const faceInk = f => (f > 0.6 ? "#1B1A24" : "#F4F7FC");
  M.faceColor = faceColor;
  M.faceInk = faceInk;

  /* ---------------- Anordnung aus dem Inventar ---------------- */
  function buildLayout() {
    const inv = P.data.inventory;
    const live = Object.keys((P.data.snap && P.data.snap.modules) || {});
    let mppts = [];
    let derived = false;
    const hasInv = inv && Array.isArray(inv.mppts) && inv.mppts.some(m => (m.strings || []).some(s => (s.modules || []).length));
    if (hasInv) {
      mppts = inv.mppts.map((m, i) => ({
        name: m.comments || window.t("mods.mppt_n", { n: i + 1 }),
        strings: (m.strings || []).map((s, j) => ({
          name: s.comments || window.t("mods.string_n", { n: j + 1 }),
          key: i + "." + j,
          modules: (s.modules || []).map(x => ({ label: x.label, id: x.id, type: x.type })),
        })),
      }));
    } else if (live.length) {
      derived = true;
      const groups = {};
      live.slice().sort(natural).forEach(l => {
        const k = ((String(l).match(/^[A-Za-z]+/) || ["?"])[0]).toUpperCase();
        (groups[k] = groups[k] || []).push({ label: l });
      });
      mppts = Object.keys(groups).sort().map((k, i) => ({
        name: window.t("mods.mppt_n", { n: i + 1 }),
        strings: [{ name: window.t("mods.string_letter", { s: k }), key: i + ".0", modules: groups[k] }],
      }));
    }
    const known = new Set();
    mppts.forEach(m => m.strings.forEach(s => s.modules.forEach(x => known.add(x.label))));
    const extra = live.filter(l => !known.has(l)).sort(natural);
    if (extra.length) {
      mppts.push({ name: window.t("mods.unassigned"), extra: true,
        strings: [{ name: window.t("mods.unassigned_str"), key: "x", modules: extra.map(l => ({ label: l })) }] });
    }
    const where = {}, order = [];
    mppts.forEach((m, mi) => m.strings.forEach(s => s.modules.forEach((x, pos) => {
      where[x.label] = { mppt: m.name, mi, string: s.name, key: s.key, pos: pos + 1, count: s.modules.length, mod: x };
      order.push(x.label);
    })));
    return { derived, hasInv, mppts, order, where };
  }
  M.layout = () => buildLayout();

  /* ---------------- Werte eines Moduls ---------------- */
  const pick = (...v) => { for (const x of v) if (x !== undefined && x !== null && x !== "") return x; return null; };
  function rec(label) {
    const snap = P.data.snap || {};
    const live = (snap.modules || {})[label] || null;
    const w = layout.where[label] || null;
    const node = (P.data.nodes || {})[label] || {};
    const l = live || {};
    const num = P.fmt.isNum;
    // Werte können einzeln null sein (Modul noch nicht gehört) -> "–" und Status "keine Daten"
    const has = !!live && (num(l.pin) || num(l.vin) || num(l.vout) || num(l.iin));
    const ts = pick(l.ts, l.last_seen);
    const age = num(ts) ? Date.now() / 1000 - ts : null;
    return {
      label, live, has, where: w, node, ts, age, old: age !== null && age > 300,
      pin: pick(l.pin), vin: pick(l.vin), vout: pick(l.vout), iin: pick(l.iin),
      temp: pick(l.temp), rssi: pick(l.rssi, node.heard_dbm),
      pwm: pick(l.pwm), stat: pick(l.status, l.stat), flags: pick(l.flags, l.Flags, node.flags),
      short_id: pick(l.short_id, node.short_id), serial: pick(node.serial, w && w.mod.id),
      fw: pick(node.version, l.version),
      address: pick(node.address),
      type: pick(w && w.mod.type, l.type), parent: P.data.topology ? P.data.topology[label] : undefined,
    };
  }
  M.rec = label => { if (!layout.where[label]) layout = buildLayout(); return rec(label); };

  /** RSSI -> 0..4 Balken. Gemeldet werden Rohwerte 0..255 (höher = besser); negative Werte = dBm. */
  function sigBars(v) {
    if (!P.fmt.isNum(v)) return null;
    v = +v;
    if (v < 0) return v >= -65 ? 4 : v >= -75 ? 3 : v >= -85 ? 2 : v > -100 ? 1 : 0;
    return v >= 120 ? 4 : v >= 90 ? 3 : v >= 60 ? 2 : v > 0 ? 1 : 0;
  }
  M.sigBars = sigBars;

  function isStale() {
    const s = P.data.snap;
    if (!s || !P.data.online) return true;
    return P.fmt.isNum(s.last_poll) && (Date.now() / 1000 - s.last_poll) > 180;
  }

  function scaleMax() {
    const mods = (P.data.snap && P.data.snap.modules) || {};
    let obs = 0;
    Object.values(mods).forEach(m => { if (P.fmt.isNum(m.pin) && +m.pin > obs) obs = +m.pin; });
    let peak = +P.store.get("mods_peak", 0) || 0;
    if (obs > peak) { peak = obs; P.store.set("mods_peak", Math.round(obs)); }
    return Math.max(100, Math.ceil(peak / 50) * 50);
  }

  function medians() {
    const by = {};
    layout.order.forEach(l => {
      const w = layout.where[l], m = ((P.data.snap || {}).modules || {})[l];
      if (m && P.fmt.isNum(m.pin)) (by[w.key] = by[w.key] || []).push(+m.pin);
    });
    const out = {};
    Object.keys(by).forEach(k => {
      const a = by[k].sort((x, y) => x - y);
      out[k] = a.length ? (a.length % 2 ? a[(a.length - 1) / 2] : (a[a.length / 2 - 1] + a[a.length / 2]) / 2) : 0;
    });
    return out;
  }

  /** ok | warn | nodata, mit Begründung in Klartext. */
  function status(r, med, stale) {
    if (!r.has) return { k: "nodata", text: window.t("st.nodata"), why: [window.t("st.nodata_why")] };
    if (r.old) return { k: "nodata", text: window.t("st.stale"), why: [window.t("st.stale_mod", { ago: P.fmt.ago(r.ts) })] };
    if (stale) return { k: "nodata", text: window.t("st.stale"), why: [window.t("st.stale_why")] };
    const why = [];
    const m = r.where ? med[r.where.key] : 0;
    if (m > 25 && P.fmt.isNum(r.pin) && +r.pin < m * 0.5) {
      why.push(window.t("st.low", { pct: Math.round((1 - r.pin / m) * 100), string: r.where.string }));
    }
    if (P.fmt.isNum(r.temp) && +r.temp >= 75) why.push(window.t("st.hot", { t: P.fmt.num(r.temp, 0) }));
    if (sigBars(r.rssi) === 1) why.push(window.t("st.weak"));
    return why.length ? { k: "warn", text: window.t("st.warn"), why } : { k: "ok", text: window.t("st.ok"), why: [] };
  }
  M.status = function (label) {
    layout = layout.order.length ? layout : buildLayout();
    return status(rec(label), medians(), isStale());
  };

  /* ---------------- Aufbau ---------------- */
  function cardHTML(label, i, tag) {
    const e = P.esc;
    return '<li class="mc" data-label="' + e(label) + '">' +
      '<button type="button" class="mc-btn" data-open="' + e(label) + '">' +
      '<span class="mc-face" style="--i:' + i + '">' +
      '<span class="mc-head"><span><span class="mc-label">' + e(label) + "</span>" + (tag ? '<span class="mc-tag" style="display:block">' + e(tag) + "</span>" : "") + "</span>" +
      '<span class="st" data-st></span></span>' +
      '<span class="mc-pw"><span class="fig" data-pw>–</span><span class="u" data-pwu>W</span></span>' +
      '<span class="mc-bar"><i></i></span>' +
      "</span>" +
      '<span class="mc-vals">' +
      '<span class="mc-v"><span class="k">' + e(window.t("card.vin")) + '</span><span class="v fig" data-vin>–</span></span>' +
      '<span class="mc-v"><span class="k">' + e(window.t("card.vout")) + '</span><span class="v fig" data-vout>–</span></span>' +
      '<span class="mc-v"><span class="k">' + e(window.t("card.temp")) + '</span><span class="v fig" data-temp>–</span></span>' +
      '<span class="mc-v"><span class="k">' + e(window.t("card.signal")) + '</span><span class="v" data-sig>' + P.bars(0) + "</span></span>" +
      "</span></button></li>";
  }

  function fillFilter() {
    const sel = $("#mods-filter");
    const opts = ['<option value="">' + P.esc(window.t("mods.filter_all")) + "</option>"];
    layout.mppts.forEach(m => m.strings.forEach(s => {
      opts.push('<option value="' + P.esc(s.key) + '">' + P.esc(m.extra ? s.name : window.t("mods.filter_item", { string: s.name, mppt: m.name })) + "</option>");
    }));
    sel.innerHTML = opts.join("");
    if (![...sel.options].some(o => o.value === filter)) filter = "";
    sel.value = filter;
    sel.hidden = layout.order.length === 0 || layout.mppts.reduce((n, m) => n + m.strings.length, 0) < 2;
  }

  function sortedLabels(med, stale) {
    let labels = layout.order.filter(l => !filter || layout.where[l].key === filter);
    if (sortMode === "power") {
      labels = labels.slice().sort((a, b) => {
        const ra = rec(a), rb = rec(b);
        return (P.fmt.isNum(rb.pin) ? +rb.pin : -1) - (P.fmt.isNum(ra.pin) ? +ra.pin : -1) || natural(a, b);
      });
    } else if (sortMode === "problems") {
      const rank = { nodata: 0, warn: 1, ok: 2 };
      labels = labels.slice().sort((a, b) => {
        const ra = rec(a), rb = rec(b);
        const sa = status(ra, med, stale), sb = status(rb, med, stale);
        return rank[sa.k] - rank[sb.k] || (P.fmt.isNum(ra.pin) ? +ra.pin : -1) - (P.fmt.isNum(rb.pin) ? +rb.pin : -1) || natural(a, b);
      });
    }
    return labels;
  }

  function build(med, stale) {
    const box = $("#mods");
    const note = $("#mods-note");
    if (!layout.order.length) {
      shownOrder = [];
      const offline = !P.data.online && P.data.everOnline !== true;
      box.innerHTML = '<div class="mods-empty">' +
        "<h2>" + P.esc(window.t(offline ? "mods.offline_title" : "mods.empty_title")) + "</h2>" +
        "<p>" + P.esc(window.t(offline ? "mods.offline_text" : "mods.empty_text")) + "</p>" +
        (offline ? "" : '<a class="btn" href="#setup">' + P.icon("flag") + "<span>" + P.esc(window.t("mods.empty_cta")) + "</span></a>") +
        "</div>";
      note.innerHTML = "";
      return;
    }
    note.innerHTML = layout.derived
      ? P.notice("info", P.esc(window.t("mods.derived_note")) + ' <a href="#setup">' + P.esc(window.t("mods.derived_link")) + "</a>") + "<div style=\"height:16px\"></div>"
      : "";
    let html = "";
    let i = 0;
    if (sortMode === "physical") {
      shownOrder = [];
      layout.mppts.forEach((m, mi) => {
        const strs = m.strings.filter(s => !filter || s.key === filter);
        if (!strs.length) return;
        html += '<section class="mppt" aria-labelledby="mp-' + mi + '"><div class="mppt-head"><h2 class="mppt-name" id="mp-' + mi + '">' + P.esc(m.name) + "</h2>" +
          '<span class="mppt-sum" data-mppt="' + mi + '"></span></div>';
        strs.forEach(s => {
          const sid = "st-" + s.key.replace(/\W/g, "_");
          html += '<div class="string" data-str="' + P.esc(s.key) + '"><div class="string-head"><h3 class="string-name" id="' + sid + '">' + P.esc(s.name) + "</h3>" +
            '<span class="string-meta" data-str-meta="' + P.esc(s.key) + '"></span><span class="string-warn" data-str-warn="' + P.esc(s.key) + '"></span>' +
            (s.key !== "x" && P.dayview ? '<button type="button" class="btn ghost sm string-day" data-day="' + P.esc(s.key) + '">' + P.esc(window.t("dv.open")) + "</button>" : "") + "</div>" +
            '<ul class="mod-grid" aria-labelledby="' + sid + '">' + s.modules.map(x => { shownOrder.push(x.label); return cardHTML(x.label, i++); }).join("") + "</ul></div>";
        });
        html += "</section>";
      });
    } else {
      shownOrder = sortedLabels(med, stale);
      const multi = layout.mppts.reduce((n, m) => n + m.strings.length, 0) > 1;
      html = '<ul class="mod-grid flat" aria-label="' + P.esc(window.t("mods.title")) + '">' +
        shownOrder.map(l => cardHTML(l, i++, multi ? layout.where[l].string : "")).join("") + "</ul>";
    }
    const focused = document.activeElement && document.activeElement.closest && document.activeElement.closest(".mc");
    const focusLabel = focused ? focused.dataset.label : null;
    box.innerHTML = html;
    if (focusLabel) {
      const el = box.querySelector('.mc[data-label="' + CSS.escape(focusLabel) + '"] .mc-btn');
      if (el) el.focus({ preventScroll: true });
    }
    if (box.classList.contains("intro") && !introTimer && P.data.snap) {
      introTimer = setTimeout(() => box.classList.remove("intro"), 1800);
    }
  }

  /* ---------------- Werte aktualisieren ---------------- */
  function update() {
    const box = $("#mods");
    const snap = P.data.snap || {};
    const stale = isStale();
    const med = medians();
    const scale = scaleMax();
    box.classList.toggle("stale", stale && !!P.data.snap);
    $("#legend-max").textContent = P.fmt.num(scale) + " W";

    const perStr = {}, perMppt = {};
    layout.order.forEach(l => {
      const r = rec(l), st = status(r, med, stale), w = layout.where[l];
      const ps = perStr[w.key] = perStr[w.key] || { w: 0, on: 0, n: 0, warn: 0 };
      const pm = perMppt[w.mi] = perMppt[w.mi] || { w: 0 };
      ps.n++;
      if (st.k !== "nodata") { ps.on++; ps.w += +r.pin || 0; pm.w += +r.pin || 0; }
      if (st.k === "warn") ps.warn++;
    });

    $$(".mc", box).forEach(li => {
      const r = rec(li.dataset.label);
      const st = status(r, med, stale);
      const has = r.has && !r.old;
      const f = has && P.fmt.isNum(r.pin) ? P.clamp(+r.pin / scale, 0, 1) : 0;
      const face = li.querySelector(".mc-btn");
      face.style.setProperty("--face", faceColor(f));
      face.style.setProperty("--face-ink", faceInk(f));
      face.style.setProperty("--f", f.toFixed(3));
      li.classList.toggle("nodata", !has);
      li.classList.toggle("warn", st.k === "warn");
      const pw = P.fmt.power(r.pin);
      li.querySelector("[data-pw]").textContent = has ? pw.v : r.has && r.old ? window.t("card.last", { ago: P.fmt.ago(r.ts) }) : window.t("card.nodata");
      const u = li.querySelector("[data-pwu]");
      u.textContent = pw.u;
      u.hidden = !has;
      li.querySelector("[data-st]").className = "st " + st.k;
      li.querySelector("[data-vin]").innerHTML = has ? P.esc(P.fmt.num(r.vin, 1)) + '<span class="u">V</span>' : "–";
      li.querySelector("[data-vout]").innerHTML = has ? P.esc(P.fmt.num(r.vout, 1)) + '<span class="u">V</span>' : "–";
      li.querySelector("[data-temp]").innerHTML = has && P.fmt.isNum(r.temp) ? P.esc(P.fmt.num(r.temp, 0)) + '<span class="u">°C</span>' : "–";
      const b = sigBars(r.rssi);
      li.querySelector("[data-sig]").innerHTML = P.bars(has && b != null ? b : 0, b === 1);
      const where = r.where ? window.t("card.where", { string: r.where.string, pos: r.where.pos }) : "";
      li.querySelector(".mc-btn").setAttribute("aria-label", window.t("card.aria", {
        label: r.label, where,
        power: has ? pw.v + " " + pw.u : window.t("card.nodata"),
        status: st.text + (st.why.length ? ": " + st.why.join(" ") : ""),
      }));
      li.querySelector(".mc-btn").title = st.why.join(" ");
    });

    $$("[data-str-meta]", box).forEach(el => {
      const s = perStr[el.dataset.strMeta] || { w: 0, on: 0, n: 0 };
      const p = P.fmt.power(s.w);
      el.innerHTML = '<span class="string-w"><span class="fig">' + P.esc(p.v) + '</span><span class="u">' + p.u + "</span></span>" +
        '<span class="string-on">' + P.esc(window.t("mods.string_online", { on: s.on, n: s.n })) + "</span>";
    });
    $$("[data-str-warn]", box).forEach(el => {
      const s = perStr[el.dataset.strWarn] || {};
      el.innerHTML = s.warn ? P.icon("alert", "sm") + P.esc(s.warn === 1 ? window.t("mods.warn_one") : window.t("mods.warn_other", { n: s.warn })) : "";
    });
    $$("[data-mppt]", box).forEach(el => {
      const m = perMppt[el.dataset.mppt] || { w: 0 };
      const p = P.fmt.power(m.w);
      el.innerHTML = '<span class="fig">' + P.esc(p.v) + '</span><span class="u">' + p.u + "</span>";
    });

    // Zusammenfassung
    const total = P.fmt.isNum(snap.total_power_w) ? snap.total_power_w : Object.values(snap.modules || {}).reduce((a, m) => a + (+m.pin || 0), 0);
    const tp = P.fmt.power(P.data.snap ? total : null);
    $("#sum-power").textContent = tp.v;
    $("#sum-power-u").textContent = tp.u;
    const en = snap.energy || {};
    const today = P.fmt.isNum(en.today_kwh);
    $("#sum-energy-k").textContent = window.t(today ? "sum.energy_today" : "sum.energy_since");
    $("#sum-energy-tip").innerHTML = today ? "" : P.tip(window.t("sum.energy_since_tip"), window.t("sum.energy_since"));
    const kwh = today ? en.today_kwh : en.energy_kwh;
    $("#sum-energy").textContent = P.fmt.isNum(kwh) ? P.fmt.num(kwh, kwh < 10 ? 2 : 1) : "–";
    const totalN = layout.order.length;
    const online = layout.order.filter(l => { const r = rec(l); return r.has && !r.old && !stale; }).length;
    $("#sum-online").innerHTML = P.data.snap ? P.esc(online) + '<span class="u">/ ' + P.esc(totalN) + "</span>" : "–";
    const gw = M.gwInfo();
    const dot = $("#sum-gw-dot");
    if (!P.data.online) { dot.className = "dot bad"; $("#sum-gw").textContent = window.t("conn.offline"); $("#sum-gw-x").textContent = ""; }
    else if (snap.connected) {
      dot.className = "dot ok live";
      $("#sum-gw").textContent = window.t("gw.connected");
      $("#sum-gw-x").textContent = gw.channel != null ? window.t("gw.channel_n", { n: gw.channel }) : "";
    } else { dot.className = "dot warn"; $("#sum-gw").textContent = window.t("gw.disconnected"); $("#sum-gw-x").textContent = ""; }

    renderGw();
    if ($("#sheet").open && sheetLabel) renderSheet(sheetLabel, true);
  }

  /* Module, die seit Tagen weniger liefern als ihr Dachteil (/api/compare über P.dayview). */
  let cmpSig = "";
  function findings() {
    const box = $("#mods-findings");
    if (!box || !P.dayview || !P.dayview.compare) return;
    P.dayview.compare().then(r => {
      const list = (r && r.findings) || [];
      const sig = JSON.stringify([P.i18n.lang, list]);
      if (sig === cmpSig) return;
      cmpSig = sig;
      box.innerHTML = list.length
        ? P.notice("caution", "<b>" + P.esc(window.t("cmp.title")) + '</b><ul class="cmp-list">' + list.map(f => "<li>" + P.dayview.sentence(f, r) +
          ' <button type="button" class="link-btn" data-cmp="' + P.esc(f.key) + '" data-cmp-label="' + P.esc(f.label) + '">' + P.esc(window.t("cmp.look")) + "</button></li>").join("") +
          '</ul><div class="cmp-hint">' + P.esc(window.t("cmp.hint")) + "</div>") + '<div style="height:16px"></div>'
        : "";
    }).catch(() => { /* ohne Verlauf kein Hinweis */ });
  }

  M.render = function (force) {
    findings();
    layout = buildLayout();
    const stale = isStale();
    const med = medians();
    if (sortMode !== "physical" && Date.now() - sortEpoch > 30000) { sortEpoch = Date.now(); force = true; }
    const sig = JSON.stringify([P.i18n.lang, sortMode, filter, layout.derived, !!P.data.online,
      layout.mppts.map(m => [m.name, m.strings.map(s => [s.name, s.modules.map(x => x.label)])])]);
    if (force || sig !== lastSig) {
      lastSig = sig;
      fillFilter();
      build(med, stale);
    }
    update();
  };

  /* ---------------- Gateway ---------------- */
  M.gwInfo = function () {
    const g = (P.data.snap && P.data.snap.gateway) || {};
    const first = v => (Array.isArray(v) ? v[0] : v);
    let power = null, amp = null;
    if (Array.isArray(g.power)) { power = g.power[0]; amp = g.power[1]; }
    else if (g.power && typeof g.power === "object") { power = pick(g.power.level, g.power.power); amp = pick(g.power.amp); }
    else if (g.power != null) power = g.power;
    let version = g.version;
    if (Array.isArray(version)) version = version.filter(Boolean).join(" ");
    else if (version && typeof version === "object") version = pick(version.version, version.text, JSON.stringify(version));
    return {
      version: pick(version), channel: pick(first(g.channel)), power: pick(power), amp: pick(amp),
      comm_id: pick(g.comm_id, g.commid, g.address), mac: pick(g.mac), error: pick(g.error), found: g.found,
    };
  };

  function renderGw() {
    const g = M.gwInfo(), snap = P.data.snap || {};
    const mode = snap.mode;
    const modeTxt = mode === "demo" ? window.t("gw.mode_mock") : mode === "radio" ? window.t("gw.mode_radio") : mode === "gateway" ? window.t("gw.mode_gateway") : (mode || "–");
    const raw = snap.gateway || {};
    const sendTxt = raw.sending ? window.t("gw.sending_on") : raw.armed ? window.t("gw.sending_armed") : window.t("gw.sending_off");
    const rows = [
      ["gw.state", !P.data.online ? window.t("conn.offline") : snap.connected ? window.t("gw.connected") : window.t("gw.disconnected"), "gw.state_tip"],
      ["gw.mode", modeTxt, "gw.mode_tip"],
      ["gw.version", P.fwText(g.version) || "–", "gw.version_tip"],
      ["gw.channel", g.channel != null ? String(g.channel) : "–", "gw.channel_tip"],
      ["gw.sending", mode === "radio" ? sendTxt : mode === "gateway" ? window.t("gw.sending_gateway") : "–", "gw.sending_tip"],
      ["gw.last", P.fmt.isNum(snap.last_poll) ? P.fmt.ago(snap.last_poll) : "–", "gw.last_tip"],
    ];
    if (g.mac) rows.splice(3, 0, ["gw.mac", g.mac, "gw.mac_tip"]);
    if (g.error) rows.push(["gw.error", g.error, "gw.error_tip"]);
    renderPv();
    $("#gw-kv").innerHTML = rows.map(r => "<div><dt>" + P.esc(window.t(r[0])) + P.tip(window.t(r[2]), window.t(r[0])) + "</dt><dd>" + P.esc(r[1]) + "</dd></div>").join("");
  }

  /* ---------------- Module ein/aus (PV) ---------------- */
  M.pvState = function () {
    const ms = P.data.meshStatus;
    return ms && typeof ms.pv_on === "boolean" ? ms.pv_on : null;
  };
  function renderPv() {
    const box = $("#gw-pv");
    if (!box) return;
    if (!P.data.meshStatus || !P.data.online) { box.innerHTML = ""; return; }
    const on = M.pvState();
    const k = on === true ? "is_on" : on === false ? "is_off" : "unknown";
    const T = { is_on: ["pv.is_on", "pv.is_on_sub"], is_off: ["pv.is_off", "pv.is_off_sub"], unknown: ["pv.unknown", "pv.unknown_sub"] }[k];
    const btn = (val, key) => '<button type="button" class="btn secondary sm" data-pv="' + val + '">' + P.icon("shield", "sm") + "<span>" + P.esc(window.t(key)) + "</span></button>";
    box.innerHTML = '<div class="pv-box ' + k + '"><span class="dot ' + (on === true ? "ok" : on === false ? "bad" : "off") + '"></span>' +
      '<div class="pv-txt"><b>' + P.esc(window.t(T[0])) + "</b><p>" + P.esc(window.t(T[1])) + "</p></div>" +
      '<div class="pv-acts">' + (on !== false ? btn(0, "pv.turn_off") : "") + (on !== true ? btn(1, "pv.turn_on") : "") + "</div></div>";
  }
  /** Module ein- oder abschalten: in beide Richtungen kritisch, daher ausdrückliche Bestätigung. */
  M.switchPv = async function (on, btn) {
    const ok = await P.confirm({
      tone: "danger",
      title: window.t(on ? "pv.on_t" : "pv.off_t"),
      html: "<p>" + P.esc(window.t(on ? "pv.on_body" : "pv.off_body")) + "</p>",
      ack: window.t(on ? "pv.on_ack" : "pv.off_ack"),
      confirm: window.t(on ? "pv.turn_on" : "pv.turn_off"),
    });
    if (!ok) return;
    P.busy(btn, true);
    try {
      const r = await P.post("/api/action/pv", { on: !!on, confirm: true }, { timeout: 30000 });
      if (r && r.ok === false) throw new Error(r.error || window.t("err.unknown"));
      P.toast(window.t(on ? "pv.done_on" : "pv.done_off"), "good");
    } catch (err) {
      P.toast(P.errText(err), "bad");
    }
    P.busy(btn, false);
    P.emit("refresh-mesh");
  };

  /* ---------------- Verlauf ---------------- */
  M.renderChart = function () {
    const box = $("#chart");
    if (!box || box.offsetParent === null) return;
    const h = P.data.history || {};
    P.chart.area(box, h.history || [], {
      onPeak: pk => {
        const pill = $("#chart-peak");
        if (!pk || pk.w <= 0) { pill.hidden = true; return; }
        const p = P.fmt.power(pk.w);
        pill.hidden = false;
        pill.textContent = window.t("chart.peak", { v: p.v + " " + p.u, at: P.fmt.time(pk.ts) });
      },
    });
  };

  /* ---------------- Detail-Blatt ---------------- */
  const FIELDS = {
    power: [["pin", "W", 1], ["vin", "V", 2], ["iin", "A", 2], ["vout", "V", 2]],
    state: [["temp", "°C", 1], ["pwm", "", 0], ["stat", "", null], ["flags", "", null]],
    radio: [["rssi", "", null], ["parent", "", null], ["hops", "", null], ["address", "", null]],
    ident: [["serial", "", null], ["short_id", "", null], ["fw", "", null], ["type", "", null], ["last", "", null]],
  };
  // [Bezeichnung, Erklaerung (nur wo nicht selbsterklaerend, als Info-Symbol), Kurzzeichen]
  const LABEL_KEYS = {
    pin: ["val.pin", null, "Pin"], vin: ["val.vin", null, "Vin"], iin: ["val.iin", null, "Iin"],
    vout: ["val.vout", null, "Vout"], temp: ["val.temp", null, "Temp"], pwm: ["val.pwm", "val.pwm_help", "PWM"],
    stat: ["val.stat", "val.stat_help", "Status"], flags: ["val.flags", "val.flags_help", "Flags"],
    rssi: ["val.rssi", null, "RSSI"], parent: ["val.parent", null, ""],
    hops: ["val.hops", null, ""], short_id: ["val.short_id", "val.short_id_help", ""],
    serial: ["val.serial", null, ""], fw: ["val.fw", null, ""], type: ["val.type", null, ""],
    last: ["val.last", null, ""], address: ["val.address", "val.address_help", ""],
  };

  function hopsOf(label) {
    const topo = P.data.topology || {};
    let cur = label, n = 0;
    const seen = new Set();
    while (cur && !String(cur).startsWith("@")) {
      if (seen.has(cur)) return null;
      seen.add(cur);
      cur = topo[cur];
      n++;
      if (cur === undefined || cur === null || cur === "") return null;
    }
    return n;
  }
  M.hopsOf = hopsOf;

  function fieldValue(r, key, unit, digits) {
    const e = P.esc;
    switch (key) {
      case "rssi": {
        const v = r[key];
        if (!P.fmt.isNum(v)) return { html: "–" };
        const b = sigBars(v);
        return { html: P.bars(b, b === 1) + " " + e(P.fmt.num(v)) + (+v < 0 ? '<span class="u">dBm</span>' : "") };
      }
      case "parent": {
        const p = r.parent;
        if (p === undefined || p === null || p === "") return { html: "–", txt: true };
        if (String(p).startsWith("@")) return { html: e(window.t("mesh.direct")), txt: true };
        return { html: e(window.t("mesh.via", { p })), txt: true };
      }
      case "hops": {
        const h = r.parent === undefined ? null : hopsOf(r.label);
        return { html: h == null ? "–" : e(h === 1 ? window.t("mesh.hops_one") : window.t("mesh.hops_other", { n: h })), txt: true };
      }
      case "fw": {
        return { html: r.fw == null ? "–" : e(r.fw) };
      }
      case "last": {
        const ts = P.fmt.isNum(r.ts) ? r.ts : (P.data.snap && P.data.snap.last_poll);
        return { html: r.has && P.fmt.isNum(ts) ? e(P.fmt.timeSec(ts)) + ' <span class="u">' + e(P.fmt.ago(ts)) + "</span>" : "–" };
      }
      default: {
        const v = r[key];
        if (v === null || v === undefined || v === "") return { html: "–" };
        if (digits != null && P.fmt.isNum(v)) return { html: e(P.fmt.num(v, digits)) + (unit ? '<span class="u">' + e(unit) + "</span>" : "") };
        return { html: e(v), txt: !P.fmt.isNum(v) };
      }
    }
  }

  // Diese Zeilen erscheinen nur, wenn Pharos das Feld liefert (echter Betrieb)
  const OPTIONAL = new Set(["address"]);
  function section(title, keys, r, badge) {
    return '<section class="sh-sec"><h3>' + P.esc(title) + (badge ? ' <span class="pill sample">' + P.esc(badge) + "</span>" : "") + "</h3><dl>" +
      keys.filter(([k]) => !OPTIONAL.has(k) || (r[k] !== null && r[k] !== undefined) || (r.live && Object.prototype.hasOwnProperty.call(r.live, k))).map(([k, unit, digits]) => {
        const lk = LABEL_KEYS[k];
        const v = fieldValue(r, k, unit, digits);
        return '<div class="vrow"><dt>' + P.esc(window.t(lk[0])) + (lk[2] ? '<span class="sym">' + P.esc(lk[2]) + "</span>" : "") +
          (lk[1] ? P.tip(window.t(lk[1]), window.t(lk[0])) : "") + "</dt>" +
          '<dd class="fig' + (v.txt ? " txt" : "") + '">' + v.html + "</dd></div>";
      }).join("") + "</dl></section>";
  }

  function renderSheet(label, keepScroll) {
    const d = $("#sheet");
    layout = layout.order.length ? layout : buildLayout();
    const r = rec(label);
    const med = medians(), stale = isStale();
    const st = status(r, med, stale);
    const scale = scaleMax();
    const f = r.has && P.fmt.isNum(r.pin) ? P.clamp(+r.pin / scale, 0, 1) : 0;
    const order = shownOrder.length ? shownOrder : layout.order;
    const idx = order.indexOf(label);
    const pw = P.fmt.power(r.pin);
    const scroller = d.querySelector(".sh-scroll");
    const top = keepScroll && scroller ? scroller.scrollTop : 0;
    const where = r.where ? (layout.where[label].mppt && !layout.mppts[r.where.mi].extra
      ? window.t("sheet.where", { string: r.where.string, mppt: r.where.mppt, pos: r.where.pos, count: r.where.count })
      : r.where.string) : "";
    const hist = (P.data.modHist || {})[label] || [];
    const sp = P.chart.spark(hist, window.t("sheet.spark_aria", { label }));
    const e = P.esc;

    const html =
      '<div class="sh-top">' +
      '<button type="button" class="icon-btn plain" data-close aria-label="' + e(window.t("common.close")) + '">' + P.icon("close") + "</button>" +
      '<div class="sh-nav"><button type="button" class="icon-btn" data-prev aria-label="' + e(window.t("sheet.prev")) + '"' + (idx <= 0 ? " disabled" : "") + ">" + P.icon("chev-left") + "</button>" +
      "<span>" + e(window.t("sheet.pos", { i: idx + 1, n: order.length })) + "</span>" +
      '<button type="button" class="icon-btn" data-next aria-label="' + e(window.t("sheet.next")) + '"' + (idx < 0 || idx >= order.length - 1 ? " disabled" : "") + ">" + P.icon("chev-right") + "</button></div>" +
      "</div>" +
      '<div class="sh-scroll">' +
      '<div class="mc-face sh-face' + (r.has ? "" : " nodata") + '" style="--face:' + (r.has ? faceColor(f) : "var(--navy)") + ";--face-ink:" + faceInk(f) + ";--f:" + f.toFixed(3) + '">' +
      '<div><h2 class="mc-label" id="sheet-title">' + e(label) + "</h2>" + (where ? '<p class="sh-where">' + e(where) + "</p>" : "") + "</div>" +
      '<p class="sh-pw">' + (r.has ? '<span class="fig">' + e(pw.v) + '</span><span class="u">' + e(pw.u) + "</span>" : '<span class="fig" style="font-size:22px">' + e(window.t("card.nodata")) + "</span>") + "</p>" +
      '<span class="mc-bar"><i></i></span></div>' +
      '<p class="sh-status"><span class="st ' + st.k + '"></span>' + e(st.text) + "</p>" +
      (st.why.length ? '<p class="sh-status-txt">' + e(st.why.join(" ")) + "</p>" : "") +
      (sp ? '<section class="sh-sec"><h3>' + e(window.t(P.data.modHistApi ? "sheet.spark_api" : "sheet.spark", { n: hist.length })) + "</h3>" + sp + "</section>" : "") +
      section(window.t("sheet.sec_power"), FIELDS.power, r) +
      section(window.t("sheet.sec_state"), FIELDS.state, r) +
      section(window.t("sheet.sec_radio"), FIELDS.radio, r, P.data.topoSample ? window.t("common.sample") : "") +
      section(window.t("sheet.sec_ident"), FIELDS.ident, r, P.data.nodesSample ? window.t("common.sample") : "") +
      '<p class="sh-foot">' + e(window.t("sheet.foot")) + "</p>" +
      "</div>";
    d.innerHTML = html;
    if (keepScroll) d.querySelector(".sh-scroll").scrollTop = top;
  }

  async function loadModHist(label) {
    if (P.data.modHistApi === false) return;
    try {
      const r = await P.api("/api/modules/history?label=" + encodeURIComponent(label), { timeout: 5000 });
      if (r && Array.isArray(r.points)) {
        P.data.modHistApi = true;
        P.data.modHist[label] = r.points;
        if (sheetLabel === label && $("#sheet").open) renderSheet(label, true);
      }
    } catch (e) {
      if (e.status === 404) P.data.modHistApi = false;
    }
  }

  M.open = function (label, opener) {
    const d = $("#sheet");
    sheetLabel = label;
    if (opener) sheetOpener = opener;
    renderSheet(label, false);
    if (!d.open) d.showModal();
    const c = d.querySelector("[data-close]");
    if (c) c.focus();
    if (!$("#view-modules").hidden) history.replaceState(null, "", "#modules/" + encodeURIComponent(label));
    loadModHist(label);
  };

  function step(dir) {
    const order = shownOrder.length ? shownOrder : layout.order;
    const i = order.indexOf(sheetLabel) + dir;
    if (i >= 0 && i < order.length) {
      M.open(order[i]);
      const b = $("#sheet").querySelector(dir < 0 ? "[data-prev]" : "[data-next]");
      if (b && !b.disabled) b.focus();
    }
  }

  /* ---------------- Ereignisse ---------------- */
  M.init = function () {
    $$("#mods-sort input").forEach(inp => {
      inp.checked = inp.value === sortMode;
      inp.addEventListener("change", () => { sortMode = inp.value; P.store.set("mods_sort", sortMode); sortEpoch = Date.now(); M.render(true); });
    });
    $("#mods-filter").addEventListener("change", e => { filter = e.target.value; P.store.set("mods_filter", filter); M.render(true); });
    $("#mods").addEventListener("click", e => {
      const dv = e.target.closest("[data-day]");
      if (dv && P.dayview) { P.dayview.open(dv.dataset.day); return; }
      const b = e.target.closest("[data-open]");
      if (b) M.open(b.dataset.open, b);
    });
    $("#mods-findings").addEventListener("click", e => {
      const b = e.target.closest("[data-cmp]");
      if (b && P.dayview) P.dayview.open(b.dataset.cmp, { tab: "weeks", sel: b.dataset.cmpLabel });
    });
    const d = $("#sheet");
    d.addEventListener("click", e => {
      if (e.target === d) { d.close(); return; }
      if (e.target.closest("[data-close]")) d.close();
      else if (e.target.closest("[data-prev]")) step(-1);
      else if (e.target.closest("[data-next]")) step(1);
    });
    d.addEventListener("keydown", e => {
      if (e.target.closest && e.target.closest("input,select,textarea")) return;
      if (e.key === "ArrowLeft") { e.preventDefault(); step(-1); }
      if (e.key === "ArrowRight") { e.preventDefault(); step(1); }
    });
    d.addEventListener("close", () => {
      const lbl = sheetLabel;
      sheetLabel = null;
      if (/^#modules\//.test(location.hash)) history.replaceState(null, "", "#modules");
      let target = lbl && $('#mods .mc[data-label="' + CSS.escape(lbl) + '"] .mc-btn');
      if (!target || target.offsetParent === null) target = sheetOpener;
      if (target && target.isConnected && target.offsetParent !== null) target.focus({ preventScroll: false });
      sheetOpener = null;
    });
    $("#gw-pv").addEventListener("click", ev => {
      const b = ev.target.closest("[data-pv]");
      if (b) M.switchPv(b.dataset.pv === "1", b);
    });
    if (window.ResizeObserver) {
      let w = 0;
      new ResizeObserver(entries => {
        const nw = Math.round(entries[0].contentRect.width);
        if (nw && nw !== w) { w = nw; M.renderChart(); }
      }).observe($("#chart"));
    }
  };
})();
