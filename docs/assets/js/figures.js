/* Interactive figures for "Detecting GPS spoofing in hardware".
   A: C/A code correlation   B: authentic + counterfeit peak   C: three vs seven taps   D: Stage 7 board replay.
   Plain JavaScript and SVG, no dependencies. Each chart redraws at its container's pixel width,
   so text stays legible on narrow screens. */
(function () {
  'use strict';
  var NS = 'http://www.w3.org/2000/svg';
  var root = getComputedStyle(document.documentElement);
  function cv(n) { return root.getPropertyValue(n).trim(); }
  var COL = {
    ink: cv('--ink'), soft: cv('--ink-soft'), faint: cv('--ink-faint'), rule: cv('--rule'), grid: cv('--grid'),
    auth: cv('--auth'), authWash: cv('--auth-wash'), spoof: cv('--spoof'), spoofWash: cv('--spoof-wash'),
    extra: cv('--extra'), extraWash: cv('--extra-wash'), paper: cv('--paper'), raised: cv('--paper-raised')
  };
  var MONO = 'JetBrains Mono, monospace', SANS = 'Archivo, sans-serif', SERIF = 'Source Serif 4, Georgia, serif';
  var reducedMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  function el(tag, attrs, parent) {
    var e = document.createElementNS(NS, tag);
    for (var k in attrs) if (attrs[k] !== undefined && attrs[k] !== null) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }
  function txt(parent, x, y, s, a) {
    a = a || {};
    var t = el('text', {
      x: x, y: y, 'font-family': a.font || MONO, 'font-size': a.size || 11, fill: a.fill || COL.faint,
      'text-anchor': a.anchor || 'start', 'font-weight': a.weight || null, 'letter-spacing': a.ls || null,
      'dominant-baseline': a.base || null
    }, parent);
    t.textContent = s;
    return t;
  }
  function scale(d0, d1, r0, r1) {
    var f = function (v) { return r0 + (v - d0) * (r1 - r0) / (d1 - d0); };
    f.inv = function (p) { return d0 + (p - r0) * (d1 - d0) / (r1 - r0); };
    return f;
  }
  function poly(points, attrs, parent) {
    var d = '';
    for (var i = 0; i < points.length; i++) d += (i ? 'L' : 'M') + points[i][0].toFixed(1) + ' ' + points[i][1].toFixed(1);
    attrs.d = d; attrs.fill = attrs.fill || 'none';
    return el('path', attrs, parent);
  }
  function fmt(v, n, sign) {
    n = n === undefined ? 2 : n;
    v = Math.round(v * Math.pow(10, n)) / Math.pow(10, n) + 0; /* + 0 turns -0 into 0 */
    var s = v.toFixed(n);
    if (sign && v >= 0) s = '+' + s;
    return s.replace('-', '−');
  }
  function commas(n) { return n.toLocaleString('en-US'); }
  /* A chart that redraws when its container changes width. */
  function chart(container, heightFn, draw) {
    var svg = el('svg', { role: 'img' }, container);
    var lastW = 0;
    function render(force) {
      var w = Math.max(280, Math.round(container.clientWidth));
      if (!force && w === lastW) return;
      lastW = w;
      var h = heightFn(w);
      svg.setAttribute('viewBox', '0 0 ' + w + ' ' + h);
      svg.setAttribute('width', w); svg.setAttribute('height', h);
      while (svg.firstChild) svg.removeChild(svg.firstChild);
      draw(svg, w, h);
    }
    if (window.ResizeObserver) new ResizeObserver(function () { render(false); }).observe(container);
    else window.addEventListener('resize', function () { render(false); });
    render(true);
    return { svg: svg, redraw: function () { render(true); } };
  }
  function seg(group, onChange) {
    var buttons = group.querySelectorAll('button');
    buttons.forEach(function (b) {
      b.addEventListener('click', function () {
        buttons.forEach(function (o) { o.setAttribute('aria-pressed', o === b ? 'true' : 'false'); });
        onChange(b.getAttribute('data-v'));
      });
    });
  }
  function axisY(g, y, ticks, x0, x1, opts) {
    opts = opts || {};
    ticks.forEach(function (v) {
      el('line', { x1: x0, x2: x1, y1: y(v), y2: y(v), stroke: v === 0 && opts.zero !== false ? COL.rule : COL.grid, 'stroke-width': 1 }, g);
      if (!opts.nolabel) txt(g, x0 - 6, y(v) + 3.5, fmt(v, opts.dec === undefined ? 1 : opts.dec), { anchor: 'end', size: 10 });
    });
  }

  /* ============ shared signal model ============ */
  function tri(x) { var a = Math.abs(x); return a < 1 ? 1 - a : 0; }
  var TAPS = [
    { n: 'VE', o: -1, extra: true }, { n: 'E', o: -0.5 }, { n: 'EM', o: -0.25, extra: true }, { n: 'P', o: 0 },
    { n: 'LM', o: 0.25, extra: true }, { n: 'L', o: 0.5 }, { n: 'VL', o: 1, extra: true }
  ]; /* o: position relative to Prompt in code delay (chips); negative = early. Offsets +1, +0.5, +0.25, 0 ... as in the RTL. */

  /* ============ A. C/A code correlation ============ */
  var G2SEL = { 1: [2, 6], 2: [3, 7], 3: [4, 8], 4: [5, 9], 5: [1, 9], 6: [2, 10], 7: [1, 8], 8: [2, 9], 9: [3, 10], 10: [2, 3],
    11: [3, 4], 12: [5, 6], 13: [6, 7], 14: [7, 8], 15: [8, 9], 16: [9, 10], 17: [1, 4], 18: [2, 5], 19: [3, 6], 20: [4, 7],
    21: [5, 8], 22: [6, 9], 23: [1, 3], 24: [4, 6], 25: [5, 7], 26: [6, 8], 27: [7, 9], 28: [8, 10], 29: [1, 6], 30: [2, 7],
    31: [3, 8], 32: [4, 9] };
  function caCode(prn) { /* IS-GPS-200 G1 = 1 + x^3 + x^10, G2 = 1 + x^2 + x^3 + x^6 + x^8 + x^9 + x^10; +1 for bit 0 */
    var g1 = [0, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1], g2 = g1.slice(), s = G2SEL[prn], out = [];
    for (var n = 0; n < 1023; n++) {
      out.push((g1[10] ^ g2[s[0]] ^ g2[s[1]]) ? -1 : 1);
      var f1 = g1[3] ^ g1[10], f2 = g2[2] ^ g2[3] ^ g2[6] ^ g2[8] ^ g2[9] ^ g2[10];
      for (var k = 10; k > 1; k--) { g1[k] = g1[k - 1]; g2[k] = g2[k - 1]; }
      g1[1] = f1; g2[1] = f2;
    }
    return out;
  }
  function mseq31() { /* 5-bit maximal-length sequence, x^5 + x^3 + 1: an illustration, not a GPS code */
    var r = [1, 1, 1, 1, 1], out = [];
    for (var n = 0; n < 31; n++) {
      out.push(r[4] ? -1 : 1);
      var f = r[4] ^ r[2];
      r = [f, r[0], r[1], r[2], r[3]];
    }
    return out;
  }
  function rng(seed) { return function () { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 4294967296; }; }
  function gauss(r) { var u = 1 - r(), v = r(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v); }

  function initCorrelation() {
    var box = document.getElementById('viz-corr');
    if (!box) return;
    var st = { mode: 'simple', prn: 6, other: false, noise: false, tau: 3 };
    var cache = {};
    var q = function (s) { return box.querySelector(s); };
    var slider = q('#corr-tau'), out = q('#corr-tau-out'), prnSel = q('#corr-prn'), repSel = q('#corr-rep'),
      noiseBox = q('#corr-noise'), caCtl = q('#corr-ca-ctl'), read = q('#corr-read'), note = q('#corr-note');
    for (var p = 1; p <= 32; p++) {
      var o = document.createElement('option'); o.value = p; o.textContent = 'PRN ' + p; if (p === 6) o.selected = true; prnSel.appendChild(o);
    }
    function signals() {
      var key = st.mode + st.prn + st.other + st.noise;
      if (cache[key]) return cache[key];
      var rx, rep, N;
      if (st.mode === 'simple') { rx = mseq31(); rep = rx; N = 31; }
      else {
        var code = caCode(st.prn); N = 1023;
        rep = st.other ? caCode(st.prn % 32 + 1) : code;
        rx = code.slice();
        if (st.noise) { var r = rng(12345 + st.prn); rx = rx.map(function (v) { return v + 2.5 * gauss(r); }); }
      }
      var Rint = [];
      for (var k = 0; k < N; k++) {
        var s = 0;
        for (var n = 0; n < N; n++) s += rx[n] * rep[((n - k) % N + N) % N];
        Rint.push(s / N);
      }
      cache[key] = { rx: rx, rep: rep, N: N, Rint: Rint };
      return cache[key];
    }
    function R(sig, tau) {
      var k = Math.floor(tau), f = tau - k, N = sig.N;
      return (1 - f) * sig.Rint[((k % N) + N) % N] + f * sig.Rint[(((k + 1) % N) + N) % N];
    }
    var strip = chart(q('#corr-strip'), function (w) { return w < 520 ? 150 : 140; }, drawStrip);
    var plot = chart(q('#corr-plot'), function (w) { return w < 520 ? 200 : 220; }, drawPlot);

    function drawStrip(svg, w) {
      var sig = signals(), win = st.mode === 'simple' ? 31 : (w < 520 ? 24 : 40);
      var L = w < 520 ? 58 : 92, Rr = w - 8, x = scale(0, win, L, Rr);
      var rows = [{ y: 22, lab: 'received' }, { y: 62, lab: 'replica' }, { y: 106, lab: 'product' }];
      svg.setAttribute('aria-label', 'Received code, delayed replica and their product, chip by chip');
      rows.forEach(function (r) { txt(svg, 0, r.y + 4, r.lab, { size: w < 520 ? 9.5 : 10.5, fill: COL.soft }); });
      var amp = 12, rx = sig.rx, rep = sig.rep, N = sig.N, tau = st.tau;
      var scaleRx = st.noise ? 12 / 4 : 12;
      /* received */
      var pts = [];
      for (var n = 0; n < win; n++) {
        var v = Math.max(-1.7, Math.min(1.7, rx[n] * (st.noise ? 0.33 : 1)));
        pts.push([x(n), 22 - v * amp], [x(n + 1), 22 - v * amp]);
      }
      el('line', { x1: L, x2: Rr, y1: 22, y2: 22, stroke: COL.grid }, svg);
      poly(pts, { stroke: COL.ink, 'stroke-width': 1.4 }, svg);
      /* replica: chip m occupies [m + tau, m + tau + 1) */
      el('line', { x1: L, x2: Rr, y1: 62, y2: 62, stroke: COL.grid }, svg);
      var p2 = [], m0 = Math.floor(-tau) - 1;
      for (var m = m0; m < m0 + win + 3; m++) {
        var a = Math.max(0, m + tau), b = Math.min(win, m + tau + 1);
        if (b <= a) continue;
        var vr = rep[((m % N) + N) % N];
        p2.push([x(a), 62 - vr * amp], [x(b), 62 - vr * amp]);
      }
      poly(p2, { stroke: COL.auth, 'stroke-width': 1.6 }, svg);
      /* product cells, split at chip edges of both signals */
      var edges = [];
      for (var e = 0; e <= win; e++) edges.push(e);
      var fr = tau - Math.floor(tau);
      for (var e2 = 0; e2 < win; e2++) if (fr > 1e-9) edges.push(e2 + fr);
      edges.sort(function (p, q2) { return p - q2; });
      for (var i = 0; i + 1 < edges.length; i++) {
        var t0 = edges[i], t1 = edges[i + 1];
        if (t1 - t0 < 1e-9) continue;
        var mid = (t0 + t1) / 2, ra = rx[Math.floor(mid)], rb = rep[(((Math.floor(mid - tau)) % N) + N) % N];
        var agree = ra * rb > 0;
        el('rect', { x: x(t0), y: 96, width: Math.max(0.5, x(t1) - x(t0)), height: 20,
          fill: agree ? COL.authWash : COL.spoofWash, stroke: COL.raised, 'stroke-width': 0.6 }, svg);
      }
      txt(svg, L, 136, st.mode === 'simple' ? 'all 31 chips shown' : 'first ' + win + ' of 1,023 chips shown', { size: 9.5 });
      el('rect', { x: Rr - 122, y: 128, width: 9, height: 9, fill: COL.authWash }, svg);
      txt(svg, Rr - 109, 136, 'agree', { size: 9.5 });
      el('rect', { x: Rr - 64, y: 128, width: 9, height: 9, fill: COL.spoofWash }, svg);
      txt(svg, Rr, 136, 'disagree', { size: 9.5, anchor: 'end' });
    }
    function drawPlot(svg, w, h) {
      var sig = signals(), L = 44, Rr = w - 10, T = 14, B = h - 34;
      var x = scale(-12, 12, L, Rr), y = scale(-0.3, 1.1, B, T);
      svg.setAttribute('aria-label', 'Correlation as a function of replica delay');
      axisY(svg, y, [0, 0.5, 1], L, Rr);
      [-12, -8, -4, 0, 4, 8, 12].forEach(function (v) { txt(svg, x(v), B + 14, (v > 0 ? '+' : '') + String(v).replace('-', '−'), { anchor: 'middle', size: 10 }); });
      txt(svg, (L + Rr) / 2, h - 4, 'replica delay (chips)', { anchor: 'middle', size: 10, font: SANS, weight: 700, ls: '.04em' });
      txt(svg, L - 38, T - 2, 'correlation', { size: 10, font: SANS, weight: 700 });
      var pts = [];
      for (var t = -12; t <= 12.0001; t += 0.05) pts.push([x(t), y(Math.max(-0.3, Math.min(1.1, R(sig, t))))]);
      poly(pts, { stroke: COL.auth, 'stroke-width': 1.8, 'stroke-linejoin': 'round' }, svg);
      var r = R(sig, st.tau);
      el('line', { x1: x(st.tau), x2: x(st.tau), y1: T, y2: B, stroke: COL.ink, 'stroke-width': 1, 'stroke-dasharray': '3 3' }, svg);
      el('circle', { cx: x(st.tau), cy: y(Math.max(-0.3, Math.min(1.1, r))), r: 5, fill: COL.ink }, svg);
    }
    function update() {
      var sig = signals(), r = R(sig, st.tau);
      out.textContent = fmt(st.tau, 2, true);
      read.innerHTML = 'correlation <b>' + fmt(r, 3) + '</b> &nbsp; ' +
        (st.mode === 'ca' && st.other ? 'different codes never align' : Math.abs(st.tau) < 1 ? 'within one chip of alignment' : 'more than one chip from alignment');
      caCtl.style.display = st.mode === 'ca' ? '' : 'none';
      note.textContent = st.mode === 'simple'
        ? 'Illustration: a 31-chip maximal-length sequence, short enough to show every chip. Away from alignment its correlation is exactly −1/31.'
        : (st.other ? 'Replica from a different satellite: the two GPS codes are nearly uncorrelated at every delay, so no peak appears. This is how a receiver separates satellites that share one frequency.'
          : st.noise ? 'Actual GPS C/A code with noise 2.5 times the signal amplitude on every chip. Summing 1,023 chips still lifts the peak clear of the noise. A real receiver faces more noise per chip still, and recovers the peak by integrating for longer.'
            : 'Actual GPS C/A code for PRN ' + st.prn + ', generated from the two shift registers in the GPS specification. Away from alignment the correlation takes only the values −1/1023, −65/1023 and +63/1023.');
      strip.redraw(); plot.redraw();
    }
    slider.addEventListener('input', function () { st.tau = parseFloat(slider.value); update(); });
    seg(q('#corr-mode'), function (v) { st.mode = v; update(); });
    prnSel.addEventListener('change', function () { st.prn = parseInt(prnSel.value, 10); update(); });
    repSel.addEventListener('change', function () { st.other = repSel.value === 'other'; update(); });
    noiseBox.addEventListener('change', function () { st.noise = noiseBox.checked; update(); });
    update();
  }

  /* ============ B. authentic + counterfeit ============ */
  function initPeak() {
    var box = document.getElementById('viz-peak');
    if (!box) return;
    var q = function (s) { return box.querySelector(s); };
    var st = { d: 0.35, a: 0.8, ph: 0 };
    var sd = q('#pk-d'), sa = q('#pk-a'), sp = q('#pk-ph');
    function comp(x) { return tri(x) + st.a * Math.cos(st.ph * Math.PI / 180) * tri(x - st.d); }
    var plot = chart(q('#pk-plot'), function (w) { return w < 520 ? 250 : 290; }, function (svg, w, h) {
      var L = 44, Rr = w - 10, T = 16, B = h - 36;
      var top = Math.max(2.2, 1 + st.a + 0.25), x = scale(-2, 3.5, L, Rr), y = scale(-1.2, top, B, T);
      svg.setAttribute('aria-label', 'Authentic, counterfeit and combined correlation peaks');
      axisY(svg, y, top > 3 ? [-1, 0, 1, 2, 3] : [-1, 0, 1, 2], L, Rr);
      [-2, -1, 0, 1, 2, 3].forEach(function (v) { txt(svg, x(v), B + 14, String(v).replace('-', '−'), { anchor: 'middle', size: 10 }); });
      txt(svg, (L + Rr) / 2, h - 4, 'code delay relative to the authentic signal (chips)', { anchor: 'middle', size: 10, font: SANS, weight: 700, ls: '.03em' });
      var A = [], S = [], Cc = [], k = st.a * Math.cos(st.ph * Math.PI / 180);
      for (var t = -2; t <= 3.5001; t += 0.01) {
        A.push([x(t), y(tri(t))]); S.push([x(t), y(k * tri(t - st.d))]); Cc.push([x(t), y(comp(t))]);
      }
      poly(A, { stroke: COL.auth, 'stroke-width': 1.8 }, svg);
      poly(S, { stroke: COL.spoof, 'stroke-width': 1.6, 'stroke-dasharray': '5 4' }, svg);
      poly(Cc, { stroke: COL.ink, 'stroke-width': 2.6, 'stroke-linejoin': 'round' }, svg);
      txt(svg, x(-1.95), T + 8, 'early', { size: 10 });
      txt(svg, x(3.45), T + 8, 'late', { size: 10, anchor: 'end' });
    });
    function stats() {
      var xs = [], cs = [], M = -1e9, xm = 0;
      for (var t = -2; t <= 3.5001; t += 0.005) { var c = comp(t); xs.push(t); cs.push(c); if (c > M) { M = c; xm = t; } }
      var wid = 0, peaks = 0;
      for (var i = 1; i < cs.length - 1; i++) {
        if (cs[i] >= M / 2) wid += 0.005;
        if (cs[i] > cs[i - 1] + 1e-12 && cs[i] >= cs[i + 1] - 1e-12 && cs[i] > 0.08 * M) {
          var j = i; while (j < cs.length - 1 && Math.abs(cs[j + 1] - cs[i]) < 1e-12) j++;
          if (j < cs.length - 1 && cs[j + 1] < cs[i]) peaks++;
          i = j;
        }
      }
      return { M: M, xm: Math.round(xm * 100) / 100 + 0, wid: wid, peaks: Math.max(1, peaks) };
    }
    function update() {
      q('#pk-d-out').textContent = fmt(st.d, 2) + ' chip';
      q('#pk-a-out').textContent = fmt(st.a, 2) + '×';
      q('#pk-ph-out').textContent = Math.round(st.ph) + '°';
      var s = stats();
      q('#pk-read').innerHTML = 'highest point <b>' + fmt(s.xm, 2, true) + ' chip</b> &nbsp; width at half height <b>' +
        fmt(s.wid, 2) + ' chip</b> (authentic 1.00) &nbsp; peaks <b>' + s.peaks + '</b>';
      plot.redraw();
    }
    function set(d, a, ph) { st.d = d; st.a = a; st.ph = ph; sd.value = d; sa.value = a; sp.value = ph; update(); }
    sd.addEventListener('input', function () { st.d = parseFloat(sd.value); update(); });
    sa.addEventListener('input', function () { st.a = parseFloat(sa.value); update(); });
    sp.addEventListener('input', function () { st.ph = parseFloat(sp.value); update(); });
    box.querySelectorAll('[data-preset]').forEach(function (b) {
      b.addEventListener('click', function () { var p = b.getAttribute('data-preset').split(',').map(parseFloat); set(p[0], p[1], p[2]); });
    });
    update();
  }

  /* ============ C. three vs seven taps ============ */
  var METRICS = [
    { k: 'dEL', lab: 'Δ E−L', pair: [1, 5], kind: 'd' }, { k: 'rEL', lab: 'ρ E+L', pair: [1, 5], kind: 'r' },
    { k: 'dEM', lab: 'Δ EM−LM', pair: [2, 4], kind: 'd', extra: true }, { k: 'rEM', lab: 'ρ EM+LM', pair: [2, 4], kind: 'r', extra: true },
    { k: 'dVE', lab: 'Δ VE−VL', pair: [0, 6], kind: 'd', extra: true }, { k: 'rVE', lab: 'ρ VE+VL', pair: [0, 6], kind: 'r', extra: true }
  ];
  function metricsOf(v) { /* v: 7 tap values VE..VL */
    var out = {};
    METRICS.forEach(function (m) {
      var e = v[m.pair[0]], l = v[m.pair[1]];
      out[m.k] = m.kind === 'd' ? (e - l) / (2 * v[3]) : (e + l) / (2 * v[3]);
    });
    return out;
  }
  function drawMetricBars(svg, w, h, dev, seven) {
    var L = w < 520 ? 92 : 112, Rr = w - 46, T = 8, rowH = (h - T - 22) / METRICS.length;
    var lim = 0.5, x = scale(-lim, lim, L, Rr);
    el('line', { x1: x(0), x2: x(0), y1: T - 2, y2: h - 20, stroke: COL.rule }, svg);
    [-0.5, -0.25, 0.25, 0.5].forEach(function (v) {
      el('line', { x1: x(v), x2: x(v), y1: T - 2, y2: h - 20, stroke: COL.grid }, svg);
      txt(svg, x(v), h - 6, fmt(v, 2, true), { anchor: 'middle', size: 9.5 });
    });
    txt(svg, x(0), h - 6, '0', { anchor: 'middle', size: 9.5 });
    METRICS.forEach(function (m, i) {
      var yc = T + rowH * i + rowH / 2, on = seven || !m.extra;
      txt(svg, L - 8, yc + 3.5, m.lab, { anchor: 'end', size: 10.5, fill: on ? COL.ink : '#A9B6BD', font: MONO });
      if (!on) {
        el('rect', { x: L, y: yc - rowH * 0.3, width: Rr - L, height: rowH * 0.6, fill: COL.paper }, svg);
        txt(svg, (L + Rr) / 2, yc + 3.5, 'not measured with three taps', { anchor: 'middle', size: 9.5, fill: '#A9B6BD', font: SANS });
        return;
      }
      var v = dev[m.k], vc = Math.max(-lim, Math.min(lim, v));
      el('rect', { x: Math.min(x(0), x(vc)), y: yc - rowH * 0.28, width: Math.max(1, Math.abs(x(vc) - x(0))), height: rowH * 0.56,
        fill: m.extra ? COL.extra : COL.auth, opacity: 0.85 }, svg);
      txt(svg, Rr + 4, yc + 3.5, fmt(v, 2, true), { size: 9.5, fill: COL.soft });
    });
  }
  function initTaps() {
    var box = document.getElementById('viz-taps');
    if (!box || !window.SG || !SG.profiles) return;
    var q = function (s) { return box.querySelector(s); };
    var rows = SG.profiles.rows, base = [0, 0, 0, 0, 0, 0, 0], nb = 0;
    rows.forEach(function (r) { if (r[0] >= 100 && r[0] < 110) { for (var k = 0; k < 7; k++) base[k] += r[k + 1]; nb++; } });
    base = base.map(function (v) { return v / nb; });
    var baseM = metricsOf(base);
    var st = { src: 'model', seven: false, d: 1.5, a: 0.8, inph: true, dll: true, t: 206 };
    function comp(x) { return tri(x) + (st.inph ? 1 : -1) * st.a * tri(x - st.d); }
    function prompt() {
      if (!st.dll) return 0;
      var p = 0;
      for (var i = 0; i < 2000; i++) {
        var E = Math.abs(comp(p - 0.5)), Lv = Math.abs(comp(p + 0.5));
        if (E + Lv < 1e-9) break;
        var e = 0.5 * (E - Lv) / (E + Lv);
        p -= 0.4 * e;
        if (Math.abs(e) < 1e-7) break;
      }
      return p;
    }
    function row(t) { for (var i = 0; i < rows.length; i++) if (rows[i][0] === t) return rows[i]; return rows[rows.length - 1]; }
    function current() {
      if (st.src === 'model') {
        var p = prompt(), v = TAPS.map(function (tp) { return comp(p + tp.o); });
        var m = metricsOf(v), clean = { dEL: 0, rEL: 0.5, dEM: 0, rEM: 0.75, dVE: 0, rVE: 0 }, dev = {};
        for (var k in m) dev[k] = m[k] - clean[k];
        return { p: p, v: v, dev: dev };
      }
      var r = row(st.t), vv = r.slice(1), mm = metricsOf(vv), dv = {};
      for (var k2 in mm) dv[k2] = mm[k2] - baseM[k2];
      return { p: 0, v: vv, dev: dv };
    }
    var peak = chart(q('#tp-plot'), function (w) { return w < 520 ? 230 : 260; }, function (svg, w, h) {
      var cur = current(), L = 40, Rr = w - 10, T = 26, B = h - 36;
      var x = st.src === 'model' ? scale(-1.6, 2.8, L, Rr) : scale(-1.35, 1.35, L, Rr);
      var y = scale(st.src === 'model' ? -0.9 : -0.9, st.src === 'model' ? 2 : 1.25, B, T);
      svg.setAttribute('aria-label', 'Correlation peak with the tap positions marked');
      axisY(svg, y, st.src === 'model' ? [-0.5, 0, 0.5, 1, 1.5] : [-0.5, 0, 0.5, 1], L, Rr);
      if (st.src === 'model') {
        [-1, 0, 1, 2].forEach(function (v) { txt(svg, x(v), B + 14, String(v).replace('-', '−'), { anchor: 'middle', size: 10 }); });
        txt(svg, (L + Rr) / 2, h - 4, 'code delay relative to the authentic signal (chips)', { anchor: 'middle', size: 10, font: SANS, weight: 700 });
        var A = [], S = [], Cc = [], sg = st.inph ? 1 : -1;
        for (var t = -1.6; t <= 2.8001; t += 0.01) { A.push([x(t), y(tri(t))]); S.push([x(t), y(sg * st.a * tri(t - st.d))]); Cc.push([x(t), y(comp(t))]); }
        poly(A, { stroke: COL.auth, 'stroke-width': 1.2, opacity: 0.55 }, svg);
        poly(S, { stroke: COL.spoof, 'stroke-width': 1.2, 'stroke-dasharray': '4 4', opacity: 0.7 }, svg);
        poly(Cc, { stroke: COL.ink, 'stroke-width': 2.2, 'stroke-linejoin': 'round' }, svg);
      } else {
        TAPS.forEach(function (tp) { txt(svg, x(tp.o), B + 14, fmt(-tp.o, tp.o % 0.5 ? 2 : 1, true).replace('+0.0', '0'), { anchor: 'middle', size: 9.5 }); });
        txt(svg, (L + Rr) / 2, h - 4, 'tap offset from Prompt (chips, + = early)', { anchor: 'middle', size: 10, font: SANS, weight: 700 });
        var bp = TAPS.map(function (tp, k) { return [x(tp.o), y(base[k])]; });
        poly(bp, { stroke: COL.faint, 'stroke-width': 1.3, 'stroke-dasharray': '4 3' }, svg);
        var sel = TAPS.map(function (tp, k) { return k; }).filter(function (k) { return st.seven || !TAPS[k].extra; });
        poly(sel.map(function (k) { return [x(TAPS[k].o), y(cur.v[k])]; }), { stroke: COL.ink, 'stroke-width': 2.2 }, svg);
      }
      /* taps */
      TAPS.forEach(function (tp, k) {
        var on = st.seven || !tp.extra, xx = x(cur.p + tp.o);
        if (!on) return;
        var c = tp.extra ? COL.extra : COL.auth;
        el('line', { x1: xx, x2: xx, y1: T - 6, y2: B, stroke: c, 'stroke-width': 1, opacity: 0.35 }, svg);
        el('circle', { cx: xx, cy: y(cur.v[k]), r: tp.extra ? 4.5 : 5.5, fill: c, stroke: COL.raised, 'stroke-width': 1.5 }, svg);
        txt(svg, xx, T - 10, tp.n, { anchor: 'middle', size: 10, fill: c, weight: 700, font: SANS });
      });
    });
    var bars = chart(q('#tp-bars'), function () { return 168; }, function (svg, w, h) {
      drawMetricBars(svg, w, h, current().dev, st.seven);
    });
    var series = chart(q('#tp-series'), function () { return 120; }, function (svg, w, h) {
      var L = 40, Rr = w - 10, T = 10, B = h - 26, x = scale(1, 298, L, Rr), y = scale(-0.9, 0.5, B, T);
      svg.setAttribute('aria-label', 'Early-late and very-early-very-late asymmetry through the recorded attack');
      axisY(svg, y, [-0.5, 0], L, Rr);
      [50, 100, 150, 200, 250].forEach(function (v) { txt(svg, x(v), B + 13, v + ' s', { anchor: 'middle', size: 9.5 }); });
      el('line', { x1: x(119), x2: x(119), y1: T, y2: B, stroke: COL.spoof, 'stroke-dasharray': '3 3', opacity: 0.8 }, svg);
      txt(svg, x(119) + 4, T + 8, 'estimated onset', { size: 9, fill: COL.spoof });
      var e = [], v = [];
      rows.forEach(function (r) {
        var m = metricsOf(r.slice(1));
        e.push([x(r[0]), y(m.dEL - baseM.dEL)]); v.push([x(r[0]), y(m.dVE - baseM.dVE)]);
      });
      poly(v, { stroke: COL.extra, 'stroke-width': 1.5 }, svg);
      poly(e, { stroke: COL.auth, 'stroke-width': 1.5 }, svg);
      el('line', { x1: x(st.t), x2: x(st.t), y1: T - 4, y2: B, stroke: COL.ink, 'stroke-width': 1.2 }, svg);
      txt(svg, Rr, h - 2, 'click to choose a second', { anchor: 'end', size: 9 });
      var hit = el('rect', { x: L, y: T, width: Rr - L, height: B - T, fill: 'transparent', style: 'cursor:crosshair' }, svg);
      hit.addEventListener('click', function (ev) {
        var r = svg.getBoundingClientRect(), px = (ev.clientX - r.left) * (w / r.width);
        setT(Math.round(Math.max(1, Math.min(298, x.inv(px)))));
      });
    });
    function setT(t) { st.t = t; q('#tp-t').value = t; update(); }
    function update() {
      var cur = current(), model = st.src === 'model';
      q('#tp-model-ctl').style.display = model ? '' : 'none';
      q('#tp-rec-ctl').style.display = model ? 'none' : '';
      q('#tp-series-wrap').style.display = model ? 'none' : '';
      q('#tp-d-out').textContent = fmt(st.d, 2) + ' chip';
      q('#tp-a-out').textContent = fmt(st.a, 2) + '×';
      q('#tp-t-out').textContent = st.t + ' s';
      q('#tp-tag').className = model ? 'ev illus' : 'ev model';
      q('#tp-tag').textContent = model ? 'illustration' : 'recorded signal, software receiver';
      var extraMax = Math.max(Math.abs(cur.dev.dEM), Math.abs(cur.dev.rEM), Math.abs(cur.dev.dVE), Math.abs(cur.dev.rVE));
      var elMax = Math.max(Math.abs(cur.dev.dEL), Math.abs(cur.dev.rEL));
      var html = model
        ? 'Prompt sits <b>' + fmt(cur.p, 2, true) + ' chip</b> from the authentic peak &nbsp; E <b>' + fmt(cur.v[1], 2) + '</b> L <b>' + fmt(cur.v[5], 2) + '</b>'
        : 'second <b>' + st.t + '</b> of ds3 &nbsp; E <b>' + fmt(cur.v[1], 2) + '</b> L <b>' + fmt(cur.v[5], 2) + '</b> VE <b>' + fmt(cur.v[0], 2) + '</b>';
      html += ' &nbsp; largest change: E/L <b>' + fmt(elMax, 2) + '</b>' + (st.seven ? ' &nbsp; outer taps <b>' + fmt(extraMax, 2) + '</b>' : '');
      q('#tp-read').innerHTML = html;
      q('#tp-bars-cap').textContent = model ? 'Change of each metric from an undistorted peak' : 'Change of each metric from this satellite’s pre-attack average (100–110 s)';
      peak.redraw(); bars.redraw(); series.redraw();
    }
    seg(q('#tp-src'), function (v) { st.src = v; update(); });
    seg(q('#tp-n'), function (v) { st.seven = v === '7'; update(); });
    q('#tp-d').addEventListener('input', function (e) { st.d = parseFloat(e.target.value); update(); });
    q('#tp-a').addEventListener('input', function (e) { st.a = parseFloat(e.target.value); update(); });
    q('#tp-ph').addEventListener('change', function (e) { st.inph = e.target.value === 'in'; update(); });
    q('#tp-dll').addEventListener('change', function (e) { st.dll = e.target.checked; update(); });
    q('#tp-t').addEventListener('input', function (e) { st.t = parseInt(e.target.value, 10); update(); });
    box.querySelectorAll('[data-t]').forEach(function (b) { b.addEventListener('click', function () { setT(parseInt(b.getAttribute('data-t'), 10)); }); });
    box.querySelectorAll('[data-m]').forEach(function (b) {
      b.addEventListener('click', function () {
        var p = b.getAttribute('data-m').split(',');
        st.d = parseFloat(p[0]); st.a = parseFloat(p[1]); st.inph = p[2] === 'in';
        q('#tp-d').value = st.d; q('#tp-a').value = st.a; q('#tp-ph').value = p[2]; update();
      });
    });
    update();
  }

  /* ============ D. Stage 7 board replay ============ */
  function initReplay() {
    var box = document.getElementById('viz-replay');
    if (!box || !window.SG || !SG.stage7) return;
    var q = function (s) { return box.querySelector(s); };
    var D = SG.stage7, W = D.windows, M = D.meta, n = W.length, th = M.thresholds;
    var base = [0, 0, 0, 0, 0, 0, 0], nb = 0;
    W.forEach(function (x) { if (x.phase === 1) { for (var k = 0; k < 7; k++) base[k] += x.prof[k]; nb++; } });
    base = base.map(function (v) { return v / nb; });
    var st = { w: 37, timer: null };
    var slider = q('#rp-w'), playBtn = q('#rp-play');
    slider.max = n - 1;

    var tl = chart(q('#rp-timeline'), function () { return 172; }, function (svg, w, h) {
      var nar = w < 520, L = nar ? 46 : 78, Rr = w - 8, T = 18, barB = 86, x = scale(0, n, L, Rr), bw = (Rr - L) / n;
      svg.setAttribute('aria-label', 'Taps used and alarms raised in each one-second window of the board run');
      var learnEnd = 0; W.forEach(function (o, i) { if (o.phase < 2) learnEnd = i + 1; });
      el('rect', { x: x(0), y: T - 12, width: x(learnEnd) - x(0), height: barB - T + 12, fill: COL.paper }, svg);
      txt(svg, x(0) + 4, T - 2, nar ? 'calibration' : 'calibration: settle and learn, seven taps', { size: 9.5 });
      txt(svg, x(learnEnd) + 4, T - 2, nar ? 'monitor' : 'monitoring', { size: 9.5 });
      var yb = scale(0, 7, barB, T + 8);
      txt(svg, L - 6, yb(7) + 3, '7 taps', { anchor: 'end', size: 9.5 });
      txt(svg, L - 6, yb(3) + 3, '3 taps', { anchor: 'end', size: 9.5 });
      W.forEach(function (o, i) {
        var taps = o.m7 ? 7 : 3;
        el('rect', { x: x(i) + bw * 0.12, y: yb(taps), width: bw * 0.76, height: barB - yb(taps),
          fill: o.m7 ? COL.extra : COL.auth, opacity: o.phase < 2 ? 0.45 : 0.95 }, svg);
        el('circle', { cx: x(i) + bw / 2, cy: yb(o.pm7 ? 7 : 3) - 4, r: Math.min(2.2, bw * 0.22), fill: COL.ink }, svg);
      });
      var rowsY = [{ y: 100, lab: nar ? 'power' : 'power alarm', f: 'alarm_power', m: 'mAP' }, { y: 116, lab: nar ? 'shape' : 'shape alarm', f: 'alarm_shape', m: 'mAS' }];
      rowsY.forEach(function (r) {
        txt(svg, L - 6, r.y + 8, r.lab, { anchor: 'end', size: 9.5 });
        el('rect', { x: L, y: r.y, width: Rr - L, height: 11, fill: COL.paper }, svg);
        W.forEach(function (o, i) {
          if (o[r.f]) el('rect', { x: x(i) + bw * 0.06, y: r.y, width: bw * 0.88, height: 11, fill: COL.spoof }, svg);
          if (o[r.m]) el('circle', { cx: x(i) + bw / 2, cy: r.y + 5.5, r: Math.min(1.8, bw * 0.18), fill: '#fff' }, svg);
        });
      });
      /* onset: window w spans [t_end - 1, t_end] */
      var on = M.onset_s, wi = 0; for (var i = 0; i < n; i++) if (W[i].t <= on + 0.01) wi = i + 1;
      el('line', { x1: x(wi), x2: x(wi), y1: T + 4, y2: 130, stroke: COL.spoof, 'stroke-dasharray': '3 3' }, svg);
      txt(svg, x(wi) - 3, 141, 'estimated onset ≈ ' + on + ' s', { anchor: 'end', size: 9, fill: COL.spoof });
      [0, 10, 20, 30, 40, 50].forEach(function (i) { txt(svg, x(i) + bw / 2, h - 4, Math.round(W[i].t) + ' s', { anchor: 'middle', size: 9 }); });
      var cw = st.w;
      el('rect', { x: x(cw) - 1, y: T + 2, width: bw + 2, height: 128 - T, fill: 'none', stroke: COL.ink, 'stroke-width': 1.5, rx: 2 }, svg);
      var hit = el('rect', { x: L, y: T - 12, width: Rr - L, height: 142 - T, fill: 'transparent', style: 'cursor:pointer' }, svg);
      hit.addEventListener('click', function (ev) {
        var r = svg.getBoundingClientRect(), px = (ev.clientX - r.left) * (w / r.width);
        stop(); go(Math.max(0, Math.min(n - 1, Math.floor(x.inv(px)))));
      });
    });
    var shape = chart(q('#rp-shape'), function () { return 190; }, function (svg, w, h) {
      var o = W[st.w], L = 34, Rr = w - 8, T = 20, B = h - 30, x = scale(-1.3, 1.3, L, Rr), y = scale(-0.1, 1.12, B, T);
      svg.setAttribute('aria-label', 'Measured tap profile for this window');
      axisY(svg, y, [0, 0.5, 1], L, Rr);
      TAPS.forEach(function (tp) { txt(svg, x(tp.o), B + 13, tp.n, { anchor: 'middle', size: 9.5, fill: tp.extra ? COL.extra : COL.auth, weight: 700, font: SANS }); });
      poly(TAPS.map(function (tp, k) { return [x(tp.o), y(base[k])]; }), { stroke: COL.faint, 'stroke-width': 1.2, 'stroke-dasharray': '4 3' }, svg);
      var ks = []; o.prof.forEach(function (v, k) { if (v !== null) ks.push(k); });
      poly(ks.map(function (k) { return [x(TAPS[k].o), y(o.prof[k])]; }), { stroke: COL.ink, 'stroke-width': 2 }, svg);
      ks.forEach(function (k) { el('circle', { cx: x(TAPS[k].o), cy: y(o.prof[k]), r: 4.5, fill: TAPS[k].extra ? COL.extra : COL.auth, stroke: '#fff', 'stroke-width': 1.3 }, svg); });
      TAPS.forEach(function (tp, k) { if (o.prof[k] === null) txt(svg, x(tp.o), y(base[k]) - 8, 'off', { anchor: 'middle', size: 9, fill: '#A9B6BD' }); });
      txt(svg, L, h - 2, 'tap sum / Prompt sum over the window', { size: 9 });
    });
    var stat = chart(q('#rp-stats'), function () { return 124; }, function (svg, w, h) {
      var o = W[st.w], L = 64, Rr = w - 54;
      svg.setAttribute('aria-label', 'CUSUM states from the FPGA and z statistics from the software model');
      function bar(y, lab, v, lim, max, color, limLab) {
        txt(svg, L - 6, y + 8, lab, { anchor: 'end', size: 9.5, fill: COL.soft });
        el('rect', { x: L, y: y, width: Rr - L, height: 10, fill: COL.paper }, svg);
        if (v === null) { txt(svg, L + 4, y + 8.5, 'not active during calibration', { size: 9, fill: '#A9B6BD' }); return; }
        var xs = scale(0, max, L, Rr);
        el('rect', { x: L, y: y, width: Math.max(1, xs(Math.min(v, max)) - L), height: 10, fill: v > lim ? COL.spoof : color }, svg);
        el('line', { x1: xs(lim), x2: xs(lim), y1: y - 3, y2: y + 13, stroke: COL.ink, 'stroke-width': 1.2 }, svg);
        txt(svg, Rr + 4, y + 8.5, limLab(v), { size: 9, fill: COL.soft });
      }
      var run = o.phase === 2, LAM = o.LAM, cm = Math.max(LAM * 1.25, 1);
      txt(svg, 0, 10, 'FPGA', { size: 9, weight: 700, font: SANS, fill: COL.auth, ls: '.08em' });
      bar(16, 'CUSUM U', run ? o.U : null, LAM, cm, COL.auth, function (v) { return commas(v); });
      bar(32, 'CUSUM D', run ? o.D : null, LAM, cm, COL.auth, function (v) { return commas(v); });
      txt(svg, 0, 64, 'SOFTWARE MODEL ONLY', { size: 9, weight: 700, font: SANS, fill: COL.faint, ls: '.08em' });
      var h7 = o.m7 ? th.h7 : th.h3;
      bar(70, 'shape |z|', run ? o.z : null, h7, 12, COL.faint, function (v) { return fmt(v, 2); });
      if (run) {
        var xs2 = scale(0, 12, L, Rr);
        el('line', { x1: xs2(th.suspect), x2: xs2(th.suspect), y1: 67, y2: 83, stroke: COL.extra, 'stroke-width': 1.2, 'stroke-dasharray': '2 2' }, svg);
      }
      bar(86, 'power |z|', run ? o.za : null, th.hp, 12, COL.faint, function (v) { return fmt(v, 2); });
      txt(svg, w < 520 ? 0 : L, h - 4, run ? 'tick: alarm limit ' + fmt(h7, 2) + ' / ' + fmt(th.hp, 2) + '; dashed: suspicion ' + fmt(th.suspect, 2) : 'tick: alarm limit', { size: 8.5 });
    });

    function story(i) {
      var o = W[i], p = i ? W[i - 1] : null, s = [];
      if (o.phase === 0) s.push('<b>Settling.</b> For the first five windows the detector waits for the tracking loops to settle. All seven taps are on.');
      else if (o.phase === 1) s.push('<b>Learning, window ' + (i - 4) + ' of 32.</b> The detector learns the mean and variance of each metric from the pre-attack signal. All seven taps are on, because the outer taps need references too.');
      else if (o.why === 'scan') s.push('<b>Scheduled scan.</b> ' + (i === 37 ? 'The first monitoring window always uses seven taps.' : 'Every tenth window uses seven taps to keep the outer-tap references current.'));
      else if (o.why === 'trigger') s.push('<b>Seven taps, held by the dwell counter.</b> A trigger in the previous window set a five-window dwell.');
      else s.push('<b>Three-tap monitoring.</b> Only Early, Prompt and Late are enabled; the other four accumulators hold still and report zero.');
      if (o.phase === 2) {
        var ex = [];
        if (o.exceed_amp) ex.push('the power test exceeds its threshold');
        if (o.exceed_shape) ex.push('the shape test exceeds its threshold');
        if (o.suspect && !o.exceed_shape) ex.push('the shape statistic passes the suspicion level without reaching the alarm threshold');
        if (o.half) ex.push('the CUSUM is past half its limit');
        if (o.slow) ex.push('the CUSUM D statistic crosses its limit');
        if (ex.length) s.push('In this window ' + (ex.length > 1 ? ex.slice(0, -1).join(', ') + ' and ' + ex[ex.length - 1] : ex[0]) + '.');
        else s.push('No test exceeds.');
        if (o.next7 && !o.m7) s.push('The detector requests seven taps for the next window.');
        if (!o.next7 && o.m7) s.push('The next window returns to three taps.');
        if (o.alarm_power && !(p && p.alarm_power)) s.push('<b>Power alarm</b> after two consecutive power exceedances, at ' + fmt(o.t, 1) + ' s signal time.');
        if (o.alarm_shape && !(p && p.alarm_shape)) s.push('<b>Shape alarm</b> after two consecutive shape exceedances, at ' + fmt(o.t, 1) + ' s signal time.');
      }
      return s.join(' ');
    }
    function go(i) {
      st.w = i; slider.value = i;
      var o = W[i];
      q('#rp-w-out').textContent = 'window ' + i + ' · ends ' + fmt(o.t, 1) + ' s';
      q('#rp-phase').textContent = ['settling', 'learning', 'monitoring'][o.phase];
      q('#rp-taps').textContent = (o.m7 ? '7' : '3') + (o.phase === 2 ? (o.why === 'scan' ? ' (scan)' : o.why === 'trigger' ? ' (dwell)' : '') : '') + ' → next ' + (o.next7 ? '7' : '3');
      q('#rp-pred').textContent = (o.pm7 ? '7' : '3') + (o.pm7 === o.m7 ? ', same' : ', differs');
      q('#rp-match').textContent = o.match ? 'all fields equal' : 'mismatch';
      var fl = { exceed_shape: 'shape exceed', exceed_amp: 'power exceed', suspect: 'suspicion', half: 'CUSUM half', slow: 'CUSUM limit', alarm_shape: 'shape alarm', alarm_power: 'power alarm' };
      var fh = '';
      for (var k in fl) fh += '<span class="flag' + (k.indexOf('alarm') === 0 ? ' alarm' : '') + (o[k] ? ' on' : '') + '">' + fl[k] + '</span>';
      q('#rp-flags').innerHTML = fh;
      q('#rp-story').innerHTML = story(i);
      var ok = 0; for (var j = 0; j <= i; j++) ok += W[j].match;
      q('#rp-c-sig').textContent = fmt(o.end / 1000, 1) + ' s';
      q('#rp-c-out').textContent = commas(o.outs);
      q('#rp-c-win').textContent = ok + ' / ' + (i + 1);
      tl.redraw(); shape.redraw(); stat.redraw();
    }
    function stop() { if (st.timer) { clearInterval(st.timer); st.timer = null; } playBtn.textContent = 'Play'; playBtn.setAttribute('aria-pressed', 'false'); }
    function play() {
      if (st.w >= n - 1) go(0);
      playBtn.textContent = 'Pause'; playBtn.setAttribute('aria-pressed', 'true');
      st.timer = setInterval(function () {
        var nx = st.w + 1;
        if (nx >= n) { stop(); return; }
        if (W[nx].phase === 1 && nx > 6 && nx < 35) nx = 35; /* skip most learning windows: nothing changes there */
        go(nx);
      }, reducedMotion ? 1400 : 900);
    }
    playBtn.addEventListener('click', function () { if (st.timer) stop(); else play(); });
    q('#rp-prev').addEventListener('click', function () { stop(); go(Math.max(0, st.w - 1)); });
    q('#rp-next').addEventListener('click', function () { stop(); go(Math.min(n - 1, st.w + 1)); });
    slider.addEventListener('input', function () { stop(); go(parseInt(slider.value, 10)); });
    box.querySelectorAll('[data-w]').forEach(function (b) { b.addEventListener('click', function () { stop(); go(parseInt(b.getAttribute('data-w'), 10)); }); });
    var tot = document.getElementById('rp-total'); if (tot) tot.textContent = commas(M.enabled_outputs);
    go(st.w);
  }

  // The evidence legend sits in Section 09; earlier labels take their definition from it as hover text.
  function labelEvidence() {
    var defs = {};
    document.querySelectorAll('.evkey dt').forEach(function (dt) {
      var tag = dt.querySelector('.ev'), dd = dt.nextElementSibling;
      if (tag && dd) defs[tag.className.replace('ev', '').trim()] = dd.textContent;
    });
    document.querySelectorAll('.ev').forEach(function (e) {
      if (e.closest('.evkey') || e.title) return;
      var k = e.className.replace('ev', '').trim();
      if (defs[k]) e.title = defs[k];
    });
  }

  function boot() { labelEvidence(); initCorrelation(); initPeak(); initTaps(); initReplay(); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
