/*
 * DrillBit Twin - auto-fit to screen
 * Applies ONLY on the "DrillBit Twin" page (/viewer-twin). Every other page stays at normal size.
 * Scales that page so its 1920x990 design fills any PC's browser window.
 *   zoom = min(windowWidth / 1920, windowHeight / 990), clamped to 0.5 .. 2
 * Screen-relative CSS units (vh / vw) and width/height media queries are corrected so
 * full-height layouts still fill the window exactly after zooming.
 * Disable on a PC: open the app once with ?autofit=off  (re-enable with ?autofit=on).
 */
(function () {
  'use strict';
  var BASE_W = 1920, BASE_H = 990, MIN_Z = 0.5, MAX_Z = 2;
  var KEY = 'drillbit_autofit';
  var PAGES = ['/viewer-twin']; // pages that auto-fit to the screen
  function onFitPage() {
    var p = (location.pathname || '/').replace(/\/+$/, '') || '/';
    return PAGES.indexOf(p) >= 0;
  }

  try {
    var m = /[?&]autofit=(on|off)\b/i.exec(location.search);
    if (m) localStorage.setItem(KEY, m[1].toLowerCase());
    if (localStorage.getItem(KEY) === 'off') return;
  } catch (e) { /* storage unavailable: keep auto-fit on */ }

  var html = document.documentElement;
  if (!('zoom' in html.style)) return; // browser without CSS zoom support

  var z = 1;
  function computeZoom() {
    if (!onFitPage()) return 1;
    var w = window.innerWidth || BASE_W, h = window.innerHeight || BASE_H;
    var v = Math.min(w / BASE_W, h / BASE_H);
    v = Math.max(MIN_Z, Math.min(MAX_Z, v));
    return Math.round(v * 1000) / 1000;
  }

  /* ---- vh / vw correction (applied once per rule; follows --af-z afterwards) ---- */
  var VP_RE = /(-?(?:\d+\.?\d*|\.\d+))(vh|vw|vmin|vmax|svh|lvh|dvh|svw|lvw|dvw)\b/g;
  var VP_TEST = /\d(?:vh|vw|vmin|vmax|svh|lvh|dvh|svw|lvw|dvw)\b/;
  function fixValue(v) {
    return v.replace(VP_RE, 'calc($1$2 / var(--af-z, 1))');
  }
  var doneStyles = new WeakSet();
  function fixStyle(style) {
    if (!style || doneStyles.has(style)) return;
    doneStyles.add(style);
    var props = [];
    for (var i = 0; i < style.length; i++) props.push(style[i]);
    for (var j = 0; j < props.length; j++) {
      var name = props[j], val = style.getPropertyValue(name);
      if (val && VP_TEST.test(val) && val.indexOf('--af-z') < 0) {
        style.setProperty(name, fixValue(val), style.getPropertyPriority(name));
      }
    }
  }

  /* ---- width/height media queries: breakpoints follow the zoomed layout ---- */
  var MQ_RE = /((?:min|max)-(?:device-)?(?:width|height))\s*:\s*(\d+\.?\d*)px/g;
  function scaleQuery(q) {
    if (z === 1 || typeof q !== 'string') return q;
    return q.replace(MQ_RE, function (_, f, n) {
      return f + ': ' + (Math.round(parseFloat(n) * z * 100) / 100) + 'px';
    });
  }
  var mediaRules = [];
  var mediaOrig = new WeakMap();
  function fixMedia(rule) {
    try {
      if (!mediaOrig.has(rule)) {
        var t = rule.media.mediaText;
        if (!/(width|height)/.test(t)) { mediaOrig.set(rule, null); return; }
        mediaOrig.set(rule, t);
        mediaRules.push(rule);
      }
      var orig = mediaOrig.get(rule);
      if (orig) {
        var next = scaleQuery(orig);
        if (rule.media.mediaText !== next) rule.media.mediaText = next;
      }
    } catch (e) { /* ignore */ }
  }

  function fixRule(rule) {
    if (!rule) return;
    if (rule.style) fixStyle(rule.style);
    if (rule.media && typeof rule.conditionText === 'string' && rule.type === 4) fixMedia(rule);
    var list;
    try { list = rule.cssRules; } catch (e) { list = null; }
    if (list) for (var i = 0; i < list.length; i++) fixRule(list[i]);
  }
  function fixSheet(sheet) {
    var list;
    try { list = sheet.cssRules; } catch (e) { return; }
    if (!list) return;
    for (var i = 0; i < list.length; i++) fixRule(list[i]);
  }
  function fixAll() {
    var sheets = document.styleSheets;
    for (var i = 0; i < sheets.length; i++) fixSheet(sheets[i]);
  }

  // Rules added at runtime (MUI / emotion) go through insertRule.
  var origInsert = CSSStyleSheet.prototype.insertRule;
  CSSStyleSheet.prototype.insertRule = function (rule, index) {
    var at = origInsert.apply(this, arguments);
    try { fixRule(this.cssRules[at]); } catch (e) { /* ignore */ }
    return at;
  };
  if (window.CSSGroupingRule && CSSGroupingRule.prototype.insertRule) {
    var origGroupInsert = CSSGroupingRule.prototype.insertRule;
    CSSGroupingRule.prototype.insertRule = function () {
      var at = origGroupInsert.apply(this, arguments);
      try { fixRule(this.cssRules[at]); } catch (e) { /* ignore */ }
      return at;
    };
  }

  // JavaScript media queries (e.g. MUI useMediaQuery).
  if (window.matchMedia) {
    var origMatch = window.matchMedia.bind(window);
    window.matchMedia = function (q) { return origMatch(scaleQuery(q)); };
  }

  // Style tags / stylesheets added later.
  var pending = false;
  function schedule() {
    if (pending) return;
    pending = true;
    (window.requestAnimationFrame || setTimeout)(function () { pending = false; fixAll(); });
  }
  try {
    new MutationObserver(schedule).observe(html, { childList: true, subtree: true, characterData: false });
  } catch (e) { /* ignore */ }
  window.addEventListener('load', fixAll);
  document.addEventListener('DOMContentLoaded', fixAll);

  function apply() {
    var next = computeZoom();
    if (next === z && html.style.zoom) return;
    z = next;
    html.style.setProperty('--af-z', String(z));
    html.style.zoom = String(z);
    for (var i = 0; i < mediaRules.length; i++) fixMedia(mediaRules[i]);
    window.dispatchEvent(new Event('resize'));
  }
  var resizeTimer = null, applying = false;
  window.addEventListener('resize', function () {
    if (applying) return;
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () { applying = true; apply(); applying = false; }, 120);
  });

  // Single-page app: re-check the page on every in-app navigation.
  function onNav() { setTimeout(function () { applying = true; apply(); applying = false; }, 0); }
  ['pushState', 'replaceState'].forEach(function (fn) {
    var orig = history[fn];
    if (typeof orig !== 'function') return;
    history[fn] = function () { var r = orig.apply(this, arguments); onNav(); return r; };
  });
  window.addEventListener('popstate', onNav);

  z = computeZoom();
  html.style.setProperty('--af-z', String(z));
  html.style.zoom = String(z);
  fixAll();
  window.DrillbitAutoFit = { zoom: function () { return z; }, refresh: function () { fixAll(); apply(); } };
})();
