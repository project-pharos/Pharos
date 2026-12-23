"use strict";
/* Pharos — Einstellungen, vollständig aus dem Register erzeugt.
 * Gruppen -> Untergruppen -> Einstellungen; Aktionen als Knöpfe; Ansichten als Tabellen.
 * Kennt keine einzelne Einstellung: jedes neue Register-Element erscheint automatisch. */
(function () {
  const P = window.P;
  const S = P.settings = {};
  /* Zusatzteile einzelner Gruppen (z. B. updates.js für „updates“): {html(), bind(root), railBadge()} */
  S.panels = {};
  const e = v => P.esc(v);
  const natural = (a, b) => String(a).localeCompare(String(b), undefined, { numeric: true });
  const NUM = new Set(["number", "integer", "port"]);
  const HOST_RE = /^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$/;
  const SERIAL = ["/dev/ttyUSB0", "/dev/ttyUSB1", "/dev/ttyAMA0", "/dev/serial0", "/dev/ttyS0", "/dev/ttyACM0"];
  /* Herkunft eines Pharos-Werts (/api/settings/meta "source") */
  const SRC_KEYS = { ui: "set.src_ui", config: "set.src_config", default: "set.src_default", file: "set.src_file", auto: "set.src_auto" };

  const st = {
    reg: null, sample: false, valuesErr: false, byId: {}, actions: {}, views: {},
    saved: {}, draft: {}, errors: {}, group: null, search: "", loading: null, advOpen: new Set(), advClosed: new Set(), saving: false,
    meta: {}, // /api/settings/meta: {id: {source, pending, running}} (Herkunft, „wirkt nach Neustart“)
  };
  S.state = st;

  /* ---------------- Laden ---------------- */
  function usable(reg) {
    return reg && Array.isArray(reg.groups) && reg.groups.length && (Array.isArray(reg.settings) || Array.isArray(reg.actions));
  }
  S.ensure = function () {
    if (!st.loading) st.loading = load();
    return st.loading;
  };
  async function load() {
    let reg = null;
    try {
      reg = await P.api("/api/settings/registry");
      if (!usable(reg)) reg = null;
    } catch (err) { reg = null; }
    if (!reg) reg = {};
    ["groups", "settings", "actions", "views"].forEach(k => { if (!Array.isArray(reg[k])) reg[k] = []; });
    reg.groups.sort((a, b) => (a.order || 0) - (b.order || 0));
    st.reg = reg;
    st.byId = {};
    reg.settings.forEach(s => { st.byId[s.id] = s; });
    reg.actions.forEach(a => { st.actions[a.id] = a; });
    reg.views.forEach(v => { st.views[v.id] = v; });
    await loadValues();
    return reg;
  }
  async function loadValues() {
    st.valuesErr = false;
    try {
      const v = await P.api("/api/settings/values");
      st.saved = (v && typeof v.values === "object" && v.values) ? v.values : (v || {});
    } catch (err) {
      st.saved = {};
      st.valuesErr = true;
    }
    await loadMeta();
  }
  /* Herkunft der Pharos-Werte (Web-UI / pharos.toml / Standard / Datei / automatisch) und ausstehender
   * Neustart; ältere Pharos ohne diesen Endpunkt -> keine Zusatzangaben. */
  async function loadMeta() {
    if (st.sample) { st.meta = {}; return; }
    try {
      const m = await P.api("/api/settings/meta");
      st.meta = m && typeof m === "object" && !m.error ? m : {};
    } catch (err) {
      st.meta = {};
    }
  }

  /* ---------------- Werte ---------------- */
  const str = v => (v === null || v === undefined ? "" : Array.isArray(v) ? v.join(", ") : String(v));
  function parseNum(v) {
    const s = str(v).trim().replace(/\s/g, "").replace(",", ".");
    if (!/^-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/.test(s)) return null;
    return parseFloat(s);
  }
  /* 12 Hex, Trenner : - . und Leerzeichen erlaubt, Großbuchstaben */
  function macNorm(v) {
    const x = str(v).replace(/[\s:.-]/g, "").toUpperCase();
    return /^[0-9A-F]{12}$/.test(x) ? x : null;
  }
  const IPV4_RE = /^(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(\.(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}$/;
  /* wie settings_registry.valid_host: Hostname oder IPv4; nur Ziffern und Punkte -> gültige IPv4 */
  function hostOk(x) {
    if (!HOST_RE.test(x) || x.split(".").some(l => !l || l.length > 63)) return false;
    return /^[0-9.]+$/.test(x) ? IPV4_RE.test(x) : true;
  }
  /** Zusatzprüfung "format" (wie settings_registry._check_format); liefert Meldung oder null. */
  function formatErr(fmt, x) {
    const T = window.t;
    if (fmt === "mac") return macNorm(x) ? null : T("val.mac_bad");
    if (fmt === "ipv4") return IPV4_RE.test(x) ? null : T("val.ipv4");
    if (fmt === "unit_id") return /^[A-Za-z0-9._-]{1,64}$/.test(x) ? null : T("val.unit_id");
    if (fmt === "auth_user") return x && x.length <= 128 && !/[:\x00-\x1f\x7f]/.test(x) ? null : T("val.auth_user");
    if (fmt === "auth_password") return x && x.length <= 256 && !/[\x00-\x1f\x7f]/.test(x) ? null : T("val.auth_password");
    if (fmt === "serial_device") return /^\/[A-Za-z0-9._/-]{1,250}$/.test(x) && !(x + "/").includes("/../") ? null : T("val.device");
    return null;
  }
  function norm(s, v) {
    let x = str(v).trim();
    if (s.format === "mac") return macNorm(x) || x;
    if (s.type === "number") { const n = parseNum(x); return n === null ? x : String(n); }
    if (s.type === "integer" || s.type === "port") return /^-?\d+$/.test(x) ? String(parseInt(x, 10)) : x;
    if (s.type === "hexid" || s.type === "boolYN") return x.toUpperCase();
    if (s.type === "list") return x.split(",").map(y => y.trim()).filter(Boolean).join(",");
    return x;
  }
  /* Wertemodell (wie settings_registry):
   *   gespeichert null  = nicht gesetzt -> der Dienst nimmt seinen Standard (Register "default")
   *   Entwurf ""        = zurück auf Standard (Schlüssel löschen) — nur ini/pharos und nicht "required";
   *                       bei "clearable" (Pharos): Web-UI-Wert entfernen, dann gilt pharos.toml bzw. automatisch
   *   cur()  = ausdrücklich gesetzter Wert oder "" ; eff() = Wert, der tatsächlich gilt */
  const CHOICE = new Set(["bool01", "boolYN", "enum"]);
  const canClear = s => (["ini", "pharos"].includes(s.backend || "ini") || !!s.clearable) && !s.required && s.type !== "password";
  const dflt = s => (s.default == null ? "" : String(s.default));
  const has = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  function savedRaw(s, sec) {
    const v = st.saved[s.id];
    if (s.instance_of) return v && typeof v === "object" ? v[sec] : undefined;
    return v;
  }
  function savedStr(s, sec) {
    if (s.type === "password") return "";
    const v = savedRaw(s, sec);
    return v === null || v === undefined ? "" : str(v);
  }
  function cur(s, sec) {
    const d = st.draft[s.id];
    if (s.instance_of) return d && has(d, sec) ? d[sec] : savedStr(s, sec);
    return d !== undefined ? d : savedStr(s);
  }
  function eff(s, sec) {
    const v = cur(s, sec);
    return v === "" ? dflt(s) : v;
  }
  function setDraft(s, v, sec) {
    const base = savedStr(s, sec);
    let same = norm(s, v) === norm(s, base);
    // Schalter/Auswahl zurück auf den Wert, der ohnehin gilt -> keine Änderung
    if (!same && CHOICE.has(s.type) && base === "" && v !== "" && norm(s, v) === norm(s, dflt(s))) same = true;
    if (s.instance_of) {
      const d = st.draft[s.id] || {};
      if (same) delete d[sec]; else d[sec] = v;
      if (Object.keys(d).length) st.draft[s.id] = d; else delete st.draft[s.id];
    } else if (s.type === "password") {
      if (v) st.draft[s.id] = v; else delete st.draft[s.id];
    } else if (same) delete st.draft[s.id];
    else st.draft[s.id] = v;
  }
  const isDirty = s => st.draft[s.id] !== undefined;
  function wire(s, v) {
    let x = str(v).trim();
    if (s.format === "mac" && macNorm(x)) x = macNorm(x);
    if (s.type === "number") x = x.replace(/\s/g, "").replace(",", ".");
    if (s.type === "hexid" || s.type === "boolYN") x = x.toUpperCase();
    if (s.type === "list") x = x.split(",").map(y => y.trim()).filter(Boolean).join(",");
    return x;
  }
  function wireValue(s) {
    const d = st.draft[s.id];
    if (s.instance_of) { const o = {}; Object.keys(d).forEach(k => { o[k] = wire(s, d[k]); }); return o; }
    return wire(s, d);
  }

  /** Prüft wie settings_registry.validate(); liefert verständliche Meldung oder null. */
  function validate(s, v) {
    const x = str(v).trim();
    if (x === "" && canClear(s)) return null; // leer = zurück auf Standard
    return validateType(s, x) || (s.format ? formatErr(s.format, x) : null);
  }
  function validateType(s, x) {
    const t = s.type || "string";
    const T = window.t;
    if (t === "integer" || t === "port") {
      if (!/^-?\d+$/.test(x)) return T("val.integer");
      const n = parseInt(x, 10);
      let lo = s.min, hi = s.max;
      if (t === "port") { lo = lo == null ? 1 : lo; hi = hi == null ? 65535 : hi; }
      if ((lo != null && n < lo) || (hi != null && n > hi)) return rangeMsg(s, lo, hi);
      return null;
    }
    if (t === "number") {
      const n = parseNum(x);
      if (n === null) return T("val.number");
      if ((s.min != null && n < s.min) || (s.max != null && n > s.max)) return rangeMsg(s, s.min, s.max);
      return null;
    }
    if (t === "enum") return (s.choices || []).some(c => String(c.value) === x) ? null : T("val.choice");
    if (t === "bool01") return x === "0" || x === "1" ? null : T("val.bool");
    if (t === "boolYN") return /^[YN]$/i.test(x) ? null : T("val.bool");
    if (t === "hexid") return /^[0-9A-Fa-f]+$/.test(x) ? null : T("val.hex");
    if (t === "host") return hostOk(x) ? null : T("val.host");
    if (/[\r\n]/.test(x)) return T("val.newline");
    if (s.maxlen && x.length > s.maxlen) return T("val.too_long", { n: s.maxlen });
    if (t === "path" && x && !x.startsWith("/")) return T("val.path");
    return null;
  }
  S.validate = validate;
  function rangeMsg(s, lo, hi) {
    const u = s.unit ? " " + s.unit : "";
    if (lo != null && hi != null) return window.t("val.range", { min: P.fmt.num(lo, dec(lo)) + u, max: P.fmt.num(hi, dec(hi)) + u });
    if (lo != null) return window.t("val.min", { min: P.fmt.num(lo, dec(lo)) + u });
    return window.t("val.max", { max: P.fmt.num(hi, dec(hi)) + u });
  }
  const dec = n => { const s = String(n); const i = s.indexOf("."); return i < 0 ? 0 : Math.min(6, s.length - i - 1); };

  /** Meldungen des Backends (englisch, technisch) in Klartext übersetzen. */
  function srvMsg(m) {
    const T = window.t;
    m = String(m || "");
    let r;
    if (/^integer expected/.test(m)) return T("val.integer");
    if (/^number expected/.test(m)) return T("val.number");
    if ((r = m.match(/out of range \((.*)\.\.(.*)\)/))) return T("val.range", { min: r[1], max: r[2] });
    if (/^not one of/.test(m)) return T("val.choice");
    if (/0 or 1 expected|Y or N expected/.test(m)) return T("val.bool");
    if (/hex expected/.test(m)) return T("val.hex");
    if (/invalid host/.test(m)) return T("val.host");
    if (/invalid MAC/.test(m)) return T("val.mac_bad");
    if (/invalid IPv4/.test(m)) return T("val.ipv4");
    if (/invalid unit ID/.test(m)) return T("val.unit_id");
    if (/invalid user name/.test(m)) return T("val.auth_user");
    if (/invalid password/.test(m)) return T("val.auth_password");
    if (/invalid device path/.test(m)) return T("val.device");
    if (/line breaks/.test(m)) return T("val.newline");
    if (/too long/.test(m)) return T("val.too_long_generic");
    if (/unknown setting/.test(m)) return T("val.unknown_setting");
    if (/could not save/.test(m)) return T("val.save_failed");
    if (/backend not available/.test(m)) return T("val.backend_na");
    return m;
  }

  function visible(s, depth) {
    const c = s.visible_if;
    if (!c || (depth || 0) > 6) return true;
    return (Array.isArray(c) ? c : [c]).every(one => {
      const dep = st.byId[one.id];
      if (!dep) return true;
      if (!visible(dep, (depth || 0) + 1)) return false;
      const v = norm(dep, eff(dep));
      if ("equals" in one) return (Array.isArray(one.equals) ? one.equals : [one.equals]).some(x => norm(dep, x) === v);
      if ("not_equals" in one) return norm(dep, one.not_equals) !== v;
      if (Array.isArray(one.in)) return one.in.some(x => norm(dep, x) === v);
      return true;
    });
  }

  function show(s, v) {
    const x = str(v);
    if (x === "" && s.clearable) return window.t("set.from_config");
    if (x === "") return dflt(s) !== "" && s.type !== "password" ? window.t("set.uses_default", { v: show(s, dflt(s)) }) : window.t("set.not_set");
    if (s.type === "bool01") return x === "1" ? window.t("common.on") : window.t("common.off");
    if (s.type === "boolYN") return /^y$/i.test(x) ? window.t("common.yes") : window.t("common.no");
    if (s.type === "enum") { const c = (s.choices || []).find(y => String(y.value) === x); return c ? (L(c.label) || String(c.value)) : x; }
    if (s.type === "password") return "••••••";
    if (NUM.has(s.type)) { const n = parseNum(x); if (n !== null) return P.fmt.num(n, s.type === "number" ? Math.min(3, dec(n)) : 0) + (s.unit ? " " + s.unit : ""); }
    return x + (s.unit ? " " + s.unit : "");
  }
  function showNumInput(s, v) {
    if (s.type !== "number" || P.i18n.lang !== "de") return str(v);
    return str(v).replace(".", ",");
  }
  function prettySec(s, sec) {
    const raw = String(sec).replace(/^\[|\]$/g, "");
    const pre = String(s.instance_of || "").replace(/^\[|\]$/g, "").split("*")[0];
    return pre && raw.startsWith(pre) && raw.length > pre.length ? raw.slice(pre.length) : raw;
  }
  /* Untergruppen haben im Register (Schema v1) keine eigenen Texte. Bis das Register
   * "subgroups": [{id, label:{de,en}}] je Gruppe liefert, gelten diese Namen (Register-Vokabular). */
  const SUB_FALLBACK = {
    ethernet: { de: "Kabel-Netzwerk", en: "Wired network" }, time: { de: "Uhrzeit", en: "Clock" }, wifi: { de: "WLAN", en: "Wi-Fi" },
    access: { de: "Zugang", en: "Access" }, device: { de: "Gerät", en: "Device" }, restart: { de: "Neustart", en: "Restart" },
  };
  function subLabel(g, sub) {
    const list = g.subgroups || (st.reg && st.reg.subgroups);
    if (Array.isArray(list)) { const f = list.find(x => x.id === sub); if (f) return L(f.label); }
    else if (list && list[sub]) return L(list[sub].label || list[sub]);
    if (SUB_FALLBACK[sub]) return L(SUB_FALLBACK[sub]);
    return String(sub).replace(/[_-]+/g, " ").replace(/^./, c => c.toUpperCase());
  }

  /* ---------------- Bausteine ---------------- */
  const cidOf = id => "s-" + String(id).replace(/[^A-Za-z0-9_-]/g, "_");
  function ctlHTML(s, cid, sec) {
    const v = cur(s, sec), ev = eff(s, sec);
    const secAttr = sec != null ? ' data-sec="' + e(sec) + '"' : "";
    const desc = ' aria-describedby="' + cid + "-err " + cid + '-meta"';
    const inv = st.errors[s.id + (sec != null ? "|" + sec : "")] ? ' aria-invalid="true"' : "";
    const t = s.type || "string";
    if (t === "bool01" || t === "boolYN") {
      const on = t === "bool01" ? ev === "1" : /^y$/i.test(ev);
      return '<label class="switch"><input type="checkbox" role="switch" id="' + cid + '" data-ctl' + secAttr + (on ? " checked" : "") + desc + (sec == null ? ' aria-labelledby="' + cid + '-l"' : "") + '>' +
        '<span class="switch-ui" aria-hidden="true"></span><span class="switch-txt" data-swtxt>' + e(on ? window.t("common.on") : window.t("common.off")) + "</span></label>";
    }
    if (t === "enum") {
      const ch = s.choices || [];
      const short = sec == null && ch.length && ch.length <= 3 && ch.every(c => (L(c.label) || String(c.value)).length <= 16);
      if (short && ch.some(c => String(c.value) === ev)) {
        return '<div class="seg" role="radiogroup" aria-labelledby="' + cid + '-l" id="' + cid + '">' +
          ch.map(c => '<label><input type="radio" name="' + cid + '" value="' + e(c.value) + '" data-ctl' + secAttr + (String(c.value) === ev ? " checked" : "") + desc + "><span>" + e(L(c.label) || c.value) + "</span></label>").join("") + "</div>";
      }
      const known = ch.some(c => String(c.value) === v);
      const first = canClear(s) ? '<option value=""' + (v === "" ? " selected" : "") + ">" + e(show(s, "")) + "</option>"
        : (known ? "" : '<option value="' + e(v) + '" selected>' + e(v === "" ? window.t("set.not_set") : v) + "</option>");
      return '<select class="select" id="' + cid + '" data-ctl' + secAttr + desc + inv + ">" + first +
        ch.map(c => '<option value="' + e(c.value) + '"' + (String(c.value) === v ? " selected" : "") + ">" + e(L(c.label) || c.value) + "</option>").join("") + "</select>";
    }
    if (NUM.has(t)) {
      return '<div class="unit-wrap"><input class="input fig" type="text" inputmode="' + (t === "number" ? "decimal" : "numeric") + '" autocomplete="off" id="' + cid + '" data-ctl' + secAttr +
        ' value="' + e(showNumInput(s, v)) + '"' + (dflt(s) !== "" ? ' placeholder="' + e(showNumInput(s, dflt(s))) + '"' : "") + desc + inv + ">" + (s.unit ? '<span class="unit">' + e(s.unit) + "</span>" : "") + "</div>";
    }
    if (t === "password") {
      const has = savedRaw(s) != null && savedRaw(s) !== "";
      return '<div class="pw-wrap"><input class="input" type="password" autocomplete="new-password" id="' + cid + '" data-ctl' + secAttr + ' value="' + e(st.draft[s.id] || "") + '"' +
        ' placeholder="' + e(window.t(has ? "set.pw_keep" : "set.pw_unset")) + '"' + desc + inv + ">" +
        '<button type="button" class="icon-btn" data-reveal="' + cid + '" aria-pressed="false" aria-label="' + e(window.t("set.pw_show")) + '">' + P.icon("eye") + "</button></div>";
    }
    let extra = ' spellcheck="false" autocomplete="off"';
    let list = "";
    if (t === "host") extra += ' inputmode="url" autocapitalize="off"';
    if (t === "hexid") extra += ' autocapitalize="characters" style="text-transform:uppercase"';
    extra += ' placeholder="' + e(dflt(s) !== "" ? dflt(s) : t === "list" ? window.t("set.list_ph") : "") + '"';
    if (t === "serialport") {
      extra += ' list="' + cid + '-dl"';
      list = '<datalist id="' + cid + '-dl">' + SERIAL.map(p => '<option value="' + p + '"></option>').join("") + "</datalist>";
    }
    return '<input class="input' + (t === "hexid" || t === "port" ? " fig" : "") + '" type="text" id="' + cid + '" data-ctl' + secAttr + ' value="' + e(v) + '"' + extra + desc + inv + ">" + list;
  }

  function instHTML(s, cid) {
    const v = st.saved[s.id];
    const secs = v && typeof v === "object" ? Object.keys(v).sort(natural) : [];
    if (!secs.length) return '<p class="muted" style="font-size:14px">' + e(window.t("set.inst_none")) + "</p>";
    return '<div class="inst" role="group" aria-labelledby="' + cid + '-l">' + secs.map((sec, i) =>
      '<div class="inst-row"><label class="inst-name" for="' + cid + "-" + i + '">' + e(prettySec(s, sec)) + "</label>" + ctlHTML(s, cid + "-" + i, sec) + "</div>").join("") + "</div>";
  }

  function metaHTML(s) {
    const parts = [];
    if (isDirty(s)) {
      parts.push('<span class="chg"><span class="dot"></span>' + e(window.t("set.changed")) + "</span>");
      parts.push('<button type="button" class="link-btn" data-undo>' + P.icon("reset", "sm") + "<span>" + e(window.t("set.undo")) + "</span></button>");
    }
    const m = st.meta[s.id];
    if (m && m.source && SRC_KEYS[m.source] && !isDirty(s)) parts.push('<span class="src">' + e(window.t(SRC_KEYS[m.source])) + "</span>");
    if (!s.instance_of && s.type !== "password") {
      if (dflt(s) !== "") {
        parts.push("<span>" + e(window.t(cur(s) === "" && !s.clearable ? "set.default_active" : "set.default", { v: show(s, dflt(s)) })) + "</span>");
      }
      // clearable (Pharos): Zurücksetzen nur, wenn ein Web-UI-Wert gilt oder gerade eingegeben wurde
      const resettable = canClear(s) ? cur(s) !== "" && (!s.clearable || !m || isDirty(s) || m.source === "ui")
        : (dflt(s) !== "" && norm(s, cur(s)) !== norm(s, dflt(s)));
      if (resettable) parts.push('<button type="button" class="link-btn" data-reset>' + e(window.t("set.reset")) + "</button>");
    }
    if (NUM.has(s.type) && (s.min != null || s.max != null)) {
      parts.push("<span>" + e(s.min != null && s.max != null
        ? window.t("set.range", { min: show(s, s.min), max: show(s, s.max) })
        : s.min != null ? window.t("set.min", { min: show(s, s.min) }) : window.t("set.max", { max: show(s, s.max) })) + "</span>");
    }
    return parts.join("");
  }
  /* Pharos startet sich nicht selbst neu: Einstellungen mit apply.restart "pharos" wirken erst nach einem
   * Neustart des Dienstes; die übrigen Dienste (modbusd, …) startet der Supervisor nach dem Speichern neu. */
  const restartSplit = rs => ({ self: rs.includes("pharos"), others: rs.filter(x => x !== "pharos") });
  function noteHTML(s) {
    const m = st.meta[s.id];
    if (!isDirty(s)) {
      return m && m.pending ? P.notice("caution", e(window.t("set.pending_restart", { v: m.running == null ? window.t("set.not_set") : show(s, m.running) })), "refresh") : "";
    }
    const rs = restartSplit((s.apply || {}).restart || []);
    let h = "";
    if (s.risk === "danger") h += P.notice("danger", e(window.t("set.danger_note")));
    else if (s.risk === "caution" && !rs.self) h += P.notice("caution", e(window.t("set.caution_note")));
    if (rs.self) h += P.notice("info", e(window.t("set.restart_pharos_note")), "refresh");
    if (rs.others.length) h += P.notice("info", e(window.t("set.restart_note", { list: rs.others.join(", ") })), "refresh");
    return h;
  }
  function errFor(s) {
    const own = st.errors[s.id];
    if (own) return own;
    const k = Object.keys(st.errors).find(x => x.startsWith(s.id + "|"));
    return k ? prettySec(s, k.split("|")[1]) + ": " + st.errors[k] : "";
  }
  function riskTag(r) {
    if (r === "danger") return '<span class="risk-tag danger">' + P.icon("shield") + e(window.t("set.risk_danger")) + "</span>";
    if (r === "caution") return '<span class="risk-tag caution">' + e(window.t("set.risk_caution")) + "</span>";
    return "";
  }
  function rowHTML(s) {
    const cid = cidOf(s.id);
    const err = errFor(s);
    return '<div class="srow' + (isDirty(s) ? " dirty" : "") + '" data-id="' + e(s.id) + '"' + (visible(s) ? "" : " hidden") + ">" +
      '<div class="srow-main"><div class="srow-label">' +
      (s.instance_of ? '<span class="lbl" id="' + cid + '-l">' : '<label for="' + cid + '" id="' + cid + '-l">') + e(L(s.label)) + (s.instance_of ? "</span>" : "</label>") +
      P.tip(L(s.help), L(s.label)) + riskTag(s.risk) + "</div>" +
      '<div class="srow-meta" id="' + cid + '-meta" data-meta>' + metaHTML(s) + "</div></div>" +
      '<div class="srow-ctl">' + (s.instance_of ? instHTML(s, cid) : ctlHTML(s, cid)) + "</div>" +
      '<p class="srow-err" id="' + cid + '-err" data-err>' + (err ? P.icon("alert", "sm") + e(err) : "") + "</p>" +
      '<div class="srow-note" data-note>' + noteHTML(s) + "</div></div>";
  }
  function updateRow(row) {
    const s = st.byId[row.dataset.id];
    if (!s) return;
    row.classList.toggle("dirty", isDirty(s));
    $("[data-meta]", row).innerHTML = metaHTML(s);
    const err = errFor(s);
    $("[data-err]", row).innerHTML = err ? P.icon("alert", "sm") + e(err) : "";
    $("[data-note]", row).innerHTML = noteHTML(s);
    $$("[data-ctl]", row).forEach(c => {
      const k = s.id + (c.dataset.sec != null ? "|" + c.dataset.sec : "");
      if (c.type !== "radio" && c.type !== "checkbox") c.setAttribute("aria-invalid", st.errors[k] ? "true" : "false");
    });
  }
  function updateVisibility() {
    $$("#set-main .srow").forEach(row => {
      const s = st.byId[row.dataset.id];
      if (s) row.hidden = !visible(s);
    });
  }

  function paramHTML(a, p, i) {
    const cid = cidOf(a.id) + "-p" + i;
    const lab = '<label for="' + cid + '">' + e(L(p.label) || p.name) + "</label>";
    const d = p.default != null ? String(p.default) : "";
    let ctl;
    if (p.type === "enum") {
      ctl = '<select class="select" id="' + cid + '" data-param="' + e(p.name) + '">' + (p.choices || []).map(c => '<option value="' + e(c.value) + '"' + (String(c.value) === d ? " selected" : "") + ">" + e(L(c.label) || c.value) + "</option>").join("") + "</select>";
    } else if (p.type === "bool01" || p.type === "boolYN") {
      const on = d === "1" || /^y$/i.test(d) || d === "true";
      return '<div class="field"><span class="flabel">' + e(L(p.label) || p.name) + '</span><label class="switch"><input type="checkbox" role="switch" id="' + cid + '" data-param="' + e(p.name) + '" data-ptype="' + e(p.type) + '"' + (on ? " checked" : "") + '><span class="switch-ui" aria-hidden="true"></span></label></div>';
    } else {
      ctl = '<input class="input" type="text" id="' + cid + '" data-param="' + e(p.name) + '" data-ptype="' + e(p.type) + '" value="' + e(d) + '"' + (NUM.has(p.type) ? ' inputmode="decimal"' : "") + ">";
    }
    return '<div class="field">' + lab + ctl + "</div>";
  }
  function actionHTML(a) {
    const params = a.params || [];
    if (a.ui === "inventory_editor") {   // verschachteltes Inventar: eigener Editor in der Einrichtung
      return '<div class="arow" data-action="' + e(a.id) + '"><div class="srow-main"><div class="srow-label"><span class="lbl">' + e(L(a.label)) + "</span></div>" +
        '<p class="muted" style="font-size:14px;margin-top:2px;max-width:60ch">' + e(L(a.help)) + "</p></div>" +
        '<a class="btn secondary sm" href="#setup/modules">' + P.icon("panel", "sm") + "<span>" + e(window.t("set.open_editor")) + "</span></a></div>";
    }
    return '<div class="arow" data-action="' + e(a.id) + '"><div class="srow-main"><div class="srow-label"><span class="lbl">' + e(L(a.label)) + "</span>" + riskTag(a.risk) + "</div>" +
      '<p class="muted" style="font-size:14px;margin-top:2px;max-width:60ch">' + e(L(a.help)) + "</p></div>" +
      '<button type="button" class="btn secondary sm" data-run>' + P.icon("play", "sm") + "<span>" + e(window.t("set.run")) + "</span></button>" +
      (params.length ? '<div class="arow-params">' + params.map((p, i) => paramHTML(a, p, i)).join("") + "</div>" : "") +
      '<div class="arow-res" data-res aria-live="polite"></div></div>';
  }
  S.viewHTML = function (v) {
    return '<details class="vview" data-vid="' + e(v.id) + '"><summary>' + P.icon("list") + "<span>" + e(L(v.label)) + "</span>" + P.tip(L(v.help), L(v.label)) +
      '<span class="chev-i">' + P.icon("chev-down") + "</span></summary>" +
      '<div class="vview-body"><p class="muted">' + e(window.t("common.loading")) + "</p></div></details>";
  };

  function groupItems(gid) {
    return {
      settings: st.reg.settings.filter(s => s.group === gid),
      actions: st.reg.actions.filter(a => a.group === gid),
      views: st.reg.views.filter(v => v.group === gid),
      gid,
    };
  }
  function bySub(list) {
    const order = [], map = {};
    list.forEach(s => { const k = s.subgroup || ""; if (!map[k]) { map[k] = []; order.push(k); } map[k].push(s); });
    return order.map(k => ({ sub: k, items: map[k] }));
  }
  function notices() {
    let h = "";
    if (st.sample) h += P.notice("sample", "<b>" + e(window.t("set.sample_t")) + "</b> " + e(window.t("set.sample")));
    if (st.valuesErr) h += P.notice("caution", e(window.t("set.values_err")));
    return h;
  }
  function groupHTML(g) {
    const it = groupItems(g.id);
    const basic = it.settings.filter(s => !s.advanced), adv = it.settings.filter(s => s.advanced);
    let h = '<a class="link-btn back-link" href="#settings">' + P.icon("chev-left", "sm") + "<span>" + e(window.t("set.all")) + "</span></a>" +
      '<div class="grp-head"><span class="gi">' + P.icon(g.icon) + "</span><div><h2 id=\"grp-title\" tabindex=\"-1\">" + e(L(g.label)) + "</h2>" +
      (g.description ? "<p>" + e(L(g.description)) + "</p>" : "") + "</div></div>" + notices() +
      (S.panels[g.id] ? S.panels[g.id].html() : "");
    const all = bySub(it.settings);
    const fold = (key, title, n, inner, open, cls) =>
      '<details class="adv ' + cls + '" data-adv="' + e(key) + '"' + (open ? " open" : "") + "><summary>" + P.icon("chev-down") +
      '<span class="subd-t">' + e(title) + '</span><span class="subd-n">' + e(n === 1 ? window.t("set.n_one") : window.t("set.n_other", { n })) + "</span></summary>" + inner + "</details>";
    if (basic.length > 16) {
      // Viele Grundeinstellungen (z. B. je Gerätetyp): jede Untergruppe einklappbar, „Erweitert" jeweils darin
      all.forEach(sg => {
        const key = g.id + "/" + sg.sub;
        const b = sg.items.filter(s => !s.advanced), a = sg.items.filter(s => s.advanced);
        const open = st.advOpen.has("sub:" + key) || sg.items.some(isDirty);
        const n = sg.items.length;
        h += '<section class="sub"><details class="adv subd" data-adv="sub:' + e(key) + '"' + (open ? " open" : "") + "><summary>" + P.icon("chev-down") +
          '<span class="subd-t">' + e(sg.sub ? subLabel(g, sg.sub) : L(g.label)) + '</span><span class="subd-n">' + e(n === 1 ? window.t("set.n_one") : window.t("set.n_other", { n })) + "</span></summary>" +
          (b.length ? '<div class="sub-body">' + b.map(rowHTML).join("") + "</div>" : "") +
          (a.length ? '<details class="adv inner" data-adv="adv:' + e(key) + '"' + (st.advOpen.has("adv:" + key) || !b.length || a.some(isDirty) ? " open" : "") + "><summary>" + P.icon("chev-down") +
            "<span>" + e(window.t("set.advanced", { n: a.length })) + '</span></summary><div class="sub-body">' + a.map(rowHTML).join("") + "</div></details>" : "") +
          "</details></section>";
      });
      return h + toolsHTML(it);
    }
    // Normalfall: Grundeinstellungen offen, alles Erweiterte hinter EINER Klappe
    const subs = bySub(basic);
    subs.forEach(sg => {
      h += '<section class="sub">' + (sg.sub && subs.length > 1 ? '<div class="sub-head"><h3>' + e(subLabel(g, sg.sub)) + "</h3></div>" : '<div style="height:4px"></div>') +
        '<div class="sub-body">' + sg.items.map(rowHTML).join("") + "</div></section>";
    });
    if (!basic.length && adv.length) h += P.notice("info", e(window.t("set.only_advanced")));
    if (adv.length) {
      const open = st.advOpen.has(g.id) || adv.some(isDirty);
      const asubs = bySub(adv);
      const inner = adv.length > 12 && asubs.length > 1
        ? asubs.map(sg => fold("adv:" + g.id + "/" + sg.sub, sg.sub ? subLabel(g, sg.sub) : L(g.label), sg.items.length,
          '<div class="sub-body">' + sg.items.map(rowHTML).join("") + "</div>", st.advOpen.has("adv:" + g.id + "/" + sg.sub) || sg.items.some(isDirty), "inner")).join("")
        : asubs.map(sg => (sg.sub && asubs.length > 1 ? '<div class="sub-head"><h3>' + e(subLabel(g, sg.sub)) + "</h3></div>" : "") + '<div class="sub-body">' + sg.items.map(rowHTML).join("") + "</div>").join("");
      h += '<section class="sub"><details class="adv subd" data-adv="' + e(g.id) + '"' + (open ? " open" : "") + "><summary>" + P.icon("chev-down") +
        '<span class="subd-t">' + e(window.t("set.advanced", { n: adv.length })) + '</span><span class="subd-n">' + e(window.t("set.advanced_hint")) + "</span></summary>" +
        inner + "</details></section>";
    }
    return h + toolsHTML(it);
  }
  function toolsHTML(it) {
    let h = "";
    const g = it.gid;
    const sec = (key, title, n, body, openDefault) => {
      const open = st.advOpen.has(key) || (openDefault && !st.advClosed.has(key));
      return '<section class="sub"><details class="adv subd" data-adv="' + e(key) + '"' + (open ? " open" : "") + "><summary>" + P.icon("chev-down") +
        '<span class="subd-t">' + e(title) + '</span><span class="subd-n">' + e(String(n)) + "</span></summary>" +
        '<div class="sub-body">' + body + "</div></details></section>";
    };
    if (it.actions.length) h += sec("act:" + g, window.t("set.actions"), it.actions.length, it.actions.map(actionHTML).join(""), it.actions.length <= 3);
    if (it.views.length) h += sec("view:" + g, window.t("set.views"), it.views.length, it.views.map(S.viewHTML).join(""), false);
    if (!it.settings.length && !it.actions.length && !it.views.length) h += P.notice("info", e(window.t("set.group_empty")));
    return h;
  }
  function searchHTML(q) {
    const words = q.toLowerCase().split(/\s+/).filter(Boolean);
    const hit = s => {
      const hay = [L(s.label), L(s.help), s.id, s.key || "", (s.label || {}).de, (s.label || {}).en].join(" ").toLowerCase();
      return words.every(w => hay.includes(w));
    };
    let h = '<div class="grp-head"><span class="gi">' + P.icon("search") + '</span><div><h2 id="grp-title" tabindex="-1">' + e(window.t("set.search_res", { q })) + "</h2></div></div>";
    let n = 0;
    st.reg.groups.forEach(g => {
      const list = st.reg.settings.filter(s => s.group === g.id && hit(s));
      if (!list.length) return;
      n += list.length;
      h += '<section class="sub"><div class="sub-head"><h3><a href="#settings/' + e(g.id) + '">' + e(L(g.label)) + "</a></h3></div><div class=\"sub-body\">" + list.map(rowHTML).join("") + "</div></section>";
    });
    if (!n) h += P.notice("info", e(window.t("set.search_none")));
    return h;
  }

  /* ---------------- Seitenleiste ---------------- */
  function renderRail() {
    const g = st.group;
    const items = st.reg.groups.map(gr => {
      const it = groupItems(gr.id);
      const dirty = it.settings.filter(isDirty).length;
      const n = it.settings.length;
      const sub = dirty ? '<span class="gc" style="color:var(--sun-ink);font-weight:600">' + e(window.t("set.n_changed", { n: dirty })) + "</span>"
        : '<span class="gc">' + e(n === 1 ? window.t("set.n_one") : n ? window.t("set.n_other", { n }) : window.t("set.n_tools")) + "</span>";
      const badge = S.panels[gr.id] && S.panels[gr.id].railBadge ? S.panels[gr.id].railBadge() : "";
      return '<a class="grp" href="#settings/' + e(gr.id) + '"' + (g === gr.id && !st.search ? ' aria-current="page"' : "") + '><span class="gi">' + P.icon(gr.icon) + '</span><span class="gl">' + e(L(gr.label)) + badge + "<br>" + sub + '</span><span class="chev">' + P.icon("chev-right", "sm") + "</span></a>";
    });
    items.push("<hr>");
    items.push('<a class="grp" href="#settings/-net"' + (g === "-net" && !st.search ? ' aria-current="page"' : "") + '><span class="gi">' + P.icon("wifi") + '</span><span class="gl">' + e(window.t("sys.title")) + '<br><span class="gc">' + e(window.t("sys.rail_sub")) + '</span></span><span class="chev">' + P.icon("chev-right", "sm") + "</span></a>");
    items.push('<a class="grp" href="#setup"><span class="gi">' + P.icon("flag") + '</span><span class="gl">' + e(window.t("set.wizard")) + '<br><span class="gc">' + e(window.t("set.wizard_sub")) + '</span></span><span class="chev">' + P.icon("chev-right", "sm") + "</span></a>");
    $("#set-groups").innerHTML = items.join("");
  }

  function renderMain(focusTitle) {
    const main = $("#set-main");
    if (st.search) main.innerHTML = searchHTML(st.search);
    else if (st.group === "-net") { main.innerHTML = '<a class="link-btn back-link" href="#settings">' + P.icon("chev-left", "sm") + "<span>" + e(window.t("set.all")) + "</span></a>" + '<div id="sys-box" class="set-main"></div>'; P.system.render($("#sys-box")); }
    else {
      const g = st.reg.groups.find(x => x.id === st.group) || st.reg.groups[0];
      main.innerHTML = g ? groupHTML(g) : P.notice("info", e(window.t("set.group_empty")));
      if (g && S.panels[g.id] && S.panels[g.id].bind) S.panels[g.id].bind(main);
    }
    if (focusTitle) { const h = $("#grp-title", main); if (h) h.focus({ preventScroll: true }); }
  }

  function dirtyCount() { return Object.keys(st.draft).length; }
  function updateSavebar() {
    const n = dirtyCount();
    const onSettings = !$("#view-settings").hidden;
    $("#savebar").hidden = !(n && onSettings);
    $("#savebar-txt").textContent = n === 1 ? window.t("save.n_one") : window.t("save.n_other", { n });
    $("#nav-dirty").hidden = !n;
    $("#save-go").disabled = st.saving;
  }
  S.updateSavebar = updateSavebar;
  S.refreshRail = function () { if (st.reg && !$("#view-settings").hidden && !st.saving) renderRail(); };
  S.dirtyCount = dirtyCount;

  /* ---------------- Eingaben ---------------- */
  function onCtl(el, commit) {
    const row = el.closest(".srow");
    if (!row) return;
    const s = st.byId[row.dataset.id];
    if (!s) return;
    const sec = el.dataset.sec != null ? el.dataset.sec : undefined;
    let v;
    if (el.type === "checkbox") {
      v = s.type === "boolYN" ? (el.checked ? "Y" : "N") : (el.checked ? "1" : "0");
      const tx = el.parentElement.querySelector("[data-swtxt]");
      if (tx) tx.textContent = el.checked ? window.t("common.on") : window.t("common.off");
    } else v = el.value;
    setDraft(s, v, sec);
    const key = s.id + (sec != null ? "|" + sec : "");
    const showErr = commit || st.errors[key] || el.type === "checkbox" || el.type === "radio" || el.tagName === "SELECT";
    if (showErr) {
      const err = (s.type === "password" && !v) ? null : validate(s, v);
      if (err && (isDirty(s))) st.errors[key] = err; else delete st.errors[key];
    }
    updateRow(row);
    updateVisibility();
    renderRail();
    updateSavebar();
  }

  async function runAction(row, btn) {
    const a = st.actions[row.dataset.action];
    if (!a) return;
    const body = {};
    for (const inp of $$("[data-param]", row)) {
      const p = (a.params || []).find(x => x.name === inp.dataset.param) || {};
      let v = inp.type === "checkbox" ? (p.type === "boolYN" ? (inp.checked ? "Y" : "N") : (inp.checked ? 1 : 0)) : inp.value;
      if (NUM.has(p.type) && v !== "") {
        const n = parseNum(v);
        if (n === null) { $("[data-res]", row).innerHTML = '<p class="err-txt">' + e(L(p.label) + ": " + window.t("val.number")) + "</p>"; inp.focus(); return; }
        v = n;
      }
      body[inp.dataset.param] = v;
    }
    if (a.risk === "caution" || a.risk === "danger") {
      const ok = await P.confirm({
        tone: a.risk, title: L(a.label),
        html: "<p>" + e(L(a.help)) + "</p>" + (a.risk === "danger" ? "<p>" + e(window.t("set.danger_action")) + "</p>" : ""),
        ack: a.risk === "danger" ? window.t("set.ack") : null,
        confirm: window.t("set.run_confirm"),
      });
      if (!ok) return;
      body.confirm = true;          // Server prueft das bei schaltenden Aktionen (z. B. PV-Aus/-Ein) erneut
    }
    P.busy(btn, true);
    const res = $("[data-res]", row);
    try {
      let r = await P.api(a.endpoint, { method: a.method || "POST", body: (a.method || "POST") === "GET" ? undefined : body, timeout: 300000 });
      if (r && r.needs_second_confirm) {          // z. B. Werksreset: zweite, ausdrückliche Bestätigung
        const ok2 = await P.confirm({ tone: "danger", title: L(a.label), html: "<p>" + e(srvMsg(r.message || "")) + "</p><p>" + e(window.t("set.second_confirm")) + "</p>",
          ack: window.t("set.ack"), confirm: window.t("set.run_confirm") });
        if (!ok2) { P.busy(btn, false); res.innerHTML = ""; return; }
        r = await P.api(a.endpoint, { method: "POST", body: Object.assign({}, body, { confirm_token: r.token }), timeout: 300000 });
      }
      res.innerHTML = (r && r.ok === false ? '<p class="err-txt">' + e(srvMsg(r.error || window.t("err.unknown"))) + "</p>" : '<p class="ok-txt">' + P.icon("check", "sm") + " " + e(window.t("set.run_done")) + "</p>") + P.resultView(r);
    } catch (err) {
      res.innerHTML = '<p class="err-txt">' + e(P.errText(err)) + "</p>";
    }
    P.busy(btn, false);
  }

  function rowsOf(data, v) {
    const first = (v.columns && v.columns[0] && v.columns[0].key) || "key";
    if (Array.isArray(data)) return data.map(r => (r && typeof r === "object" ? r : { [first]: r }));
    if (data && Array.isArray(data.rows)) return data.rows;
    if (data && typeof data === "object") {
      return Object.keys(data).sort(natural).map(k => {
        const o = data[k];
        if (o && typeof o === "object" && !Array.isArray(o)) return Object.assign({ [first]: k }, o);
        return { [first]: k, value: o };
      });
    }
    return [];
  }
  function tableHTML(v, rows) {
    let cols = v.columns && v.columns.length ? v.columns : Object.keys(rows[0] || {}).map(k => ({ key: k, label: { de: k, en: k } }));
    // Spalten, die erst die Daten kennen (z. B. je Gateway "Kanal[MAC]" in den Suchtabellen), hinten anhängen
    if (v.dynamic_columns && rows.length) {
      const known = new Set(cols.map(c => c.key));
      cols = cols.concat(Object.keys(rows[0]).filter(k => !known.has(k)).map(k => ({ key: k, label: { de: k, en: k } })));
    }
    if (!rows.length) return '<p class="muted">' + e(window.t("set.view_empty")) + "</p>";
    const numeric = cols.map(c => rows.every(r => r[c.key] === undefined || r[c.key] === null || r[c.key] === "" || P.fmt.isNum(r[c.key])));
    return '<div class="table-wrap"><table class="tbl"><thead><tr>' + cols.map((c, i) => '<th scope="col"' + (numeric[i] && i ? ' class="num"' : "") + ">" + e(L(c.label) || c.key) + (c.help ? P.tip(L(c.help), L(c.label)) : "") + "</th>").join("") + "</tr></thead><tbody>" +
      rows.map(r => "<tr>" + cols.map((c, i) => "<td" + (numeric[i] && i ? ' class="num"' : "") + ">" + e(c.values && c.values[r[c.key]] ? L(c.values[r[c.key]]) : r[c.key] === undefined || r[c.key] === null || r[c.key] === "" ? "–" : (typeof r[c.key] === "object" ? JSON.stringify(r[c.key]) : r[c.key])) + "</td>").join("") + "</tr>").join("") +
      "</tbody></table></div>";
  }
  async function loadView(det) {
    const v = st.views[det.dataset.vid];
    if (!v) return;
    const body = $(".vview-body", det);
    body.innerHTML = '<p class="muted">' + e(window.t("common.loading")) + "</p>";
    let rows, sample = false;
    try {
      rows = rowsOf(await P.api(v.data), v);
    } catch (err) {
      body.innerHTML = '<p class="err-txt">' + e(P.errText(err)) + '</p><div><button type="button" class="btn secondary sm" data-vreload>' + P.icon("refresh", "sm") + "<span>" + e(window.t("common.retry")) + "</span></button></div>"; return;
    }
    body.innerHTML = (sample ? P.notice("sample", e(window.t("set.view_sample"))) : "") + tableHTML(v, rows) +
      '<div style="display:flex;gap:12px;align-items:center"><button type="button" class="btn secondary sm" data-vreload>' + P.icon("refresh", "sm") + "<span>" + e(window.t("common.refresh")) + '</span></button><span class="muted" style="font-size:13.5px">' + e(window.t("set.view_at", { t: P.fmt.timeSec(Date.now() / 1000) })) + "</span></div>";
  }
  /** Ansichten in einem beliebigen Container (auch Diagnose) bedienbar machen. */
  S.bindViews = function (root) {
    root.addEventListener("toggle", ev => {
      const det = ev.target;
      if (det.matches && det.matches("details.vview") && det.open) loadView(det);
      if (det.matches && det.matches("details.adv")) {
        if (det.open) { st.advOpen.add(det.dataset.adv); st.advClosed.delete(det.dataset.adv); } else { st.advOpen.delete(det.dataset.adv); st.advClosed.add(det.dataset.adv); }
      }
    }, true);
    root.addEventListener("click", ev => {
      const b = ev.target.closest("[data-vreload]");
      if (b) loadView(b.closest("details.vview"));
    });
  };

  /* ---------------- Speichern ---------------- */
  function dangerHTML(ids) {
    return "<p>" + e(window.t("set.danger_body")) + "</p><ul>" + ids.map(id => {
      const s = st.byId[id];
      if (!s) return "<li><b>" + e(id) + "</b></li>";
      let chg;
      if (s.instance_of) chg = Object.keys(st.draft[id] || {}).map(sec => prettySec(s, sec) + ": " + window.t("set.from_to", { old: show(s, savedStr(s, sec)), new: show(s, st.draft[id][sec]) })).join("; ");
      else chg = window.t("set.from_to", { old: show(s, savedStr(s)), new: show(s, st.draft[id]) });
      return "<li><b>" + e(L(s.label)) + '</b><div class="chg">' + e(chg) + '</div><div style="margin-top:4px">' + e(L(s.help)) + "</div></li>";
    }).join("") + "</ul>";
  }
  async function askDanger(ids) {
    return P.confirm({ tone: "danger", title: ids.length === 1 ? window.t("set.danger_t_one") : window.t("set.danger_t_other", { n: ids.length }), html: dangerHTML(ids), ack: window.t("set.ack"), confirm: window.t("set.danger_go") });
  }
  async function save() {
    if (st.saving) return;
    const ids = Object.keys(st.draft);
    if (!ids.length) return;
    // 1) Prüfen
    let bad = null;
    ids.forEach(id => {
      const s = st.byId[id];
      if (!s) return;
      const d = st.draft[id];
      if (s.instance_of) Object.keys(d).forEach(sec => { const m = validate(s, d[sec]); if (m) { st.errors[id + "|" + sec] = m; bad = bad || id; } else delete st.errors[id + "|" + sec]; });
      else { const m = validate(s, d); if (m) { st.errors[id] = m; bad = bad || id; } else delete st.errors[id]; }
    });
    if (bad) {
      if (!$('#set-main .srow[data-id="' + CSS.escape(bad) + '"]')) { st.group = st.byId[bad].group; st.search = ""; $("#set-search").value = ""; renderRail(); }
      renderMain();
      const row = $('#set-main .srow[data-id="' + CSS.escape(bad) + '"]');
      for (let d = row && row.closest("details"); d; d = d.parentElement && d.parentElement.closest("details")) d.open = true;
      if (row) { row.scrollIntoView({ block: "center" }); const c = $("[data-ctl]", row); if (c) c.focus({ preventScroll: true }); }
      P.toast(window.t("save.invalid"), "bad");
      return;
    }
    // 2) Gefährliches ausdrücklich bestätigen lassen
    let confirm = ids.filter(id => st.byId[id] && st.byId[id].risk === "danger");
    if (confirm.length && !(await askDanger(confirm))) return;
    const values = {};
    ids.forEach(id => { values[id] = wireValue(st.byId[id]); });
    st.saving = true;
    updateSavebar();
    P.busy($("#save-go"), true);
    let r;
    try {
      for (let round = 0; round < 2; round++) {
        r = await P.post("/api/settings", { values, confirm }, { timeout: 60000 });
        const need = (r && r.needs_confirm) || [];
        if (!need.length) break;
        if (!(await askDanger(need))) { r = null; break; }
        confirm = Array.from(new Set(confirm.concat(need)));
      }
    } catch (err) {
      // Pharos meldet Ausnahmen als HTTP 500 mit {"ok": false, "errors": {"_": "..."}}
      r = err.data && typeof err.data === "object" ? err.data : { ok: false, error: P.errText(err) };
    }
    st.saving = false;
    P.busy($("#save-go"), false);
    if (!r) { updateSavebar(); return; }
    const errors = Object.assign({}, r.errors || {});
    if (errors._) { r.error = r.error || errors._; delete errors._; }
    Object.keys(errors).forEach(id => { st.errors[id] = srvMsg(errors[id]); });
    const applied = r.applied || (r.ok ? ids : []);
    applied.forEach(id => {
      const s = st.byId[id];
      if (!s) return;
      if (s.instance_of) { const o = Object.assign({}, st.saved[id] || {}); Object.keys(values[id]).forEach(k => { o[k] = values[id][k] === "" ? null : values[id][k]; }); st.saved[id] = o; }
      else if (s.type === "password") st.saved[id] = values[id] ? "********" : st.saved[id];
      else st.saved[id] = values[id] === "" ? null : values[id];
      delete st.draft[id];
      Object.keys(st.errors).forEach(k => { if (k === id || k.startsWith(id + "|")) delete st.errors[k]; });
    });
    // Pharos-Werte mit Rückfall (leer = pharos.toml/automatisch) samt Herkunft und „wirkt nach Neustart“ neu lesen
    if (!st.sample && applied.some(id => st.byId[id] && st.byId[id].clearable)) await loadValues();
    else if (applied.length) await loadMeta();
    renderRail();
    renderMain();
    updateSavebar();
    if (r.pending && r.pending.network) await confirmNetwork(r.pending.network, values);
    if (r.ok) {
      const rs = restartSplit(r.restart || []);
      P.toast((st.sample ? window.t("save.done_sample") : window.t("save.done")) +
        (rs.others.length ? " " + window.t("save.restarted", { list: rs.others.join(", ") }) : "") +
        (rs.self ? " " + window.t("save.restart_pharos") : ""), "good");
    } else if (r.error) {
      P.toast(window.t("save.failed", { msg: srvMsg(r.error) }), "bad");
    } else {
      P.toast(applied.length ? window.t("save.partial", { n: applied.length }) : window.t("save.rejected"), "bad");
    }
  }
  /** Netzwerk geändert: behalten oder zurücksetzen. Ohne Antwort setzt Pharos nach der Frist selbst zurück
   *  (falls die Seite unter der alten Adresse nicht mehr erreichbar ist). */
  async function confirmNetwork(net, values) {
    const addr = values["network.ipv4_mode"] === "static" && values["network.ipv4_address"] ? values["network.ipv4_address"] : null;
    const html = "<p>" + e(window.t("net.keep_q", { s: net.rollback_s || 120 })) + "</p>" +
      (addr ? "<p>" + e(window.t("net.new_addr", { addr: "http://" + addr + ":" + (location.port || "8788") })) + "</p>" : "");
    const keep = await P.confirm({ tone: "caution", title: window.t("net.keep_t"), html, confirm: window.t("net.keep"), cancel: window.t("net.revert") });
    try {
      await P.post(keep ? "/api/system/network/keep" : "/api/system/network/revert", { token: net.token }, { timeout: 60000 });
      P.toast(window.t(keep ? "net.kept" : "net.reverted"), keep ? "good" : "bad");
    } catch (err) {
      P.toast(P.errText(err), "bad");
    }
    if (!keep) await loadValues();
  }
  async function discard() {
    const n = dirtyCount();
    if (!n) return;
    const ok = await P.confirm({ tone: "neutral", title: window.t("save.discard_t"), html: "<p>" + e(n === 1 ? window.t("save.discard_one") : window.t("save.discard_other", { n })) + "</p>", confirm: window.t("save.discard") });
    if (!ok) return;
    st.draft = {};
    st.errors = {};
    renderRail();
    renderMain();
    updateSavebar();
  }

  /* ---------------- Einstieg ---------------- */
  S.init = function () {
    const main = $("#set-main");
    main.addEventListener("input", ev => { if (ev.target.matches("[data-ctl]")) onCtl(ev.target, false); });
    main.addEventListener("change", ev => { if (ev.target.matches("[data-ctl]")) onCtl(ev.target, true); });
    main.addEventListener("click", ev => {
      const b = ev.target.closest("button");
      if (!b) return;
      const row = b.closest(".srow");
      if (b.hasAttribute("data-reset") && row) {
        const s = st.byId[row.dataset.id];
        setDraft(s, canClear(s) ? "" : dflt(s));
        delete st.errors[s.id];
        row.outerHTML = rowHTML(s);
        const nr = $('#set-main .srow[data-id="' + CSS.escape(s.id) + '"] [data-ctl]');
        if (nr) nr.focus();
        updateVisibility(); renderRail(); updateSavebar();
      } else if (b.hasAttribute("data-undo") && row) {
        const s = st.byId[row.dataset.id];
        delete st.draft[s.id];
        Object.keys(st.errors).forEach(k => { if (k === s.id || k.startsWith(s.id + "|")) delete st.errors[k]; });
        row.outerHTML = rowHTML(s);
        const nr = $('#set-main .srow[data-id="' + CSS.escape(s.id) + '"] [data-ctl]');
        if (nr) nr.focus();
        updateVisibility(); renderRail(); updateSavebar();
      } else if (b.dataset.reveal) {
        const inp = document.getElementById(b.dataset.reveal);
        const on = inp.type === "password";
        inp.type = on ? "text" : "password";
        b.setAttribute("aria-pressed", String(on));
        b.setAttribute("aria-label", window.t(on ? "set.pw_hide" : "set.pw_show"));
        b.innerHTML = P.icon(on ? "eye-off" : "eye");
      } else if (b.hasAttribute("data-run")) {
        runAction(b.closest(".arow"), b);
      }
    });
    S.bindViews(main);
    let tmr = null;
    $("#set-search").addEventListener("input", ev => {
      clearTimeout(tmr);
      tmr = setTimeout(() => {
        st.search = ev.target.value.trim();
        $("#set-layout").classList.toggle("has-group", !!st.search || !!st.group);
        renderRail();
        renderMain();
      }, 150);
    });
    $("#save-go").addEventListener("click", save);
    $("#save-discard").addEventListener("click", discard);
    window.addEventListener("beforeunload", ev => { if (dirtyCount()) { ev.preventDefault(); ev.returnValue = ""; } });
    P.on("lang", () => { if (st.reg && !$("#view-settings").hidden) { renderRail(); renderMain(); updateSavebar(); } });
  };

  S.enter = async function (sub) {
    const main = $("#set-main");
    if (!st.reg) main.innerHTML = '<p class="muted">' + e(window.t("common.loading")) + "</p>";
    try {
      await S.ensure();
    } catch (err) {
      main.innerHTML = P.notice("danger", e(window.t("set.load_err")) + " " + e(P.errText(err)));
      return;
    }
    const valid = sub && (sub === "-net" || st.reg.groups.some(g => g.id === sub));
    const changed = st.group !== (valid ? sub : null);
    st.group = valid ? sub : null;
    $("#set-layout").classList.toggle("has-group", !!st.group || !!st.search);
    if (!st.group && !st.search) {
      // Desktop zeigt die erste Gruppe, Mobil die Liste
      st.group = null;
    }
    const shown = st.group || (st.reg.groups[0] && st.reg.groups[0].id) || "-net";
    const keep = st.group;
    st.group = shown;
    renderRail();
    if (!keep) $$("#set-groups .grp").forEach(a => { if (window.matchMedia("(max-width: 760px)").matches) a.removeAttribute("aria-current"); });
    renderMain(changed && !!keep);
    st.group = keep || shown;
    updateSavebar();
  };
})();
