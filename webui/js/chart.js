"use strict";
/* Pharos — handgezeichnete SVG-Diagramme (Verlauf + Mini-Verlauf). */
(function () {
  const P = window.P;
  let uid = 0;

  function niceCeil(v) {
    if (v <= 0) return 10;
    const e = Math.pow(10, Math.floor(Math.log10(v)));
    for (const m of [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (m * e >= v) return m * e;
    return 10 * e;
  }

  function downsample(pts, maxN) {
    if (pts.length <= maxN) return pts;
    const out = [];
    const step = pts.length / maxN;
    for (let i = 0; i < maxN; i++) {
      const a = Math.floor(i * step), b = Math.floor((i + 1) * step);
      let best = pts[a];
      for (let j = a; j < b && j < pts.length; j++) if (pts[j][1] > best[1]) best = pts[j];
      out.push(best);
    }
    out.push(pts[pts.length - 1]);
    return out;
  }

  function fmtW(w) {
    const p = P.fmt.power(w);
    return p.v + " " + p.u;
  }

  /**
   * Flächendiagramm der Gesamtleistung.
   * points: [[ts, watt], ...]; opts.onPeak({ts, w}) meldet das Maximum.
   */
  function area(box, points, opts) {
    opts = opts || {};
    const pts = (points || []).filter(p => P.fmt.isNum(p[0]) && P.fmt.isNum(p[1])).map(p => [+p[0], +p[1]]).sort((a, b) => a[0] - b[0]);
    if (pts.length < 2) {
      box.innerHTML = '<div class="chart-empty">' + P.esc(window.t("chart.empty")) + "</div>";
      if (opts.onPeak) opts.onPeak(null);
      return;
    }
    const W = Math.max(280, box.clientWidth || 600), H = Math.max(160, box.clientHeight || 230);
    const pl = 46, pr = 14, pt = 14, pb = 28;
    const iw = W - pl - pr, ih = H - pt - pb;
    const data = downsample(pts, Math.floor(iw / 2));
    const t0 = data[0][0], t1 = data[data.length - 1][0];
    const span = Math.max(1, t1 - t0);
    let max = 0, peak = data[0];
    data.forEach(p => { if (p[1] >= max) { max = p[1]; peak = p; } });
    const yMax = niceCeil(Math.max(max * 1.08, 10));
    const x = ts => pl + (ts - t0) / span * iw;
    const y = w => pt + ih - (Math.max(0, w) / yMax) * ih;
    const id = "ch-grad-" + (++uid);

    let grid = "";
    for (let i = 0; i <= 4; i++) {
      const v = yMax * i / 4, yy = y(v);
      grid += '<line class="ch-grid" x1="' + pl + '" x2="' + (W - pr) + '" y1="' + yy.toFixed(1) + '" y2="' + yy.toFixed(1) + '"/>';
      grid += '<text class="ch-axis" x="' + (pl - 8) + '" y="' + (yy + 4).toFixed(1) + '" text-anchor="end">' + P.esc(i === 0 ? "0" : fmtW(v)) + "</text>";
    }
    // Zeitachse: runde Uhrzeiten in Ortszeit
    const steps = [300, 600, 900, 1800, 3600, 7200, 10800, 21600];
    let step = steps[steps.length - 1];
    for (const s of steps) if (span / s <= 6) { step = s; break; }
    const off = -new Date().getTimezoneOffset() * 60;
    for (let tk = Math.ceil((t0 + off) / step) * step - off; tk <= t1; tk += step) {
      const xx = x(tk);
      if (xx < pl + 16 || xx > W - pr - 16) continue;
      grid += '<text class="ch-axis" x="' + xx.toFixed(1) + '" y="' + (H - 8) + '" text-anchor="middle">' + P.esc(P.fmt.time(tk)) + "</text>";
    }

    let line = "";
    data.forEach((p, i) => { line += (i ? "L" : "M") + x(p[0]).toFixed(1) + " " + y(p[1]).toFixed(1); });
    const areaPath = line + "L" + x(t1).toFixed(1) + " " + y(0).toFixed(1) + "L" + x(t0).toFixed(1) + " " + y(0).toFixed(1) + "Z";
    const label = window.t("chart.aria", { from: P.fmt.time(t0), to: P.fmt.time(t1), peak: fmtW(peak[1]), at: P.fmt.time(peak[0]) });

    box.innerHTML =
      '<svg viewBox="0 0 ' + W + " " + H + '" role="img" tabindex="0" aria-label="' + P.esc(label) + '">' +
      '<defs><linearGradient id="' + id + '" x1="0" x2="0" y1="0" y2="1">' +
      '<stop offset="0" style="stop-color:var(--sun);stop-opacity:.38"/><stop offset="1" style="stop-color:var(--sun);stop-opacity:0"/></linearGradient></defs>' +
      grid +
      '<path d="' + areaPath + '" style="fill:url(#' + id + ')"/>' +
      '<path class="ch-line" d="' + line + '"/>' +
      '<circle class="ch-peak" r="4.5" cx="' + x(peak[0]).toFixed(1) + '" cy="' + y(peak[1]).toFixed(1) + '"/>' +
      '<g class="ch-hover" visibility="hidden"><line class="ch-cursor" y1="' + pt + '" y2="' + (pt + ih) + '"/><circle class="ch-dot" r="5"/></g>' +
      '<rect x="' + pl + '" y="' + pt + '" width="' + iw + '" height="' + ih + '" fill="transparent" class="ch-hit"/>' +
      "</svg>" +
      '<div class="ch-read" aria-hidden="true" hidden></div>';
    if (opts.onPeak) opts.onPeak({ ts: peak[0], w: peak[1] });

    const svg = box.querySelector("svg");
    const hov = svg.querySelector(".ch-hover");
    const cur = hov.querySelector("line"), dot = hov.querySelector("circle");
    const read = box.querySelector(".ch-read");
    let idx = -1;
    function show(i) {
      idx = P.clamp(i, 0, data.length - 1);
      const p = data[idx];
      const sx = box.clientWidth / W;
      const xx = x(p[0]), yy = y(p[1]);
      cur.setAttribute("x1", xx); cur.setAttribute("x2", xx);
      dot.setAttribute("cx", xx); dot.setAttribute("cy", yy);
      hov.setAttribute("visibility", "visible");
      read.hidden = false;
      read.innerHTML = '<span class="fig">' + P.esc(fmtW(p[1])) + "</span> " + P.esc(P.fmt.time(p[0]));
      const half = read.offsetWidth / 2 + 4;
      read.style.left = P.clamp(xx * sx, half, box.clientWidth - half) + "px";
      read.style.top = Math.max(0, yy * (box.clientHeight / H) - 46) + "px";
    }
    function hide() { hov.setAttribute("visibility", "hidden"); read.hidden = true; }
    function nearest(clientX) {
      const r = svg.getBoundingClientRect();
      const ts = t0 + ((clientX - r.left) / r.width * W - pl) / iw * span;
      let lo = 0, hi = data.length - 1;
      while (hi - lo > 1) { const m = (lo + hi) >> 1; if (data[m][0] < ts) lo = m; else hi = m; }
      return Math.abs(data[lo][0] - ts) < Math.abs(data[hi][0] - ts) ? lo : hi;
    }
    svg.addEventListener("pointermove", e => show(nearest(e.clientX)));
    svg.addEventListener("pointerdown", e => show(nearest(e.clientX)));
    svg.addEventListener("pointerleave", hide);
    svg.addEventListener("blur", hide);
    svg.addEventListener("keydown", e => {
      if (e.key === "ArrowLeft") { e.preventDefault(); show(idx < 0 ? data.length - 1 : idx - 1); }
      else if (e.key === "ArrowRight") { e.preventDefault(); show(idx < 0 ? 0 : idx + 1); }
      else if (e.key === "Home") { e.preventDefault(); show(0); }
      else if (e.key === "End") { e.preventDefault(); show(data.length - 1); }
      else if (e.key === "Escape") hide();
    });
  }

  /** Mini-Verlauf als SVG-Text. points: [[ts, w], ...] */
  function spark(points, label) {
    const pts = (points || []).filter(p => P.fmt.isNum(p[1]));
    if (pts.length < 2) return "";
    const W = 300, H = 64;
    const t0 = pts[0][0], t1 = pts[pts.length - 1][0], span = Math.max(1, t1 - t0);
    let max = 0;
    pts.forEach(p => { if (+p[1] > max) max = +p[1]; });
    const yMax = niceCeil(Math.max(max * 1.1, 5));
    let d = "";
    pts.forEach((p, i) => {
      d += (i ? "L" : "M") + ((p[0] - t0) / span * W).toFixed(1) + " " + (H - 3 - (Math.max(0, +p[1]) / yMax) * (H - 8)).toFixed(1);
    });
    return '<svg class="spark" viewBox="0 0 ' + W + " " + H + '" preserveAspectRatio="none" role="img" aria-label="' + P.esc(label || "") + '">' +
      '<path class="sp-area" d="' + d + "L" + W + " " + H + "L0 " + H + 'Z"/>' +
      '<path class="sp-line" d="' + d + '" vector-effect="non-scaling-stroke"/></svg>';
  }

  P.chart = { area, spark, niceCeil };
})();
