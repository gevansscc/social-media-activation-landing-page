(() => {
  "use strict";
  const { el, setAccent, timeAgo, richText, SOURCE_LABEL } = GW;
  const $ = id => document.getElementById(id);
  const REFRESH_MS = 5000;
  const TABS = ["pending", "flagged", "approved", "pinned", "rejected", "all"];

  let tab = "pending", source = "", query = "";
  let posts = [], cards = new Map(), cursorId = null;
  const checked = new Set();
  const seenIds = new Set(); let firstLoad = true;
  let settings = null, stats = {};
  let refreshTimer = null, inflight = null;

  // ------------------------------------------------------------ API
  async function api(path, body) {
    const r = await fetch(path, body === undefined ? { cache: "no-store" } :
      { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || `Request failed (${r.status})`);
    return data;
  }

  // ------------------------------------------------------------ toast
  let toastTimer;
  function toast(msg, undo, isErr) {
    const t = $("toast");
    t.textContent = "";
    t.className = "toast show" + (isErr ? " err" : "");
    t.append(el("span", null, msg));
    if (undo) { const b = el("button", null, "Undo"); b.onclick = () => { undo(); t.classList.remove("show"); }; t.append(b); }
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove("show"), undo ? 6000 : 3000);
  }

  // ------------------------------------------------------------ stats + header
  function renderStats(s) {
    if (!s) return;
    stats = s;
    document.querySelectorAll("[data-count]").forEach(n => {
      const v = s[n.dataset.count] || 0;
      n.textContent = v;
      n.toggleAttribute("data-zero", !v);
    });
    document.title = (s.pending ? `(${s.pending}) ` : "") + "Moderation · GradWall";
    const n = s.videos_processing || 0, busy = $("videoBusy");
    busy.hidden = !n;
    renderMoment(s.takeover);
    busy.textContent = n ? `Getting ${n === 1 ? "an upload" : n + " uploads"} ready (video or voice message). ${n === 1 ? "It appears" : "They appear"} in Pending when done.` : "";
  }

  function renderWallState() {
    if (!settings) return;
    const b = $("pauseBtn"), p = settings.paused;
    b.classList.toggle("paused", p);
    b.querySelector("span").textContent = p ? "Wall is hidden: resume" : "Wall is live";
    b.title = p ? "The wall shows only the title card. Click to put posts back." : "Hide every post from the wall at once";
    $("brandTag").textContent = "";
    $("brandTag").append(el("span", "hash", "#"), settings.hashtag);
    setAccent(settings.accent);
  }

  // ------------------------------------------------------------ cards
  function sig(p) { return [p.status, p.pinned, p.flagged, p.flag_reason, p.media, p.archive_hide].join("|"); }

  // Afterglow: can this post go in the archive at all (guest said yes, or a social post)?
  function agEligible(p) { return p.source !== "submit" ? !!(settings && settings.afterglow_social) : p.archive_ok === 1; }
  function agLabel(p) {
    if (p.source === "submit" && p.archive_ok === 0) return el("span", "ag no", "show only");
    if (p.source === "submit" && p.archive_ok == null) return null;
    if (!agEligible(p)) return null;
    return p.archive_hide ? el("span", "ag off", "afterglow") : el("span", "ag", "✦ afterglow");
  }

  function buildCard(p) {
    const c = el("article", "card");
    c.dataset.id = p.id;
    c.dataset.status = p.status;
    c._sig = sig(p);

    const sel = el("label", "sel"); const cb = el("input"); cb.type = "checkbox"; cb.checked = checked.has(p.id);
    cb.setAttribute("aria-label", "Select post");
    cb.onchange = () => { cb.checked ? checked.add(p.id) : checked.delete(p.id); c.classList.toggle("checked", cb.checked); renderBulk(); };
    sel.append(cb);
    c.append(sel);

    const m = el("div", "m");
    if (p.media && p.media_type === "audio") {
      m.classList.add("is-voice");
      if (p.poster) { const img = new Image(); img.loading = "lazy"; img.src = p.poster; img.alt = "Voice message waveform"; m.append(img); }
    } else if (p.media && p.media_type === "video") {
      const v = el("video"); Object.assign(v, { muted: true, loop: true, playsInline: true, preload: p.poster ? "none" : "metadata", src: p.media });
      if (p.poster) v.poster = p.poster;
      m.classList.add("is-video");
      c.onmouseenter = () => v.play().catch(() => {}); c.onmouseleave = () => v.pause();
      m.append(v);
    } else if (p.media) {
      const img = new Image(); img.loading = "lazy"; img.src = p.media; img.alt = p.text ? p.text.slice(0, 120) : "Post image";
      m.append(img);
    } else {
      m.classList.add("textonly");
      m.append(el("span", null, p.text.length > 220 ? p.text.slice(0, 217) + "\u2026" : p.text));
    }
    if (p.media_count > 1) m.append(el("span", "count", `1 of ${p.media_count} (wall shows the first)`));
    m.onclick = () => openLightbox(p.id);
    c.append(m);

    const b = el("div", "b");
    if (p.flagged || p.flag_reason) b.append(el("div", "flag", "⚑ " + (p.flag_reason || "Flagged")));
    const who = el("div", "who");
    who.append(el("b", null, p.author_name || (p.source === "instagram" ? "Instagram user" : "Guest")));
    if (p.author_handle) who.append(el("span", null, p.author_handle));
    b.append(who);
    if (p.text && p.media) b.append(richText(el("p", "t"), p.text));
    const meta = el("div", "meta");
    const booth = p.id.startsWith("submit:booth-");
    meta.append(el("span", null, booth ? "Recorded at the booth" : SOURCE_LABEL[p.source] || p.source), el("span", null, timeAgo(p.created_at)));
    if (tab === "all" || tab === "flagged") meta.append(el("span", "st st-" + p.status, p.status === "approved" ? "on wall" : p.status));
    const ag = agLabel(p);
    if (ag) { ag.title = p.archive_ok === 0 ? "The guest didn't want this kept after the show" : p.archive_hide ? "Left out of the afterglow" : "Goes in the afterglow"; meta.append(ag); }
    if (p.permalink) { const a = el("a", null, "original ↗"); a.href = p.permalink; a.target = "_blank"; a.rel = "noopener noreferrer"; meta.append(a); }
    b.append(meta);
    c.append(b);

    c.append(actions(p));
    c.addEventListener("mousedown", () => setCursor(p.id, false));
    return c;
  }

  function actions(p) {
    const acts = el("div", "acts");
    const btn = (cls, label, key, fn) => {
      const x = el("button", cls); x.type = "button";
      x.append(label); if (key) x.append(" ", el("kbd", null, key));
      x.onclick = e => { e.stopPropagation(); fn(); };
      acts.append(x); return x;
    };
    if (p.status !== "approved") btn("ok", "Approve", "A", () => moderate(p.id, "approved"));
    if (p.status !== "rejected") btn("no", "Reject", "R", () => moderate(p.id, "rejected"));
    if (p.status === "approved") btn("pin" + (p.pinned ? " on" : ""), p.pinned ? "Pinned" : "Pin", "P", () => togglePin(p.id));
    if (p.status !== "pending") btn("ghost", "To pending", "U", () => moderate(p.id, "pending"));
    if (p.status === "approved") btn("small wide", "Show on all screens", null, () => openMoment(p));
    if (p.status === "approved" && agEligible(p))
      btn("small wide", p.archive_hide ? "Put back in afterglow" : "Leave out of afterglow", null, () => toggleAfterglow(p.id));
    if (p.author_handle && p.source !== "submit") btn("small wide", "Block this author", null, () => blockAuthor(p));
    return acts;
  }

  function render() {
    const grid = $("grid");
    const ids = new Set(posts.map(p => p.id));
    for (const [id, node] of cards) if (!ids.has(id)) { node.remove(); cards.delete(id); }
    let prev = null;
    for (const p of posts) {
      let node = cards.get(p.id);
      if (!node || node._sig !== sig(p)) {
        const fresh = buildCard(p);
        if (node) node.replaceWith(fresh);
        node = fresh;
        cards.set(p.id, node);
      }
      node.classList.toggle("is-new", !firstLoad && !seenIds.has(p.id) && p.status === "pending" || node.classList.contains("is-new"));
      node.classList.toggle("checked", checked.has(p.id));
      node.classList.toggle("cursor", p.id === cursorId);
      const want = prev ? prev.nextSibling : grid.firstChild;
      if (want !== node) grid.insertBefore(node, want);
      prev = node;
    }
    posts.forEach(p => seenIds.add(p.id));
    firstLoad = false;
    if (!posts.find(p => p.id === cursorId)) cursorId = posts[0] ? posts[0].id : null;
    if (cursorId) cards.get(cursorId).classList.add("cursor");

    const empty = $("empty");
    empty.hidden = posts.length > 0;
    empty.textContent = "";
    if (!posts.length) {
      const msg = {
        pending: ["All clear", "Nothing is waiting for review. New posts appear here on their own."],
        flagged: ["Nothing flagged", "Posts with flag words or warnings from the network show up here."],
        approved: ["Wall is empty", "Approve posts in Pending to put them on the wall."],
        pinned: ["No pins", "Pin a post on the wall to show it more often."],
        rejected: ["Nothing rejected", ""],
        all: ["No posts yet", "Check Settings to make sure at least one source is on."],
      }[tab];
      empty.append(el("b", null, query || source ? "No matches" : msg[0]), query || source ? "Try a different search or source." : msg[1]);
    }
    renderBulk();
  }

  function renderBulk() {
    for (const id of [...checked]) if (!cards.has(id)) checked.delete(id);
    $("bulk").hidden = checked.size === 0;
    $("selCount").textContent = checked.size ? `${checked.size} selected` : "Select all";
    $("checkAll").checked = checked.size > 0 && checked.size === posts.length;
    $("checkAll").indeterminate = checked.size > 0 && checked.size < posts.length;
  }

  // ------------------------------------------------------------ load
  async function load(soon) {
    clearTimeout(refreshTimer);
    const q = new URLSearchParams({ status: tab, q: query, source });
    const ticket = inflight = {};
    try {
      const data = await api("/api/admin/posts?" + q);
      if (ticket !== inflight) return;             // a newer request replaced this one
      posts = data.posts;
      renderStats(data.stats);
      renderScreens(data.screens || []);
      render();
    } catch (e) {
      toast(e.message, null, true);
    } finally {
      if (ticket === inflight) refreshTimer = setTimeout(load, soon || REFRESH_MS);
    }
  }

  // ------------------------------------------------------------ actions
  const leavesTab = (p, status) =>
    (tab === "pending" || tab === "flagged") ? status !== "pending" :
    tab === "approved" || tab === "pinned" ? status !== "approved" :
    tab === "rejected" ? status !== "rejected" : false;

  async function moderate(id, status, quiet) {
    const p = posts.find(x => x.id === id);
    if (!p || p.status === status) return;
    const before = p.status;
    const node = cards.get(id);
    if (leavesTab(p, status)) {
      // move the cursor on before the card disappears
      const i = posts.indexOf(p);
      const next = posts[i + 1] || posts[i - 1];
      if (cursorId === id) cursorId = next ? next.id : null;
      node && node.classList.add("leaving");
    }
    try {
      const data = await api("/api/admin/posts/" + encodeURIComponent(id), { status });
      renderStats(data.stats);
      if (leavesTab(p, status)) {
        posts = posts.filter(x => x.id !== id);
        checked.delete(id);
        setTimeout(render, 180);
      } else {
        Object.assign(p, data.post);
        render();
      }
      if (!quiet) {
        const label = { approved: "On the wall", rejected: "Rejected", pending: "Back in pending" }[status];
        toast(label, () => moderate(id, before, true).then(() => load()));
      }
    } catch (e) {
      node && node.classList.remove("leaving");
      toast(e.message, null, true);
    }
  }

  async function togglePin(id) {
    const p = posts.find(x => x.id === id);
    if (!p || p.status !== "approved") return toast("Only posts on the wall can be pinned");
    try {
      const data = await api("/api/admin/posts/" + encodeURIComponent(id), { pinned: !p.pinned });
      Object.assign(p, data.post);
      renderStats(data.stats);
      if (tab === "pinned" && !p.pinned) posts = posts.filter(x => x.id !== id);
      render();
      toast(p.pinned ? "Pinned: it will come round more often" : "Unpinned");
    } catch (e) { toast(e.message, null, true); }
  }

  async function toggleAfterglow(id) {
    const p = posts.find(x => x.id === id);
    if (!p) return;
    try {
      const data = await api("/api/admin/posts/" + encodeURIComponent(id), { archive_hide: !p.archive_hide });
      Object.assign(p, data.post);
      render();
      toast(p.archive_hide ? "Left out of the afterglow" : "Back in the afterglow");
    } catch (e) { toast(e.message, null, true); }
  }

  async function blockAuthor(p) {
    if (!confirm(`Block ${p.author_handle} on ${SOURCE_LABEL[p.source]}?\n\nAll their posts are rejected now, and future ones go straight to Rejected.`)) return;
    try {
      const data = await api("/api/admin/block", { source: p.source, handle: p.author_handle });
      renderStats(data.stats);
      toast(`Blocked ${p.author_handle}`);
      load();
      if (!$("drawer").hidden) loadSettings();
    } catch (e) { toast(e.message, null, true); }
  }

  async function bulk(status) {
    const ids = [...checked];
    if (!ids.length) return;
    if (status === "approved" && ids.length > 1 && !confirm(`Put ${ids.length} posts on the wall?`)) return;
    try {
      const data = await api("/api/admin/bulk", { ids, status });
      renderStats(data.stats);
      checked.clear();
      toast(`${ids.length} ${ids.length === 1 ? "post" : "posts"} updated`);
      load();
    } catch (e) { toast(e.message, null, true); }
  }

  // ------------------------------------------------------------ lightbox
  function openLightbox(id) {
    const p = posts.find(x => x.id === id);
    if (!p) return;
    setCursor(id, false);
    const media = $("lbMedia"), body = $("lbBody");
    media.textContent = ""; body.textContent = "";
    media.className = "lb-media" + (p.media ? "" : " textonly");
    if (p.media && p.media_type === "audio") {
      media.classList.add("voice");
      if (p.poster) { const img = new Image(); img.src = p.poster; img.alt = ""; media.append(img); }
      const a = el("audio"); Object.assign(a, { src: p.media, controls: true, autoplay: true });
      media.append(a);
    } else if (p.media && p.media_type === "video") {
      // Opened by a click or key press, so the browser allows sound: moderators hear what the wall would play.
      const v = el("video"); Object.assign(v, { src: p.media, controls: true, autoplay: true, muted: false, loop: true, playsInline: true });
      if (p.poster) v.poster = p.poster;
      media.append(v);
    } else if (p.media) {
      const img = new Image(); img.src = p.media; img.alt = ""; media.append(img);
    } else media.append(el("span", null, p.text));
    if (p.flag_reason) body.append(el("div", "flag", "⚑ " + p.flag_reason));
    const who = el("div", "who"); who.append(el("b", null, p.author_name || "Guest")); if (p.author_handle) who.append(el("span", null, p.author_handle));
    body.append(who);
    if (p.text) body.append(richText(el("p", "t"), p.text));
    const meta = el("div", "meta");
    meta.append(el("span", null, SOURCE_LABEL[p.source]), el("span", null, new Date(p.created_at).toLocaleString()), el("span", "st st-" + p.status, p.status));
    if (p.permalink) { const a = el("a", null, "original ↗"); a.href = p.permalink; a.target = "_blank"; a.rel = "noopener noreferrer"; meta.append(a); }
    body.append(meta);
    const acts = actions(p);
    acts.querySelectorAll("button").forEach(b => b.addEventListener("click", () => $("lightbox").close()));
    body.append(acts);
    $("lightbox").showModal();
  }

  // ------------------------------------------------------------ cursor + keys
  function setCursor(id, scroll = true) {
    if (cursorId && cards.get(cursorId)) cards.get(cursorId).classList.remove("cursor");
    cursorId = id;
    const n = cards.get(id);
    if (n) { n.classList.add("cursor"); if (scroll) n.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
  }
  function moveCursor(d) {
    if (!posts.length) return;
    // move by grid rows for up/down feel when using arrows across columns is confusing: keep it linear
    const i = Math.max(0, posts.findIndex(p => p.id === cursorId));
    const n = Math.min(posts.length - 1, Math.max(0, i + d));
    setCursor(posts[n].id);
  }

  document.addEventListener("keydown", e => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.target.closest("input, textarea, select") || !$("drawer").hidden) {
      if (e.key === "Escape" && !$("drawer").hidden) closeDrawer();
      return;
    }
    const dlg = document.querySelector("dialog[open]");
    if (dlg) {
      if (e.key === " ") { e.preventDefault(); dlg.close(); return; }
      if (dlg.id === "lightbox" && ["a", "r", "u", "p"].includes(e.key.toLowerCase())) dlg.close(); else return;
    }
    const k = e.key.toLowerCase();
    const id = cursorId;
    const map = {
      j: () => moveCursor(1), arrowdown: () => moveCursor(1), arrowright: () => moveCursor(1),
      k: () => moveCursor(-1), arrowup: () => moveCursor(-1), arrowleft: () => moveCursor(-1),
      a: () => id && moderate(id, "approved"), r: () => id && moderate(id, "rejected"), u: () => id && moderate(id, "pending"),
      p: () => id && togglePin(id), " ": () => id && openLightbox(id), enter: () => id && openLightbox(id),
      o: () => { const p = posts.find(x => x.id === id); if (p && p.permalink) open(p.permalink, "_blank", "noopener"); },
      x: () => { const n = cards.get(id); if (n) n.querySelector(".sel input").click(); },
      "?": () => $("keys").showModal(),
    };
    if (/^[1-6]$/.test(k)) { switchTab(TABS[+k - 1]); e.preventDefault(); return; }
    if (map[k]) { e.preventDefault(); map[k](); }
  });

  // ------------------------------------------------------------ tabs + filters
  function switchTab(t) {
    tab = t;
    document.querySelectorAll("#tabs button").forEach(b => b.classList.toggle("on", b.dataset.status === t));
    checked.clear(); cards.forEach(n => n.remove()); cards.clear(); posts = []; cursorId = null;
    load();
  }
  $("tabs").addEventListener("click", e => { const b = e.target.closest("button"); if (b) switchTab(b.dataset.status); });
  $("sourceFilter").onchange = e => { source = e.target.value; load(); };
  let searchT;
  $("search").oninput = e => { clearTimeout(searchT); searchT = setTimeout(() => { query = e.target.value.trim(); load(); }, 250); };
  $("checkAll").onchange = e => {
    if (e.target.checked) posts.forEach(p => checked.add(p.id)); else checked.clear();
    cards.forEach((n, id) => { n.classList.toggle("checked", checked.has(id)); n.querySelector(".sel input").checked = checked.has(id); });
    renderBulk();
  };
  $("bulk").addEventListener("click", e => { const b = e.target.closest("[data-bulk]"); if (b) bulk(b.dataset.bulk); });
  document.querySelectorAll("dialog [data-close]").forEach(b => b.onclick = () => b.closest("dialog").close());
  document.querySelectorAll("dialog").forEach(d => d.addEventListener("click", e => { if (e.target === d) d.close(); }));
  $("lightbox").addEventListener("close", () => $("lbMedia").querySelectorAll("video, audio").forEach(v => v.pause()));
  $("keysBtn").onclick = () => $("keys").showModal();

  $("fetchBtn").onclick = async () => {
    try { await api("/api/admin/fetch", {}); toast("Checking the networks now…"); setTimeout(() => { load(); loadSettings(true); }, 6000); }
    catch (e) { toast(e.message, null, true); }
  };

  $("pauseBtn").onclick = async () => {
    const hide = !settings.paused;
    try {
      const data = await api("/api/admin/settings", { paused: hide });
      settings = data.settings; renderWallState();
      toast(hide ? "Wall hidden. It shows only the title card." : "Wall is live again");
    } catch (e) { toast(e.message, null, true); }
  };

  // ------------------------------------------------------------ screens
  function renderScreens(list) {
    const btn = $("screensBtn");
    const on = list.filter(x => x.online).length, off = list.length - on;
    btn.classList.toggle("ok", list.length > 0 && !off);
    btn.classList.toggle("bad", off > 0);
    btn.querySelector("span").textContent = !list.length ? "No screens yet" :
      off ? `${off} screen${off > 1 ? "s" : ""} offline` : `${on} screen${on > 1 ? "s" : ""} live`;
    const body = $("screensBody");
    body.textContent = "";
    if (!list.length) {
      const tr = el("tr"); const td = el("td", "mono", "No wall has checked in yet. Open /display/ on a screen.");
      td.colSpan = 5; tr.append(td); body.append(tr); return;
    }
    for (const sc of list) {
      const tr = el("tr");
      const ago = sc.seconds_ago < 60 ? `${sc.seconds_ago}s ago` : timeAgo(new Date(Date.now() - sc.seconds_ago * 1000).toISOString());
      tr.append(
        el("td", null, sc.name),
        el("td", null), el("td", null, sc.online ? (sc.showing || "") : "-"),
        el("td", "mono", [sc.layout, sc.size].filter(Boolean).join(" · ")), el("td", "mono", sc.ip));
      tr.children[1].append(el("span", "dot" + (sc.online ? "" : " off"), sc.online ? "Live" : `Offline, last seen ${ago}`));
      body.append(tr);
    }
  }
  $("screensBtn").onclick = () => $("screens").showModal();
  $("forgetScreens").onclick = async () => { await api("/api/admin/screens/forget", {}); renderScreens([]); };

  // ------------------------------------------------------------ settings
  const form = $("settingsForm");
  const getPath = (obj, path) => path.split(".").reduce((o, k) => o && o[k], obj);

  function fillForm() {
    for (const inp of form.elements) {
      if (!inp.name) continue;
      const v = getPath(settings, inp.name);
      if (inp.type === "checkbox") inp.checked = !!v;
      else if (inp.dataset.secret) {
        inp.value = "";
        inp.placeholder = getPath(settings, inp.name + "_set") ? "Saved. Leave blank to keep it." : "Not set";
      } else inp.value = v == null ? "" : v;
    }
    $("accentPick").value = settings.accent;
  }

  function renderSourceStatus(st) {
    const problems = [];
    document.querySelectorAll("[data-status-for]").forEach(n => {
      const name = n.dataset.statusFor, s = st[name];
      const on = getPath(settings, `sources.${name}.enabled`);
      n.className = "status" + (s ? (s.ok ? " ok" : " err") : "");
      n.textContent = !on ? "" : s ? `${s.ok ? "✓" : "✕"} ${s.message} · checked ${timeAgo(s.last_run)}` : "Waiting for first check…";
      if (on && s && !s.ok) problems.push(`${name[0].toUpperCase() + name.slice(1)}: ${s.message}`);
    });
    const banner = $("sourceBanner");
    banner.hidden = !problems.length;
    banner.textContent = problems.length ? "Source problem. " + problems.join(" · ") + " (see Settings)" : "";
  }

  function renderBlocked(list) {
    const ul = $("blockedList");
    ul.textContent = "";
    if (!list.length) { ul.append(el("li", null, "No one is blocked.")); return; }
    for (const b of list) {
      const li = el("li");
      li.append(el("span", null, `${b.handle} · ${SOURCE_LABEL[b.source] || b.source}`));
      const btn = el("button", null, "Unblock"); btn.type = "button";
      btn.onclick = async () => { await api("/api/admin/unblock", { source: b.source, handle: b.handle }); loadSettings(true); toast(`Unblocked ${b.handle}`); };
      li.append(btn); ul.append(li);
    }
  }

  async function loadSettings(statusOnly) {
    try {
      const data = await api("/api/admin/settings");
      settings = data.settings;
      renderWallState();
      renderStats(data.stats);
      if (!statusOnly || $("drawer").hidden) fillForm();
      renderSourceStatus(data.source_status || {});
      renderBlocked(data.blocked_authors || []);
      $("videoToolsNote").hidden = data.video_tools !== false;
    } catch (e) { toast(e.message, null, true); }
  }

  function openDrawer() { loadSettings(); loadAfterglow(); loadLogo(); $("drawer").hidden = false; form.querySelector("input").focus(); }
  function closeDrawer() { $("drawer").hidden = true; $("settingsBtn").focus(); }
  $("settingsBtn").onclick = () => $("drawer").hidden ? openDrawer() : closeDrawer();
  $("closeDrawer").onclick = closeDrawer;
  $("accentPick").oninput = e => { form.elements.accent.value = e.target.value; setAccent(e.target.value); };
  form.elements.accent.addEventListener("input", e => { if (/^#[0-9a-f]{6}$/i.test(e.target.value)) $("accentPick").value = e.target.value; });

  form.onsubmit = async e => {
    e.preventDefault();
    if (!form.reportValidity()) return;
    const out = { sources: {} };
    for (const inp of form.elements) {
      if (!inp.name) continue;
      const v = inp.type === "checkbox" ? inp.checked : inp.type === "number" ? Number(inp.value) : inp.value;
      const parts = inp.name.split(".");
      if (parts[0] === "sources") { (out.sources[parts[1]] ||= {})[parts[2]] = v; }
      else out[inp.name] = v;
    }
    try {
      const data = await api("/api/admin/settings", out);
      settings = data.settings;
      fillForm(); renderWallState(); renderSourceStatus(data.source_status || {});
      $("saveMsg").textContent = "Saved " + new Date().toLocaleTimeString();
      toast("Settings saved. The wall updates within a few seconds.");
      setTimeout(() => loadSettings(true), 5000);
    } catch (err) { toast(err.message, null, true); $("saveMsg").textContent = err.message; }
  };

  // ------------------------------------------------------------ moments
  const mform = $("momentForm");
  let momentPost = null;
  function renderMoment(t) {
    const b = $("momentBanner");
    b.hidden = !t;
    if (!t) return;
    const when = t.starts_in > 0 ? `starting in ${t.starts_in} s` :
      t.ends_in == null ? "until you end it" : t.ends_in > 90 ? `${Math.round(t.ends_in / 60)} min left` : `${Math.max(0, t.ends_in)} s left`;
    $("momentText").textContent = `On every screen: ${t.label} (${when})`;
  }
  function syncMomentForm() {
    const kind = mform.elements.kind.value;
    $("msgFields").hidden = kind !== "message";
    mform.elements.title.required = kind === "message";
    mform.elements.minutes.disabled = kind === "milestone";
  }
  function openMoment(post) {
    momentPost = post || null;
    $("kindPostRow").hidden = !post;
    if (post) {
      $("kindPostText").textContent = (post.author_name || post.author_handle || "Guest") + (post.text ? ": " + post.text.slice(0, 80) : "");
      mform.elements.kind.value = "post";
    } else if (mform.elements.kind.value === "post") mform.elements.kind.value = "message";
    const url = settings && settings.afterglow_url;
    $("kindAgHint").textContent = url ? `a big QR code to ${url}` : "add the afterglow web address in Settings › Afterglow first";
    syncMomentForm();
    $("momentDlg").showModal();
  }
  mform.addEventListener("change", syncMomentForm);
  $("momentBtn").onclick = () => openMoment(null);
  mform.onsubmit = async e => {
    e.preventDefault();
    const f = mform.elements, kind = f.kind.value;
    const body = { kind, minutes: Number(f.minutes.value) };
    if (kind === "message") Object.assign(body, { title: f.title.value, text: f.text.value });
    if (kind === "post" && momentPost) body.post_id = momentPost.id;
    try {
      const data = await api("/api/admin/takeover", body);
      renderStats(data.stats);
      $("momentDlg").close();
      toast("On every screen in about 7 seconds");
    } catch (err) { toast(err.message, null, true); }
  };
  $("momentEnd").onclick = async () => {
    try { const data = await api("/api/admin/takeover/end", {}); renderStats(data.stats); toast("Ending on every screen in a few seconds"); }
    catch (err) { toast(err.message, null, true); }
  };

  // ------------------------------------------------------------ afterglow
  let agTimer = 0;
  function renderAfterglow(st) {
    const s = st.summary, msg = $("agStatus");
    $("agBuild").disabled = st.state === "building";
    $("agBuild").textContent = st.state === "building" ? "Building…" : s ? "Build it again" : "Build the afterglow";
    $("agPreview").hidden = $("agDownload").hidden = !st.ready || st.state === "building";
    msg.className = "status" + (st.state === "error" ? " err" : st.state === "done" ? " ok" : "");
    if (st.state === "building") msg.textContent = st.message + "…";
    else if (st.state === "error") msg.textContent = st.message;
    else if (s) {
      const c = s.counts, mb = (s.zip_bytes / 1048576).toFixed(s.zip_bytes > 1048576 * 10 ? 0 : 1);
      const n = (k, one, many) => `${c[k]} ${c[k] === 1 ? one : many}`;
      msg.textContent = `Last built ${new Date(s.built_at).toLocaleString()}: ${s.posts} posts (${n("photo", "photo", "photos")}, ` +
        `${n("video", "video", "videos")}, ${n("voice", "voice message", "voice messages")}, ${n("words", "note", "notes")}), ${mb} MB. ` +
        `${st.would_include} of ${st.approved} posts on the wall would go in now.`;
    } else msg.textContent = `Not built yet. ${st.would_include} of ${st.approved} posts on the wall would go in.`;
    clearTimeout(agTimer);
    if (st.state === "building") agTimer = setTimeout(loadAfterglow, 1500);
  }
  async function loadAfterglow() {
    try { renderAfterglow(await api("/api/admin/afterglow")); } catch (e) { $("agStatus").textContent = e.message; }
  }
  // ------------------------------------------------------------ show logo (afterglow header)
  function renderLogo(logo, msg, isErr) {
    const img = $("logoImg");
    img.hidden = !logo; $("logoNone").hidden = !!logo; $("logoRemove").hidden = !logo;
    if (logo) img.src = "/api/admin/branding/logo.png?v=" + encodeURIComponent(logo.v);
    else img.removeAttribute("src");
    const st = $("logoStatus");
    st.className = "status" + (isErr ? " err" : msg ? " ok" : "");
    st.textContent = msg || (logo ? `${logo.w} × ${logo.h} px` + (logo.h < 200 ? " · small: it may look soft on big screens" : "") : "");
  }
  async function loadLogo() {
    try { renderLogo((await api("/api/admin/branding")).logo); } catch (e) { renderLogo(null, e.message, true); }
  }
  $("logoFile").onchange = async e => {
    const f = e.target.files[0];
    e.target.value = "";
    if (!f) return;
    const say = (msg, isErr) => { $("logoStatus").className = "status" + (isErr ? " err" : ""); $("logoStatus").textContent = msg; };
    if (!/\.png$/i.test(f.name) && f.type !== "image/png") return say("Choose a PNG file (save the logo as PNG first).", true);
    if (f.size > 5 * 1048576) return say("That file is too large: keep the logo under 5 MB.", true);
    say("Uploading…");
    try {
      const png = await new Promise((ok, fail) => {
        const r = new FileReader();
        r.onload = () => ok(String(r.result).replace(/^data:[^,]*,/, ""));
        r.onerror = () => fail(new Error("Couldn't read that file"));
        r.readAsDataURL(f);
      });
      const { logo } = await api("/api/admin/branding/logo", { png });
      renderLogo(logo, "Saved. The screens show it within a few seconds; build the afterglow again to add it there.");
    } catch (err) { say(err.message, true); }
  };
  $("logoRemove").onclick = async () => {
    try { renderLogo((await api("/api/admin/branding/logo/remove", {})).logo, "Removed from the screens. Build the afterglow again to take it off there too."); }
    catch (err) { toast(err.message, null, true); }
  };

  $("agBuild").onclick = async () => {
    try { renderAfterglow(await api("/api/admin/afterglow", {})); } catch (e) { toast(e.message, null, true); loadAfterglow(); }
  };


  // ------------------------------------------------------------ the server Pi: clock, backup, shut down
  let host = null, clockOffset = 0, clockHidden = false, hostTimer = 0;
  const piNow = () => Date.now() + clockOffset;
  const fmtTime = ms => new Date(ms).toLocaleString(undefined,
    { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const size = n => n >= 1e9 ? (n / 1e9).toFixed(1) + " GB" : Math.max(1, Math.round(n / 1e6)) + " MB";
  function span(ms) {
    const s = Math.abs(ms) / 1000;
    return s < 90 ? Math.round(s) + " seconds" : s < 5400 ? Math.round(s / 60) + " minutes" :
      s < 172800 ? Math.round(s / 3600) + " hours" : Math.round(s / 86400) + " days";
  }
  const clockWrong = () => !!host && Math.abs(clockOffset) > host.clock_tolerance_ms;

  async function loadHost() {
    clearTimeout(hostTimer);
    try {
      const t0 = Date.now(), h = await api("/api/admin/host"), t1 = Date.now();
      host = h;
      clockOffset = h.server_time_ms - (t0 + t1) / 2;   // + : the Pi is ahead of this laptop
      GW.clockOffset = clockOffset;                     // "5 min ago" on the cards follows the Pi too
      renderHost();
    } catch (e) { /* the page's other requests already report a lost connection */ }
    hostTimer = setTimeout(loadHost, $("piDlg").open ? 4000 : 30000);
  }

  function renderHost() {
    const h = host, b = h.backup, wrong = clockWrong();
    const ago = iso => { const s = (piNow() - Date.parse(iso)) / 1000; return s < 60 ? "just now" : span(s * 1000) + " ago"; };

    // the button in the top bar
    let cls = "", label = "Server Pi";
    if (wrong) { cls = "pi-bad"; label = "Pi clock is wrong"; }
    else if (h.helper && !b) { cls = "pi-warn"; label = "Not backed up yet"; }
    else if (h.helper && !b.ok) { cls = "pi-warn"; label = b.stick ? "Backup failed" : "No backup stick"; }
    else if (h.helper) { cls = "pi-ok"; label = "Backed up " + ago(b.at); }
    const btn = $("piBtn");
    btn.className = "ghost pi-btn " + cls;
    btn.querySelector("span").textContent = label;

    // the clock warning across the page
    $("clockBanner").hidden = !wrong || clockHidden;
    if (wrong) {
      const which = clockOffset < 0 ? "behind" : "ahead of";
      $("clockText").textContent = `The Pi's clock says ${fmtTime(piNow())}, ${span(clockOffset)} ${which} this laptop (${fmtTime(Date.now())}). ` +
        "New posts get the Pi's time, and the afterglow is in that order. If this laptop is right, fix the Pi" +
        (h.helper ? "." : ": on the server Pi run  sudo date -s '" + new Date().toISOString().slice(0, 19) + "Z'");
      $("clockFix").hidden = !h.helper;
    }

    // the dialog
    $("piNoHelper").hidden = h.helper;
    renderClocks();
    $("clockFix2").disabled = !h.helper || Math.abs(clockOffset) < 2000;
    const st = $("backupState");
    if (!h.helper) { st.className = "status"; st.textContent = "Backups need the host helper (above)."; }
    else if (!b) { st.className = "status warn"; st.textContent = "No backup yet. The first one runs a minute after the Pi starts."; }
    else {
      st.className = "status " + (b.ok ? "ok" : "warn");
      st.textContent = (b.ok ? `Last backup ${ago(b.at)}` + (b.stick ? ` to ${b.stick}` : "") + ": " : `${ago(b.at)}: `) + b.message +
        (b.ok && b.free != null ? ` ${size(b.free)} free on the stick.` : "");
    }
    $("backupNow").disabled = !h.helper || backupWaiting;
    $("offBtn").disabled = !h.helper;
    const shared = h.helper && !h.can_shutdown;          // a machine that also runs other things
    $("offShared").hidden = !shared;
    $("offAsk").hidden = shared || !$("offConfirm").hidden;
    $("stickHint").textContent = h.backup_label
      ? `Plug a USB stick named ${h.backup_label} (exFAT, 32 GB or more) into the server. This server backs up to no other drive.`
      : "Plug a USB stick (exFAT, 32 GB or more; name it GRADWALL if you like) into the server Pi.";
  }
  function renderClocks() {
    if (!host) return;
    $("piTime").textContent = fmtTime(piNow());
    $("laptopTime").textContent = fmtTime(Date.now());
    const off = Math.abs(clockOffset);
    $("clockState").textContent = off < 2000 ? "The Pi and this laptop agree." :
      off <= host.clock_tolerance_ms ? `${span(clockOffset)} apart: close enough.` :
      `${span(clockOffset)} apart. Check which one is right (a phone shows the real time) before setting the Pi's clock.`;
  }
  setInterval(() => { if ($("piDlg").open) renderClocks(); }, 1000);

  async function fixClock(btn) {
    btn.disabled = true;
    try {
      const r = await api("/api/admin/host/clock", { now: Date.now() });
      const res = r.result || {};
      toast(res.message || "Done", null, res.ok === false);
    } catch (e) { toast(e.message, null, true); }
    btn.disabled = false;
    await loadHost();
  }
  $("clockFix").onclick = () => fixClock($("clockFix"));
  $("clockFix2").onclick = () => fixClock($("clockFix2"));
  $("clockHide").onclick = () => { clockHidden = true; $("clockBanner").hidden = true; };

  let backupWaiting = false;
  async function waitForBackup(id, tries) {
    for (let i = 0; i < tries; i++) {
      await new Promise(r => setTimeout(r, 2000));
      try { host = await api("/api/admin/host"); } catch (e) { continue; }
      if (host.backup && host.backup.id === id) return host.backup;
    }
    return null;
  }
  $("backupNow").onclick = async () => {
    backupWaiting = true; $("backupNow").disabled = true;
    $("backupState").className = "status"; $("backupState").textContent = "Backing up…";
    try {
      const r = await api("/api/admin/host/backup", {});
      const done = await waitForBackup(r.requested, 300);
      toast(done ? done.message : "Still backing up. The first backup of a big show can take a while.", null, done && !done.ok);
    } catch (e) { toast(e.message, null, true); }
    backupWaiting = false;
    loadHost();
  };

  $("offBtn").onclick = () => { $("offAsk").hidden = true; $("offConfirm").hidden = false; $("offNo").focus(); };
  $("offNo").onclick = () => { $("offAsk").hidden = false; $("offConfirm").hidden = true; };
  $("offYes").onclick = async () => {
    const msg = $("offState");
    $("offConfirm").hidden = true;
    try {
      const r = await api("/api/admin/host/shutdown", { confirm: "shut down" });
      clearTimeout(hostTimer);
      msg.className = "status warn"; msg.textContent = "Backing up to the stick one last time, then shutting down…";
      for (let i = 0; i < 600; i++) {            // up to 20 minutes for a big last backup
        await new Promise(res => setTimeout(res, 2000));
        let h;
        try { h = await api("/api/admin/host"); } catch (e) { break; }   // the Pi has stopped answering: it's going down
        if (h.backup && h.backup.id === r.requested) msg.textContent = (h.backup.ok ? "Backed up. " : h.backup.message + " ") + "Shutting down…";
      }
      msg.className = "status ok";
      msg.textContent = "The Pi is shutting down. When its green light has stopped flashing (about 20 seconds), it's safe to unplug.";
    } catch (e) {
      msg.className = "status err"; msg.textContent = e.message; $("offAsk").hidden = false;
    }
  };
  $("piBtn").onclick = () => {
    $("offAsk").hidden = false; $("offConfirm").hidden = true;
    if (host) renderHost();
    $("piDlg").showModal();
    loadHost();
  };

  // ------------------------------------------------------------ boot
  loadSettings();
  load();
  loadHost();
  setInterval(() => loadSettings(true), 30000);
})();
