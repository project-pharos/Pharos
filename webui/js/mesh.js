"use strict";
/* Pharos — Funknetz: welches Modul funkt über welchen Nachbarn zum Gateway.
 * Datenmodell: {label: parent_label | "@<Gateway-MAC>"} (wie mesh-routing export). */
(function () {
  const P = window.P;
  const natural = (a, b) => String(a).localeCompare(String(b), undefined, { numeric: true });

  /** Baum aufbauen: Wurzeln = Gateways, Rest per Eltern-Verweis; Zyklen/unbekannte Eltern = verwaist. */
  function tree(topo) {
    const labels = Object.keys(topo || {}).sort(natural);
    const kids = {};
    const gws = new Set();
    labels.forEach(l => {
      const p = topo[l];
      if (p && String(p).startsWith("@")) gws.add(String(p));
    });
    labels.forEach(l => {
      const p = topo[l];
      if (p === undefined || p === null || p === "") return;
      (kids[p] = kids[p] || []).push(l);
    });
    const depth = {};
    const reach = new Set();
    function walk(n, d) {
      (kids[n] || []).forEach(c => {
        if (reach.has(c)) return;
        reach.add(c);
        depth[c] = d;
        walk(c, d + 1);
      });
    }
    gws.forEach(g => walk(g, 1));
    const orphans = labels.filter(l => !reach.has(l));
    return { labels, kids, gws: Array.from(gws), depth, orphans, maxDepth: Math.max(1, ...Object.values(depth).concat([1])) };
  }
  P.meshTree = tree;

  function render(box, topo, opts) {
    opts = opts || {};
    const T = tree(topo);
    if (!T.labels.length) {
      box.innerHTML = '<div class="chart-empty">' + P.esc(window.t("mesh.empty")) + "</div>";
      return T;
    }
    const S = 640, C = S / 2, R = 268;
    const ring = R / (T.maxDepth + (T.orphans.length ? 0.6 : 0.15));
    const pos = {};
    const weight = {};
    function w(n) {
      if (weight[n] != null) return weight[n];
      const ks = (T.kids[n] || []).filter(k => T.depth[k] != null && (T.depth[k] === (T.depth[n] || 0) + 1));
      weight[n] = Math.max(1, ks.reduce((a, k) => a + w(k), 0));
      return weight[n];
    }
    const roots = T.gws;
    const totalW = roots.reduce((a, g) => a + w(g), 0) || 1;
    let start = -Math.PI / 2;
    function place(n, a0, a1) {
      const ks = (T.kids[n] || []).filter(k => T.depth[k] === (T.depth[n] || 0) + 1);
      let a = a0;
      ks.forEach(k => {
        const span = (a1 - a0) * w(k) / Math.max(1, ks.reduce((s, x) => s + w(x), 0));
        const mid = a + span / 2;
        const r = T.depth[k] * ring;
        pos[k] = { x: C + r * Math.cos(mid), y: C + r * Math.sin(mid) };
        place(k, a, a + span);
        a += span;
      });
    }
    const gwPos = {};
    roots.forEach((g, i) => {
      const span = 2 * Math.PI * w(g) / totalW;
      gwPos[g] = roots.length === 1 ? { x: C, y: C } : { x: C + 34 * Math.cos(start + span / 2), y: C + 34 * Math.sin(start + span / 2) };
      place(g, start, start + span);
      start += span;
    });
    // Verwaiste Knoten außen unten
    T.orphans.forEach((l, i) => {
      const a = Math.PI / 2 + (i - (T.orphans.length - 1) / 2) * 0.16;
      pos[l] = { x: C + (R + 6) * Math.cos(a), y: C + (R + 6) * Math.sin(a) };
    });

    const e = P.esc;
    let svg = '<svg class="mesh-svg" viewBox="-20 -20 ' + (S + 40) + " " + (S + 40) + '" role="group" aria-label="' + e(window.t("mesh.aria", { n: T.labels.length })) + '"><g class="mesh-zoom">';
    let labels = "";
    for (let d = 1; d <= T.maxDepth; d++) {
      const r = d * ring;
      svg += '<circle class="mesh-ring" cx="' + C + '" cy="' + C + '" r="' + r.toFixed(1) + '"/>';
      // Beschriftung in die größte Lücke zwischen den Knoten dieses Rings setzen
      const angs = T.labels.filter(l => T.depth[l] === d && pos[l]).map(l => Math.atan2(pos[l].y - C, pos[l].x - C)).sort((a, b) => a - b);
      let at = -Math.PI / 2;
      if (angs.length) {
        let best = -1;
        angs.forEach((a, i) => {
          const b = i + 1 < angs.length ? angs[i + 1] : angs[0] + 2 * Math.PI;
          if (b - a > best) { best = b - a; at = a + (b - a) / 2; }
        });
      }
      const tx = C + r * Math.cos(at), ty = C + r * Math.sin(at);
      labels += '<text class="mesh-ring-l" text-anchor="middle" dy="4" x="' + tx.toFixed(1) + '" y="' + ty.toFixed(1) + '">' + e(d === 1 ? window.t("mesh.hops_one") : window.t("mesh.hops_other", { n: d })) + "</text>";
    }
    T.labels.forEach(l => {
      const p = topo[l];
      const a = pos[l];
      const b = p && String(p).startsWith("@") ? gwPos[p] : pos[p];
      if (!a || !b) return;
      const mx = (a.x + b.x) / 2 + (C - (a.x + b.x) / 2) * 0.08, my = (a.y + b.y) / 2 + (C - (a.y + b.y) / 2) * 0.08;
      svg += '<path class="mesh-edge" data-from="' + e(l) + '" d="M' + a.x.toFixed(1) + " " + a.y.toFixed(1) + "Q" + mx.toFixed(1) + " " + my.toFixed(1) + " " + b.x.toFixed(1) + " " + b.y.toFixed(1) + '"/>';
    });
    roots.forEach(g => {
      const q = gwPos[g];
      svg += '<g class="mesh-gw" transform="translate(' + q.x.toFixed(1) + " " + q.y.toFixed(1) + ')">' +
        '<circle class="gw-pulse" r="22"/><circle class="gw-pulse p2" r="22"/>' +
        '<circle class="gw-disc" r="24"/>' +
        '<g transform="translate(-12 -13) scale(.8)" style="color:#F4F7FC"><path d="M12.6 28 14 14.2h4L19.4 28z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/><path d="M13 14.2h6M9.5 28h13" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><rect x="14" y="8.6" width="4" height="4.2" rx=".8" fill="#FFB42E"/><path d="M18.2 10.4 31 6.8v7.4zM13.8 10.4 1 6.8v7.4z" fill="#FFB42E" opacity=".5"/></g>' +
        '<text y="40" text-anchor="middle">' + e(window.t("mesh.gateway")) + "</text>" +
        "<title>" + e(window.t("mesh.gateway") + " " + g.slice(1)) + "</title></g>";
    });
    svg += labels;
    const colorOf = opts.colorOf || (() => ({ fill: "#18233F", ink: "#F4F7FC" }));
    T.labels.forEach(l => {
      const a = pos[l];
      if (!a) return;
      const c = colorOf(l);
      const p = topo[l];
      const via = !p ? window.t("mesh.unknown") : String(p).startsWith("@") ? window.t("mesh.direct") : window.t("mesh.via", { p });
      const d = T.depth[l];
      const hop = d == null ? window.t("mesh.orphan") : (d === 1 ? window.t("mesh.hops_one") : window.t("mesh.hops_other", { n: d }));
      svg += '<g class="mesh-node" tabindex="0" role="button" data-node="' + e(l) + '" transform="translate(' + a.x.toFixed(1) + " " + a.y.toFixed(1) + ')" aria-label="' + e(l + ": " + via + ", " + hop) + '">' +
        '<circle r="17" style="fill:' + c.fill + '"/>' +
        '<text text-anchor="middle" dy="4" style="fill:' + c.ink + '">' + e(l) + "</text></g>";
    });
    svg += "</g></svg>";
    box.innerHTML = svg;

    const el = box.querySelector("svg");
    function chain(l) {
      const out = new Set();
      let cur = l;
      while (cur && !out.has(cur) && !String(cur).startsWith("@")) { out.add(cur); cur = topo[cur]; }
      return out;
    }
    function hl(l) {
      if (!l) { el.classList.remove("hl"); $$(".on", el).forEach(x => x.classList.remove("on")); return; }
      const c = chain(l);
      el.classList.add("hl");
      $$(".mesh-node", el).forEach(n => n.classList.toggle("on", c.has(n.dataset.node)));
      $$(".mesh-edge", el).forEach(n => n.classList.toggle("on", c.has(n.dataset.from)));
    }
    el.addEventListener("mouseover", ev => { const n = ev.target.closest(".mesh-node"); hl(n ? n.dataset.node : null); });
    el.addEventListener("mouseleave", () => hl(null));
    el.addEventListener("focusin", ev => { const n = ev.target.closest(".mesh-node"); if (n) hl(n.dataset.node); });
    el.addEventListener("focusout", () => hl(null));
    const open = n => { if (n && opts.onOpen) opts.onOpen(n.dataset.node, n); };
    el.addEventListener("click", ev => { if (view.dragged) { view.dragged = false; return; } open(ev.target.closest(".mesh-node")); });
    el.addEventListener("keydown", ev => {
      if (ev.key === "Enter" || ev.key === " ") { const n = ev.target.closest(".mesh-node"); if (n) { ev.preventDefault(); open(n); } }
    });

    // Zoom: Mausrad (Desktop) oder Zwei-Finger-Pinch (Touch); Verschieben: Ziehen; Doppelklick = zuruecksetzen.
    const zg = el.querySelector(".mesh-zoom");
    const view = { k: 1, x: 0, y: 0, dragged: false };
    const clampK = k => Math.min(6, Math.max(0.5, k));
    const applyT = () => zg.setAttribute("transform", "translate(" + view.x.toFixed(2) + " " + view.y.toFixed(2) + ") scale(" + view.k.toFixed(4) + ")");
    const toUser = (cx, cy) => { const pt = el.createSVGPoint(); pt.x = cx; pt.y = cy; const m = el.getScreenCTM(); return m ? pt.matrixTransform(m.inverse()) : { x: cx, y: cy }; };
    const zoomTo = (k2, px, py) => { k2 = clampK(k2); view.x = px - (k2 / view.k) * (px - view.x); view.y = py - (k2 / view.k) * (py - view.y); view.k = k2; };
    el.addEventListener("wheel", ev => {
      ev.preventDefault();
      const p = toUser(ev.clientX, ev.clientY);
      zoomTo(view.k * Math.exp(-ev.deltaY * 0.0015), p.x, p.y);
      applyT();
    }, { passive: false });

    const pts = new Map();                 // pointerId -> {cx, cy} (Client-Koordinaten)
    let pinchDist = 0, pinchMid = null, panLast = null;
    const twoInfo = () => {
      const a = [...pts.values()];
      return { dist: Math.hypot(a[0].cx - a[1].cx, a[0].cy - a[1].cy), cx: (a[0].cx + a[1].cx) / 2, cy: (a[0].cy + a[1].cy) / 2 };
    };
    el.addEventListener("pointerdown", ev => {
      pts.set(ev.pointerId, { cx: ev.clientX, cy: ev.clientY });
      try { el.setPointerCapture(ev.pointerId); } catch (x) { /* egal */ }
      view.dragged = false;
      if (pts.size === 2) { const i = twoInfo(); pinchDist = i.dist; pinchMid = toUser(i.cx, i.cy); panLast = null; }
      else if (pts.size === 1) { panLast = toUser(ev.clientX, ev.clientY); }
    });
    el.addEventListener("pointermove", ev => {
      if (!pts.has(ev.pointerId)) return;
      pts.set(ev.pointerId, { cx: ev.clientX, cy: ev.clientY });
      if (pts.size >= 2) {
        const i = twoInfo();
        if (pinchDist > 0) {
          const k2 = clampK(view.k * (i.dist / pinchDist));
          const mid = toUser(i.cx, i.cy);
          view.x = pinchMid.x - (k2 / view.k) * (pinchMid.x - view.x) + (mid.x - pinchMid.x);
          view.y = pinchMid.y - (k2 / view.k) * (pinchMid.y - view.y) + (mid.y - pinchMid.y);
          view.k = k2;
          pinchMid = mid;
        }
        pinchDist = i.dist;
        view.dragged = true; el.classList.add("grabbing"); applyT();
      } else if (panLast) {
        const p = toUser(ev.clientX, ev.clientY);
        if (Math.abs(p.x - panLast.x) + Math.abs(p.y - panLast.y) > 1.5) view.dragged = true;
        view.x += p.x - panLast.x; view.y += p.y - panLast.y; panLast = p;
        el.classList.add("grabbing"); applyT();
      }
    });
    const endPt = ev => {
      pts.delete(ev.pointerId);
      if (pts.size < 2) pinchDist = 0;
      if (pts.size === 1) { const a = [...pts.values()][0]; panLast = toUser(a.cx, a.cy); }   // nach Pinch sauber mit dem verbliebenen Finger weiter-verschieben
      else if (pts.size === 0) { panLast = null; el.classList.remove("grabbing"); }
    };
    el.addEventListener("pointerup", endPt);
    el.addEventListener("pointercancel", endPt);
    el.addEventListener("dblclick", ev => { ev.preventDefault(); view.k = 1; view.x = 0; view.y = 0; applyT(); });
    return T;
  }

  P.mesh = { render, tree };
})();
