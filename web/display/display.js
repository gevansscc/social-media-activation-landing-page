(() => {
  "use strict";
  const { el, setAccent, timeAgo, richText, qrSvg, SOURCE_LABEL } = GW;
  const $ = id => document.getElementById(id);
  const params = new URLSearchParams(location.search);
  const forced = params.get("layout");
  const screenName = (params.get("name") || "").slice(0, 40);
  // ?sound=1 on screens with speakers: voice messages and video sound play there. Elsewhere the wall is silent.
  const SOUND = params.get("sound") === "1";               // sound for everything: the wall's videos and voice messages too
  const REEL_SOUND = SOUND || params.get("sound") === "reel";  // ?sound=reel: only the reel's posters or slides
  // A browser opened by hand won't play sound until someone clicks the page once (the screen Pis' kiosk is
  // started so that it can). When it refuses, the screen says so, and that one click turns the sound on.
  let soundBlocked = false, soundHint = null;
  function blockedSound() {
    if (!REEL_SOUND || soundBlocked) return;
    soundBlocked = true;
    if (!soundHint) {
      soundHint = document.createElement("div");
      soundHint.className = "sound-hint";
      soundHint.textContent = "Click anywhere to turn the sound on";
      document.body.append(soundHint);
    }
    soundHint.hidden = false;
  }
  function unlockSound() {
    if (!soundBlocked) return;
    soundBlocked = false;
    if (soundHint) soundHint.hidden = true;
    // whatever should be playing with sound right now gets it
    document.querySelectorAll("video").forEach(v => {
      if (v._sound && !v.paused) { v.muted = false; v.play().catch(() => {}); }
    });
  }
  ["pointerdown", "keydown", "touchstart"].forEach(ev => document.addEventListener(ev, unlockSound, true));
  // A reel between turns of the wall: ?posters=1 on the poster screens (the BrightSigns: the students' motion
  // posters), ?reel=projector on the projector (1920 x 1080 images and videos, with sound where ?sound=1).
  const LANE = /^[1-4]$/.test(params.get("posters") || "") ? params.get("posters") : "1";   // &posters=2: the second poster screen
  const REEL = ["posters", "projector"].includes(params.get("reel")) ? params.get("reel") :
    /^[1-4]$/.test(params.get("posters") || "") ? "posters" : "";
  const POSTERS = !!REEL;
  const NOTES_ONLY = params.get("notes") === "1";   // ?notes=1: a screen showing the post-it wall, all the time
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
  let moment = null, momentKey = "", momentStart = 0, momentEnd = 0;   // a takeover shown on every screen at once
  const serverNow = () => Date.now() + (GW.clockOffset || 0);
  // the post-it wall (web/display/notes.js): reveals new drawings on the projector, or fills a ?notes=1 screen
  const notesWall = GWNotes({ stage, standalone: NOTES_ONLY, blocked: () => !!moment || !!(cfg && cfg.paused) });
  if (NOTES_ONLY) stage.classList.add("notes-only");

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
    stage.classList.toggle("no-blur", params.get("blur") === "0");   // &blur=0: plain panels, for a slow Pi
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
    fitFoot();
  }

  // Landscape: the right column holds the header (logo, hashtag, tagline), the QR code and "Up next".
  // When they don't all fit (a logo, a long tagline), "Up next" shows one row instead of two.
  function fitFoot() {
    const foot = document.querySelector(".foot");
    foot.classList.remove("tight");
    if (isPortrait()) return;
    const first = [...foot.children].find(c => !c.hidden);
    if (first && first.getBoundingClientRect().top < foot.getBoundingClientRect().top - 1) foot.classList.add("tight");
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
    return "http://" + location.host + "/submit/";   // always http: guests' phones can't use the staff HTTPS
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
    ["logo", "pLogo"].forEach(id => {
      const img = $(id);
      if (!cfg.logo) { img.hidden = true; img.removeAttribute("src"); img.onload = img.onerror = null; return; }
      img.alt = cfg.title;
      if (img.getAttribute("src") !== cfg.logo) {
        img.onload = () => { img.hidden = false; fitFoot(); };
        img.onerror = () => { img.hidden = true; fitFoot(); };     // a broken logo never leaves a broken-image icon on the wall
        img.src = cfg.logo;
      }
    });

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
    if (busy || moment || reelUp || NOTES_ONLY) return;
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
        vid.currentTime = 0; vid.muted = false; vid._sound = true;
        vid.play().catch(() => { blockedSound(); vid.muted = true; vid.play().catch(() => {}); });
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
      blockedSound();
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
    countTo(total);
  }

  // The live counter: when the count goes up, the number ticks up to it.
  let shownCount = null, countAnim = 0;
  function countTo(n) {
    const node = $("count");
    const label = v => v ? `${v} ${v === 1 ? "post" : "posts"} shared` : "";
    if (shownCount === null || n <= shownCount) { shownCount = n; node.textContent = label(n); return; }
    const from = shownCount, t0 = performance.now(), ms = Math.min(1600, 300 + (n - from) * 120);
    shownCount = n;
    cancelAnimationFrame(countAnim);
    node.classList.add("bump");
    const step = t => {
      const k = Math.min(1, (t - t0) / ms), e = 1 - Math.pow(1 - k, 3);
      node.textContent = label(Math.round(from + (n - from) * e));
      if (k < 1) countAnim = requestAnimationFrame(step); else node.classList.remove("bump");
    };
    countAnim = requestAnimationFrame(step);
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

  // ------------------------------------------------------------ moments (takeovers)
  // The server schedules each moment a few seconds ahead; every screen starts and ends it at the same instant
  // by the server's clock, so a room full of screens changes together.
  function scheduleMoment(t) {
    const key = t ? t.id + ":" + (t.ends_at || "") : "";
    if (key === momentKey) return;
    momentKey = key;
    clearTimeout(momentStart); clearTimeout(momentEnd);
    if (!t) { if (moment) endMoment(); return; }
    const now = serverNow();
    if (t.ends_at && now >= t.ends_at) { if (moment) endMoment(); return; }
    if (!moment || moment.id !== t.id) momentStart = setTimeout(() => beginMoment(t), Math.max(0, t.starts_at - now));
    if (t.ends_at) momentEnd = setTimeout(endMoment, Math.max(0, t.ends_at - now));
  }

  function quietHero() {
    clearTimeout(timer);
    if (!currentSlide) return;
    currentSlide.querySelectorAll("video").forEach(v => v.pause());
    currentSlide.querySelectorAll(".voice").forEach(v => v._audio.pause());
  }

  function cleanMoment(box) {
    box.querySelectorAll("video").forEach(v => { v.pause(); v.removeAttribute("src"); v.load(); });
    box.querySelectorAll(".voice").forEach(stopVoice);
  }

  async function beginMoment(t) {
    const box = $("moment");
    const prev = moment;
    moment = t;
    quietHero();
    reelTick();                             // a moment comes before the posters too
    const inner = await buildMoment(t);
    if (moment !== t) return;               // replaced or ended while loading
    if (prev) cleanMoment(box);
    box.className = "moment m-" + t.kind;
    box.textContent = "";
    box.append(inner);
    box.hidden = false;
    fitMoment(box);
    box.animate([{ clipPath: "inset(0 100% 0 0)" }, { clipPath: "inset(0 0 0 0)" }],
      { duration: 650, easing: "cubic-bezier(.75,0,.25,1)" });
    const vid = box.querySelector("video");
    if (vid) {
      vid.currentTime = 0;
      if (SOUND) {
        vid.muted = false; vid.loop = false; vid._sound = true;
        vid.onended = () => { vid._sound = false; vid.muted = true; vid.loop = true; vid.play().catch(() => {}); };   // sound once, then loop quietly
      }
      vid.play().catch(() => { if (vid._sound) blockedSound(); vid.muted = true; vid.play().catch(() => {}); });
    }
    const voice = box.querySelector(".voice");
    if (voice) startVoice(voice, 0);
    if (t.kind === "milestone") celebrate(box, t.n);
  }

  async function endMoment() {
    const box = $("moment");
    if (!moment) return;
    moment = null;
    clearTimeout(momentStart); clearTimeout(momentEnd);
    await box.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 500, fill: "forwards" }).finished.catch(() => {});
    if (moment) return;                     // a new one began meanwhile
    cleanMoment(box);
    box.hidden = true; box.textContent = ""; box.getAnimations().forEach(a => a.cancel());
    reelTick();                             // back to the poster that's on now, if one is
    if (currentSlide && !reelUp) currentSlide.querySelectorAll("video").forEach(v => v.play().catch(() => {}));
    advance();
  }

  async function buildMoment(t) {
    const wrap = el("div", "m-inner");
    const eyebrow = el("p", "m-eyebrow");
    eyebrow.append(el("span", null, cfg ? cfg.title : ""), el("span", "m-tag", "#" + (cfg ? cfg.hashtag : "")));
    if (t.kind === "message") {
      wrap.append(eyebrow, el("h2", "m-head", t.title));
      if (t.text) wrap.append(el("p", "m-sub", t.text));
    } else if (t.kind === "post" && t.post) {
      const slide = await buildSlide(Object.assign({}, t.post, { _isNew: false }));
      const frame = el("div", "m-frame");
      frame.append(slide);
      wrap.append(eyebrow, frame);
    } else if (t.kind === "afterglow") {
      const text = el("div", "m-ag-text");
      text.append(el("p", "m-kicker", "The afterglow"), el("h2", "m-head", "Relive the show"),
        el("p", "m-sub", t.line || ""), el("p", "m-url", (t.url || "").replace(/^https?:\/\//, "").replace(/\/$/, "")));
      const qr = el("div", "m-qr");
      qr.innerHTML = qrSvg(t.url || "", "#0c0c0c", "#ffffff");
      wrap.append(eyebrow, text, qr);
    } else if (t.kind === "milestone") {
      const num = el("p", "m-num", "0");
      wrap.append(eyebrow, num, el("p", "m-what", "posts on the wall"), el("p", "m-thanks", "Thank you for sharing the show"));
      wrap.append(el("div", "confetti"));
    }
    return wrap;
  }

  function fitMoment(box) {
    const head = box.querySelector(".m-message .m-head, .m-head");
    if (head && box.classList.contains("m-message")) {
      let lo = 60, hi = isPortrait() ? 260 : 300;
      head.style.overflowWrap = "normal";   // measure whole words: never break SPEECHES into SPEECHE / S
      while (hi - lo > 2) {
        const mid = (lo + hi) / 2;
        head.style.fontSize = mid + "px";
        (head.scrollHeight <= (isPortrait() ? 1000 : 600) && head.scrollWidth <= head.clientWidth) ? lo = mid : hi = mid;
      }
      head.style.fontSize = lo + "px";
      head.style.overflowWrap = "";         // a single huge word at the floor size may still break
    }
    const slide = box.querySelector(".m-frame .slide");
    if (slide) fitQuote(slide);
  }

  function celebrate(box, n) {
    const num = box.querySelector(".m-num"), t0 = performance.now(), ms = 1800;
    const step = t => {
      const k = Math.min(1, (t - t0) / ms), e = 1 - Math.pow(1 - k, 4);
      num.textContent = Math.round(n * e);
      if (k < 1 && moment) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
    const conf = box.querySelector(".confetti");
    const w = isPortrait() ? 1080 : 1920, h = isPortrait() ? 1920 : 1080;
    for (let i = 0; i < 70; i++) {
      const bit = el("i");
      const size = 10 + Math.random() * 26;
      bit.style.cssText = `left:${Math.random() * w}px;width:${size}px;height:${size * (Math.random() < .5 ? 1 : .4)}px;` +
        `background:${["var(--accent)", "var(--ink)", "var(--accent)", "var(--muted)"][i % 4]}`;
      conf.append(bit);
      bit.animate([
        { transform: `translate(0, -80px) rotate(0deg)` },
        { transform: `translate(${(Math.random() - .5) * 300}px, ${h + 120}px) rotate(${(Math.random() - .5) * 1080}deg)` },
      ], { duration: 3200 + Math.random() * 3800, delay: Math.random() * 2400, easing: "cubic-bezier(.3,.1,.6,1)", fill: "both" });
    }
  }

  // ------------------------------------------------------------ the reels (?posters=1, ?reel=projector)
  // The server plans the reel by its own clock, so every screen of a reel shows the same item at the same
  // moment, and the wall carries on between turns. Two players of each kind (video, image): one shows, the
  // other loads the next.
  const reelBox = $("reel"), slots = Array.from(reelBox.querySelectorAll(".r-vid"));
  const isImg = x => x.tagName === "IMG";
  let reelData = null, reelUp = false, reelKey = "", reelTimer = 0, reelShowing = "", reelSlot = null;
  const PRELOAD_MS = 8000;
  slots.forEach(v => { if (!isImg(v)) { v.loop = true; v.muted = true; } v._src = ""; });
  const pause = v => { if (!isImg(v)) v.pause(); };
  const ready = v => isImg(v) ? v.complete && v.naturalWidth > 0 : v.readyState >= 2;
  const broken = v => isImg(v) ? v.complete && !v.naturalWidth && !!v._src : !!v.error;
  // Invisible between posters, but never display:none: a hidden player doesn't get the next poster ready.
  if (POSTERS) reelBox.hidden = false;

  function setReel(r) {
    const key = JSON.stringify(r);
    if (key === setReel.last) return;
    setReel.last = key;
    reelData = r && r.segments && r.segments.length ? r : null;
    reelTick();
  }
  const reelSegAt = t => reelData && reelData.segments.find(x => x.start <= t && (x.end == null || t < x.end)) || null;
  const nextPosterSeg = t => reelData && reelData.segments.find(x => x.kind === "poster" && x.start > t) || null;
  const activeSlot = () => slots.find(v => v.classList.contains("on")) || null;

  function loadSlot(item, keep) {
    const src = item.src;
    const had = slots.find(v => v._src === src);
    if (had) return had;
    const pool = slots.filter(x => isImg(x) === (item.kind === "image"));
    const v = pool.find(x => x !== keep && !x.classList.contains("on")) || pool.find(x => x !== keep) || pool[0];
    v.classList.remove("on");
    pause(v);
    v._src = src;
    v.src = src;
    if (!isImg(v)) v.load();
    return v;
  }

  function reelTick() {
    clearTimeout(reelTimer);
    if (!POSTERS) return;
    const now = serverNow();
    const seg = moment || !cfg || cfg.paused ? null : reelSegAt(now);
    const p = seg && seg.kind === "poster" ? reelData.posters[seg.id] : null;
    if (p && p.src) showPoster(seg, p); else hideReel();
    if (!reelData) return;
    const next = nextPosterSeg(now);
    const busyLoading = reelSlot && !reelSlot.classList.contains("on");   // the poster due now is still loading
    if (next && next.start - now < PRELOAD_MS && reelData.posters[next.id] && !busyLoading)
      loadSlot(reelData.posters[next.id], reelSlot || activeSlot());  // ready to start on the dot
    const times = [];
    reelData.segments.forEach(x => { times.push(x.start); if (x.end != null) times.push(x.end); });
    if (next) times.push(next.start - PRELOAD_MS);
    // Wake just after the next change: a timer can fire a little early by this screen's estimate of the server's clock.
    const at = Math.min.apply(null, times.filter(t => t > now));
    if (isFinite(at)) reelTimer = setTimeout(reelTick, Math.max(20, Math.min(at - now + 40, 30000)));
  }

  function showPoster(seg, p) {
    const key = seg.id + ":" + seg.start;
    if (key === reelKey) return;
    reelKey = key;
    const v = reelSlot = loadSlot(p, activeSlot());
    let done = false;
    const go = () => {
      if (done || reelKey !== key) return;
      done = true;
      clearTimeout(wait);
      if (broken(v)) { hideReel(true); return; }           // a broken file: the wall instead, until the next item
      if (!isImg(v)) {
        const late = (serverNow() - seg.start) / 1000;      // joined part-way (a reload, or after a moment): catch up
        try { v.currentTime = late > 0.4 && v.duration > 0 && isFinite(v.duration) ? late % v.duration : 0; } catch (e) { /* not seekable yet */ }
        // sound screens; a poster's only with the reel's Play sound on; a tagged video (every screen together) always
        v._sound = REEL_SOUND && !!p.audio && (p.tagged || reelData.sound !== false);
        v.muted = !v._sound;
        v.loop = !v._sound && !p.tagged;
        v.onended = p.tagged ? () => { if (reelKey === key) hideReel(true); } : null;   // ended early: the wall
        v.play().catch(() => { if (v._sound) blockedSound(); v.muted = true; v.play().catch(() => {}); });
      }
      v.classList.add("on");
      slots.forEach(x => {
        if (x === v) return;
        x.classList.remove("on");
        setTimeout(() => { if (!x.classList.contains("on")) pause(x); }, 450);
      });
      reelShowing = seg.id;
      credit(p);
      setTimeout(reelTick, 50);                             // now load the next one
      if (!reelUp) {
        reelUp = true;
        quietHero();
        reelBox.getAnimations().forEach(a => a.cancel());
        reelBox.classList.add("up");
        reelBox.animate([{ clipPath: "inset(0 100% 0 0)" }, { clipPath: "inset(0 0 0 0)" }],
          { duration: 650, easing: "cubic-bezier(.75,0,.25,1)" });
      }
    };
    const wait = setTimeout(go, 3000);                      // don't wait for ever on a slow file
    if (ready(v) || broken(v)) go();                       // loaded ahead: start on the dot
    else (isImg(v) ? ["load", "error"] : ["loadeddata", "canplay", "error"]).forEach(ev => v.addEventListener(ev, go, { once: true }));
  }

  function hideReel(keepKey) {
    if (!keepKey) reelKey = "";
    reelSlot = null;
    if (!reelUp) return;
    reelUp = false;
    reelShowing = "";
    $("rCredit").classList.remove("on");
    reelBox.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 450 }).finished.then(() => {
      if (reelUp) return;
      reelBox.classList.remove("up");
      slots.forEach(v => { v.classList.remove("on"); pause(v); });
    }).catch(() => {});
    if (!moment) {
      if (currentSlide) currentSlide.querySelectorAll("video").forEach(v => v.play().catch(() => {}));
      advance();
    }
  }

  let creditTurn = 0;
  function credit(p) {
    const box = $("rCredit");
    const turn = ++creditTurn;
    const wasUp = box.classList.contains("on") && !box.hidden;
    box.classList.remove("on");                    // the old one goes (down, on a landscape screen) before the text changes
    if (wasUp) { setTimeout(() => { if (turn === creditTurn) fillCredit(box, p, turn); }, 550); return; }
    fillCredit(box, p, turn);
  }
  function fillCredit(box, p, turn) {
    const who = !!((reelData.credit || p.tagged) && p.designer);
    const link = !!(reelData.qr && p.url);         // the QR code shows with or without the name
    box.hidden = !(who || link);
    box.classList.toggle("link-only", link && !who);
    if (box.hidden) return;
    $("rWho").hidden = !who;
    $("rKicker").textContent = p.kicker || (cfg ? cfg.title : "");
    $("rName").textContent = p.designer || "";
    $("rTitle").textContent = p.title || "";
    $("rLink").hidden = !link;
    if (link) {
      $("rQr").innerHTML = qrSvg(p.url, "#0c0c0c", "#ffffff");
      $("rUrl").textContent = p.url.replace(/^https?:\/\//, "").replace(/\/$/, "");
    }
    setTimeout(() => { if (reelUp && turn === creditTurn) box.classList.add("on"); }, 700);
  }

  function showingNow() {
    return moment ? "moment" : notesWall.showing() || (reelUp && reelShowing ? "poster:" + reelShowing : current || "");
  }

  // ------------------------------------------------------------ live reactions (guests tap them on the upload page)
  const reactBox = $("reacts");
  let reactSeq = null, reactTimer = 0, reactOn = false;
  function reactsWanted() {
    const where = cfg && !cfg.paused ? cfg.reactions : "";
    return where === "all" || (where === "projector" && REEL === "projector") || (where === "posters" && REEL === "posters");
  }
  function setReacts() {
    const want = reactsWanted();
    if (want === reactOn) return;
    reactOn = want; reactSeq = null;
    clearTimeout(reactTimer);
    if (want) pollReacts();
  }
  async function pollReacts() {
    if (!reactOn) return;
    try {
      // say what's on this screen, so each tap can be credited to it
      const q = "?screen=" + encodeURIComponent(screenName) + "&showing=" + encodeURIComponent(showingNow()) +
        (reactSeq == null ? "" : "&since=" + reactSeq);
      const r = await fetch("/api/reactions" + q, { cache: "no-store" });
      const d = await r.json();
      reactSeq = d.seq;
      d.items.forEach((k, n) => setTimeout(() => floatReaction(k), n * 1400 / Math.max(1, d.items.length) + Math.random() * 200));
    } catch (e) { /* the next poll tries again */ }
    reactTimer = setTimeout(pollReacts, 1500);
  }
  function floatReaction(k) {
    if (!reactOn || reactBox.childElementCount > 45) return;     // a flood: the screen stays calm
    const W = stage.clientWidth, H = stage.clientHeight, short = Math.min(W, H);
    const size = Math.round(short * (0.07 + Math.random() * 0.06));
    const n = document.createElement("div");
    n.className = "react";
    n.style.width = n.style.height = size + "px";
    n.style.left = Math.round(W * (0.06 + Math.random() * 0.88) - size / 2) + "px";
    n.innerHTML = GW.reactionSvg(k, Math.random() < 0.65 ? "var(--accent)" : "#f3f1ec");
    reactBox.appendChild(n);
    const rise = H * (0.55 + Math.random() * 0.35), sway = (Math.random() - 0.5) * short * 0.16, turn = (Math.random() - 0.5) * 40;
    n.animate([
      { transform: "translate(0, 0) scale(.4) rotate(0deg)", opacity: 0 },
      { transform: `translate(${sway * 0.4}px, ${-rise * 0.15}px) scale(1.1) rotate(${turn * 0.3}deg)`, opacity: 1, offset: 0.12 },
      { transform: `translate(${-sway * 0.5}px, ${-rise * 0.55}px) scale(1) rotate(${-turn * 0.5}deg)`, opacity: 1, offset: 0.6 },
      { transform: `translate(${sway}px, ${-rise}px) scale(.9) rotate(${turn}deg)`, opacity: 0 },
    ], { duration: 3800 + Math.random() * 1800, easing: "cubic-bezier(.25,.6,.35,1)", fill: "forwards" }).finished
      .then(() => n.remove(), () => n.remove());
  }

  // ------------------------------------------------------------ data
  function apply(data, fromCache) {
    cfg = data.config;
    setReacts();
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

    scheduleMoment(cfg.paused ? null : data.takeover || null);
    notesWall.update(cfg.paused ? null : data.notes || null, cfg, fromCache);
    if (POSTERS) setReel(cfg.paused ? null : data.reel || null);

    const currentGone = current && !ids.has(current);         // un-approved: take it down now
    const idle = !current && posts.length && !cfg.paused;
    const toEmpty = current && (cfg.paused || !posts.length);
    if (currentGone || idle || toEmpty || !currentSlide) advance();
  }

  let lastTag = null, lastData = null;
  async function poll() {
    try {
      const sent = Date.now();
      const headers = {
        "X-Screen-Name": screenName,
        "X-Screen-Layout": (isPortrait() ? "portrait" : "landscape") + (REEL_SOUND ? soundBlocked ? ", SOUND BLOCKED by this browser" : SOUND ? ", sound on" : ", reel sound on" : "") + (NOTES_ONLY ? ", post-it wall" : "") + (REEL ? ", " + (REEL === "posters" ? "posters" + (reelData && reelData.lanes > 1 ? " screen " + reelData.lane : "") : "projector reel") : ""),
        "X-Screen-Size": `${screen.width}x${screen.height}`,
        "X-Screen-Showing": showingNow(),
      };
      if (lastTag && lastData) headers["If-None-Match"] = lastTag;
      // We revalidate ourselves rather than through the browser cache: on a 304, Chromium 87
      // (BrightSign) hands back the cached response with its OLD X-Server-Time, and moments start late.
      const q = [REEL ? "reel=" + REEL + "&lane=" + LANE : "", NOTES_ONLY ? "notes=1" : ""].filter(Boolean).join("&");
      const r = await fetch("/api/wall" + (q ? "?" + q : ""), { cache: "no-store", headers });
      if (r.status !== 304 && !r.ok) throw new Error(r.status);
      // Display Pis have no battery clock; trust the server's time for "5 min ago".
      // X-Server-Time is in milliseconds, so moments start together on every screen (to within the network delay).
      const ms = Number(r.headers.get("X-Server-Time")), got = Date.now();
      const served = ms || Date.parse(r.headers.get("Date") || "");
      if (served) GW.clockOffset = served - (ms ? (sent + got) / 2 : got);
      if (r.status === 304) { apply(JSON.parse(lastData), false); return; }   // a fresh copy, as before
      const text = await r.text(), data = JSON.parse(text);
      lastTag = r.headers.get("ETag"); lastData = text;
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
