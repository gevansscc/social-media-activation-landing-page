/* The post-it wall on the screens: a digital twin of the real wall, and the reveal of each new drawing.
 *
 * On the projector (?reel=projector, when Post-it wall → New drawings is "on the projector"): each new drawing
 * appears large and alone, then flies into its spot on the whole wall, which stays for a few seconds before the
 * projector goes back to what it was showing. Its sound (if any) is muted meanwhile. Moments come first.
 * On a screen of its own (?notes=1): the whole wall, all the time, with the same reveals.
 *
 * GWNotes({ stage, standalone, blocked, onShowing }) → { update(notes, cfg, fromCache), showing() } */
(function () {
  "use strict";
  const SOLO_MS = 5500;          // the drawing alone
  const FLY_MS = 1600;           // into its spot
  const FRESH_S = 180;           // a screen that starts up doesn't replay drawings older than this
  const hash = s => { let h = 0; for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0; return Math.abs(h); };
  const tilt = id => (hash(id) % 500) / 100 - 2.5;   // the way real notes never sit quite straight: -2.5° to 2.5°
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const rowName = r => { let s = "", x = r; for (;;) { s = String.fromCharCode(65 + x % 26) + s; x = Math.floor(x / 26) - 1; if (x < 0) return s; } };

  window.GWNotes = function (opts) {
    const { el } = GW;
    const stage = opts.stage, standalone = !!opts.standalone;
    const layer = el("div", "pw" + (standalone ? "" : " off"));
    layer.hidden = !standalone;
    const wall = el("div", "pw-wall"), grid = el("div", "pw-grid"), labels = el("div", "pw-labels");
    const head = el("div", "pw-head"), eyebrow = el("p", "pw-eyebrow"), count = el("p", "pw-count");
    const foot = el("p", "pw-foot", "Draw yours at the post-it station"), empty = el("p", "pw-empty", "The wall is waiting for its first drawing");
    head.append(eyebrow, count);
    wall.append(head, labels, grid, foot, empty);
    const solo = el("div", "pw-solo"), snote = el("div", "pw-snote"), simg = el("img"), stext = el("div", "pw-stext");
    simg.alt = "";
    snote.append(simg); solo.append(snote, stext);
    layer.append(wall, solo);
    stage.insertBefore(layer, document.getElementById("moment"));

    let data = null, cfg = null, geo = null, geoKey = "";
    const known = new Set(), shown = new Map();   // id → element on the wall
    let queue = [], holding = new Set(), busy = false, up = standalone, nowShowing = "", first = true, lastWall = Date.now(), muter = 0;

    function setShowing(s) { nowShowing = s; if (opts.onShowing) opts.onShowing(s); }

    // ---------------------------------------------------------------- layout
    function layout() {
      const W = stage.clientWidth, H = stage.clientHeight, port = H > W;
      const rows = data.rows, cols = data.cols;
      const pad = port ? { l: 70, r: 50, t: 190, b: 150 } : { l: 90, r: 70, t: 150, b: 110 };
      const aw = W - pad.l - pad.r, ah = H - pad.t - pad.b;
      const cell = Math.floor(Math.min(aw / cols, ah / rows));
      const gx = pad.l + Math.round((aw - cell * cols) / 2), gy = pad.t + Math.round((ah - cell * rows) / 2);
      return { W, H, port, rows, cols, cell, gx, gy, size: Math.round(cell * 0.88) };
    }

    function spotRect(n) {
      const g = geo, off = (g.cell - g.size) / 2;
      return { x: g.gx + n.col * g.cell + off, y: g.gy + n.row * g.cell + off, s: g.size };
    }

    function build() {
      geo = layout();
      geoKey = [geo.W, geo.H, geo.rows, geo.cols].join(",");
      grid.textContent = ""; labels.textContent = ""; shown.clear();
      const g = geo, frag = document.createDocumentFragment();
      for (let r = 0; r < g.rows; r++) for (let c = 0; c < g.cols; c++) {
        const s = el("div", "pw-spot"), p = spotRect({ row: r, col: c });
        Object.assign(s.style, { left: p.x + "px", top: p.y + "px", width: p.s + "px", height: p.s + "px" });
        frag.append(s);
      }
      grid.append(frag);
      if (g.cell >= 22) {           // the wall's own labels: letters down the side, numbers along the top
        const fs = Math.max(11, Math.min(22, Math.round(g.cell * 0.3)));
        for (let r = 0; r < g.rows; r++) {
          const l = el("span", "pw-lab", rowName(r));
          Object.assign(l.style, { left: g.gx - fs * 2.4 + "px", top: g.gy + r * g.cell + g.cell / 2 - fs / 2 + "px", fontSize: fs + "px", width: fs * 1.8 + "px" });
          labels.append(l);
        }
        for (let c = 0; c < g.cols; c++) {
          const l = el("span", "pw-lab", String(c + 1));
          Object.assign(l.style, { left: g.gx + c * g.cell + "px", top: g.gy - fs * 1.9 + "px", fontSize: fs + "px", width: g.cell + "px" });
          labels.append(l);
        }
      }
    }

    function noteEl(n) {
      const d = el("div", "pw-note"), img = el("img"), p = spotRect(n);
      img.alt = ""; img.decoding = "async";
      img.src = geo.size > 180 ? n.image : n.thumb;
      d.append(img);
      Object.assign(d.style, { left: p.x + "px", top: p.y + "px", width: p.s + "px", height: p.s + "px", transform: `rotate(${tilt(n.id)}deg)` });
      d.dataset.id = n.id;
      return d;
    }

    function place(n, pop) {
      holding.delete(n.id);
      if (shown.has(n.id)) return;
      const d = noteEl(n);
      if (pop) d.classList.add("pop");
      grid.append(d); shown.set(n.id, d);
    }

    function renderWall() {
      if (!data) return;
      if ([stage.clientWidth, stage.clientHeight, data.rows, data.cols].join(",") !== geoKey) build();
      const ids = new Set(data.items.map(n => n.id)), waiting = new Set([...queue.map(n => n.id), ...holding]);
      for (const [id, d] of shown) if (!ids.has(id)) { d.remove(); shown.delete(id); }
      data.items.forEach(n => { if (!waiting.has(n.id)) place(n, false); });
      eyebrow.textContent = (cfg && cfg.title ? cfg.title + " · " : "") + "Post-it wall";
      const k = data.items.length;
      count.textContent = k ? `${k} drawing${k === 1 ? "" : "s"}` : "";
      empty.hidden = k > 0;
    }

    // ---------------------------------------------------------------- showing and hiding (projector)
    function show() {
      if (up) return;
      up = true; layer.hidden = false; void layer.offsetWidth; layer.classList.remove("off");
      // the reel's (or the wall's) sound waits while the drawing is up
      const mute = () => stage.querySelectorAll("video").forEach(v => { if (!v.muted) { v.muted = true; v._pwMuted = true; } });
      mute(); clearInterval(muter); muter = setInterval(mute, 300);
    }
    async function hide() {
      if (!up || standalone) return;
      up = false; layer.classList.add("off"); setShowing("");
      clearInterval(muter);
      stage.querySelectorAll("video").forEach(v => { if (v._pwMuted) { v._pwMuted = false; v.muted = false; } });
      await wait(650);
      if (!up) layer.hidden = true;
    }

    // ---------------------------------------------------------------- the reveal
    function loadImg(src) {
      return new Promise(res => {
        const i = new Image(); let done = false;
        const fin = ok => { if (!done) { done = true; res(ok); } };
        i.onload = () => fin(true); i.onerror = () => fin(false); setTimeout(() => fin(false), 4000);
        i.src = src;
      });
    }

    function soloLayout(n) {
      const g = geo, S = Math.round(g.port ? g.W * 0.72 : g.H * 0.62);
      const x = g.port ? (g.W - S) / 2 : g.W * 0.36 - S / 2, y = g.port ? g.H * 0.4 - S / 2 : (g.H - S) / 2;
      Object.assign(snote.style, { left: x + "px", top: y + "px", width: S + "px", height: S + "px", transform: `rotate(${tilt(n.id) * 0.6}deg)` });
      Object.assign(stext.style, g.port ? { left: "80px", right: "80px", top: y + S + 70 + "px", textAlign: "center", transform: "" }
                                        : { left: x + S + 110 + "px", right: "80px", top: "50%", transform: "translateY(-50%)", textAlign: "left" });
      stext.textContent = "";
      stext.append(el("p", "pw-kicker", "New on the wall"));
      if (n.name) stext.append(el("p", "pw-name", n.name));
      const spot = el("p", "pw-spotname"); spot.append(el("span", null, "Spot "), el("b", null, n.spot));
      stext.append(spot);
      return { x, y, S };
    }

    async function reveal() {
      busy = true;
      const batch = queue.splice(0), main = batch[batch.length - 1];
      holding = new Set(batch.map(n => n.id));
      try {
        if (!(await loadImg(main.image))) await loadImg(main.thumb);
        if (opts.blocked()) { batch.forEach(n => place(n, false)); return; }
        renderWall();
        simg.src = main.image;
        const s = soloLayout(main);
        layer.classList.add("solo");
        snote.getAnimations().forEach(a => a.cancel());
        show();
        setShowing("note:" + main.id);
        snote.style.visibility = "visible";
        snote.animate([{ opacity: 0, transform: `translateY(80px) scale(.9) rotate(${tilt(main.id) * 2}deg)` },
                       { opacity: 1, transform: snote.style.transform }], { duration: 900, easing: "cubic-bezier(.2,.8,.2,1)" });
        await wait(SOLO_MS);
        if (opts.blocked()) { batch.forEach(n => place(n, false)); snote.style.visibility = "hidden"; await hide(); return; }
        // into its spot, as the whole wall comes up around it
        batch.slice(0, -1).forEach(n => place(n, true));     // a backlog: the others just appear, with a ring
        layer.classList.remove("solo");
        const t = spotRect(main), k = t.s / s.S;
        const dx = t.x + t.s / 2 - (s.x + s.S / 2), dy = t.y + t.s / 2 - (s.y + s.S / 2);
        await snote.animate([{ transform: snote.style.transform },
                             { transform: `translate(${dx}px, ${dy}px) scale(${k}) rotate(${tilt(main.id)}deg)` }],
          { duration: FLY_MS, easing: "cubic-bezier(.65,0,.25,1)", fill: "forwards" }).finished.catch(() => {});
        place(main, true);
        snote.style.visibility = "hidden";
        snote.getAnimations().forEach(a => a.cancel());
        await wait(data.hold * 1000);
        lastWall = Date.now();
        if (queue.length && !opts.blocked()) return;          // straight on to the next (finally starts it)
        if (standalone) setShowing("notes"); else await hide();
      } finally {
        busy = false;
        setTimeout(kick, 50);
      }
    }

    async function showWallFor(ms) {
      busy = true;
      try {
        renderWall(); layer.classList.remove("solo"); show(); setShowing("notes");
        await wait(ms); lastWall = Date.now();
        if (!queue.length) await hide();
      } finally { busy = false; setTimeout(kick, 50); }
    }

    function kick() {
      if (busy || !data || opts.blocked()) return;
      if (queue.length) { reveal(); return; }
      if (!standalone && data.every && Date.now() - lastWall > data.every * 60000) showWallFor(Math.max(10, data.hold) * 1000);
    }
    setInterval(kick, 1000);
    addEventListener("resize", () => requestAnimationFrame(() => { geoKey = ""; renderWall(); }));

    // ---------------------------------------------------------------- data from the wall's poll
    function update(notes, config, fromCache) {
      cfg = config;
      if (!notes) {                       // switched off, or the wall is hidden
        data = null; queue = []; holding.clear();
        if (!standalone) hide();
        return;
      }
      data = notes;
      const now = Date.now() / 1000 + ((GW.clockOffset || 0) / 1000);
      const ids = new Set(notes.items.map(n => n.id));
      queue = queue.filter(n => ids.has(n.id));
      notes.items.forEach(n => {
        if (known.has(n.id)) return;
        if (!fromCache) known.add(n.id);
        if (!first && !fromCache && now - n.ts < FRESH_S) queue.push(n);
      });
      if (!fromCache) first = false;
      if (up || standalone) renderWall();
      if (standalone && !busy && !nowShowing) setShowing("notes");
      kick();
    }

    return { update, showing: () => (up ? nowShowing : "") };
  };
})();
