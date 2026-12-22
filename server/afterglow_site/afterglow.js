/* Afterglow: filters, voice messages, lightbox and slideshow. No libraries, no requests outside this folder. */
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var grid = $("grid"), lb = $("lb"), stage = $("lbStage"), capBox = $("lbCap"), bar = $("lbProgress").firstElementChild;
  var cards = Array.prototype.slice.call(document.querySelectorAll(".card"));
  var SLIDE_MS = 6500;

  function el(tag, cls, text) { var n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; }
  function visible() { return cards.filter(function (c) { return c.offsetParent !== null || c.getClientRects().length; }); }
  function fmt(s) { s = Math.max(0, Math.round(s || 0)); return Math.floor(s / 60) + ":" + ("0" + (s % 60)).slice(-2); }
  // Restart a GIF from its first frame (it then fills in time with the sound).
  function freshGif(src) { return src + (src.indexOf("?") < 0 ? "?" : "&") + "t=" + Date.now(); }

  // ------------------------------------------------------------ filters
  document.querySelectorAll("[data-filter]").forEach(function (b) {
    b.addEventListener("click", function () {
      document.querySelectorAll("[data-filter]").forEach(function (x) { x.setAttribute("aria-pressed", x === b ? "true" : "false"); });
      if (b.dataset.filter === "all") document.body.removeAttribute("data-filter");
      else document.body.setAttribute("data-filter", b.dataset.filter);
    });
  });

  // ------------------------------------------------------------ the posters: they move while they're on screen
  var posterVids = Array.prototype.slice.call(document.querySelectorAll(".poster video"));
  if (posterVids.length) {
    var still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if ("IntersectionObserver" in window && !still) {
      var io = new IntersectionObserver(function (entries) {
        entries.forEach(function (e) {
          var v = e.target;
          if (e.isIntersecting) { v.preload = "auto"; v.play().catch(function () {}); } else v.pause();
        });
      }, { threshold: 0.35 });
      posterVids.forEach(function (v) { io.observe(v); });
    }
    // a click opens it full screen (with the browser's own controls), or plays it where it is
    posterVids.forEach(function (v) {
      v.addEventListener("click", function () {
        var fs = v.requestFullscreen || v.webkitRequestFullscreen || v.webkitEnterFullscreen;
        v.muted = false; v.controls = true;           // full screen with sound (the projector's videos have it)
        v.play().catch(function () {});
        if (fs) { try { var r = fs.call(v); if (r && r.catch) r.catch(function () {}); } catch (err) { /* fine where it is */ } }
      });
    });
  }

  // ------------------------------------------------------------ voice messages in the grid
  var audio = new Audio(), playingCard = null, playAll = false;
  audio.preload = "none";

  function stopVoice() {
    audio.pause();
    if (!playingCard) return;
    var img = playingCard.querySelector(".wave img"), len = playingCard.querySelector(".vplay em");
    if (img && img.dataset.still) img.src = img.dataset.still;
    if (len && len.dataset.total) len.textContent = len.dataset.total;
    playingCard.classList.remove("playing");
    playingCard = null;
  }

  function playVoice(card) {
    stopVoice();
    playingCard = card;
    card.classList.add("playing");
    var img = card.querySelector(".wave img");
    if (img && card.dataset.gif) {
      if (!img.dataset.still) img.dataset.still = img.getAttribute("src");
      img.src = freshGif(card.dataset.gif);
    }
    var len = card.querySelector(".vplay em");
    if (len && !len.dataset.total) len.dataset.total = len.textContent;
    audio.src = card.dataset.src;
    audio.play().catch(function () { stopVoice(); });
  }

  audio.addEventListener("timeupdate", function () {
    var len = playingCard && playingCard.querySelector(".vplay em");
    if (len) len.textContent = fmt(audio.currentTime) + " / " + (len.dataset.total || fmt(audio.duration));
  });
  audio.addEventListener("ended", function () {
    var done = playingCard;
    stopVoice();
    if (!playAll) return;
    var list = visible().filter(function (c) { return c.classList.contains("k-voice"); });
    var next = list[list.indexOf(done) + 1];
    if (next) { next.scrollIntoView({ block: "center", behavior: "smooth" }); playVoice(next); }
    else setPlayAll(false);
  });

  function setPlayAll(on) {
    playAll = on;
    var b = $("playAll");
    if (!b) return;
    b.classList.toggle("on", on);
    b.lastChild.textContent = on ? "Stop" : "Play all voice messages";
  }
  if ($("playAll")) $("playAll").addEventListener("click", function () {
    if (playAll) { setPlayAll(false); stopVoice(); return; }
    var first = visible().filter(function (c) { return c.classList.contains("k-voice"); })[0];
    if (!first) return;
    setPlayAll(true);
    first.scrollIntoView({ block: "center", behavior: "smooth" });
    playVoice(first);
  });

  grid.addEventListener("click", function (e) {
    var card = e.target.closest(".card");
    if (!card || e.target.closest("a")) return;
    if (e.target.closest(".vplay") || (card.classList.contains("k-voice") && e.target.closest(".wave"))) {
      if (playingCard === card) { setPlayAll(false); stopVoice(); } else playVoice(card);
      return;
    }
    if (e.target.closest(".m")) open(visible().indexOf(card), false);
  });

  // ------------------------------------------------------------ lightbox and slideshow
  var list = [], at = 0, auto = false, timer = 0, media = null;

  function clearStage() {
    clearTimeout(timer);
    if (media) { media.pause(); media.removeAttribute("src"); media.load(); media = null; }
    stage.textContent = ""; capBox.textContent = "";
    bar.style.transition = "none"; bar.style.width = "0";
  }

  function progress(ms) {
    bar.style.transition = "none"; bar.style.width = "0";
    void bar.offsetWidth;
    bar.style.transition = "width " + ms + "ms linear"; bar.style.width = "100%";
  }

  function advanceAfter(ms) {
    if (!auto) return;
    progress(ms);
    timer = setTimeout(function () { show(at + 1); }, ms);
  }

  function show(i) {
    if (!list.length) return close();
    if (auto && i >= list.length) i = 0;
    at = (i + list.length) % list.length;
    clearStage();
    var card = list[at], kind = card.dataset.kind, inner;
    if (kind === "photo") {
      inner = el("img"); inner.src = card.dataset.src; inner.alt = (card.querySelector(".m img") || {}).alt || "";
      advanceAfter(SLIDE_MS);
    } else if (kind === "video") {
      inner = media = el("video");
      inner.src = card.dataset.src; inner.controls = true; inner.playsInline = true; inner.autoplay = true;
      if (card.dataset.poster) inner.poster = card.dataset.poster;
      inner.addEventListener("ended", function () { if (auto) show(at + 1); });
      inner.addEventListener("loadedmetadata", function () { if (auto && isFinite(inner.duration)) progress(inner.duration * 1000); });
      inner.play().catch(function () { inner.muted = true; inner.play().catch(function () {}); });
    } else if (kind === "voice") {
      inner = el("div", "voice");
      inner.append(el("p", null, "Voice message"));
      if (card.dataset.gif) { var g = el("img"); g.src = freshGif(card.dataset.gif); g.alt = ""; inner.append(g); }
      media = new Audio(card.dataset.src);
      media.addEventListener("ended", function () { if (auto) show(at + 1); });
      media.addEventListener("loadedmetadata", function () { if (auto && isFinite(media.duration)) progress(media.duration * 1000); });
      stopVoice();
      media.play().catch(function () { advanceAfter(SLIDE_MS); });
    } else {
      inner = el("div", "words");
      inner.innerHTML = card.querySelector(".quote span").innerHTML;
      advanceAfter(SLIDE_MS);
    }
    stage.append(inner);
    var cap = card.querySelector(".cap");
    if (cap) capBox.innerHTML = cap.innerHTML;
  }

  function open(i, slideshow) {
    list = visible();
    if (!list.length || i < 0) return;
    auto = !!slideshow;
    lb.classList.toggle("slideshow", auto);
    stopVoice(); setPlayAll(false);
    if (!lb.open) lb.showModal();
    show(i);
  }

  // Full screen: the page goes full screen, then the slideshow is put back on top. Browsers draw what went
  // full screen last on top, so without this the page covered the slideshow (Safari, Firefox).
  function fullscreenEl() { return document.fullscreenElement || document.webkitFullscreenElement || null; }
  function fullscreenOn() {
    var root = document.documentElement, go = root.requestFullscreen || root.webkitRequestFullscreen;
    if (!go) return;                                   // iPhone: no full screen for pages; the slideshow still fills the window
    function raise() {
      document.removeEventListener("fullscreenchange", raise);
      document.removeEventListener("webkitfullscreenchange", raise);
      if (fullscreenEl() && lb.open) { lb.close(); lb.showModal(); }
    }
    document.addEventListener("fullscreenchange", raise);
    document.addEventListener("webkitfullscreenchange", raise);
    try { var r = go.call(root); if (r && r.catch) r.catch(raise); } catch (e) { raise(); }
  }
  function fullscreenOff() {
    if (!fullscreenEl()) return;
    var off = document.exitFullscreen || document.webkitExitFullscreen;
    try { var r = off.call(document); if (r && r.catch) r.catch(function () {}); } catch (e) {}
  }

  function close() {
    clearStage(); auto = false;
    fullscreenOff();
    if (lb.open) lb.close();
  }

  lb.addEventListener("close", function () {
    if (lb.open) return;                               // put back on top over the full-screen page: keep playing
    clearStage(); auto = false; fullscreenOff();
  });
  $("lbClose").addEventListener("click", close);
  $("lbPrev").addEventListener("click", function () { show(at - 1); });
  $("lbNext").addEventListener("click", function () { show(at + 1); });
  $("slideshow").addEventListener("click", function () {
    open(0, true);
    if (lb.open) fullscreenOn();
  });
  document.addEventListener("keydown", function (e) {
    if (!lb.open) return;
    if (e.key === "ArrowRight") show(at + 1);
    else if (e.key === "ArrowLeft") show(at - 1);
  });
  var x0 = null;
  stage.addEventListener("touchstart", function (e) { x0 = e.touches[0].clientX; }, { passive: true });
  stage.addEventListener("touchend", function (e) {
    if (x0 === null) return;
    var dx = e.changedTouches[0].clientX - x0; x0 = null;
    if (Math.abs(dx) > 50) show(at + (dx < 0 ? 1 : -1));
  });
})();
