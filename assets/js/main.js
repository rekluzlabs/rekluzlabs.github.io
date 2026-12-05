(function () {
  "use strict";
  // Sticky navigation
  var nav = document.getElementById("nav");
  function onScroll() { if (nav) nav.classList.toggle("is-scrolled", window.scrollY > 40); }
  document.addEventListener("scroll", onScroll, { passive: true });
  onScroll();
  var toggle = document.getElementById("navToggle");
  var menu = document.getElementById("navMenu");
  if (toggle && menu) {
    toggle.addEventListener("click", function () {
      var open = menu.classList.toggle("is-open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
    menu.querySelectorAll("a").forEach(function (link) {
      link.addEventListener("click", function () {
        menu.classList.remove("is-open");
        toggle.setAttribute("aria-expanded", "false");
      });
    });
  }
  // Scroll-triggered reveal
  var revealEls = document.querySelectorAll(".reveal");
  if ("IntersectionObserver" in window && revealEls.length) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-visible");
          io.unobserve(entry.target);
        }
      });
    }, { threshold: 0.12, rootMargin: "0px 0px -60px 0px" });
    revealEls.forEach(function (el) { io.observe(el); });
  } else {
    revealEls.forEach(function (el) { el.classList.add("is-visible"); });
  }
  // Ambient background and hummingbird wake
  var animElements = document.querySelectorAll(".glow-blob, .floating-logo-graphic");
  var motionQuery = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  var ambientFrame = null;
  if (animElements.length) {
    var mouseX = window.innerWidth / 2, mouseY = window.innerHeight / 2;
    var targetX = mouseX, targetY = mouseY, lastTime = 0;
    document.addEventListener("mousemove", function (event) {
      targetX = event.clientX; targetY = event.clientY;
    }, { passive: true });
    var canvas = document.getElementById("contrail");
    var ctx = canvas && canvas.getContext("2d");
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    var birdImg = new Image(), birdReady = false, birdW = 0, birdH = 0;
    birdImg.onload = function () {
      birdReady = true; birdW = birdImg.naturalWidth || 1; birdH = birdImg.naturalHeight || 1;
    };
    birdImg.src = "assets/images/rl_goldlogo_t.png";
    var TRAIL_DECAY = 0.20, TRAIL_OPACITY = 0.08;
    var IDLE_CLEAR_MS = 400, MOVE_EPSILON = 1.2;
    var lastPos = { x: -1, y: -1 }, lastMoveAt = 0;
    function sizeCanvas() {
      if (!ctx) return;
      var w = window.innerWidth, h = window.innerHeight;
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.floor(w * dpr); canvas.height = Math.floor(h * dpr);
      canvas.style.width = w + "px"; canvas.style.height = h + "px";
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    if (ctx) { sizeCanvas(); window.addEventListener("resize", sizeCanvas); }
    function clearContrail() {
      if (ctx) ctx.clearRect(0, 0, canvas.width / dpr, canvas.height / dpr);
    }
    function stepContrail(now) {
      if (!ctx || !birdReady || !birdW || !birdH) return;
      var logoEl = document.querySelector(".floating-logo-graphic");
      if (!logoEl) return;
      var r = logoEl.getBoundingClientRect();
      var lx = r.left + r.width / 2, ly = r.top + r.height / 2;
      var moved = Math.abs(lx - lastPos.x) > MOVE_EPSILON || Math.abs(ly - lastPos.y) > MOVE_EPSILON;
      if (moved) lastMoveAt = now;
      else if (now - lastMoveAt > IDLE_CLEAR_MS) {
        clearContrail(); lastPos.x = lx; lastPos.y = ly; return;
      }
      lastPos.x = lx; lastPos.y = ly;
      // Fade existing pixels without painting an opaque background.
      ctx.save();
      ctx.globalCompositeOperation = "destination-out";
      ctx.fillStyle = "rgba(0, 0, 0, " + TRAIL_DECAY + ")";
      ctx.fillRect(0, 0, canvas.width / dpr, canvas.height / dpr);
      ctx.restore();
      if (!moved) return;
      var drawW = r.width * 0.92, drawH = drawW * (birdH / birdW);
      ctx.save();
      ctx.globalCompositeOperation = "source-over";
      ctx.globalAlpha = TRAIL_OPACITY;
      ctx.filter = "blur(1.5px)";
      ctx.drawImage(birdImg, lx - drawW / 2, ly - drawH / 2, drawW, drawH);
      ctx.restore();
    }
    function animateAmbient(timestamp) {
      if (document.hidden || (motionQuery && motionQuery.matches)) { ambientFrame = null; return; }
      var delta = lastTime ? Math.min(timestamp - lastTime, 32) : 16;
      lastTime = timestamp;
      var easing = 1 - Math.pow(1 - 0.04, delta / 16.67);
      mouseX += (targetX - mouseX) * easing; mouseY += (targetY - mouseY) * easing;
      var moveX = mouseX - window.innerWidth / 2, moveY = mouseY - window.innerHeight / 2;
      var time = timestamp * 0.00018;
      animElements.forEach(function (element, index) {
        var isLogo = element.classList.contains("floating-logo-graphic");
        var speed = parseFloat(element.getAttribute("data-speed")) || (isLogo ? 0.6 : 0.03);
        var phase = index * 2.1;
        var ambientX = isLogo ? 0 : Math.sin(time + phase) * 22;
        var ambientY = isLogo ? 0 : Math.cos(time * 0.9 + phase) * 22;
        var x = moveX * speed + ambientX, y = moveY * speed + ambientY;
        element.style.setProperty("--float-x", x.toFixed(2) + "px");
        element.style.setProperty("--float-y", y.toFixed(2) + "px");
        if (element.classList.contains("glow-blob")) {
          element.style.transform = "translate3d(" + x.toFixed(2) + "px, " + y.toFixed(2) + "px, 0)";
        }
      });
      stepContrail(timestamp);
      ambientFrame = window.requestAnimationFrame(animateAmbient);
    }
    function startAmbientAnimation() {
      if (ambientFrame === null && !document.hidden && !(motionQuery && motionQuery.matches)) {
        lastTime = 0; ambientFrame = window.requestAnimationFrame(animateAmbient);
      }
    }
    function stopAmbientAnimation() {
      if (ambientFrame !== null) { window.cancelAnimationFrame(ambientFrame); ambientFrame = null; }
      clearContrail(); lastPos.x = -1; lastPos.y = -1;
    }
    document.addEventListener("visibilitychange", function () {
      if (document.hidden) stopAmbientAnimation(); else startAmbientAnimation();
    });
    if (motionQuery) {
      var onMotionPreferenceChange = function (event) {
        if (event.matches) {
          stopAmbientAnimation();
          animElements.forEach(function (element) {
            element.style.removeProperty("--float-x"); element.style.removeProperty("--float-y");
            if (element.classList.contains("glow-blob")) element.style.transform = "";
          });
        } else startAmbientAnimation();
      };
      if (motionQuery.addEventListener) motionQuery.addEventListener("change", onMotionPreferenceChange);
      else if (motionQuery.addListener) motionQuery.addListener(onMotionPreferenceChange);
    }
    startAmbientAnimation();
  }
  // Single-line vertical studio ticker
  var reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  document.querySelectorAll("[data-ticker]").forEach(function (root) {
    var track = root.querySelector("[data-ticker-track]");
    var viewport = root.querySelector(".ticker-viewport");
    var dotsWrap = root.querySelector("[data-ticker-dots]");
    if (!track || !viewport) return;
    var items = Array.prototype.slice.call(track.children), count = items.length;
    if (count < 2) return;
    if (reducedMotion) { root.classList.add("is-static"); return; }
    var dots = [];
    if (dotsWrap) items.forEach(function (_, i) {
      var d = document.createElement("span");
      d.className = "ticker-dot" + (i === 0 ? " is-active" : "");
      dotsWrap.appendChild(d); dots.push(d);
    });
    var clone = items[0].cloneNode(true);
    clone.setAttribute("aria-hidden", "true"); track.appendChild(clone);
    var index = 0, rowHeight = 0;
    function measure() {
      items.forEach(function (li) { li.style.height = ""; }); clone.style.height = "";
      rowHeight = items.reduce(function (max, li) { return Math.max(max, li.getBoundingClientRect().height); }, 0);
      items.forEach(function (li) { li.style.height = rowHeight + "px"; });
      clone.style.height = rowHeight + "px"; viewport.style.height = rowHeight + "px";
      track.classList.add("no-transition"); track.style.transform = "translateY(-" + index * rowHeight + "px)";
      track.offsetHeight; track.classList.remove("no-transition");
    }
    function setActiveDot(i) {
      if (!dots.length) return;
      dots.forEach(function (d) { d.classList.remove("is-active"); });
      dots[i % count].classList.add("is-active");
    }
    function advance() {
      if (index >= count) return;
      index++; track.style.transform = "translateY(-" + index * rowHeight + "px)"; setActiveDot(index);
      if (index === count) {
        track.addEventListener("transitionend", function snapBack() {
          track.removeEventListener("transitionend", snapBack);
          track.classList.add("no-transition"); index = 0; track.style.transform = "translateY(0)";
          track.offsetHeight; track.classList.remove("no-transition");
        }, { once: true });
      }
    }
    measure();
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(measure);
    window.setTimeout(measure, 1200);
    var timer = window.setInterval(advance, 3800), resizeTimeout;
    window.addEventListener("resize", function () { clearTimeout(resizeTimeout); resizeTimeout = setTimeout(measure, 150); });
    document.addEventListener("visibilitychange", function () {
      clearInterval(timer);
      if (!document.hidden) timer = window.setInterval(advance, 3800);
    });
  });
})();
// Cloudflare Web Analytics (existing integration)
(function () {
  var beacon = document.createElement("script");
  beacon.type = "module";
  beacon.src = "https://static.cloudflareinsights.com/beacon.min.js";
  beacon.setAttribute("data-cf-beacon", '{"token": "0c23be45c4a0464aa7a467bf9286dfa2"}');
  var nav = document.getElementById("nav");
  if (nav) nav.after(beacon); else document.body.appendChild(beacon);
})();
