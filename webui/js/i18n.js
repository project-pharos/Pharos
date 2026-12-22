"use strict";
/* Pharos — Sprache (DE/EN).
 * Alle UI-Texte liegen in i18n/de.json und i18n/en.json.
 * t(schlüssel, {platzhalter}) liefert den Text, L({de, en}) einen Register-Text. */
(function () {
  const P = window.P = window.P || {};
  const SUPPORTED = ["de", "en"];
  let lang = "de";
  let dict = {};
  let fallbackDict = {};

  function storedLang() {
    try {
      const v = localStorage.getItem("pharos.lang");
      return SUPPORTED.includes(v) ? v : null;
    } catch (e) {
      return null;
    }
  }

  function browserLang() {
    const list = (navigator.languages && navigator.languages.length) ? navigator.languages : [navigator.language || "en"];
    for (const l of list) {
      const base = String(l).toLowerCase().slice(0, 2);
      if (SUPPORTED.includes(base)) return base;
    }
    return "en";
  }

  async function fetchDict(l) {
    const r = await fetch("i18n/" + l + ".json", { cache: "no-cache" });
    if (!r.ok) throw new Error("i18n " + l + " " + r.status);
    return r.json();
  }

  /** Text zum Schlüssel; {name} wird ersetzt. Fehlt der Schlüssel, erscheint er selbst. */
  window.t = function (key, vars) {
    let s = dict[key];
    if (s == null) s = fallbackDict[key];
    if (s == null) return key;
    if (vars) s = s.replace(/\{(\w+)\}/g, (m, k) => (vars[k] != null ? String(vars[k]) : m));
    return s;
  };

  /** Register-Text {de, en} in der aktuellen Sprache. */
  window.L = function (obj) {
    if (obj == null) return "";
    if (typeof obj === "string") return obj;
    return obj[lang] || obj.en || obj.de || "";
  };

  function apply(root) {
    const r = root || document;
    r.querySelectorAll("[data-i18n]").forEach(el => { el.textContent = window.t(el.dataset.i18n); });
    r.querySelectorAll("[data-i18n-attr]").forEach(el => {
      el.dataset.i18nAttr.split(";").forEach(pair => {
        const [attr, key] = pair.split(":");
        if (attr && key) el.setAttribute(attr.trim(), window.t(key.trim()));
      });
    });
  }

  async function set(l, opts) {
    if (!SUPPORTED.includes(l)) l = "en";
    const other = l === "de" ? "en" : "de";
    try {
      dict = await fetchDict(l);
    } catch (e) {
      dict = {};
    }
    try {
      fallbackDict = await fetchDict(other);
    } catch (e) {
      fallbackDict = {};
    }
    lang = l;
    document.documentElement.lang = l;
    if (!opts || opts.persist !== false) {
      try { localStorage.setItem("pharos.lang", l); } catch (e) { /* ignorieren */ }
    }
    apply(document);
    document.querySelectorAll("[data-lang]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.lang === l)));
    if (P.emit) P.emit("lang", l);
  }

  function locale() {
    if (lang === "de") return "de-DE";
    const nav = navigator.language || "en-GB";
    return /^en/i.test(nav) ? nav : "en-GB";
  }

  P.i18n = {
    get lang() { return lang; },
    initial() { return storedLang() || browserLang(); },
    set,
    apply,
    locale,
  };

  /* ---------------- Zahlen & Zeiten ---------------- */
  const nfCache = {};
  function nf(d) {
    const key = locale() + "|" + d;
    if (!nfCache[key]) nfCache[key] = new Intl.NumberFormat(locale(), { minimumFractionDigits: d, maximumFractionDigits: d });
    return nfCache[key];
  }
  function isNum(v) {
    return v !== null && v !== undefined && v !== "" && !isNaN(+v) && isFinite(+v);
  }
  P.fmt = {
    isNum,
    num(v, d) {
      if (!isNum(v)) return "–";
      return nf(d == null ? 0 : d).format(+v);
    },
    /** Leistung: {v, u} — ab 10 kW in kW. */
    power(w) {
      if (!isNum(w)) return { v: "–", u: "W" };
      const a = Math.abs(+w);
      if (a >= 10000) return { v: nf(1).format(+w / 1000), u: "kW" };
      return { v: nf(0).format(+w), u: "W" };
    },
    time(ts) {
      if (!isNum(ts)) return "–";
      return new Date(+ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
    },
    timeSec(ts) {
      if (!isNum(ts)) return "–";
      return new Date(+ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    },
    dateTime(ts) {
      if (!isNum(ts)) return "–";
      return new Date(+ts * 1000).toLocaleString(locale(), { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    },
    /** "vor 12 s" / "12 s ago" */
    ago(ts) {
      if (!isNum(ts)) return "–";
      const s = Math.max(0, Math.round(Date.now() / 1000 - ts));
      if (s < 60) return window.t("time.sec_ago", { n: s });
      const m = Math.round(s / 60);
      if (m < 60) return window.t("time.min_ago", { n: m });
      return P.fmt.dateTime(ts);
    },
  };
})();
