/* Brand intro for the homepage, shown once per browser session.
 *
 * The logo (docs/assets/logo.svg) is a crossbar-less "A" whose right leg is
 * cut, plus a slanted bar that joins the lower leg. The intro starts from the
 * uncut "A", flies the hyphen of "archetype-py" into the crossbar position,
 * and opens the cut in the leg as it lands, ending on the exact logo paths.
 */
(function () {
  "use strict";

  var root = document.documentElement;
  if (!root.classList.contains("ax-intro")) return;
  window.__axIntro = true;
  // Mark it seen as soon as it starts, so a reload or skip doesn't replay it.
  try { sessionStorage.setItem("ax-intro-seen", "1"); } catch (e) {}

  // Geometry from docs/assets/logo.svg (viewBox 79 170 865 682).
  var VB = { x: 79, y: 170, w: 865, h: 682 };
  var LEFT = "M439 190H576L758 526H597L503 349L258 832H99Z";
  var RIGHT = "M466 591H793L924 832H741L660 675H424Z";
  // Lower right leg: from uncut (overlapping the upper leg, no seam) to cut.
  var LEG_FROM = [[594.2, 520], [754.7, 520], [924, 832], [741, 832]];
  var LEG_TO = [[617, 591], [793, 591], [924, 832], [741, 832]];
  // Crossbar: top-left corner, top width, height; the left edge leans 1:2.
  var BAR = { x: 466, y: 591, w: 234, h: 84 };
  var SKEW = -Math.atan(42 / 84) * 180 / Math.PI;

  var EASE = "cubic-bezier(0.65, 0, 0.35, 1)";
  var EASE_OUT = "cubic-bezier(0.22, 1, 0.36, 1)";

  var NS = "http://www.w3.org/2000/svg";
  function el(tag, cls, parent, svg) {
    var node = svg ? document.createElementNS(NS, tag) : document.createElement(tag);
    if (cls) node.setAttribute("class", cls);
    if (parent) parent.appendChild(node);
    return node;
  }

  // Build the overlay.
  var overlay = el("div", "ax-intro-overlay");
  overlay.setAttribute("aria-hidden", "true");
  var bg = el("div", "ax-intro-overlay__bg", overlay);
  var row = el("div", "ax-intro-overlay__row", overlay);
  var markWrap = el("div", "ax-intro-overlay__mark", row);
  var svg = el("svg", null, markWrap, true);
  svg.setAttribute("viewBox", VB.x + " " + VB.y + " " + VB.w + " " + VB.h);
  var left = el("path", null, svg, true);
  left.setAttribute("d", LEFT);
  var leg = el("polygon", null, svg, true);
  var right = el("path", null, svg, true);
  right.setAttribute("d", RIGHT);
  right.style.opacity = "0";
  var word = el("span", "ax-intro-overlay__word", row);
  var letters = [];
  function addLetters(text) {
    text.split("").forEach(function (ch) {
      var span = el("span", "ax-intro-overlay__ch", word);
      span.textContent = ch;
      letters.push(span);
    });
  }
  addLetters("archetype");
  var hyphen = el("span", "ax-intro-overlay__hyphen", word);
  addLetters("py");
  var bar = el("div", "ax-intro-overlay__bar", overlay);

  function setLeg(t) {
    leg.setAttribute("points", LEG_FROM.map(function (p, i) {
      var q = LEG_TO[i];
      return (p[0] + (q[0] - p[0]) * t).toFixed(2) + "," + (p[1] + (q[1] - p[1]) * t).toFixed(2);
    }).join(" "));
  }
  setLeg(0);
  document.body.appendChild(overlay);

  var done = false;
  var timers = [];
  function later(fn, ms) { timers.push(setTimeout(fn, ms)); }
  function wait(anim) { return anim.finished.catch(function () {}); }

  function finish() {
    timers.forEach(clearTimeout);
    root.classList.remove("ax-intro", "ax-intro--reveal");
    overlay.remove();
    removeSkip();
  }
  function cleanup() {
    if (done) return;
    done = true;
    finish();
  }

  // Any input skips straight to the page.
  function skip() {
    if (done) return;
    done = true; // stops every later step of the timeline
    timers.forEach(clearTimeout);
    root.classList.remove("ax-intro");
    wait(overlay.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 250, fill: "forwards" })).then(finish);
  }
  var skipEvents = ["keydown", "pointerdown", "wheel", "touchstart"];
  function removeSkip() {
    skipEvents.forEach(function (e) { window.removeEventListener(e, skip, true); });
  }
  skipEvents.forEach(function (e) { window.addEventListener(e, skip, { capture: true, passive: true }); });

  // Map a point in logo units to the screen, using the mark's current box.
  function toScreen(rect, x, y) {
    var s = rect.width / VB.w;
    return { x: rect.left + (x - VB.x) * s, y: rect.top + (y - VB.y) * s, s: s };
  }

  function easeInOut(t) { return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2; }
  function clamp01(t) { return t < 0 ? 0 : t > 1 ? 1 : t; }

  // 2. The hyphen leaves the word and becomes the crossbar.
  function flyHyphen() {
    return new Promise(function (resolve) {
      var h = hyphen.getBoundingClientRect();
      var m = svg.getBoundingClientRect();
      var end = toScreen(m, BAR.x, BAR.y);
      var endW = BAR.w * end.s, endH = BAR.h * end.s;
      var fontSize = parseFloat(getComputedStyle(word).fontSize);

      bar.style.left = h.left + "px";
      bar.style.top = h.top + "px";
      bar.style.width = h.width + "px";
      bar.style.height = h.height + "px";
      bar.style.visibility = "visible";
      hyphen.style.visibility = "hidden";

      // Straight to the A, drifting down to the crossbar's height. Each letter
      // dissolves just before the hyphen reaches it; "py" goes as it leaves.
      var dx = end.x - h.left;
      var dy = end.y - h.top;
      var sx = endW / h.width, sy = endH / h.height;
      function progressAt(screenX) { // invert x(t) = easeInOut(t) * dx
        var e = clamp01((screenX - h.left) / dx), lo = 0, hi = 1;
        for (var i = 0; i < 24; i++) { var mid = (lo + hi) / 2; if (easeInOut(mid) < e) lo = mid; else hi = mid; }
        return lo;
      }
      var tLeg = progressAt(m.right - 0.08 * m.width);
      var pending = letters.map(function (span) {
        var r = span.getBoundingClientRect();
        return { span: span, at: r.left > h.left ? 0.03 : progressAt(r.right + 0.6 * fontSize) };
      });
      function dissolve(span) {
        span.animate([
          { opacity: 1, transform: "none" },
          { opacity: 0, transform: "translateY(0.18em)" }
        ], { duration: 260, easing: EASE_OUT, fill: "forwards" });
      }

      var duration = 900, start = null;
      function frame(now) {
        if (done) return resolve();
        if (start === null) start = now;
        var t = clamp01((now - start) / duration);
        var e = easeInOut(t);
        var g = e * e; // grow and lean late in the flight
        var x = e * dx;
        var y = e * dy;
        pending = pending.filter(function (p) { if (t >= p.at) { dissolve(p.span); return false; } return true; });
        bar.style.transform = "translate(" + x + "px," + y + "px) skewX(" + SKEW * g + "deg) scale(" +
          (1 + (sx - 1) * g) + "," + (1 + (sy - 1) * g) + ")";
        // The leg makes room as the bar slides into it.
        setLeg(easeInOut(clamp01((t - tLeg) / (1 - tLeg))));
        if (t < 1) requestAnimationFrame(frame);
        else resolve();
      }
      requestAnimationFrame(frame);
    });
  }

  // 4. Hand the logo over to the header and reveal the page.
  function reveal() {
    if (done) return;
    removeSkip();
    var from = svg.getBoundingClientRect();
    var target = document.querySelector(".md-header__button.md-logo img");
    var to = target && target.getBoundingClientRect();
    var visible = to && to.width > 0 && to.height > 0;

    // Detach the mark from its row so it can travel freely.
    markWrap.getAnimations().forEach(function (a) { a.commitStyles(); a.cancel(); });
    svg.getAnimations().forEach(function (a) { a.cancel(); });
    overlay.appendChild(svg);
    svg.setAttribute("class", "ax-intro-overlay__flying");
    svg.style.left = from.left + "px";
    svg.style.top = from.top + "px";
    svg.style.width = from.width + "px";
    svg.style.height = from.height + "px";
    if (visible) target.style.visibility = "hidden";

    root.classList.remove("ax-intro");
    root.classList.add("ax-intro--reveal");
    overlay.style.pointerEvents = "none";

    // The overlay retracts into the header, which shares its colour, so the
    // logo always travels over dark and the intro becomes the navigation.
    var edge = 0; // bottom of the dark header area (the tabs are hidden on small screens)
    document.querySelectorAll(".md-header, .md-tabs").forEach(function (node) {
      var r = node.getBoundingClientRect();
      if (r.height > 0) edge = Math.max(edge, r.bottom);
    });
    bg.animate([
      { clipPath: "inset(0 0 0 0)" },
      { clipPath: "inset(0 0 " + (window.innerHeight - edge) + "px 0)" }
    ], { duration: 700, easing: EASE, fill: "forwards" });
    var flight = visible
      ? svg.animate([
          { transform: "none" },
          { transform: "translate(" + (to.left - from.left) + "px," + (to.top - from.top) + "px) scale(" + to.height / from.height + ")" }
        ], { duration: 700, easing: EASE, fill: "forwards" })
      : svg.animate([
          { transform: "none", opacity: 1 },
          { transform: "translateY(-24px) scale(0.6)", opacity: 0 }
        ], { duration: 600, easing: EASE, fill: "forwards" });

    wait(flight).then(function () {
      if (visible) target.style.visibility = "";
      // Fade the last of the curtain so the header's own items ease in.
      wait(overlay.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 300, easing: "ease-out", fill: "forwards" }))
        .then(cleanup);
    });
  }

  function run() {
    if (done) return;
    // 1. The mark and the word appear.
    // The A wipes up from its baseline, the letters rise in one by one, and
    // the hyphen draws itself last: the piece the rest of the intro is about.
    row.style.opacity = "1";
    svg.animate([
      { clipPath: "inset(100% 0 0 0)", transform: "translateY(10%)" },
      { clipPath: "inset(0 0 0 0)", transform: "none" }
    ], { duration: 650, easing: EASE_OUT, fill: "backwards" });
    letters.forEach(function (span, i) {
      span.animate([
        { transform: "translateY(105%)", opacity: 0 },
        { transform: "none", opacity: 1 }
      ], { duration: 550, delay: 140 + i * 28, easing: EASE_OUT, fill: "backwards" });
    });
    hyphen.animate([
      { transform: "scaleX(0)" },
      { transform: "none" }
    ], { duration: 360, delay: 140 + letters.length * 28 + 120, easing: EASE_OUT, fill: "backwards" });

    later(function () {
      flyHyphen().then(function () {
        if (done) return;
        // Land: swap the moving parts for the exact logo path.
        right.style.opacity = "1";
        leg.style.display = "none";
        bar.style.visibility = "hidden";

        // 3. The word is gone; the logo takes the centre.
        var m = markWrap.getBoundingClientRect();
        var dx = window.innerWidth / 2 - (m.left + m.width / 2);
        var center = markWrap.animate([
          { transform: "none" },
          { transform: "translateX(" + dx + "px)" }
        ], { duration: 450, easing: EASE, fill: "forwards" });
        wait(center).then(reveal);
      });
    }, 1050);
  }

  // Measure only once the display font is in, so the hyphen doesn't jump.
  var fontReady = document.fonts && document.fonts.load
    ? document.fonts.load('700 1em "Schibsted Grotesk"').catch(function () {})
    : Promise.resolve();
  Promise.race([fontReady, new Promise(function (r) { setTimeout(r, 700); })]).then(run);
})();
