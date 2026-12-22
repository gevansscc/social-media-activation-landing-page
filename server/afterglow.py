#!/usr/bin/env python3
"""
Afterglow: build a static archive site of the show from the approved posts.

The result is a plain folder (and a .zip of it) with an index.html, the photos, videos and voice
messages, the fonts, one CSS and one JS file. It needs no server code, makes no requests to anything
outside its own folder, and also works when opened straight from a USB stick (file://).

What goes in: approved posts, minus any a moderator left out. Guest uploads only if the guest ticked
"keep it in the afterglow". Social hashtag posts only if Settings › Afterglow › Include social posts
is on; they are credited and linked to the original.

From the admin page: Settings › Afterglow › Build the afterglow.
From the command line (works with the server running or stopped; it only reads the database):

  sudo -u gradwall python3 /opt/gradwall/server/afterglow.py
  python3 server/afterglow.py --data ./data --out ~/afterglow     # a folder, no zip
"""
import argparse
import html
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE_DIR = HERE / "afterglow_site"
FONT_DIR = HERE.parent / "web" / "assets" / "fonts"
SOURCE_LABEL = {"submit": "Shared at the show", "instagram": "Instagram", "bluesky": "Bluesky", "mastodon": "Mastodon"}
STORED = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp4", ".webm", ".m4a", ".woff2", ".zip"}  # already compressed


# ---------------------------------------------------------------- small helpers

def image_size(path):
    """(width, height) of a JPEG, PNG, GIF or WebP, read from its header; None if unknown."""
    try:
        with open(path, "rb") as f:
            head = f.read(64)
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                return struct.unpack(">II", head[16:24])
            if head[:6] in (b"GIF87a", b"GIF89a"):
                return struct.unpack("<HH", head[6:10])
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                kind = head[12:16]
                if kind == b"VP8 ":
                    w, h = struct.unpack("<HH", head[26:30])
                    return w & 0x3FFF, h & 0x3FFF
                if kind == b"VP8L":
                    b = head[21:25]
                    return 1 + (((b[1] & 0x3F) << 8) | b[0]), 1 + (((b[3] & 0xF) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6))
                if kind == b"VP8X":
                    return 1 + int.from_bytes(head[24:27], "little"), 1 + int.from_bytes(head[27:30], "little")
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    marker = f.read(2)
                    if len(marker) < 2 or marker[0] != 0xFF:
                        return None
                    if marker[1] in (0xD8, 0x01) or 0xD0 <= marker[1] <= 0xD7:
                        continue
                    length = struct.unpack(">H", f.read(2))[0]
                    if marker[1] in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                        h, w = struct.unpack(">xHH", f.read(5))
                        return w, h
                    f.seek(length - 2, 1)
    except (OSError, struct.error):
        pass
    return None


def media_duration(path):
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        out = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        return round(float(out), 1)
    except (ValueError, OSError, subprocess.SubprocessError):
        return None


def waveform_still(gif, out):
    """The waveform fully lit (one of the GIF's last frames), as a small PNG for the grid."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    try:
        subprocess.run([ffmpeg, "-nostdin", "-loglevel", "error", "-y", "-i", str(gif), "-vf", "fps=2",
                        "-update", "1", "-f", "image2", str(out)], capture_output=True, timeout=120, check=True)
        return out.is_file() and out.stat().st_size > 0
    except (OSError, subprocess.SubprocessError):
        out.unlink(missing_ok=True)
        return False


def place(src, dst):
    """Put a media file into the site: a hard link where possible (no extra space on the SD card), else a copy."""
    dst.unlink(missing_ok=True)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def local_time(iso):
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
    except (AttributeError, ValueError):
        return None


def fmt_time(dt):
    return dt.strftime("%I:%M %p").lstrip("0") if dt else ""


def fmt_day(dt):
    return f"{dt.strftime('%A, %B')} {dt.day}, {dt.year}" if dt else ""


def fmt_len(sec):
    if not sec:
        return ""
    sec = int(round(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def esc(s):
    return html.escape(s or "", quote=True)


def linkify(text):
    """Escape, then make #tags and URLs look like the wall does (URLs become links)."""
    out = []
    for part in re.split(r"(https?://[^\s<]+|#\w+)", text or ""):
        if part.startswith(("http://", "https://")):
            out.append(f'<a href="{esc(part)}" rel="noopener noreferrer nofollow" target="_blank">{esc(part)}</a>')
        elif part.startswith("#") and len(part) > 1:
            out.append(f"<span class=tag>{esc(part)}</span>")
        else:
            out.append(esc(part))
    return "".join(out)


def on_accent(hex_colour):
    """Black or white text on the accent colour, whichever reads better (same rule as the wall)."""
    try:
        r, g, b = (int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    except (ValueError, TypeError):
        return "#0c0c0c"
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    lum = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    return "#0c0c0c" if (lum + 0.05) / 0.05 > 1.05 / (lum + 0.05) else "#ffffff"


# ---------------------------------------------------------------- build

def collect(rows, settings, media_dir, include):
    """Turn approved database rows into afterglow items (oldest first). include(row) decides who's in."""
    items = []
    for r in rows:
        if not include(r):
            continue
        kind = r["media_type"] if r["media_local"] and (media_dir / r["media_local"]).is_file() else "none"
        if kind not in ("image", "video", "audio"):
            kind = "none"
        if kind == "none" and not (r["text"] or "").strip():
            continue
        items.append({
            "row": r, "kind": {"image": "photo", "video": "video", "audio": "voice", "none": "words"}[kind],
            "src": (media_dir / r["media_local"]) if kind != "none" else None,
        })
    items.sort(key=lambda i: i["row"]["created_at"] or "")
    return items


def place_reel(items, site, folder, prefix):
    """Copy a reel's items into the site (folder: "posters" or "screen"). Returns what render_page needs."""
    out = []
    for n, pz in enumerate(items or [], 1):
        src = Path(pz["file"])
        if not src.is_file():
            continue
        (site / folder).mkdir(exist_ok=True)
        base = f"{prefix}-{n:03d}"
        kind = pz.get("kind") or "video"
        ext = src.suffix.lower() if kind == "image" else ".mp4"
        place(src, site / folder / (base + ext))
        entry = {"file": f"{folder}/{base}{ext}", "kind": kind, "designer": pz.get("designer") or "",
                 "title": pz.get("title") or "", "url": pz.get("url") or ""}
        still = Path(pz["still"]) if pz.get("still") else None
        if kind == "video" and still and still.is_file():
            place(still, site / folder / (base + ".jpg"))
            entry["still"] = f"{folder}/{base}.jpg"
        out.append(entry)
    return out


def build(rows, settings, media_dir, out_dir, include, make_zip=True, progress=None, logo=None, posters=None, screen=None):
    """Write the site into out_dir (replacing what's there). Returns a summary dict.
    logo: the show's logo (a PNG, already checked by the server), shown at the top; None or missing = no logo.
    posters: the students' motion posters, in reel order: [{file, still, kind, designer, title, url}] (paths to the files).
    screen: the projector reel's images and videos, the same way."""
    say = progress or (lambda msg: None)
    out_dir = Path(out_dir)
    site = out_dir / "afterglow"
    if site.exists():
        shutil.rmtree(site)
    (site / "media").mkdir(parents=True)
    (site / "assets" / "fonts").mkdir(parents=True)

    items = collect(rows, settings, Path(media_dir), include)
    say(f"Gathering {len(items)} posts")
    counts = {"photo": 0, "video": 0, "voice": 0, "words": 0}
    people = set()
    cards = []
    for n, it in enumerate(items, 1):
        r, kind, src = it["row"], it["kind"], it["src"]
        counts[kind] += 1
        who = (r["author_handle"] or r["author_name"] or "").strip().lower()
        if who:
            people.add((r["source"], who))
        base = f"{n:04d}"
        entry = {"kind": kind, "row": r}
        if src:
            ext = src.suffix.lower()
            place(src, site / "media" / (base + ext))
            entry["file"] = "media/" + base + ext
            if kind == "photo":
                entry["size"] = image_size(src)
            elif kind == "video":
                poster = src.with_suffix(".jpg")
                if poster.is_file():
                    place(poster, site / "media" / (base + ".jpg"))
                    entry["poster"] = "media/" + base + ".jpg"
                    entry["size"] = image_size(poster)
                entry["len"] = media_duration(src)
            elif kind == "voice":
                gif = src.with_suffix(".gif")
                if gif.is_file():
                    place(gif, site / "media" / (base + ".gif"))
                    entry["gif"] = "media/" + base + ".gif"
                    still = site / "media" / (base + "-still.png")
                    entry["still"] = ("media/" + still.name) if waveform_still(gif, still) else entry["gif"]
                entry["len"] = media_duration(src)
        cards.append(entry)
        if n % 25 == 0:
            say(f"Placed {n} of {len(items)} posts")

    reel = place_reel(posters, site, "posters", "poster")
    big = place_reel(screen, site, "screen", "slide")
    if reel or big:
        say(f"Placed {len(reel)} posters and {len(big)} from the projector")

    for f in FONT_DIR.glob("*"):
        if f.is_file():
            shutil.copy2(f, site / "assets" / "fonts" / f.name)
    for f in ("afterglow.css", "afterglow.js"):
        shutil.copy2(SITE_DIR / f, site / "assets" / f)
    logo_size = None
    if logo and Path(logo).is_file():
        logo_size = image_size(Path(logo))
        if logo_size:
            shutil.copyfile(logo, site / "assets" / "logo.png")
    (site / "index.html").write_text(render_page(cards, counts, len(people), settings, logo_size, reel, big), encoding="utf-8")
    (site / "README.txt").write_text(README_TXT, encoding="utf-8")

    summary = {"posts": len(cards), "counts": counts, "people": len(people), "posters": len(reel), "screen": len(big), "built_at": datetime.now(timezone.utc)
               .replace(microsecond=0).isoformat().replace("+00:00", "Z"), "zip": None, "zip_bytes": 0}
    if make_zip:
        say("Packing the zip")
        tag = re.sub(r"[^A-Za-z0-9_]", "", settings.get("hashtag", "")) or "show"
        zpath = out_dir / f"afterglow-{tag}.zip"
        tmp = zpath.with_suffix(".zip.part")
        with zipfile.ZipFile(tmp, "w") as z:
            for f in sorted(site.rglob("*")):
                if f.is_file():
                    z.write(f, "afterglow/" + f.relative_to(site).as_posix(),
                            zipfile.ZIP_STORED if f.suffix.lower() in STORED else zipfile.ZIP_DEFLATED)
        os.replace(tmp, zpath)
        summary.update(zip=zpath.name, zip_bytes=zpath.stat().st_size)
    say("Done")
    return summary


def render_card(c):
    r, kind = c["row"], c["kind"]
    dt = local_time(r["created_at"])
    name = (r["author_name"] or "").strip()
    handle = (r["author_handle"] or "").strip()
    is_social = r["source"] != "submit"
    who = name or handle or ("A guest" if not is_social else "Someone")
    credit = esc(SOURCE_LABEL.get(r["source"], r["source"]))
    if is_social and r["permalink"] and r["permalink"].startswith("https://"):
        credit = f'<a href="{esc(r["permalink"])}" rel="noopener noreferrer nofollow" target="_blank">{credit} ↗</a>'
    attrs = [f'class="card k-{kind}{" pinned" if r["pinned"] else ""}"', f'data-kind="{kind}"']
    text = (r["text"] or "").strip()
    w, h = (c.get("size") or (0, 0))
    media = ""
    if kind == "photo":
        dims = f' width="{w}" height="{h}"' if w and h else ""
        media = (f'<button class="m" type="button" aria-label="View larger"><img src="{c["file"]}" alt="{esc(text[:140]) or "Photo by " + esc(who)}"'
                 f'{dims} loading="lazy" decoding="async"></button>')
        attrs.append(f'data-src="{c["file"]}"')
    elif kind == "video":
        dims = f' width="{w}" height="{h}"' if w and h else ""
        poster = c.get("poster")
        inner = f'<img src="{poster}" alt=""{dims} loading="lazy" decoding="async">' if poster else '<span class="noposter"></span>'
        media = (f'<button class="m" type="button" aria-label="Play video by {esc(who)}">{inner}'
                 f'<span class="badge">▶ Video{(" · " + fmt_len(c.get("len"))) if c.get("len") else ""}</span></button>')
        attrs += [f'data-src="{c["file"]}"', f'data-poster="{poster or ""}"']
    elif kind == "voice":
        still = c.get("still")
        img = f'<img class="still" src="{still}" alt="" width="960" height="320" loading="lazy">' if still else ""
        media = (f'<div class="wave">{img}</div>'
                 f'<button class="vplay" type="button" aria-label="Play voice message from {esc(who)}"><i></i>'
                 f'<span>Voice message</span><em>{fmt_len(c.get("len"))}</em></button>')
        attrs += [f'data-src="{c["file"]}"', f'data-gif="{c.get("gif", "")}"']
    words = ""
    if kind == "words":
        size = "xl" if len(text) < 60 else "l" if len(text) < 140 else "m"
        words = f'<button class="m quote q-{size}" type="button" aria-label="Read larger"><span>{linkify(text)}</span></button>'
    caption = f'<p class="text">{linkify(text)}</p>' if text and kind != "words" else ""
    return (f'<article {" ".join(attrs)}>{media}{words}<div class="cap">{caption}'
            f'<p class="who"><b>{esc(who)}</b>{(" <span>" + esc(handle) + "</span>") if name and handle else ""}</p>'
            f'<p class="meta"><span>{credit}</span><time datetime="{esc(r["created_at"] or "")}">{fmt_time(dt)}</time></p>'
            f'</div></article>')


def render_poster(p):
    who = esc(p["designer"]) or "&nbsp;"
    link = f' <a href="{esc(p["url"])}" rel="noopener">Portfolio ↗</a>' if p["url"] else ""
    still = f' poster="{p["still"]}"' if p.get("still") else ""
    title = f'<span>{esc(p["title"])}</span>' if p["title"] else ""
    label = esc((p["designer"] + " " + p["title"]).strip()) or "Poster"
    if p.get("kind") == "image":
        media = f'<a class="p-img" href="{p["file"]}"><img src="{p["file"]}" alt="{label}" loading="lazy"></a>'
    else:
        media = f'<video src="{p["file"]}"{still} muted loop playsinline preload="none" aria-label="{label}"></video>'
    return f'<figure class="poster">{media}<figcaption><b>{who}</b>{title}{link}</figcaption></figure>'


def render_page(cards, counts, people, settings, logo=None, posters=None, screen=None):
    title = settings.get("title") or "Grad Show"
    tag = re.sub(r"[^A-Za-z0-9_]", "", settings.get("hashtag", ""))
    accent = settings.get("accent") if re.match(r"^#[0-9a-fA-F]{6}$", settings.get("accent") or "") else "#ff5a1f"
    note = (settings.get("afterglow_note") or "").strip()
    days = [d for d in (local_time(c["row"]["created_at"]) for c in cards) if d]
    when = ""
    if days:
        a, b = min(days), max(days)
        when = fmt_day(a) if a.date() == b.date() else f"{fmt_day(a)} – {fmt_day(b)}"
    parts = []
    for k, one, many in (("photo", "photo", "photos"), ("video", "video", "videos"), ("voice", "voice message", "voice messages"),
                         ("words", "note", "notes")):
        if counts[k]:
            parts.append(f'<li><b>{counts[k]}</b> {one if counts[k] == 1 else many}</li>')
    if people:
        parts.append(f'<li><b>{people}</b> {"person" if people == 1 else "people"} named</li>')
    if posters:
        parts.insert(0, f'<li><b>{len(posters)}</b> {"poster" if len(posters) == 1 else "posters"}</li>')
    reel = ""
    if posters:
        reel = (f'<section class="posters" aria-labelledby="postersHead"><h2 id="postersHead">The posters</h2>'
                f'<div class="p-grid">{"".join(render_poster(p) for p in posters)}</div></section>')
    if screen:
        reel += (f'<section class="posters screen" aria-labelledby="screenHead"><h2 id="screenHead">On the big screen</h2>'
                 f'<div class="p-grid">{"".join(render_poster(p) for p in screen)}</div></section>')
    filters = [("all", "Everything", len(cards))] + [(k, lbl, counts[k]) for k, lbl in
                                                     (("photo", "Photos"), ("video", "Videos"), ("voice", "Voice"), ("words", "Words")) if counts[k]]
    fbtns = "".join(f'<button type="button" data-filter="{k}"{" aria-pressed=true" if k == "all" else " aria-pressed=false"}>'
                    f'{lbl} <span>{n}</span></button>' for k, lbl, n in filters)
    robots = '<meta name="robots" content="noindex, nofollow">' if settings.get("afterglow_noindex", True) else ""
    home = settings.get("afterglow_url") or ""
    if re.match(r"^https?://[^\s<>\"]+$", home):
        robots += f'\n<link rel="canonical" href="{esc(home)}">\n<meta property="og:url" content="{esc(home)}">'
    desc = esc(f"#{tag} · {title}" + (f" · {when}" if when else ""))
    body = "".join(render_card(c) for c in cards) or '<p class="empty">Nothing here yet.</p>'
    social_note = ("Posts from Instagram, Bluesky and Mastodon belong to the people who made them and link to the originals. "
                   if any(c["row"]["source"] != "submit" for c in cards) else "")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0c0c0c">
<meta name="description" content="{desc}">
<meta property="og:title" content="#{esc(tag)} · {esc(title)}">
<meta property="og:description" content="{esc(note) or desc}">
{robots}
<title>#{esc(tag)} · {esc(title)} · Afterglow</title>
<script>/* Opened as ".../2026" without the closing slash, some hosts serve this page but its files would load from the
folder above: add the slash. (Not when it's opened from a folder on a computer.) */
if (/^https?:$/.test(location.protocol) && !/\\/$|\\.html?$/i.test(location.pathname)) location.replace(location.pathname + "/" + location.search + location.hash);</script>
<link rel="stylesheet" href="assets/afterglow.css">
<style>:root {{ --accent: {accent}; --on-accent: {on_accent(accent)}; }}</style>
</head>
<body>
<header class="hero">
  {f'<img class="logo" src="assets/logo.png" width="{logo[0]}" height="{logo[1]}" alt="{esc(title)}">' if logo else ""}
  <p class="eyebrow"><span>{esc(title)}</span><span>Afterglow</span>{f"<span>{esc(when)}</span>" if when else ""}</p>
  <h1 style="--n: {len(tag) + 1}"><span class="hash">#</span>{esc(tag.upper())}</h1>
  {f'<p class="note">{esc(note)}</p>' if note else ""}
  <ul class="counts">{"".join(parts)}</ul>
</header>
{reel}
<nav class="bar" aria-label="Show">
  <div class="filters">{fbtns}</div>
  <div class="tools">
    {'<button type="button" class="tool" id="playAll"><i></i>Play all voice messages</button>' if counts["voice"] else ""}
    <button type="button" class="tool" id="slideshow"><i></i>Slideshow</button>
  </div>
</nav>
<main id="grid">{body}</main>
<footer>
  <p class="big" style="--n: {len(tag) + 1}"><span class="hash">#</span>{esc(tag.upper())}</p>
  <p>{esc(title)}{(" · " + esc(when)) if when else ""}. Every post here was shared by a guest and checked by our team before it went on the wall.
  {social_note}Guests chose whether their own posts stay here.</p>
</footer>
<dialog id="lb" aria-label="Post">
  <div class="lb-stage" id="lbStage"></div>
  <div class="lb-cap" id="lbCap"></div>
  <button type="button" class="lb-btn lb-close" id="lbClose" aria-label="Close">✕</button>
  <button type="button" class="lb-btn lb-prev" id="lbPrev" aria-label="Previous">←</button>
  <button type="button" class="lb-btn lb-next" id="lbNext" aria-label="Next">→</button>
  <div class="lb-progress" id="lbProgress"><i></i></div>
</dialog>
<noscript><style>.bar .tools, .bar .filters {{ display: none; }}</style></noscript>
<script src="assets/afterglow.js"></script>
</body>
</html>
"""


README_TXT = """AFTERGLOW
=========

This folder is a complete website. Open index.html in a browser to look at it,
or upload the whole "afterglow" folder (index.html at the top) to any web host:
a school web server, GitHub Pages, Netlify, Cloudflare Pages, or a shared drive
that serves web pages. It needs no database or server code, and loads nothing
from anywhere else.

  media/    the photos, videos and voice messages (and waveform pictures)
  assets/   the page's style, script and fonts (Archivo and IBM Plex Mono,
            open licences: see assets/fonts/LICENSE.txt)

Guests chose on the upload page whether their post may stay here after the show.
If someone asks for theirs to come down, delete its card from index.html (each
post is one <article> ... </article>) and its files from media/, or leave it out
in the admin page and build the afterglow again.
"""


# ---------------------------------------------------------------- command line

def main():
    ap = argparse.ArgumentParser(description="Build the afterglow archive site from the GradWall database.")
    ap.add_argument("--data", default=os.environ.get("GRADWALL_DATA") or str(HERE.parent / "data"),
                    help="GradWall data folder (holds gradwall.db and media/)")
    ap.add_argument("--out", help="where to write it (default: <data>/afterglow)")
    ap.add_argument("--no-zip", action="store_true", help="only write the folder, not the .zip")
    a = ap.parse_args()
    os.environ["GRADWALL_DATA"] = a.data
    sys.path.insert(0, str(HERE))
    import app  # noqa: E402 - for DEFAULT_SETTINGS and the shared "who goes in" rule

    data = Path(a.data)
    db = sqlite3.connect(f"file:{data / 'gradwall.db'}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    row = db.execute("SELECT value FROM settings WHERE id=1").fetchone()
    settings = app.deep_merge(app.DEFAULT_SETTINGS, json.loads(row["value"]) if row else {})
    cols = {c[1] for c in db.execute("PRAGMA table_info(posts)")}
    if "archive_ok" not in cols:
        sys.exit("This database is from before the afterglow was added. Start the GradWall server once, then try again.")
    rows = db.execute("SELECT * FROM posts WHERE status='approved'").fetchall()
    out = Path(a.out) if a.out else data / "afterglow"
    out.mkdir(parents=True, exist_ok=True)
    t = time.time()
    pcols = {c[1] for c in db.execute("PRAGMA table_info(posters)")}

    def reel_items(rk):
        if "reel" not in pcols:
            return []
        return [{"file": data / "media" / r["file"], "still": data / "media" / r["still"] if r["still"] else None,
                 "kind": r["kind"], "designer": r["designer"], "title": r["title"], "url": r["url"]}
                for r in db.execute("SELECT * FROM posters WHERE status='ready' AND enabled=1 AND file IS NOT NULL "
                                    "AND reel=? ORDER BY position, created_at", (rk,))]
    posters = reel_items("posters") if settings.get("afterglow_posters", True) else []
    screen = reel_items("projector") if settings.get("afterglow_projector", True) else []
    s = build(rows, settings, data / "media", out, lambda r: app.in_afterglow(r, settings), not a.no_zip, print,
              data / "branding" / "logo.png", posters, screen)
    db.close()
    print(f"{s['posts']} posts in {time.time() - t:.0f} s: {out / 'afterglow'}"
          + (f" and {out / s['zip']} ({s['zip_bytes'] / 1048576:.1f} MB)" if s["zip"] else ""))


if __name__ == "__main__":
    main()
