/* Tagesverlauf je String: Median, Band schwächstes–stärkstes Modul, ausgewähltes Modul; Heatmap relativ zum besten
 * Modul des Dachteils (oder in Watt); rechts Tagesertrag und Abweichung vom Median. Daten: /api/day (
  * Minutenmittel der Verlaufsdatenbank). Dachteile: Trenner zwischen zwei Modulen anklicken (gespeichert je String).
 * Reiter „Wochen“: Anteil jedes Moduls am Median seines Dachteils, Tag für Tag (/api/compare). */
(function () {
  "use strict";
  const P = window.P;
  const t = (k, v) => window.t(k, v);
  const $ = (s, r) => (r || document).querySelector(s);
  const D = P.dayview = {};
  let st = null;
  let raf = 0;

  const today = () => { const d = new Date(); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 10); };
  const shift = (iso, days) => { const d = new Date(iso + "T12:00:00"); d.setDate(d.getDate() + days); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 10); };
  const hm = ts => { const d = new Date(ts * 1000); return String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0"); };
  const median = a => { const v = a.filter(x => x != null).sort((x, y) => x - y); if (!v.length) return null; const m = v.length >> 1; return v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2; };
  const nice = v => { const p = Math.pow(10, Math.floor(Math.log10(Math.max(v, 1)))); for (const s of [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (s * p >= v) return s * p; return 10 * p; };
  const fmt = (v, d) => (v == null ? "–" : Number(v).toLocaleString(document.documentElement.lang || "de", { minimumFractionDigits: d, maximumFractionDigits: d }));

  function dlg() {
    let d = $("#dayv");
    if (!d) {
      d = document.createElement("dialog");
      d.id = "dayv";
      d.className = "dlg dayv";
      d.setAttribute("aria-labelledby", "dayv-title");
      document.body.appendChild(d);
      d.addEventListener("click", onClick);
      d.addEventListener("change", onChange);
      d.addEventListener("pointermove", onMove);
      d.addEventListener("pointerleave", () => { if (st && st.cursor != null) { st.cursor = null; render(); } });
      d.addEventListener("close", () => { st = null; });
    }
    return d;
  }

  D.open = function (key, opts) {
    const L = P.modules.layout();
    let s = null;
    L.mppts.forEach(m => m.strings.forEach(x => { if (x.key === key) s = x; }));
    if (!s) return;
    opts = opts || {};
    st = { key, name: s.name, labels: s.modules.map(x => x.label), tab: opts.tab || "day", date: today(), mode: "rel", data: null,
      sel: opts.sel || null, cursor: null, err: null, cmp: null, cmpErr: null };
    render();
    dlg().showModal();
    load();
    if (st.tab === "weeks") loadWeeks(false);
  };

  /* ---------------- Vergleich über Wochen ---------------- */
  let cmp = null, cmpAt = 0, cmpWait = null, cmpErr = null, cmpErrAt = 0;
  /** Ergebnis von /api/compare; höchstens alle 30 min neu, nach einem Fehler erst nach 10 min, mit fresh sofort. */
  D.compare = function (fresh) {
    if (!fresh && cmp && Date.now() - cmpAt < 30 * 60000) return Promise.resolve(cmp);
    if (!fresh && cmpErr && Date.now() - cmpErrAt < 10 * 60000) return Promise.reject(cmpErr);
    if (!cmpWait) {
      cmpWait = P.api("/api/compare", { timeout: 60000 })
        .then(r => { cmp = r; cmpAt = Date.now(); cmpErr = null; return r; },
          x => { cmpErr = x; cmpErrAt = Date.now(); throw x; })
        .finally(() => { cmpWait = null; });
    }
    return cmpWait;
  };
  const dm = iso => new Date(iso + "T12:00:00").toLocaleDateString(document.documentElement.lang || "de", { day: "2-digit", month: "2-digit" });
  function ranges(hours) {
    const out = [];
    let a = null, b = null;
    (hours || []).forEach(h => { if (a != null && h === b + 1) b = h; else { if (a != null) out.push([a, b + 1]); a = b = h; } });
    if (a != null) out.push([a, b + 1]);
    return out.map(([x, y]) => t("cmp.range", { a: x, b: y })).join(", ");
  }
  /** Ein Befund als Satz (HTML). */
  D.sentence = function (f, r) {
    const parts = ((r && r.sections) || []).filter(s => s.key === f.key).length;
    const where = parts > 1 ? t("cmp.where_part", { string: f.string, part: f.part }) : f.string;
    const since = f.run_days >= f.days ? t("cmp.since_start", { date: dm(f.since) }) : t("cmp.since_days", { n: f.since_days });
    const text = t(f.pattern === "hours" ? "cmp.hours" : "cmp.all_day",
      { since, where, loss: Math.round((1 - f.run_share) * 100), hours: ranges(f.low_hours) });
    return "<b>" + P.esc(f.label) + "</b> " + P.esc(text);
  };
  async function loadWeeks(fresh) {
    if (!st) return;
    st.cmp = null; st.cmpErr = null;
    render();
    try {
      const r = await D.compare(fresh);
      if (st) st.cmp = r;
    } catch (x) { if (st) st.cmpErr = P.errText(x); }
    render();
  }
  const pct = s => { const d = Math.round((s - 1) * 100); return (d > 0 ? "+" : d < 0 ? "−" : "±") + Math.abs(d) + " %"; };
  function weeksHTML() {
    if (st.cmpErr) return '<p class="err-txt">' + P.esc(st.cmpErr) + "</p>";
    const r = st.cmp;
    if (!r) return '<p class="muted">' + P.esc(t("common.loading")) + "</p>";
    const mods = r.modules || {}, dates = r.dates || [];
    if (!dates.length || !st.labels.some(l => mods[l] && mods[l].days)) return P.notice("info", P.esc(t("cmp.none")));
    const sp = new Set(((st.data && st.data.sections) || {})[st.key] || []);
    let h = '<div class="dv-heat">';
    st.labels.forEach((l, row) => {
      const m = mods[l] || { daily: [], verdict: "unknown", share: null };
      const by = {};
      (m.daily || []).forEach(([d, s]) => { by[d] = s; });
      const cells = dates.map(d => {
        const s = by[d];
        const tip = s == null ? t("cmp.cell_none", { label: l, date: dm(d) }) : t("cmp.cell", { label: l, date: dm(d), p: Math.round(s * 100) });
        return '<i title="' + P.esc(tip) + '" style="background:' + (s == null ? "var(--surface-2)" : heat((s - 0.6) / 0.4)) + '"></i>';
      });
      const right = m.verdict === "alone" ? '<small title="' + P.esc(t("cmp.alone")) + '">' + P.esc(t("cmp.alone_short")) + "</small>"
        : m.share == null || m.verdict === "unknown" ? '<small title="' + P.esc(t("cmp.unknown")) + '">–</small>'
          : '<small class="' + (m.verdict === "weak" ? "bad" : "") + '">' + pct(m.share) + "</small>";
      h += '<div class="dv-row' + (st.sel === l ? " sel" : "") + '" data-row="' + P.esc(l) + '">' +
        '<span class="dv-lab">' + P.esc(l) + "</span>" +
        '<span class="dv-cells" style="grid-template-columns:repeat(' + dates.length + ',1fr)">' + cells.join("") + "</span>" +
        '<span class="dv-e">' + right + "</span></div>";
      if (row < st.labels.length - 1) h += '<button type="button" class="dv-gap' + (sp.has(row + 1) ? " on" : "") + '" data-gap="' + (row + 1) + '" aria-label="' + P.esc(t("dv.gap_aria", { a: l, b: st.labels[row + 1] })) + '"></button>';
    });
    h += "</div>" +
      '<div class="dv-scale"><span>' + P.esc(dm(dates[0])) + " – " + P.esc(dm(dates[dates.length - 1])) + '</span><span class="dv-ramp"></span><span>' + P.esc(t("cmp.scale")) + "</span><span>" + P.esc(t("cmp.right")) + "</span></div>";
    const mine = (r.findings || []).filter(f => st.labels.includes(f.label));
    if (mine.length) h += P.notice("caution", '<ul class="cmp-list">' + mine.map(f => "<li>" + D.sentence(f, r) + "</li>").join("") + "</ul>");
    const f = st.sel && mine.find(x => x.label === st.sel);
    if (f && f.hours && f.hours.length) {
      h += '<p class="muted">' + P.esc(t("cmp.hours_line", { label: f.label, list: f.hours.map(([hr, s]) => t("cmp.hour", { h: hr, p: Math.round(s * 100) })).join(" · ") })) + "</p>";
    }
    return h + '<p class="muted">' + P.esc(t("cmp.hint")) + "</p>";
  }

  async function load() {
    if (!st) return;
    st.data = null; st.err = null;
    render();
    const want = st.date;
    try {
      const d = await P.api("/api/day?date=" + encodeURIComponent(want), { timeout: 15000 });
      if (st && st.date === want) st.data = d;
    } catch (x) { if (st) st.err = P.errText(x); }
    render();
  }

  /* ---------------- Auswertung ---------------- */
  function groups() {
    const sp = new Set(((st.data && st.data.sections) || {})[st.key] || []);
    const out = []; let cur = [];
    st.labels.forEach((l, i) => { cur.push(l); if (sp.has(i + 1) && i + 1 < st.labels.length) { out.push(cur); cur = []; } });
    if (cur.length) out.push(cur);
    return out;
  }
  function calc() {
    const d = st.data, n = d.t.length, mods = d.modules || {};
    const series = st.labels.map(l => mods[l] || new Array(n).fill(null));
    const med = [], lo = [], hi = [];
    for (let i = 0; i < n; i++) {
      const col = series.map(s => s[i]).filter(v => v != null);
      med.push(median(col)); lo.push(col.length ? Math.min(...col) : null); hi.push(col.length ? Math.max(...col) : null);
    }
    const grp = groups(), gi = {};
    grp.forEach((g, k) => g.forEach(l => { gi[l] = k; }));
    const best = grp.map(g => { const b = []; for (let i = 0; i < n; i++) { let m = 0; g.forEach(l => { const v = (mods[l] || [])[i]; if (v != null && v > m) m = v; }); b.push(m); } return b; });
    const e = d.energy_wh || {};
    const eMed = grp.map(g => median(g.map(l => e[l]).filter(v => v != null)));
    const total = st.labels.reduce((s, l) => s + (e[l] || 0), 0);
    let wmax = 0; series.forEach(s => s.forEach(v => { if (v != null && v > wmax) wmax = v; }));
    return { n, series, med, lo, hi, grp, gi, best, e, eMed, total, wmax };
  }
  const rel = (c, l, i) => { const v = (st.data.modules[l] || [])[i]; const b = c.best[c.gi[l]][i]; return v == null || !b ? null : v / b; };

  /* ---------------- Darstellung ---------------- */
  function seg(name, opts, val) {
    return '<div class="seg" role="radiogroup">' + opts.map(([v, lab]) =>
      '<label><input type="radio" name="' + name + '" value="' + v + '"' + (v === val ? " checked" : "") + "><span>" + P.esc(lab) + "</span></label>").join("") + "</div>";
  }
  function heat(f) {
    // 0 -> Fläche, 1 -> Sonne (Pharos-Akzent), Zwischenwerte gemischt
    const x = Math.max(0, Math.min(1, f == null ? 0 : f));
    return "color-mix(in srgb, var(--sun) " + Math.round(x * 100) + "%, var(--surface-2))";
  }
  function chartSVG(c) {
    const W = 900, H = 250, L = 46, R = 8, T = 10, B = 26, d = st.data;
    const ymax = nice(c.wmax || 1), n = c.n;
    const x = i => L + (n <= 1 ? 0 : (i / (n - 1)) * (W - L - R));
    const y = v => T + (1 - v / ymax) * (H - T - B);
    const line = arr => { let p = "", on = false; arr.forEach((v, i) => { if (v == null) { on = false; return; } p += (on ? "L" : "M") + x(i).toFixed(1) + " " + y(v).toFixed(1); on = true; }); return p; };
    let band = "";
    for (let i = 0; i < n; i++) if (c.hi[i] != null) band += (band ? "L" : "M") + x(i).toFixed(1) + " " + y(c.hi[i]).toFixed(1);
    for (let i = n - 1; i >= 0; i--) if (c.lo[i] != null) band += "L" + x(i).toFixed(1) + " " + y(c.lo[i]).toFixed(1);
    let g = "";
    for (let k = 0; k <= 3; k++) { const v = ymax * k / 3, yy = y(v); g += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + yy + '" y2="' + yy + '" class="dv-grid"/><text x="' + (L - 6) + '" y="' + (yy + 4) + '" class="dv-ax" text-anchor="end">' + Math.round(v) + " W</text>"; }
    let lastH = -1;
    d.t.forEach((ts, i) => { const h = new Date(ts * 1000).getHours(); if (h !== lastH && new Date(ts * 1000).getMinutes() < d.bin_s / 60) { lastH = h; g += '<text x="' + x(i) + '" y="' + (H - 6) + '" class="dv-ax" text-anchor="middle">' + String(h).padStart(2, "0") + ":00</text>"; } });
    const sel = st.sel ? c.series[st.labels.indexOf(st.sel)] : null;
    const cur = st.cursor != null ? '<line x1="' + x(st.cursor) + '" x2="' + x(st.cursor) + '" y1="' + T + '" y2="' + (H - B) + '" class="dv-cur"/>' : "";
    return '<svg class="dv-chart" data-dv="chart" viewBox="0 0 ' + W + " " + H + '" preserveAspectRatio="none" role="img" aria-label="' + P.esc(t("dv.chart_aria")) + '">' + g +
      '<path d="' + band + 'Z" class="dv-band"/><path d="' + line(c.med) + '" class="dv-med"/>' + (sel ? '<path d="' + line(sel) + '" class="dv-sel"/>' : "") + cur + "</svg>";
  }
  function heatHTML(c) {
    const d = st.data, n = c.n;
    const sp = new Set(((d.sections || {})[st.key]) || []);
    let h = '<div class="dv-heat" data-dv="heat">';
    st.labels.forEach((l, r) => {
      const vals = d.modules[l] || [];
      const cells = [];
      for (let i = 0; i < n; i++) {
        const v = vals[i];
        const f = st.mode === "rel" ? rel(c, l, i) : (v == null || !c.wmax ? null : v / c.wmax);
        cells.push('<i style="background:' + (v == null ? "var(--surface-2)" : heat(f)) + '"></i>');
      }
      const e = c.e[l], em = c.eMed[c.gi[l]];
      const dev = e != null && em ? Math.round((e / em - 1) * 100) : null;
      h += '<div class="dv-row' + (st.sel === l ? " sel" : "") + '" data-row="' + P.esc(l) + '">' +
        '<span class="dv-lab">' + P.esc(l) + "</span>" +
        '<span class="dv-cells" style="grid-template-columns:repeat(' + Math.max(n, 1) + ',1fr)">' + cells.join("") + "</span>" +
        '<span class="dv-e">' + fmt(e == null ? null : e / 1000, 2) + (dev == null ? "" : ' <small class="' + (dev <= -10 ? "bad" : "") + '">(' + (dev > 0 ? "+" : dev < 0 ? "−" : "±") + Math.abs(dev) + " %)</small>") + "</span></div>";
      if (r < st.labels.length - 1) h += '<button type="button" class="dv-gap' + (sp.has(r + 1) ? " on" : "") + '" data-gap="' + (r + 1) + '" aria-label="' + P.esc(t("dv.gap_aria", { a: l, b: st.labels[r + 1] })) + '"></button>';
    });
    if (st.cursor != null) {
      const pct = (st.cursor + 0.5) / Math.max(n, 1) * 100;
      h += '<span class="dv-hcur" style="left:calc(var(--dv-lab) + (100% - var(--dv-lab) - var(--dv-e)) * ' + (pct / 100).toFixed(4) + ')"></span>';
    }
    return h + "</div>";
  }
  function infoLine(c) {
    const d = st.data;
    const i = st.cursor;
    if (i == null) return '<p class="muted dv-info">' + P.esc(t("dv.hint")) + "</p>";
    const l = st.sel || st.labels[0];
    const v = (d.modules[l] || [])[i], f = rel(c, l, i);
    return '<p class="dv-info"><b>' + P.esc(l) + "</b> · " + hm(d.t[i]) + " · " + (v == null ? "–" : Math.round(v) + " W") +
      (f == null ? "" : " · " + P.esc(t("dv.of_best", { p: Math.round(f * 100) }))) + " · " + P.esc(t("dv.median_at", { w: c.med[i] == null ? "–" : Math.round(c.med[i]) })) + "</p>";
  }
  function nowHTML() {
    const mods = (P.data.snap && P.data.snap.modules) || {};
    const vals = st.labels.map(l => { const m = mods[l] || {}; return [l, typeof m.pin === "number" ? m.pin : null]; });
    const best = Math.max(1, ...vals.map(v => v[1] || 0));
    return '<div class="dv-now">' + vals.map(([l, w]) =>
      '<div class="dv-nrow"><span class="dv-lab">' + P.esc(l) + '</span><span class="dv-bar"><i style="width:' + (w == null ? 0 : Math.round(w / best * 100)) + '%"></i></span><span class="dv-e">' + (w == null ? "–" : Math.round(w) + " W") + "</span></div>").join("") + "</div>";
  }
  const SCALE_KEYS = { rel: "dv.scale_rel", w: "dv.scale_w" };
  const scaleKey = () => SCALE_KEYS[st.mode] || SCALE_KEYS.rel;
  function render() {
    if (!st) return;
    const d = dlg();
    let h = '<div class="dv-body"><div class="dv-head"><h2 id="dayv-title">' + P.esc(t("dv.title", { name: st.name })) + '</h2><button type="button" class="btn ghost icon" data-dv="close" aria-label="' + P.esc(t("common.close")) + '">' + P.icon("close") + "</button></div>" +
      seg("dv-tab", [["now", t("dv.tab_now")], ["day", t("dv.tab_day")], ["weeks", t("dv.tab_weeks")]], st.tab);
    if (st.tab === "now") {
      h += nowHTML();
    } else if (st.tab === "weeks") {
      h += weeksHTML();
    } else {
      h += '<div class="dv-ctl"><div class="dv-nav"><button type="button" class="btn ghost" data-dv="prev" aria-label="' + P.esc(t("dv.prev")) + '">‹</button>' +
        '<input type="date" class="input" data-dv="date" value="' + st.date + '" max="' + today() + '"><button type="button" class="btn ghost" data-dv="next" aria-label="' + P.esc(t("dv.next")) + '"' + (st.date >= today() ? " disabled" : "") + ">›</button></div>" +
        seg("dv-mode", [["rel", t("dv.relative")], ["w", t("dv.watt")]], st.mode) + "</div>";
      if (st.err) h += '<p class="err-txt">' + P.esc(st.err) + "</p>";
      else if (!st.data) h += '<p class="muted">' + P.esc(t("common.loading")) + "</p>";
      else if (!st.data.t.length || !st.labels.some(l => st.data.modules[l])) h += P.notice("info", P.esc(t("dv.none")));
      else {
        const c = calc();
        const dd = new Date(st.date + "T12:00:00");
        h += '<p class="muted">' + P.esc(dd.toLocaleDateString(document.documentElement.lang || "de", { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" })) + " · " + P.esc(t("dv.total", { kwh: fmt(c.total / 1000, 2) })) + "</p>" +
          chartSVG(c) +
          '<div class="dv-legend"><span><i class="lg-med"></i>' + P.esc(t("dv.median")) + '</span><span><i class="lg-band"></i>' + P.esc(t("dv.band")) + "</span>" +
          (st.sel ? '<span><i class="lg-sel"></i>' + P.esc(st.sel) + "</span>" : "") + "</div>" +
          infoLine(c) + heatHTML(c) +
          '<div class="dv-scale"><span class="dv-ramp"></span><span>' + P.esc(t(scaleKey(), { w: Math.round(c.wmax) })) + "</span><span>" + P.esc(t("dv.right")) + "</span></div>" +
          '<p class="muted">' + P.esc(t("dv.sections_hint")) + (st.data.source === "daqs" ? " " + P.esc(t("dv.source_live")) : "") + "</p>";
      }
    }
    d.innerHTML = h + "</div>";
  }

  /* ---------------- Ereignisse ---------------- */
  function onClick(ev) {
    if (!st) return;
    const b = ev.target.closest("[data-dv],[data-row],[data-gap]");
    if (ev.target === dlg()) { dlg().close(); return; }
    if (!b) return;
    if (b.dataset.dv === "close") dlg().close();
    else if (b.dataset.dv === "prev") { st.date = shift(st.date, -1); load(); }
    else if (b.dataset.dv === "next") { if (st.date < today()) { st.date = shift(st.date, 1); load(); } }
    else if (b.dataset.row) { st.sel = st.sel === b.dataset.row ? null : b.dataset.row; render(); }
    else if (b.dataset.gap) toggleGap(+b.dataset.gap);
  }
  async function toggleGap(idx) {
    const cur = new Set(((st.data && st.data.sections) || {})[st.key] || []);
    if (cur.has(idx)) cur.delete(idx); else cur.add(idx);
    const splits = Array.from(cur).sort((a, b) => a - b);
    try {
      const r = await P.post("/api/day/sections", { key: st.key, splits });
      if (st && st.data) { st.data.sections = Object.assign({}, st.data.sections, { [st.key]: r.splits }); render(); }
      if (st && st.tab === "weeks") loadWeeks(true);
    } catch (x) { /* Anzeige bleibt */ }
  }
  function onChange(ev) {
    if (!st) return;
    const e = ev.target;
    if (e.name === "dv-tab") { st.tab = e.value; render(); if (st.tab === "weeks" && !st.cmp) loadWeeks(false); }
    else if (e.name === "dv-mode") { st.mode = e.value; render(); }
    else if (e.dataset.dv === "date" && /^\d{4}-\d{2}-\d{2}$/.test(e.value)) { st.date = e.value; load(); }
  }
  function onMove(ev) {
    if (!st || !st.data || st.tab !== "day") return;
    const area = ev.target.closest('[data-dv="chart"],[data-dv="heat"]');
    if (!area) return;
    let i;
    if (area.dataset.dv === "chart") {
      const r = area.getBoundingClientRect();
      const fx = (ev.clientX - r.left) / r.width * 900;
      i = Math.round((fx - 46) / (900 - 46 - 8) * (st.data.t.length - 1));
    } else {
      const cells = $(".dv-cells", area);
      if (!cells) return;
      const r = cells.getBoundingClientRect();
      i = Math.floor((ev.clientX - r.left) / r.width * st.data.t.length);
      const row = ev.target.closest("[data-row]");
      if (row && ev.buttons === 0 && st.sel == null) { /* nur Cursor */ }
    }
    i = Math.max(0, Math.min(st.data.t.length - 1, i));
    if (i === st.cursor) return;
    st.cursor = i;
    if (!raf) raf = requestAnimationFrame(() => { raf = 0; render(); });
  }
})();
