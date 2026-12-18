(() => {
  "use strict";
  const { el, setAccent, timeAgo, richText, qrSvg, SOURCE_LABEL } = GW;
  const $ = id => document.getElementById(id);
  const params = new URLSearchParams(location.search);
  const forced = params.get("layout");
  const screenName = (params.get("name") || "").slice(0, 40);
  // ?sound=1 on screens with speakers: voice messages and video sound play there. Elsewhere the wall is silent.
  const SOUND = params.get("sound") === "1";
  const fmtTime = s => isFinite(s) ? `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}` : "";
  const shareWhat = () => {
    const k = ["photo"];
    if (cfg && cfg.video_enabled) k.push("video");
    if (cfg && cfg.audio_enabled) k.push("voice message");
    return k.length > 1 ? k.slice(0, -1).join(", ") + " or " + k[k.length - 1] : k[0];
  };
  const POLL_MS = 5000;
  const CACHE_KEY = "gradwall:wall";

  if (!params.get("cursor")) document.body.classList.add("no-cursor");

  const stage = $("stage"), hero = $("hero"), wipe = $("wipe");
  hero.appendChild(wipe);                     // wipe lives inside the hero frame
  wipe.style.inset = "0";

  let cfg = null;
  let posts = [], byId = new Map(), total = 0;
  let known = new Set(), loaded = false;
  let fresh = [];          // ids that arrived since the wall started: shown next
  let queue = [];          // the rest of the playlist
  let pinTurn = 0;
  let current = null, currentSlide = null, timer = null, busy = false;
  let lastCfgKey = "", tickerKey = "", pendingTicker = null;

  // ------------------------------------------------------------ layout
  function isPortrait() {
    if (forced === "portrait" || forced === "landscape") return forced === "portrait";
    return innerHeight > innerWidth;
  }
  function fitStage() {
    const p = isPortrait();
    const want = p ? "portrait" : "landscape";
    const changed = !stage.classList.contains(want);
    stage.classList.toggle("portrait", p);
    stage.classList.toggle("landscape", !p);
    const sw = p ? 1080 : 1920, sh = p ? 1920 : 1080;
    const k = Math.min(innerWidth / sw, innerHeight / sh);
    stage.style.transform = `translate(${(innerWidth - sw * k) / 2}px, ${(innerHeight - sh * k) / 2}px) scale(${k})`;
    if (changed) { fitHeader(); renderThumbs(); if (currentSlide) fitQuote(currentSlide); }
  }
  addEventListener("resize", fitStage);

  // Fit one line of type to a width.
  function fitWidth(node, width, max) {
    node.style.fontSize = "100px";
    const w = node.scrollWidth || 1;
    node.style.fontSize = Math.min(max, Math.floor(100 * width / w)) + "px";
  }
  function fitHeader() {
    const tag = $("tag"), p = isPortrait();
    fitWidth(tag, tag.parentElement.clientWidth, p ? 300 : 190);
    const pt = $("pTag");
    fitWidth(pt, stage.clientWidth - (p ? 160 : 240) - 4, p ? 360 : 420);
  }

  // Fit a text-only post into its poster box.
  function fitQuote(slide) {
    const box = slide.querySelector(".q");
    if (!box) return;
    const span = box.firstElementChild;
    let lo = 40, hi = isPortrait() ? 170 : 150;
    while (hi - lo > 2) {
      const mid = (lo + hi) / 2;
      box.style.fontSize = mid + "px";
      (span.offsetHeight <= box.clientHeight && span.scrollWidth <= box.clientWidth) ? lo = mid : hi = mid;
    }
    box.style.fontSize = lo + "px";
  }

  // ------------------------------------------------------------ header + how-to
  function submitUrl() {
    if (cfg.submit_url) return cfg.submit_url;
    if (/^(localhost|127\.|\[?::1)/.test(location.hostname)) return "";   // phones can't reach "localhost"
    return location.origin + "/submit/";
  }

  function renderConfig() {
    const key = JSON.stringify(cfg);
    if (key === lastCfgKey) return;
    lastCfgKey = key;
    setAccent(cfg.accent);
    document.title = `#${cfg.hashtag} · ${cfg.title}`;
    $("title").textContent = cfg.title;
    $("tagText").textContent = cfg.hashtag;
    $("tagline").textContent = cfg.tagline;
    $("pTitle").textContent = cfg.title;
    $("pTag").textContent = "";
    $("pTag").append(el("span", "hash", "#"), cfg.hashtag);
    $("pMsg").textContent = cfg.pause_message || cfg.tagline;

    const guestWifi = (cfg.guest_wifi_ssid || "").trim();
    const url = guestWifi ? GW.wifiQrText(guestWifi, cfg.guest_wifi_password) : submitUrl();
    const showQr = cfg.show_qr && cfg.submit_enabled && !!url;
    const nets = cfg.networks || [];
    $("qr").hidden = !showQr;
    if (showQr) $("qr").innerHTML = qrSvg(url, "#0c0c0c", "#ffffff");
    const how2 = $("how2");
    how2.textContent = "";
    const tag = el("b", null, "#" + cfg.hashtag);
    if (showQr && guestWifi) {
      // QR joins the sealed-off upload Wi-Fi; the phone then opens the upload page by itself.
      $("how1").textContent = `Scan to put your ${shareWhat()} on this wall`;
      how2.append("Joins our upload Wi\u2011Fi, ", el("b", null, guestWifi), ", and the upload page opens by itself. ");
      if (nets.length) how2.append("Or post with ", tag, " on " + listJoin(nets) + ".");
    } else if (showQr) {
      $("how1").textContent = `Scan to put your ${shareWhat()} on this wall`;
      if (nets.length) how2.append("Or post with ", tag, " on " + listJoin(nets) + ". ");
      how2.append("Posts appear after a quick review.");
    } else {
      $("how1").textContent = nets.length ? `Post with #${cfg.hashtag}` : "";
      how2.append(nets.length ? "on " + listJoin(nets) + ". Posts appear after a quick review." : "");
    }
    $("how").hidden = !showQr && !nets.length;
    document.fonts.ready.then(fitHeader);
  }
  const listJoin = a => a.length < 2 ? a.join("") : a.slice(0, -1).join(", ") + " or " + a[a.length - 1];

  function renderPaused() {
    const p = !!cfg.paused;
    if ($("paused").hidden !== !p) {
      $("paused").hidden = !p;
      document.fonts.ready.then(fitHeader);
    }
  }

  // ------------------------------------------------------------ playlist
  function refillQueue() {
    if (!posts.length) return;
    const pinned = posts.filter(p => p.pinned);
    let guard = 0;
    while (queue.length < 8 && guard++ < 4) {
      const loop = [];
      posts.forEach((p, i) => {
        loop.push(p.id);
        if (pinned.length && i % 4 === 3) loop.push(pinned[pinTurn++ % pinned.length].id);
      });
      for (const id of loop) {
        const prev = queue.length ? queue[queue.length - 1] : current;
        if (id !== prev || posts.length === 1) queue.push(id);
      }
    }
  }

  function upcoming(n) {
    refillQueue();
    const out = [], seen = new Set([current]);
    for (const id of [...fresh, ...queue]) {
      if (out.length >= n) break;
      if (!seen.has(id) && byId.has(id)) { out.push(byId.get(id)); seen.add(id); }
    }
    return out;
  }

  function takeNext() {
    while (fresh.length) { const id = fresh.shift(); if (byId.has(id)) return byId.get(id); }
    refillQueue();
    while (queue.length) { const id = queue.shift(); if (byId.has(id)) return byId.get(id); }
    return null;
  }

  // ------------------------------------------------------------ slides
  function caption(p, wrap) {
    const who = el("div", "who");
    if (p.author_name) who.append(el("span", "name", p.author_name));
    if (p.author_handle) who.append(el("span", "handle", p.author_handle));
    if (!p.author_name && !p.author_handle) who.append(el("span", "name", p.source === "instagram" ? "On Instagram" : "Guest"));
    const meta = el("div", "meta");
    if (p._isNew) meta.append(el("span", "badge-new", "Just posted"));
    meta.append(el("span", "src", SOURCE_LABEL[p.source] || p.source));
    meta.append(el("span", "ago", timeAgo(p.created_at)));
    wrap.append(who, meta);
    return { who, meta };
  }

  function loadMedia(p) {
    return new Promise(resolve => {
      const done = node => { clearTimeout(t); resolve(node); };
      const t = setTimeout(() => done(null), 10000);
      if (p.media_type === "audio") {
        // Voice message: the animated waveform GIF, and on sound screens the message itself, started together.
        const box = el("div", "art voice");
        const label = el("p", "voice-label"); label.append(el("i"), "Voice message");
        const img = new Image(); img.className = "wave"; img.alt = "";
        const len = el("p", "voice-len");
        const a = new Audio(); a.preload = SOUND ? "auto" : "metadata";
        box._audio = a; box._img = img;
        let waiting = p.poster ? 2 : 1;
        const ready = () => { if (--waiting === 0) done(box); };
        if (p.poster) {
          fetch(p.poster).then(r => r.ok ? r.blob() : Promise.reject(new Error("gif"))).then(b => {
            box._gif = b; img.onload = ready; img.onerror = () => done(null); img.src = URL.createObjectURL(b);
          }).catch(() => done(null));
        }
        a.addEventListener(SOUND ? "canplay" : "loadedmetadata", () => { len.textContent = fmtTime(a.duration); ready(); }, { once: true });
        a.onerror = () => done(null);
        a.src = p.media;
        box.append(label, img, len);
        return;
      }
      if (p.media_type === "video") {
        const v = el("video", "art");
        Object.assign(v, { muted: true, loop: !SOUND, autoplay: true, playsInline: true, preload: "auto" });
        if (p.poster) v.poster = p.poster;
        v.oncanplay = () => done(v);
        v.onerror = () => done(null);
        v.src = p.media;
      } else {
        const img = new Image();
        img.className = "art";
        img.decoding = "async";
        img.onload = () => (img.decode ? img.decode().catch(() => {}) : Promise.resolve()).then(() => done(img));
        img.onerror = () => done(null);
        img.src = p.media;
      }
    });
  }

  async function buildSlide(p) {
    if (p.media && p.media_type !== "none") {
      const media = await loadMedia(p);
      if (media) {
        const s = el("div", "slide media");
        const frame = el("div", "frame");
        const bd = el("div", "backdrop");
        const still = p.media_type === "video" ? p.poster : p.media_type === "audio" ? null : p.media;
        bd.style.backgroundImage = still ? `url("${still.replace(/"/g, "%22")}")` : "none";
        frame.append(bd, media);
        const cap = el("div", "cap");
        cap.append(el("div", "progress"));
        cap.firstChild.append(el("i"));
        caption(p, cap);
        if (p.text) cap.append(richText(el("p", "text"), p.text));
        if (p.media_count > 1) cap.querySelector(".meta").prepend(el("span", null, `1/${p.media_count}`));
        s.append(frame, cap);
        return s;
      }
      if (!p.text) return null;            // media broke and nothing else to show
    }
    if (!p.text) return null;
    const s = el("div", "slide quote");
    const prog = el("div", "progress"); prog.append(el("i"));
    const q = el("blockquote", "q");
    q.append(richText(el("span"), p.text.replace(/\s+/g, " ").trim()));
    const foot = el("div", "who");
    const left = el("div"); left.style.display = "flex"; left.style.gap = "18px"; left.style.alignItems = "baseline";
    const tmp = el("div");
    const { who, meta } = caption(p, tmp);
    left.append(...who.childNodes);
    foot.append(left, meta);
    s.append(prog, el("p", "q-mark", "\u201C"), q, foot);
    return s;
  }

  function emptySlide() {
    const s = el("div", "slide empty");
    const big = el("p", "empty-big");
    big.append("Your post", el("br"), "could be ", el("em", null, "here"));
    s.append(big, el("p", "empty-small", `Share a ${shareWhat()} with #${cfg ? cfg.hashtag : ""} and it will appear on this wall after a quick review.`));
    return s;
  }

  async function transitionTo(slide) {
    const ease = "cubic-bezier(.75,0,.25,1)";
    const first = !currentSlide;
    if (!first) {
      await wipe.animate([{ transform: "scaleX(0)", transformOrigin: "0 50%" }, { transform: "scaleX(1)", transformOrigin: "0 50%" }],
        { duration: 420, easing: ease, fill: "forwards" }).finished;
    }
    hero.insertBefore(slide, wipe);
    if (currentSlide && currentSlide !== slide) {
      currentSlide.querySelectorAll("video").forEach(v => v.pause());
      currentSlide.querySelectorAll(".voice").forEach(stopVoice);
      currentSlide.remove();
    }
    currentSlide = slide;
    fitQuote(slide);
    if (!first) {
      await wipe.animate([{ transform: "scaleX(1)", transformOrigin: "100% 50%" }, { transform: "scaleX(0)", transformOrigin: "100% 50%" }],
        { duration: 520, easing: ease, fill: "forwards" }).finished;
    } else {
      slide.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 600 });
    }
  }

  async function advance() {
    if (busy) return;
    busy = true;
    clearTimeout(timer);
    try {
      if (!posts.length || cfg.paused) {
        current = null;
        if (!currentSlide || !currentSlide.classList.contains("empty")) await transitionTo(emptySlide());
        renderThumbs();
        return;
      }
      let slide = null, p = null, tries = 0;
      while (!slide && tries++ < Math.min(posts.length, 6)) {
        p = takeNext();
        if (!p) break;
        if (p.id === current && posts.length > 1) { p = null; continue; }
        slide = await buildSlide(p);
      }
      if (!slide) { timer = setTimeout(advance, 3000); return; }
      current = p.id;
      p._isNew = false;
      renderThumbs();
      await transitionTo(slide);
      let ms = Math.max(3, cfg.rotate_seconds || 9) * 1000;
      const vid = slide.querySelector("video");
      if (vid && isFinite(vid.duration)) ms = Math.max(ms, Math.min(vid.duration * 1000, 30000));
      if (vid && SOUND) {
        // Sound screens: start the clip from the top with its sound, once.
        vid.currentTime = 0; vid.muted = false;
        vid.play().catch(() => { vid.muted = true; vid.play().catch(() => {}); });
      }
      const voice = slide.querySelector(".voice");
      if (voice) ms = await startVoice(voice, ms);
      const bar = slide.querySelector(".progress i");
      if (bar) bar.animate([{ transform: "scaleX(0)" }, { transform: "scaleX(1)" }], { duration: ms, easing: "linear", fill: "forwards" });
      timer = setTimeout(advance, ms);
    } finally {
      busy = false;
    }
  }

  // Restart the waveform GIF from the blob (a new URL starts its animation at frame 0) and, on sound screens,
  // play the message at the same moment. The GIF runs at an exact 20 fps, so the fill stays with the voice.
  async function startVoice(box, ms) {
    const a = box._audio, img = box._img;
    if (box._gif) {
      const old = img.src;
      img.src = URL.createObjectURL(box._gif);
      URL.revokeObjectURL(old);
    }
    if (!SOUND) return ms;
    try {
      a.currentTime = 0;
      await a.play();
      return Math.min(Math.max(a.duration * 1000 + 1200, 3000), 185000);
    } catch (_) {
      return ms;  // the browser refused to play sound: show it silently
    }
  }
  function stopVoice(box) {
    box._audio.pause(); box._audio.removeAttribute("src"); box._audio.load();
    if (box._img.src.startsWith("blob:")) URL.revokeObjectURL(box._img.src);
  }

  // ------------------------------------------------------------ thumbs + ticker
  let thumbKey = "";
  function renderThumbs() {
    const n = isPortrait() ? 4 : 8;
    const list = (cfg && !cfg.paused) ? upcoming(n) : [];
    const key = n + ":" + list.map(p => p.id).join(",");
    if (key === thumbKey) return;
    const before = new Set(thumbKey.split(":")[1]?.split(",") || []);
    thumbKey = key;
    const box = $("thumbs");
    box.textContent = "";
    for (let i = 0; i < n; i++) {
      const p = list[i];
      let t;
      if (!p) t = el("div", "thumb t-empty");
      else if (p.media && (p.media_type === "image" || p.poster)) {
        t = el("div", "thumb");
        const img = new Image(); img.src = p.media_type === "image" ? p.media : p.poster; img.alt = ""; img.onerror = () => img.remove();
        t.append(img);
      } else if (p.media && p.media_type === "audio") {
        t = el("div", "thumb t-voice");
        if (p.poster) { const img = new Image(); img.src = p.poster; img.alt = ""; t.append(img); }
        t.append(el("span", null, "Voice"));
      } else if (p.media && p.media_type === "video") {
        t = el("div", "thumb");
        const v = el("video"); Object.assign(v, { muted: true, preload: "metadata", src: p.media + "#t=0.5" });
        v.style.cssText = "width:100%;height:100%;object-fit:cover"; t.append(v);
      } else {
        t = el("div", "thumb t-quote"); t.append(el("span", null, p.text));
      }
      if (p && !before.has(p.id)) { t.classList.add("enter"); t.style.animationDelay = i * 80 + "ms"; }
      box.append(t);
    }
    $("count").textContent = total ? `${total} ${total === 1 ? "post" : "posts"} shared` : "";
  }

  function renderTicker() {
    const items = posts.filter(p => p.text).slice(0, 24).map(p => [p.author_handle || p.author_name || "", p.text.replace(/\s+/g, " ").trim()]);
    if (!items.length && cfg) {
      items.push(["", `Post with #${cfg.hashtag}`], ["", cfg.title], ["", cfg.tagline]);
    }
    const key = JSON.stringify(items);
    if (key === tickerKey) return;
    tickerKey = key;
    const track = $("ticker");
    const build = () => {
      track.textContent = "";
      const one = el("span");
      for (const [h, t] of items) {
        const it = el("span", "item");
        if (h) it.append(el("span", "h", h));
        richText(it.appendChild(el("span")), t.length > 160 ? t.slice(0, 157) + "\u2026" : t);
        one.append(it, el("span", "sep", "\u2731"));
      }
      // repeat until one copy is wider than the screen, then double for a seamless loop
      const copy = el("span");
      track.append(one);
      let guard = 0;
      while (one.scrollWidth < 2200 && guard++ < 8) one.append(...[...one.childNodes].slice(0, items.length * 2).map(n => n.cloneNode(true)));
      copy.append(...[...one.childNodes].map(n => n.cloneNode(true)));
      track.append(copy);
      const px = one.scrollWidth;
      track.getAnimations().forEach(a => a.cancel());
      track.animate([{ transform: "translateX(0)" }, { transform: `translateX(${-px}px)` }],
        { duration: px / 90 * 1000, iterations: Infinity, easing: "linear" });
    };
    // swap content at a loop boundary so the text never jumps mid-read
    const anim = track.getAnimations()[0];
    if (!anim) { document.fonts.ready.then(build); return; }
    clearTimeout(pendingTicker);
    const t = anim.effect.getComputedTiming();
    const left = t.duration - (t.localTime % t.duration);
    pendingTicker = setTimeout(build, Math.max(0, left - 30));
  }

  // ------------------------------------------------------------ data
  function apply(data, fromCache) {
    cfg = data.config;
    total = data.total || 0;
    const incoming = data.posts || [];
    const ids = new Set(incoming.map(p => p.id));
    const firstReal = !loaded && !fromCache;
    for (const p of incoming) {
      if (loaded && !known.has(p.id) && !fromCache) {
        p._isNew = true;
        fresh.push(p.id);
      }
      const old = byId.get(p.id);
      if (old && old._isNew) p._isNew = true;
    }
    if (!fromCache) { incoming.forEach(p => known.add(p.id)); if (firstReal) loaded = true; }
    posts = incoming;
    byId = new Map(posts.map(p => [p.id, p]));
    fresh = fresh.filter(id => ids.has(id));
    queue = queue.filter(id => ids.has(id));

    renderConfig();
    renderPaused();
    renderTicker();
    renderThumbs();

    const currentGone = current && !ids.has(current);         // un-approved: take it down now
    const idle = !current && posts.length && !cfg.paused;
    const toEmpty = current && (cfg.paused || !posts.length);
    if (currentGone || idle || toEmpty || !currentSlide) advance();
  }

  async function poll() {
    try {
      const r = await fetch("/api/wall", {
        cache: "no-cache",
        headers: {
          "X-Screen-Name": screenName,
          "X-Screen-Layout": (isPortrait() ? "portrait" : "landscape") + (SOUND ? ", sound on" : ""),
          "X-Screen-Size": `${screen.width}x${screen.height}`,
          "X-Screen-Showing": current || "",
        },
      });
      if (!r.ok) throw new Error(r.status);
      // Display Pis have no battery clock; trust the server's time for "5 min ago".
      const served = Date.parse(r.headers.get("Date") || "");
      if (served) GW.clockOffset = served - Date.now();
      const data = await r.json();
      apply(data, false);
      try { localStorage.setItem(CACHE_KEY, JSON.stringify(data)); } catch (e) { /* storage full: fine */ }
    } catch (e) {
      console.warn("wall poll failed, retrying", e);
    } finally {
      setTimeout(poll, POLL_MS);
    }
  }

  // ------------------------------------------------------------ boot
  fitStage();
  try {
    const cached = JSON.parse(localStorage.getItem(CACHE_KEY) || "null");
    if (cached && cached.config) { cached.posts.forEach(p => known.add(p.id)); apply(cached, true); }
  } catch (e) { /* ignore bad cache */ }
  poll();
  // Reload once a night-ish to shed any memory creep on long kiosk runs (only while idle between slides).
  setTimeout(() => location.reload(), 6 * 3600 * 1000);
})();
