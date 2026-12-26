/* Shared helpers for wall, admin and submit pages. No frameworks; user text is only ever set via textContent. */
(function (G) {
  const SOURCE_LABEL = { submit: "Shared at the show", mastodon: "Mastodon", bluesky: "Bluesky", instagram: "Instagram" };

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  // Readable ink colour for text sitting on the accent.
  function onColor(hex) {
    const m = /^#?([0-9a-f]{6})$/i.exec(hex || "");
    if (!m) return "#0c0c0c";
    const v = parseInt(m[1], 16);
    const lin = c => { c /= 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); };
    const L = 0.2126 * lin(v >> 16 & 255) + 0.7152 * lin(v >> 8 & 255) + 0.0722 * lin(v & 255);
    return (L + 0.05) / 0.05 > 1.05 / (L + 0.05) ? "#0c0c0c" : "#ffffff";
  }

  function setAccent(hex) {
    document.documentElement.style.setProperty("--accent", hex);
    document.documentElement.style.setProperty("--on-accent", onColor(hex));
  }

  function timeAgo(iso) {
    const s = Math.max(0, (Date.now() + (G.GW.clockOffset || 0) - Date.parse(iso)) / 1000);
    if (s < 60) return "just now";
    if (s < 3600) return Math.floor(s / 60) + " min ago";
    if (s < 86400) return Math.floor(s / 3600) + " h ago";
    const d = Math.floor(s / 86400);
    return d === 1 ? "yesterday" : d + " days ago";
  }

  // Build text with #hashtags and @mentions wrapped in spans, safely.
  function richText(node, text) {
    node.textContent = "";
    const re = /([#@][\p{L}\p{N}_.]+[\p{L}\p{N}_])/gu;
    let last = 0, m;
    while ((m = re.exec(text))) {
      if (m.index > last) node.append(text.slice(last, m.index));
      node.append(el("span", m[0][0] === "#" ? "ht" : "mn", m[0]));
      last = m.index + m[0].length;
    }
    if (last < text.length) node.append(text.slice(last));
    return node;
  }

  // QR code as crisp SVG (uses bundled qrcode-generator, MIT).
  function qrSvg(text, dark, light) {
    const qr = G.qrcode(0, "M");
    qr.addData(text);
    qr.make();
    const n = qr.getModuleCount(), q = 2;
    let d = "";
    for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (qr.isDark(r, c)) d += `M${c + q} ${r + q}h1v1h-1z`;
    const size = n + q * 2;
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${size} ${size}" shape-rendering="crispEdges">` +
      `<rect width="${size}" height="${size}" fill="${light}"/><path d="${d}" fill="${dark}"/></svg>`;
  }

  // Standard "join this Wi-Fi" QR text, understood by iPhone and Android cameras.
  function wifiQrText(ssid, password) {
    const esc = v => String(v).replace(/([\\;,:"])/g, "\\$1");
    return password ? `WIFI:T:WPA;S:${esc(ssid)};P:${esc(password)};;` : `WIFI:T:nopass;S:${esc(ssid)};;`;
  }

  // Live reactions: drawn here (not emoji), so they look the same on every screen and phone, in the show's colours.
  // The order is the server's: reaction 0 is the heart, and so on (REACTION_COUNT in server/app.py).
  const REACTIONS = [
    ["Love", "M12 21s-7.5-4.6-10-9.2C.3 8.4 2.3 4.5 6 4.5c2.2 0 3.6 1.2 6 3.6 2.4-2.4 3.8-3.6 6-3.6 3.7 0 5.7 3.9 4 7.3C19.5 16.4 12 21 12 21z"],
    ["Fire", "M12 22c-4.4 0-7.5-3-7.5-7.2 0-3.6 2.4-6 4-8.3.4 2.2 1.6 3.6 3 4.2-.3-3.6 1.3-6.8 4.3-8.7-.4 3 1 5.3 2.6 7.4 1.2 1.6 1.6 3.2 1.6 5.4C20 19 16.4 22 12 22z"],
    ["Star", "M12 2.5l2.9 6.2 6.8.8-5 4.6 1.4 6.7L12 17.4l-6.1 3.4 1.4-6.7-5-4.6 6.8-.8z"],
    ["Wow", "M13.5 2 4 13.5h6.5L9 22l11-12.5h-6.8z"],
    ["Sparkle", "M12 1.5c.9 5.6 4.9 9.6 10.5 10.5-5.6.9-9.6 4.9-10.5 10.5C11.1 16.9 7.1 12.9 1.5 12 7.1 11.1 11.1 7.1 12 1.5z"],
    ["Congrats", "M12 3 1 8.5l11 5.5 9-4.5V16h2V8.5zM5.5 12.6v4.2c0 1.6 2.9 3.2 6.5 3.2s6.5-1.6 6.5-3.2v-4.2L12 15.8z"],
  ];
  function reactionSvg(i, fill) {
    const r = REACTIONS[i];
    return r ? `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="${fill}" d="${r[1]}"/></svg>` : "";
  }

  G.GW = { clockOffset: 0, wifiQrText, el, onColor, setAccent, timeAgo, richText, qrSvg, SOURCE_LABEL, REACTIONS, reactionSvg };
})(window);
