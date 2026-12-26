/* The post-it wall's capture station.
 * Opened from the private link in the admin page (…/capture/?k=…). Two ways to capture:
 *   live:  a camera over the jig (the station computer). Drag the four dots onto the jig's corners once.
 *   photo: a phone's own camera app. After each photo, nudge the dots onto the note's corners.
 * Either way the note is squared up here (a perspective warp) and only the clean, square drawing is sent.
 * The server answers with its spot on the real wall ("C-14"), which goes on the back of the note. */
(function () {
  "use strict";
  const $ = id => document.getElementById(id);
  const KEY = new URLSearchParams(location.search).get("k") || "";
  const OUT = 1200;                       // the squared-up drawing, in pixels
  const PHOTO_MAX = 2600;                 // phone photos are scaled to this first (12 MP is more than a note needs)
  const TRIM = .012;                      // a sliver off each edge, so the mat never shows along the note's edges
  const store = {
    get(k, d) { try { const v = localStorage.getItem("gw-capture-" + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem("gw-capture-" + k, JSON.stringify(v)); } catch (e) { /* private mode */ } },
  };

  const canLive = !!(window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  const coarse = matchMedia("(pointer: coarse)").matches;
  let mode = store.get("mode", null) || (canLive && !coarse ? "live" : "photo");
  if (mode === "live" && !canLive) mode = "photo";

  // corners: [[x, y] × 4], 0–1 of the picture, in the order top left, top right, bottom right, bottom left
  // of the *picture*; rot (0–3) says which of them is the drawing's top left.
  const DEFAULT = { c: [[.3, .2], [.7, .2], [.7, .8], [.3, .8]], rot: 0 };
  let calib = store.get("corners-" + mode, DEFAULT);
  let srcData = null;      // the frame or photo, as pixels, while a capture is being checked
  let warped = null;       // the squared-up drawing, before "darken faint lines"
  let lastNote = null;     // for Undo
  let stream = null, track = null, busy = false;

  // ---------------------------------------------------------------- server
  async function call(path, body) {
    const r = await fetch(path, {
      method: body ? "POST" : "GET", cache: "no-store",
      headers: Object.assign({ "X-Capture-Key": KEY }, body ? { "Content-Type": "application/json" } : {}),
      body: body ? JSON.stringify(body) : undefined,
    });
    const d = await r.json().catch(() => ({}));
    if (r.status === 403) { lock(d.error); throw new Error(d.error || "Not allowed"); }
    if (!r.ok) throw new Error(d.error || `Something went wrong (${r.status})`);
    return d;
  }

  function lock(why) {
    $("app").hidden = true; $("locked").hidden = false;
    if (why) $("lockedWhy").textContent = why;
    if (stream) stream.getTracks().forEach(t => t.stop());
  }

  function showCount(d) {
    const c = $("count"); c.textContent = "";
    const b = t => { const e = document.createElement("b"); e.textContent = t; return e; };
    c.append(b(d.count), ` on the wall · `);
    if (d.next) c.append("next spot ", b(d.next)); else c.append(b("the wall is full"));
  }

  async function refresh() { try { showCount(await call("/api/capture/status")); } catch (e) { /* shown when it matters */ } }

  function msg(text, ok) {
    const m = $("msg");
    m.hidden = !text; m.textContent = text || ""; m.classList.toggle("ok", !!ok);
  }

  // ---------------------------------------------------------------- the four corners
  const view = $("view"), quad = $("quad"), poly = $("poly");
  const handles = [...document.querySelectorAll(".handle")];

  function mediaSize() {
    if (mode === "live") return [$("video").videoWidth, $("video").videoHeight];
    return [$("photo").width, $("photo").height];
  }

  // where the picture sits inside the view (object-fit: contain)
  function box() {
    const [w, h] = mediaSize(), vw = view.clientWidth, vh = view.clientHeight;
    if (!w || !h) return null;
    const s = Math.min(vw / w, vh / h);
    return { x: (vw - w * s) / 2, y: (vh - h * s) / 2, w: w * s, h: h * s };
  }

  function drawCorners() {
    const b = box(), show = !!b && (mode === "live" ? !$("video").hidden : !$("photo").hidden);
    quad.hidden = !show; handles.forEach(h => { h.hidden = !show; });
    if (!show) return;
    Object.assign(quad.style, { left: b.x + "px", top: b.y + "px", width: b.w + "px", height: b.h + "px" });
    poly.setAttribute("points", calib.c.map(p => p.join(",")).join(" "));
    const tl = (4 - calib.rot) % 4, tr = (5 - calib.rot) % 4;
    handles.forEach((h, i) => {
      h.style.transform = `translate(${b.x + calib.c[i][0] * b.w}px, ${b.y + calib.c[i][1] * b.h}px)`;
      h.style.background = i === tl || i === tr ? "var(--accent)" : "";
      h.innerHTML = i === tl ? "<span>top left</span>" : i === tr ? "<span>top right</span>" : "";
    });
  }

  handles.forEach((h, i) => {
    h.addEventListener("pointerdown", e => {
      e.preventDefault(); h.setPointerCapture(e.pointerId); h.classList.add("drag");
      const move = ev => {
        const b = box(), r = view.getBoundingClientRect();
        if (!b) return;
        calib.c[i] = [Math.min(1, Math.max(0, (ev.clientX - r.left - b.x) / b.w)),
                      Math.min(1, Math.max(0, (ev.clientY - r.top - b.y) / b.h))];
        drawCorners();
      };
      const up = () => {
        h.classList.remove("drag"); h.removeEventListener("pointermove", move);
        h.removeEventListener("pointerup", up); h.removeEventListener("pointercancel", up);
        store.set("corners-" + mode, calib);
      };
      h.addEventListener("pointermove", move); h.addEventListener("pointerup", up); h.addEventListener("pointercancel", up);
    });
  });
  addEventListener("resize", drawCorners);

  // ---------------------------------------------------------------- squaring up
  // The perspective map from the unit square to the four corners (Heckbert's square-to-quad).
  function squareToQuad(q) {
    const [[x0, y0], [x1, y1], [x2, y2], [x3, y3]] = q;
    const dx1 = x1 - x2, dx2 = x3 - x2, dx3 = x0 - x1 + x2 - x3;
    const dy1 = y1 - y2, dy2 = y3 - y2, dy3 = y0 - y1 + y2 - y3;
    let g = 0, h = 0;
    if (Math.abs(dx3) > 1e-9 || Math.abs(dy3) > 1e-9) {
      const det = dx1 * dy2 - dx2 * dy1;
      g = (dx3 * dy2 - dx2 * dy3) / det; h = (dx1 * dy3 - dx3 * dy1) / det;
    }
    return { a: x1 - x0 + g * x1, b: x3 - x0 + h * x3, c: x0, d: y1 - y0 + g * y1, e: y3 - y0 + h * y3, f: y0, g, h };
  }

  function warp(src, corners, rot, n) {
    const sw = src.width, sh = src.height, s = src.data;
    const c = [0, 1, 2, 3].map(i => corners[(i + 4 - rot) % 4]).map(([x, y]) => [x * sw - .5, y * sh - .5]);
    const m = squareToQuad(c);
    const out = new ImageData(n, n), o = out.data;
    for (let j = 0; j < n; j++) {
      const v = TRIM + (j + .5) / n * (1 - 2 * TRIM);
      for (let i = 0; i < n; i++) {
        const u = TRIM + (i + .5) / n * (1 - 2 * TRIM), w = m.g * u + m.h * v + 1;
        let x = (m.a * u + m.b * v + m.c) / w, y = (m.d * u + m.e * v + m.f) / w;
        x = Math.min(sw - 1.001, Math.max(0, x)); y = Math.min(sh - 1.001, Math.max(0, y));
        const xi = x | 0, yi = y | 0, fx = x - xi, fy = y - yi;
        const p = (yi * sw + xi) * 4, q = p + sw * 4, k = (j * n + i) * 4;
        for (let ch = 0; ch < 3; ch++) {
          const top = s[p + ch] + (s[p + 4 + ch] - s[p + ch]) * fx;
          const bot = s[q + ch] + (s[q + 4 + ch] - s[q + ch]) * fx;
          o[k + ch] = top + (bot - top) * fy;
        }
        o[k + 3] = 255;
      }
    }
    return out;
  }

  // "Darken faint lines": stretch the tones so the paper stays the paper and pen lines get darker.
  // Gentle on purpose (coloured notes keep their colour).
  function boosted(img) {
    const d = img.data, hist = new Uint32Array(256);
    for (let k = 0; k < d.length; k += 4) hist[(d[k] * 77 + d[k + 1] * 150 + d[k + 2] * 29) >> 8]++;
    const total = d.length / 4, pct = p => { let a = 0; for (let i = 0; i < 256; i++) { a += hist[i]; if (a >= total * p) return i; } return 255; };
    const lo = Math.min(90, pct(.01)), hi = Math.max(lo + 40, pct(.97));
    const scale = Math.min(1.8, 255 / (hi - lo));
    const out = new ImageData(img.width, img.height), o = out.data;
    for (let k = 0; k < d.length; k += 4) {
      for (let ch = 0; ch < 3; ch++) { const v = (d[k + ch] - lo) * scale; o[k + ch] = v < 0 ? 0 : v > 255 ? 255 : v; }
      o[k + 3] = 255;
    }
    return out;
  }

  function render() {
    warped = warp(srcData, calib.c, calib.rot, OUT);
    paint();
  }
  function paint() {
    $("out").getContext("2d").putImageData($("boost").checked ? boosted(warped) : warped, 0, 0);
  }

  // ---------------------------------------------------------------- the steps
  function step(name) {          // camera | review | done
    const live = mode === "live";
    $("app").dataset.step = name;
    if (name !== "camera") scrollTo(0, 0);
    $("livePanel").hidden = !(name === "camera" && live);
    $("photoPanel").hidden = !(name === "camera" && !live);
    $("review").hidden = name !== "review";
    $("done").hidden = name !== "done";
    if (name !== "review") msg("");
    if (name === "review") setTimeout(() => $("name").focus({ preventScroll: true }), 30);
    if (name === "done") $("next").focus({ preventScroll: true });
    if (name === "camera" && live) $("shoot").focus({ preventScroll: true });
  }

  function review(pixels) {
    srcData = pixels;
    $("name").value = ""; $("keep").checked = false;
    render(); step("review");
  }

  function grabFrame() {
    const v = $("video"), w = v.videoWidth, h = v.videoHeight;
    if (!w) return null;
    const c = document.createElement("canvas"); c.width = w; c.height = h;
    const x = c.getContext("2d", { willReadFrequently: true }); x.drawImage(v, 0, 0);
    return x.getImageData(0, 0, w, h);
  }

  async function send() {
    if (busy) return;
    busy = true; $("send").disabled = true; msg("Sending…", true);
    try {
      const d = await call("/api/capture", {
        image: $("out").toDataURL("image/jpeg", .9), name: $("name").value.trim(),
        archive_ok: $("keep").checked, device: mode === "live" ? "station camera" : "phone",
      });
      lastNote = d; showCount(d);
      $("spot").textContent = $("spot2").textContent = d.spot;
      $("undo").hidden = false;
      srcData = warped = null;
      step("done");
    } catch (e) { msg(e.message); } finally { busy = false; $("send").disabled = false; }
  }

  function nextNote() {
    lastNote = null;
    if (mode === "photo") clearPhoto();
    step("camera");
  }

  // ---------------------------------------------------------------- live camera
  async function startLive(deviceId) {
    if (stream) stream.getTracks().forEach(t => t.stop());
    const v = $("video");
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: Object.assign(
        { width: { ideal: 1920 }, height: { ideal: 1080 } },
        deviceId ? { deviceId: { exact: deviceId } } : { facingMode: "environment" }) });
    } catch (e) {
      if (deviceId) return startLive(null);
      msg("The camera didn't start: " + (e.name === "NotAllowedError" ? "allow the camera for this page (the icon in the address bar)."
        : e.name === "NotFoundError" ? "no camera is plugged in." : e.message));
      return;
    }
    track = stream.getVideoTracks()[0];
    v.srcObject = stream; v.hidden = false; $("photo").hidden = true; $("empty").hidden = true;
    v.onloadedmetadata = () => { v.play(); drawCorners(); };
    const cams = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === "videoinput");
    const sel = $("camSel"), cur = track.getSettings().deviceId;
    sel.textContent = "";
    cams.forEach((d, i) => sel.append(new Option(d.label || `Camera ${i + 1}`, d.deviceId, false, d.deviceId === cur)));
    sel.parentElement.hidden = cams.length < 2;
    store.set("camera", cur);
    // locking the exposure and white balance, where the camera lets the browser do it
    const caps = (track.getCapabilities && track.getCapabilities()) || {};
    const can = ["exposureMode", "whiteBalanceMode"].some(k => (caps[k] || []).includes("manual"));
    $("lockRow").hidden = !can; $("lockNo").hidden = can; $("lockLight").checked = false;
  }

  async function setLock(on) {
    const caps = track.getCapabilities() || {}, s = track.getSettings(), adv = [];
    if ((caps.exposureMode || []).includes("manual"))
      adv.push(on ? Object.assign({ exposureMode: "manual" }, s.exposureTime ? { exposureTime: s.exposureTime } : {}) : { exposureMode: "continuous" });
    if ((caps.whiteBalanceMode || []).includes("manual"))
      adv.push(on ? Object.assign({ whiteBalanceMode: "manual" }, s.colorTemperature ? { colorTemperature: s.colorTemperature } : {}) : { whiteBalanceMode: "continuous" });
    try { await track.applyConstraints({ advanced: adv }); msg(on ? "Light and colour locked." : "", true); }
    catch (e) { msg("The camera didn't accept that: " + e.message); $("lockLight").checked = !on; }
  }

  // ---------------------------------------------------------------- photo (phones)
  function clearPhoto() {
    $("photo").hidden = true; $("empty").hidden = false; $("file").value = $("file2").value = "";
    $("usePhoto").hidden = true; $("file2").parentElement.hidden = true;
    drawCorners();
  }

  function loadPhoto(file) {
    if (!file) return;
    const img = new Image(), url = URL.createObjectURL(file);
    img.onload = () => {
      URL.revokeObjectURL(url);
      const s = Math.min(1, PHOTO_MAX / Math.max(img.naturalWidth, img.naturalHeight));
      const c = $("photo"); c.width = Math.round(img.naturalWidth * s); c.height = Math.round(img.naturalHeight * s);
      c.getContext("2d", { willReadFrequently: true }).drawImage(img, 0, 0, c.width, c.height);
      c.hidden = false; $("empty").hidden = true; $("usePhoto").hidden = false; $("file2").parentElement.hidden = false;
      msg(""); drawCorners(); $("usePhoto").focus({ preventScroll: true });
    };
    img.onerror = () => { URL.revokeObjectURL(url); msg("That photo couldn't be opened. Try again."); };
    img.src = url;
  }

  function setMode(m) {
    mode = m; store.set("mode", m);
    calib = store.get("corners-" + m, JSON.parse(JSON.stringify(DEFAULT)));
    if (m === "live") { $("empty").hidden = true; startLive(store.get("camera", null)); }
    else { if (stream) stream.getTracks().forEach(t => t.stop()); stream = null; $("video").hidden = true; clearPhoto(); }
    $("toLive").hidden = !canLive;
    step("camera");
  }

  // ---------------------------------------------------------------- wiring
  $("shoot").onclick = () => { const f = grabFrame(); if (f) review(f); else msg("The camera isn't ready yet."); };
  $("usePhoto").onclick = () => {
    const c = $("photo");
    review(c.getContext("2d", { willReadFrequently: true }).getImageData(0, 0, c.width, c.height));
  };
  $("file").onchange = e => loadPhoto(e.target.files[0]);
  $("file2").onchange = e => loadPhoto(e.target.files[0]);
  $("camSel").onchange = e => startLive(e.target.value);
  $("lockLight").onchange = e => setLock(e.target.checked);
  $("toPhoto").onclick = () => setMode("photo");
  $("toLive").onclick = () => setMode("live");
  $("turn").onclick = () => { calib.rot = (calib.rot + 1) % 4; store.set("corners-" + mode, calib); render(); drawCorners(); };
  $("boost").onchange = () => { store.set("boost", $("boost").checked); paint(); };
  $("boost").checked = store.get("boost", false);
  $("review").onsubmit = e => { e.preventDefault(); send(); };
  $("retake").onclick = () => { srcData = warped = null; step("camera"); };
  $("next").onclick = nextNote;
  $("undo").onclick = async () => {
    if (!lastNote) return;
    try {
      showCount(await call("/api/capture/undo", { id: lastNote.id }));
      msg(`Taken back: ${lastNote.spot} is free again.`, true);
      lastNote = null; $("undo").hidden = true;
      setTimeout(() => { if (!$("done").hidden) nextNote(); }, 1600);
    } catch (e) { msg(e.message); }
  };

  document.addEventListener("keydown", e => {
    const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName) && e.target.type !== "checkbox";
    if (!$("done").hidden && (e.key === " " || e.key === "Enter")) { e.preventDefault(); nextNote(); }
    else if (!$("review").hidden) {
      if (e.key === "Escape") { e.preventDefault(); $("retake").click(); }
      else if (e.key === "Enter" && !typing && e.target.tagName !== "BUTTON") { e.preventDefault(); send(); }
    } else if (!$("livePanel").hidden && e.key === " " && !typing) { e.preventDefault(); $("shoot").click(); }
    else if (!$("photoPanel").hidden && e.key === "Enter" && !$("usePhoto").hidden && !typing) { e.preventDefault(); $("usePhoto").click(); }
  });

  // ---------------------------------------------------------------- start
  (async () => {
    if (!KEY) return lock("This page needs the full capture link, with its key. It's in the admin page, under Post-it wall.");
    try { showCount(await call("/api/capture/status")); } catch (e) { if ($("locked").hidden) msg(e.message); return; }
    fetch("/api/public-config").then(r => r.json()).then(d => {
      const c = d.config || {};
      if (c.accent) GW.setAccent(c.accent);
      if (c.title) $("showTitle").textContent = c.title + " · post-it wall";
    }).catch(() => {});
    $("app").hidden = false;
    setMode(mode);
    if (!canLive && !coarse) msg("The live camera needs this page on https:// (see the README, \"Post-it wall\"). Photos work meanwhile.");
    setInterval(refresh, 15000);
  })();
})();
