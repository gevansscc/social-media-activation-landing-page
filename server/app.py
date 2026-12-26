#!/usr/bin/env python3
"""
GradWall: hashtag social wall + moderation backend.

Standard library only (Python 3.8+), so it runs on a stock Raspberry Pi OS
without pip installs.

  python3 server/app.py                 # API only on 127.0.0.1:8787 (behind nginx)
  python3 server/app.py --static        # also serve web/ and media (no nginx needed)
  python3 server/app.py --seed-demo     # add demo posts, then exit

Environment:
  GRADWALL_ADMIN_PASSWORD   password for /admin and /api/admin (user name: anything)
  GRADWALL_DATA             data folder (default: <project>/data)
  GRADWALL_HOST / GRADWALL_PORT
"""
import sys
if sys.version_info < (3, 8):
    sys.exit("GradWall needs Python 3.8 or newer (this is %d.%d). On a Mac: brew install python, then use python3 from there."
             % sys.version_info[:2])

import argparse
import base64
import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import afterglow
import reel

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
DATA_DIR = Path(os.environ.get("GRADWALL_DATA", ROOT / "data"))
MEDIA_DIR = DATA_DIR / "media"
DB_PATH = DATA_DIR / "gradwall.db"
AFTERGLOW_DIR = DATA_DIR / "afterglow"
BRAND_DIR = DATA_DIR / "branding"             # the show's logo (logo.png), for the afterglow header
HOST_DIR = DATA_DIR / "host"                  # requests to, and answers from, deploy/host/gradwall-host.py (root, on the Pi)
ADMIN_PASSWORD = os.environ.get("GRADWALL_ADMIN_PASSWORD", "")
USER_AGENT = "GradWall/1.0 (+local grad show social wall)"
MAX_MEDIA_BYTES = 40 * 1024 * 1024
MAX_SOURCE_VIDEO_BYTES = 250 * 1024 * 1024   # a social network's video (Reels are often 50-150 MB): saved to disk, then converted
MAX_BODY_BYTES = 16 * 1024 * 1024
MAX_VIDEO_UPLOAD_BYTES = 200 * 1024 * 1024   # keep in step with client_max_body_size in the nginx sites
VIDEO_LONG_SIDE = 1280                        # converted videos are at most 1280 px on the long side (720p)
VIDEO_COPY_LONG_SIDE = 1920                   # H.264 up to 1080p is kept as it is (only trimmed): no re-encoding
VIDEO_COPY_MAX_BPS = 6_000_000                # ...unless it is heavier than this: phone clips (10-17 Mbps) are re-encoded
                                              # to 720p (~2-3 Mbps) so every screen playing them is light on the Wi-Fi
FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")

DEFAULT_SETTINGS = {
    "title": "Graphic Design Grad Show 2026",
    "hashtag": "gradshow2026",
    "more_hashtags": "",       # up to MORE_TAGS_MAX more tags to search (comma separated); the wall shows only "hashtag"
    "tagline": "Share the show",
    "accent": "#ff5a1f",
    "rotate_seconds": 9,
    "paused": False,
    "pause_message": "",
    "show_qr": True,
    "submit_url": "",          # blank = http://<host the wall was loaded from>/submit/
    "guest_wifi_ssid": "",     # set = the wall's QR code joins this upload-only Wi-Fi instead of opening a link
    "guest_wifi_password": "", # shown to guests inside the QR code, so it is not treated as a secret
    "poll_seconds": 60,
    "blocked_words": "",
    # Afterglow: the static archive site built after the show (server/afterglow.py)
    "afterglow_ask": True,      # upload page asks guests whether their post may stay in the afterglow
    "reactions_on": False,      # guests tap reactions on the upload page; they float up on the screens below
    "reactions_screens": "projector",   # projector (?reel=projector), posters (?posters=...) or all (every wall screen)
    # The post-it wall: drawings captured at the station (web/capture/), each given a spot on the real wall's grid
    # order: center (outward from the middle) or rows. reveal: each new drawing on the projector (projector) or not (off);
    # hold: seconds the whole wall stays after a reveal; every: also show the whole wall every N minutes (0: only on reveals)
    "notes": {"rows": 12, "cols": 20, "order": "center", "reveal": "projector", "hold": 8, "every": 0},
    "afterglow_social": True,   # include approved hashtag posts from the social networks (credited, linked)
    "afterglow_noindex": True,  # ask search engines not to list the afterglow
    "afterglow_posters": True,  # include the poster reel (the students' motion posters, credited)
    "afterglow_projector": True,  # include the projector reel ("On the big screen")
    "afterglow_note": "Thank you to everyone who came, shared and said something kind. This is what you made.",
    "afterglow_url": "",        # where the afterglow is published: for the QR cards and the afterglow moment
    "afterglow_card_line": "Relive the show: every photo, video and voice message.",
    # Milestones: every screen celebrates when the count of posts on the wall reaches one of these
    "milestones_on": True,
    "booth_on": True,           # the voice booth on the listening station (Surface Hub, /listen/?booth=1)
    "milestones": "25, 50, 100, 150, 200, 300, 400, 500, 750, 1000",
    # The poster reel: the students' motion posters on the screens opened with ?posters=1 (the BrightSigns)
    "reel": {"on": False, "per_turn": 3, "wall_seconds": 30, "credit": True, "qr": True, "sound": True, "lanes": 1, "videos": 0, "video_seconds": 120},
    # The projector reel: 1920 x 1080 images and videos on the screens opened with ?reel=projector
    "reel_projector": {"on": False, "per_turn": 3, "wall_seconds": 60, "credit": True, "qr": True, "sound": True,
                       "lanes": 1, "videos": 0, "video_seconds": 120},
    "sources": {
        "submit": {"enabled": True, "video": True, "max_video_seconds": 20, "video_sound": True,
                   "audio": True, "max_audio_seconds": 60, "max_video_mb": 200},
        "mastodon": {"enabled": False, "instances": "mastodon.social"},
        "bluesky": {"enabled": False, "handle": "", "app_password": ""},
        "instagram": {"enabled": False, "user_id": "", "access_token": "", "graph_version": "v23.0"},
        # The students' own Instagram accounts (public Business or Creator accounts), read with the Instagram
        # user ID and token above through Meta's Business Discovery. Posts are credited with the student's @handle.
        "students": {"enabled": False, "usernames": "", "since": "", "tag_only": False},
    },
}
SECRET_FIELDS = {("bluesky", "app_password"), ("instagram", "access_token")}

# ---------------------------------------------------------------- utilities


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm_iso(value):
    """Parse many ISO-ish timestamps into UTC 'YYYY-MM-DDTHH:MM:SSZ'."""
    if not value:
        return now_iso()
    try:
        v = value.replace("Z", "+00:00")
        v = re.sub(r"\.(\d+)", lambda m: "." + m.group(1)[:6].ljust(6, "0"), v)   # exactly 6 digits (Python < 3.11 needs it)
        v = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", v)    # +0000 -> +00:00
        dt = datetime.fromisoformat(v)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return now_iso()


def clean_tag(tag):
    return re.sub(r"[^\w]", "", (tag or "").lstrip("#"), flags=re.UNICODE)


MORE_TAGS_MAX = 3   # each extra tag is one more request per source per check, and Instagram allows 30 tags a week


def split_tags(text):
    """'#GDGradShow26, sccgrd  #gdshow' -> ['GDGradShow26', 'sccgrd', 'gdshow'] (spaces, commas or #s between)."""
    out = []
    for t in re.split(r"[\s,;#]+", text or ""):
        t = clean_tag(t)
        if t and t.lower() not in [x.lower() for x in out]:
            out.append(t)
    return out


def search_tags(settings):
    """Every tag the sources check: the main one first, then the extra ones."""
    main = clean_tag(settings.get("hashtag"))
    tags = [main] if main else []
    for t in split_tags(settings.get("more_hashtags")):
        if t.lower() not in [x.lower() for x in tags]:
            tags.append(t)
    return tags


def strip_html(s):
    s = re.sub(r"(?i)<br\s*/?>", "\n", s or "")
    s = re.sub(r"(?i)</p>\s*<p[^>]*>", "\n\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(s).strip()


def deep_merge(base, extra):
    out = json.loads(json.dumps(base))
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def http_request(url, data=None, headers=None, method=None, timeout=20, max_bytes=4 * 1024 * 1024):
    h = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    h.update(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise ValueError("response too large")
        return raw, resp.headers


def http_json(url, **kw):
    try:
        raw, _ = http_request(url, **kw)
    except urllib.error.HTTPError as e:
        detail = e.read(500).decode("utf-8", "replace")
        raise RuntimeError(f"HTTP {e.code} from {urllib.parse.urlsplit(url).netloc}: {detail}") from None
    return json.loads(raw.decode("utf-8"))


def sniff_media(head):
    """Return (extension, kind) for allowed media types, judged by content, not by name."""
    if head[:3] == b"\xff\xd8\xff":
        return "jpg", "image"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image"
    if head[:4] == b"GIF8":
        return "gif", "image"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp", "image"
    if head[4:8] == b"ftyp":
        return "mp4", "video"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "webm", "video"
    return None, None


def sniff_audio(head):
    """Recordings a phone's voice recorder may produce (judged by content). MP4/M4A/MOV count as video above."""
    if head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return "audio"          # MP3, or ADTS AAC
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio"
    if head[:4] in (b"OggS", b"fLaC") or head[:5] == b"#!AMR":
        return "audio"
    return None


def save_media(data, key):
    ext, kind = sniff_media(data[:16])
    if not ext:
        return None, None
    name = hashlib.sha1(key.encode()).hexdigest()[:24] + "." + ext
    tmp = MEDIA_DIR / (name + ".part")
    tmp.write_bytes(data)
    tmp.replace(MEDIA_DIR / name)
    return name, kind


def download_media(url, key):
    try:
        raw, _ = http_request(url, headers={"Accept": "*/*"}, timeout=40, max_bytes=MAX_MEDIA_BYTES)
        return save_media(raw, key)
    except Exception as e:  # noqa: BLE001 - a failed download just keeps the remote URL
        log(f"media download failed for {key}: {e}")
        return None, None


# ---------------------------------------------------------------- video
# Every video is turned into one safe format before anyone sees it: H.264 MP4, no sound, no metadata
# (phones store the location in it), at most max_video_seconds long, plus a poster frame (.jpg).
# H.264 that is already small enough is only trimmed and copied, which takes a second even on a Pi 2.
# Anything else (iPhone HEVC, 4K, rotated clips) is re-encoded to 720p. One video at a time.

VIDEO_LOCK = threading.Semaphore(1)
VIDEO_JOBS = {"queued": 0}
VIDEO_JOBS_LOCK = threading.Lock()


def video_tools():
    return bool(FFMPEG and FFPROBE)


def ffprobe(src, extra=()):
    out = subprocess.run([FFPROBE, "-v", "error", *extra, "-print_format", "json", "-show_streams", "-show_format", src],
                         capture_output=True, timeout=60, check=True)
    return json.loads(out.stdout or b"{}")


def video_stream(info):
    return next((st for st in info.get("streams", []) if st.get("codec_type") == "video"
                 and not (st.get("disposition") or {}).get("attached_pic")), None)


def stream_rotation(st):
    rot = (st.get("tags") or {}).get("rotate")
    for sd in st.get("side_data_list") or []:
        if "rotation" in sd:
            rot = sd["rotation"]
    try:
        return int(float(rot or 0)) % 360
    except ValueError:
        return 0


def video_bitrate(st, info=None):
    """The video's bit rate in bits/s, from the stream or else the whole file; 0 if ffprobe doesn't say."""
    for v in (st.get("bit_rate"), ((info or {}).get("format") or {}).get("bit_rate")):
        try:
            if int(v) > 0:
                return int(v)
        except (TypeError, ValueError):
            pass
    return 0


def can_copy_video(st, info=None):
    """True if the wall can play this stream as it is, so it only needs trimming (no re-encode)."""
    w, h = int(st.get("width") or 0), int(st.get("height") or 0)
    return (st.get("codec_name") == "h264" and st.get("pix_fmt") in ("yuv420p", "yuvj420p")
            and 0 < max(w, h) <= VIDEO_COPY_LONG_SIDE and min(w, h) <= 1080 and stream_rotation(st) == 0
            and video_bitrate(st, info) <= VIDEO_COPY_MAX_BPS)


def nice():
    try:
        os.nice(10)   # the wall and uploads stay responsive while a video converts
    except OSError:
        pass


LOUDNORM = "loudnorm=I=-16:TP=-1.5:LRA=11"   # every clip and message at the same, comfortable loudness


def convert_video(src, key, max_seconds, protocols="file", sound=False):
    """Convert src (a file path, or an HLS/MP4 URL) into media/<hash>.mp4 + .jpg. Returns the file name.
    sound=True keeps the first audio track, levelled; otherwise the video is silent."""
    pw = ["-protocol_whitelist", protocols]
    info = ffprobe(src, pw)
    st = video_stream(info)
    if not st:
        raise ValueError("no video in that file")
    name = hashlib.sha1(key.encode()).hexdigest()[:24]
    out, poster = MEDIA_DIR / (name + ".mp4"), MEDIA_DIR / (name + ".jpg")
    tmp = MEDIA_DIR / (name + ".part.mp4")
    cmd = [FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *pw, "-i", src,
           "-t", str(max_seconds), "-map", "0:v:0", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1"]
    if sound and any(x.get("codec_type") == "audio" for x in info.get("streams", [])):
        cmd += ["-map", "0:a:0", "-af", LOUDNORM + ",aresample=48000", "-c:a", "aac", "-b:a", "128k", "-ac", "2"]
    else:
        cmd += ["-an"]
    if can_copy_video(st, info):
        cmd += ["-c:v", "copy"]
    else:
        L = VIDEO_LONG_SIDE
        cmd += ["-vf", f"scale={L}:{L}:force_original_aspect_ratio=decrease:force_divisible_by=2,format=yuv420p",
                "-fpsmax", "30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-profile:v", "high", "-level", "4.0", "-threads", "2"]
    cmd += ["-movflags", "+faststart", "-f", "mp4", str(tmp)]
    length = float((info.get("format") or {}).get("duration") or 0)
    try:
        VIDEO_JOBS["progress"] = 0
        run_ffmpeg(cmd, min(length, max_seconds) if length > 0 else max_seconds,
                   lambda pct: VIDEO_JOBS.__setitem__("progress", pct), 900)
        dur = float(ffprobe(str(tmp)).get("format", {}).get("duration") or 0)
        if dur < 0.2:
            raise ValueError("the converted video is empty")
        at = "0.5" if dur > 1 else "0"
        subprocess.run([FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-ss", at, "-i", str(tmp), "-frames:v", "1",
                        "-q:v", "4", "-update", "1", str(poster)], capture_output=True, timeout=120, check=True)
        tmp.replace(out)
    except subprocess.CalledProcessError as e:
        tmp.unlink(missing_ok=True)
        raise ValueError((e.stderr or b"").decode(errors="replace").strip()[-300:] or "ffmpeg failed") from None
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return out.name


WAVE_W, WAVE_H, WAVE_BARS, WAVE_FPS = 960, 320, 80, 20   # 20 fps: GIF frame times are exact, so it stays in step


def waveform_gif_filter(duration, accent):
    """ffmpeg filter graph: bar waveform that fills with the accent colour from left to right over `duration`."""
    W, H, B, R, D = WAVE_W, WAVE_H, WAVE_BARS, WAVE_FPS, max(0.5, duration)
    acc = "0x" + accent.lstrip("#") if re.match(r"^#[0-9a-fA-F]{6}$", accent or "") else "0xff5a1f"
    bg, dim, step = "0x111111", "0x3d3b38", W // B
    grid = f"drawgrid=w={step}:h=ih+1:t={max(1, step // 3)}:c={bg}@1"
    still = lambda col: f"showwavespic=s={B}x{H}:colors={col}:scale=sqrt,scale={W}:{H}:flags=neighbor"  # noqa: E731
    loop = f"loop=loop=-1:size=1,fps={R},trim=duration={D:.3f},setpts=PTS-STARTPTS"
    return ";".join([
        "[0:a]aformat=channel_layouts=mono,asplit[a1][a2]",
        f"[a1]{still(acc)}[litw]", f"[a2]{still(dim)}[dimw]",
        f"color=c={bg}:s={W}x{H}:d=1,format=rgba,split[bg1][bg2]",
        f"[bg1][litw]overlay,{grid},split[litpic][litpal]",
        f"[bg2][dimw]overlay,{grid},split[dimpic][dimpal]",
        f"[litpic]{loop},format=rgba[lit]", f"[dimpic]{loop}[base]",
        f"color=c=black:s={W}x{H}:r={R}:d={D:.3f}[mb]", f"color=c=white:s={W}x{H}:r={R}:d={D:.3f}[mw]",
        f"[mb][mw]overlay=x='-W+W*t/{D:.3f}':shortest=1,format=gray[mask]",
        "[lit][mask]alphamerge[litm]", "[base][litm]overlay=shortest=1[anim]",
        "[litpal][dimpal]hstack,palettegen=max_colors=16:reserve_transparent=0[pal]",
        "[anim][pal]paletteuse=dither=none[out]",
    ])


def convert_audio(src, key, max_seconds, accent="#ff5a1f"):
    """A voice message: keep only the sound (never the picture, if it was filmed), levelled, as media/<hash>.m4a,
    plus media/<hash>.gif, the animated waveform shown with it. Returns the .m4a name."""
    info = ffprobe(src)
    if not any(x.get("codec_type") == "audio" for x in info.get("streams", [])):
        raise ValueError("no sound in that recording")
    name = hashlib.sha1(key.encode()).hexdigest()[:24]
    out, gif = MEDIA_DIR / (name + ".m4a"), MEDIA_DIR / (name + ".gif")
    tmp, tmpgif = MEDIA_DIR / (name + ".part.m4a"), MEDIA_DIR / (name + ".part.gif")
    try:
        subprocess.run([FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-protocol_whitelist", "file",
                        "-i", src, "-t", str(max_seconds), "-map", "0:a:0", "-vn", "-sn", "-dn",
                        "-map_metadata", "-1", "-map_chapters", "-1", "-af", LOUDNORM + ",aresample=48000",
                        "-ac", "1", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", "-f", "mp4", str(tmp)],
                       capture_output=True, timeout=600, check=True, preexec_fn=nice)
        dur = float(ffprobe(str(tmp)).get("format", {}).get("duration") or 0)
        if dur < 0.3:
            raise ValueError("the recording is empty")
        subprocess.run([FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(tmp),
                        "-filter_complex", waveform_gif_filter(dur, accent), "-map", "[out]", "-loop", "0",
                        "-f", "gif", str(tmpgif)], capture_output=True, timeout=600, check=True, preexec_fn=nice)
        tmpgif.replace(gif)
        tmp.replace(out)
    except subprocess.CalledProcessError as e:
        raise ValueError((e.stderr or b"").decode(errors="replace").strip()[-300:] or "ffmpeg failed") from None
    finally:
        tmp.unlink(missing_ok=True)
        tmpgif.unlink(missing_ok=True)
    return out.name


# ---------------------------------------------------------------- live reactions
# Guests tap one of a few fixed reactions on the upload page (no text, so nothing to moderate); the screens chosen in
# Settings poll for them and float them up. Kept in memory only: the last minute, and tonight's count.
REACTION_COUNT = 3                     # heart, fire, thumbs up (drawn in web/assets/common.js)
GW_REACTION_NAMES = [("Love",), ("Fire",), ("Thumbs up",)]
REACT_LOG = []                         # [(seq, time, kind)]
REACT_STATE = {"seq": 0, "total": 0, "by_kind": [0] * REACTION_COUNT}
REACT_HITS = {}                        # ip -> recent tap times
REACT_LOCK = threading.Lock()
REACT_LOOKBACK = 1.0                   # a tap is credited to what was on screen this long before it (people react late)
SCREEN_SHOWING = {}                    # reaction screen -> {"seen": time, "hist": [(since, item), ...]}


def note_showing(screen, item, now=None):
    """A reaction screen says what it shows (every 1.5 s, with its poll)."""
    now = time.time() if now is None else now
    with REACT_LOCK:
        s = SCREEN_SHOWING.setdefault(screen, {"seen": now, "hist": []})
        s["seen"] = now
        if not s["hist"] or s["hist"][-1][1] != item:
            s["hist"].append((now, item))
            del s["hist"][:-8]
        if len(SCREEN_SHOWING) > 50:
            for k in [k for k, v in SCREEN_SHOWING.items() if now - v["seen"] > 60]:
                del SCREEN_SHOWING[k]


def showing_at(t, now=None):
    """[(screen, item)]: what each reaction screen (heard from in the last 10 s) showed at time t."""
    now = time.time() if now is None else now
    out = []
    for screen, s in SCREEN_SHOWING.items():
        if now - s["seen"] > 10 or not s["hist"]:
            continue
        item = s["hist"][0][1]
        for since, it in s["hist"]:
            if since <= t:
                item = it
        if item:
            out.append((screen, item))
    return out


def add_reaction(ip, kind, now=None):
    """Returns None if it was taken, or why not."""
    now = time.time() if now is None else now
    with REACT_LOCK:
        hits = [t for t in REACT_HITS.get(ip, []) if now - t < 60]
        if hits and now - hits[-1] < 0.35 or len(hits) >= 40:
            REACT_HITS[ip] = hits
            return "slow down"
        hits.append(now)
        REACT_HITS[ip] = hits
        if len(REACT_HITS) > 5000:                  # forget phones that went quiet
            for k in [k for k, v in REACT_HITS.items() if not v or now - v[-1] > 60]:
                del REACT_HITS[k]
        REACT_STATE["seq"] += 1
        REACT_STATE["total"] += 1
        REACT_STATE["by_kind"][kind] += 1
        REACT_LOG.append((REACT_STATE["seq"], now, kind))
        while REACT_LOG and now - REACT_LOG[0][1] > 60:
            REACT_LOG.pop(0)
        on = showing_at(now - REACT_LOOKBACK, now)
    if DB is not None:
        with DB_LOCK:
            DB.executemany("INSERT INTO reactions (ts, kind, screen, item) VALUES (?,?,?,?)",
                           [(now, kind, scr, it) for scr, it in on] or [(now, kind, "", "")])
            DB.commit()
    return None


def reaction_item_info(item):
    """What a screen showed, in words, with a picture: {label, sub, thumb}."""
    if item == "moment":
        return {"label": "A Moment", "sub": "on every screen", "thumb": None}
    if item == "notes":
        return {"label": "The post-it wall", "sub": "the whole wall", "thumb": None}
    if item.startswith("note:"):
        with DB_LOCK:
            r = DB.execute("SELECT * FROM notes WHERE id=?", (item[5:],)).fetchone()
        if not r:
            return {"label": "A drawing (since deleted)", "sub": "", "thumb": None}
        return {"label": r["name"] or "A drawing", "sub": "Post-it wall · spot " + spot_label(r["row"], r["col"]),
                "thumb": "/media/" + r["thumb"] if r["thumb"] else None}
    if item.startswith("poster:"):
        pid = item[7:]
        if pid.startswith("v:"):
            info = reaction_item_info(pid[2:])
            return dict(info, sub="Tagged video on the poster screens · " + info["sub"])
        with DB_LOCK:
            r = DB.execute("SELECT * FROM posters WHERE id=?", (pid,)).fetchone()
        if not r:
            return {"label": "A poster or slide (since deleted)", "sub": "", "thumb": None}
        c = REELS.get(r["reel"] or "posters", REELS["posters"])
        return {"label": r["designer"] or r["title"] or r["original_name"] or "A " + c["item"],
                "sub": " · ".join(x for x in (r["title"] if r["designer"] else "", c["title"]) if x),
                "thumb": "/media/" + r["still"] if r["still"] else ("/media/" + r["file"] if r["kind"] == "image" and r["file"] else None)}
    with DB_LOCK:
        r = DB.execute("SELECT * FROM posts WHERE id=?", (item,)).fetchone()
    if not r:
        return {"label": "A post (since deleted)", "sub": "", "thumb": None}
    p = public_post(r)
    who = p["author_name"] or ("@" + p["author_handle"].lstrip("@") if p["author_handle"] else "A guest")
    text = " ".join(p["text"].split())
    thumb = p["poster"] if p["media_type"] in ("video", "audio") else p["media"] if p["media_type"] == "image" else None
    return {"label": who, "sub": (text[:70] + ("…" if len(text) > 70 else "")) or p["media_type"], "thumb": thumb}


# ---------------------------------------------------------------- the post-it wall
# Guests draw on a sticky note; a student lays it in the jig under the camera at the capture station
# (web/capture/, opened from a private link in the admin page). The page squares the note up and sends it;
# the server gives it the next free spot on the real wall's grid ("C-14"), which the student writes on the back.
# No moderation queue: students are doing the capturing. The admin page can take one off again.

NOTE_SIZE = 1200            # px, the squared-up drawing (the thumbnail is 320)
NOTE_UNDO_SECONDS = 300     # the capture page can take back its own capture for this long
NOTES_MAX_GRID = 60         # rows and columns, each


def notes_settings(s=None):
    n = (s or get_settings()).get("notes") or {}
    rows = max(1, min(NOTES_MAX_GRID, int(n.get("rows") or 12)))
    cols = max(1, min(NOTES_MAX_GRID, int(n.get("cols") or 20)))
    return {"rows": rows, "cols": cols, "order": n.get("order") if n.get("order") in ("center", "rows") else "center",
            "reveal": n.get("reveal") if n.get("reveal") in ("projector", "off") else "projector",
            "hold": max(3, min(60, int(n.get("hold") or 8))), "every": max(0, min(60, int(n.get("every") or 0)))}


def notes_for_wall(s):
    """The digital wall for the screens: the grid, and every note on it (thumbnails; the full drawing for reveals)."""
    ns = notes_settings(s)
    with DB_LOCK:
        rows = DB.execute("SELECT * FROM notes WHERE removed=0 ORDER BY ts").fetchall()
    return {"rows": ns["rows"], "cols": ns["cols"], "hold": ns["hold"], "every": ns["every"],
            "items": [note_public(r) for r in rows]}


def spot_label(row, col):
    """Row 0, column 0 is "A-1"; after Z come AA, AB..."""
    letters = ""
    r = row
    while True:
        letters = chr(65 + r % 26) + letters
        r = r // 26 - 1
        if r < 0:
            break
    return f"{letters}-{col + 1}"


def spot_order(rows, cols, order):
    """Every spot on the grid, in the order they fill."""
    spots = [(r, c) for r in range(rows) for c in range(cols)]
    if order == "rows":
        return spots
    # Outward from the middle in rings the shape of the wall itself, so it looks composed at every stage of the night
    # and reaches the sides and the top at the same time. At the same distance, opposite spots come in pairs
    # (left, right), so it grows evenly instead of spiralling to one side.
    import math
    cr, cc = (rows - 1) / 2, (cols - 1) / 2

    def key(p):
        dr, dc = p[0] - cr, p[1] - cc
        ang = math.atan2(dr, dc)
        return (round(math.hypot(dr / rows, dc / cols), 4), round(ang % math.pi, 3), ang)
    return sorted(spots, key=key)


def next_spot(settings=None):
    """The next free spot, or None when the wall is full. Call with DB_LOCK held."""
    ns = notes_settings(settings)
    taken = {(r["row"], r["col"]) for r in DB.execute("SELECT row, col FROM notes WHERE removed=0")}
    for p in spot_order(ns["rows"], ns["cols"], ns["order"]):
        if p not in taken:
            return p
    return None


def note_public(r):
    return {"id": r["id"], "spot": spot_label(r["row"], r["col"]), "row": r["row"], "col": r["col"], "name": r["name"],
            "image": "/media/" + r["file"] if r["file"] else None, "thumb": "/media/" + r["thumb"] if r["thumb"] else None,
            "ts": r["ts"]}


def capture_key(new=False):
    """The secret in the capture link. A new one stops every old link working."""
    k = None if new else state_get("capture_key")
    if not k:
        k = secrets.token_urlsafe(12)
        state_set("capture_key", k)
    return k


def check_capture_key(k):
    if not k or not hmac.compare_digest(str(k).encode(), capture_key().encode()):
        raise ApiError(403, "This capture link doesn't work any more. Ask for the new one: it's in the admin page, "
                            "under Post-it wall.")


def save_note_image(raw, nid):
    """The squared-up drawing from the capture page: at most NOTE_SIZE, no hidden details, plus a thumbnail."""
    ext, kind = sniff_media(raw[:16])
    if kind != "image" or ext not in ("jpg", "png", "webp"):
        raise ApiError(400, "That isn't a photo")
    name, thumb = f"note-{nid}.jpg", f"note-{nid}-t.jpg"
    src = MEDIA_DIR / f"note-{nid}.part.{ext}"
    src.write_bytes(raw)
    try:
        if not video_tools():
            if ext != "jpg":
                raise ApiError(400, "Without ffmpeg on the server, captures must be JPEG")
            src.replace(MEDIA_DIR / name)
            return name, name
        sq = f"scale={NOTE_SIZE}:{NOTE_SIZE}:force_original_aspect_ratio=decrease"
        for out, vf, q in ((name, sq, "2"), (thumb, "scale=320:-2", "4")):
            subprocess.run([FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
                            "-frames:v", "1", "-map_metadata", "-1", "-vf", vf, "-q:v", q, "-update", "1",
                            str(MEDIA_DIR / out)], capture_output=True, timeout=60, check=True)
        return name, thumb
    except subprocess.SubprocessError:
        raise ApiError(400, "That photo couldn't be read. Try again.") from None
    finally:
        src.unlink(missing_ok=True)


def add_note(raw, name="", archive_ok=False, device="", now=None):
    nid = secrets.token_hex(6)
    file, thumb = save_note_image(raw, nid)
    with DB_LOCK:
        spot = next_spot()
        if spot is None:
            for f in {file, thumb}:
                (MEDIA_DIR / f).unlink(missing_ok=True)
            raise ApiError(409, "The wall is full. Add rows or columns in the admin page (Post-it wall).")
        DB.execute("INSERT INTO notes (id, row, col, name, archive_ok, file, thumb, device, ts) VALUES (?,?,?,?,?,?,?,?,?)",
                   (nid, spot[0], spot[1], strip_html(name)[:60].strip(), 1 if archive_ok else 0, file, thumb,
                    device[:40], now or time.time()))
        DB.commit()
        r = DB.execute("SELECT * FROM notes WHERE id=?", (nid,)).fetchone()
    return note_public(r)


def remove_note(nid, removed=True):
    """Off the digital wall (its spot goes to the next capture). Kept, so it can be put back while its spot is free."""
    with DB_LOCK:
        r = DB.execute("SELECT * FROM notes WHERE id=?", (nid,)).fetchone()
        if not r:
            raise ApiError(404, "No such note")
        if not removed and DB.execute("SELECT 1 FROM notes WHERE removed=0 AND row=? AND col=? AND id!=?",
                                      (r["row"], r["col"], nid)).fetchone():
            raise ApiError(409, f"Spot {spot_label(r['row'], r['col'])} has been given to another note since.")
        DB.execute("UPDATE notes SET removed=? WHERE id=?", (1 if removed else 0, nid))
        DB.commit()


def notes_status():
    with DB_LOCK:
        n = DB.execute("SELECT COUNT(*) FROM notes WHERE removed=0").fetchone()[0]
        spot = next_spot()
    ns = notes_settings()
    return {"count": n, "spots": ns["rows"] * ns["cols"], "next": spot_label(*spot) if spot else None}


def notes_admin():
    with DB_LOCK:
        rows = DB.execute("SELECT * FROM notes ORDER BY ts DESC").fetchall()
    out = []
    counts = reaction_counts("note:")
    for r in rows:
        p = note_public(r)
        p.update(removed=bool(r["removed"]), archive_ok=bool(r["archive_ok"]), device=r["device"],
                 reactions=counts.get("note:" + r["id"]))
        out.append(p)
    return dict(notes_status(), notes=out, settings=notes_settings(), key=capture_key())


def reaction_counts(prefix=""):
    """{item: [count of each reaction]} for the items starting with `prefix`."""
    with DB_LOCK:
        rows = DB.execute("SELECT item, kind, COUNT(*) n FROM reactions WHERE item LIKE ? AND item != '' GROUP BY item, kind",
                          (prefix + "%",)).fetchall()
    out = {}
    for r in rows:
        if 0 <= r["kind"] < REACTION_COUNT:
            out.setdefault(r["item"], [0] * REACTION_COUNT)[r["kind"]] += r["n"]
    return out


def reaction_item_ref(item):
    """For the CSV: where to find it in the admin page. (reel or wall, row number in that reel, original file name)"""
    if item.startswith("poster:") and not item.startswith("poster:v:"):
        with DB_LOCK:
            r = DB.execute("SELECT id, reel, original_name FROM posters WHERE id=?", (item[7:],)).fetchone()
            if not r:
                return ("", "", "")
            ids = [x[0] for x in DB.execute("SELECT id FROM posters WHERE reel=? ORDER BY position, created_at", (r["reel"],))]
        return (REELS.get(r["reel"], REELS["posters"])["title"], ids.index(r["id"]) + 1, r["original_name"] or "")
    if item.startswith("poster:v:"):
        return ("Tagged video", "", "")
    if item.startswith("note:") or item == "notes":
        with DB_LOCK:
            r = DB.execute("SELECT row, col FROM notes WHERE id=?", (item[5:],)).fetchone() if item != "notes" else None
        return ("Post-it wall", spot_label(r["row"], r["col"]) if r else "", "")
    if item == "moment":
        return ("Moment", "", "")
    return ("Wall post", "", "") if item else ("", "", "")


def reactions_report(limit=15):
    with DB_LOCK:
        total = DB.execute("SELECT COUNT(DISTINCT ts) FROM reactions").fetchone()[0]
        rows = DB.execute("SELECT item, kind, COUNT(*) n FROM reactions WHERE item != '' GROUP BY item, kind").fetchall()
    items = {}
    for r in rows:
        x = items.setdefault(r["item"], [0] * REACTION_COUNT)
        if 0 <= r["kind"] < REACTION_COUNT:
            x[r["kind"]] += r["n"]
    top = sorted(items.items(), key=lambda kv: -sum(kv[1]))[:limit]
    return {"total": total, "items": [dict(reaction_item_info(it), item=it, by_kind=k, count=sum(k)) for it, k in top]}


def reactions_since(since, now=None):
    """The reactions after `since` from the last 10 seconds (at most 60: a flood is thinned out)."""
    now = time.time() if now is None else now
    with REACT_LOCK:
        seq = REACT_STATE["seq"]
        if since is None or since > seq:
            return {"seq": seq, "items": []}       # a screen that just started doesn't replay the past
        items = [k for s, t, k in REACT_LOG if s > since and now - t < 10]
    if len(items) > 60:
        items = items[::max(2, len(items) // 60)][:60]
    return {"seq": seq, "items": items}


def run_ffmpeg(cmd, seconds, report, timeout):
    """subprocess.run(cmd, check=True) for an ffmpeg command, calling report(percent) as it goes. `seconds`: how
    long the output will be (what 100% is)."""
    if not seconds or seconds <= 0:
        return subprocess.run(cmd, capture_output=True, timeout=timeout, check=True, preexec_fn=nice)
    cmd = [cmd[0], "-progress", "pipe:1", "-nostats"] + list(cmd[1:])
    timed_out = []
    with tempfile.TemporaryFile() as err:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL, preexec_fn=nice)
        killer = threading.Timer(timeout, lambda: (timed_out.append(1), p.kill()))
        killer.start()
        try:
            for line in p.stdout:
                k, _, v = line.decode("ascii", "replace").strip().partition("=")
                if k in ("out_time_us", "out_time_ms") and v.isdigit():      # both are microseconds
                    report(max(0, min(99, int(int(v) / 1e6 / seconds * 100))))
            p.wait()
        finally:
            killer.cancel()
            p.stdout.close()
        if timed_out:
            raise subprocess.TimeoutExpired(cmd, timeout)
        if p.returncode:
            err.seek(0)
            raise subprocess.CalledProcessError(p.returncode, cmd, stderr=err.read())


def video_job(fn, *args):
    """Run fn while holding the one video slot, counting it so moderators can see what's in the works."""
    with VIDEO_JOBS_LOCK:
        VIDEO_JOBS["queued"] += 1
    try:
        with VIDEO_LOCK:
            try:
                return fn(*args)
            finally:
                VIDEO_JOBS["progress"] = None
    finally:
        with VIDEO_JOBS_LOCK:
            VIDEO_JOBS["queued"] -= 1


def hls_best_variant(playlist_url, max_long_side=VIDEO_COPY_LONG_SIDE):
    """Pick the largest stream up to 1080p from an HLS master playlist (Bluesky serves video as HLS)."""
    raw, _ = http_request(playlist_url, timeout=20, max_bytes=256 * 1024)
    text = raw.decode("utf-8", "replace")
    best, best_px, lines = None, -1, text.splitlines()
    for i, line in enumerate(lines):
        if not line.startswith("#EXT-X-STREAM-INF"):
            continue
        uri = next((l.strip() for l in lines[i + 1:] if l.strip() and not l.startswith("#")), None)
        m = re.search(r"RESOLUTION=(\d+)x(\d+)", line)
        w, h = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
        if uri and max(w, h) <= max_long_side and w * h > best_px:
            best, best_px = urllib.parse.urljoin(playlist_url, uri), w * h
    return best or playlist_url   # not a master playlist: use it as it is


def fetch_video(item, key, max_seconds, sound=False):
    """Download a source's video and convert it. Returns the media file name, or None to fall back."""
    if item.get("video_hls"):
        host = urllib.parse.urlsplit(item["video_hls"]).hostname or ""
        if not (host == "bsky.app" or host.endswith(".bsky.app")):
            return None
        url = hls_best_variant(item["video_hls"])
        return video_job(convert_video, url, key, max_seconds, "https,tls,tcp,crypto,hls,file", sound)
    with tempfile.NamedTemporaryFile(dir=DATA_DIR, suffix=".download") as f:
        req = urllib.request.Request(item["media_url"], headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        size, head = 0, b""
        with urllib.request.urlopen(req, timeout=60) as resp:
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                head = head or chunk[:16]
                size += len(chunk)
                if size > MAX_SOURCE_VIDEO_BYTES:
                    raise ValueError(f"video larger than {MAX_SOURCE_VIDEO_BYTES // 1048576} MB")
                f.write(chunk)
        f.flush()
        if sniff_media(head)[1] != "video":
            return None
        return video_job(convert_video, f.name, key, max_seconds, "file", sound)


def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ---------------------------------------------------------------- database

DB_LOCK = threading.RLock()
DB = None


def db_init():
    global DB
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    for left in list((DATA_DIR / "incoming").glob("*.upload")) + list(MEDIA_DIR.glob("*.part*")):
        left.unlink(missing_ok=True)   # half-finished uploads or conversions from before a restart
    DB = sqlite3.connect(DB_PATH, check_same_thread=False)
    DB.row_factory = sqlite3.Row
    with DB_LOCK:
        DB.execute("PRAGMA journal_mode=WAL")
        DB.executescript(
            """
            CREATE TABLE IF NOT EXISTS posts (
                id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                source_id TEXT NOT NULL,
                hashtag TEXT,
                author_name TEXT, author_handle TEXT, author_avatar TEXT,
                text TEXT, permalink TEXT,
                media_type TEXT DEFAULT 'none',
                media_url TEXT, media_local TEXT, media_count INTEGER DEFAULT 0,
                created_at TEXT, fetched_at TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                pinned INTEGER NOT NULL DEFAULT 0,
                flagged INTEGER NOT NULL DEFAULT 0,
                flag_reason TEXT,
                moderated_at TEXT
            );
            CREATE INDEX IF NOT EXISTS posts_status ON posts(status, created_at);

            CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK (id = 1), value TEXT);
            CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS reactions (        -- each tap, and what a reaction screen showed then
                ts REAL, kind INTEGER, screen TEXT, item TEXT
            );
            CREATE INDEX IF NOT EXISTS reactions_item ON reactions(item);
            CREATE TABLE IF NOT EXISTS notes (           -- the post-it wall: one drawing, its spot on the grid
                id TEXT PRIMARY KEY,
                row INTEGER NOT NULL, col INTEGER NOT NULL,
                name TEXT NOT NULL DEFAULT '',
                archive_ok INTEGER NOT NULL DEFAULT 0,
                file TEXT, thumb TEXT,
                device TEXT NOT NULL DEFAULT '',
                ts REAL NOT NULL,
                removed INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS blocked_authors (
                source TEXT, handle TEXT, created_at TEXT, PRIMARY KEY (source, handle)
            );
            CREATE TABLE IF NOT EXISTS posters (
                id TEXT PRIMARY KEY,
                position INTEGER NOT NULL DEFAULT 0,
                designer TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
                file TEXT, still TEXT, original_name TEXT,
                width INTEGER, height INTEGER, seconds REAL,
                status TEXT NOT NULL DEFAULT 'processing',   -- processing, ready, failed
                message TEXT NOT NULL DEFAULT '',            -- what was done to it, or why it failed
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT
            );
            """
        )
        cols = {c[1] for c in DB.execute("PRAGMA table_info(posts)")}
        # archive_ok: the guest's answer to "keep it in the afterglow" (1/0; NULL = not asked, e.g. social posts)
        # archive_hide: a moderator left it out of the afterglow
        if "archive_ok" not in cols:
            DB.execute("ALTER TABLE posts ADD COLUMN archive_ok INTEGER")
        if "archive_hide" not in cols:
            DB.execute("ALTER TABLE posts ADD COLUMN archive_hide INTEGER NOT NULL DEFAULT 0")
        # deleting: status 'deleted' (can still be undone) then 'gone' (text, names and files wiped). The row itself
        # stays, so the next hashtag check doesn't bring the post back into Pending.
        pcols = {c[1] for c in DB.execute("PRAGMA table_info(posters)")}
        if "reel" not in pcols:          # which reel: posters or projector
            DB.execute("ALTER TABLE posters ADD COLUMN reel TEXT NOT NULL DEFAULT 'posters'")
        if "kind" not in pcols:          # video or image
            DB.execute("ALTER TABLE posters ADD COLUMN kind TEXT NOT NULL DEFAULT 'video'")
        if "has_audio" not in pcols:
            DB.execute("ALTER TABLE posters ADD COLUMN has_audio INTEGER NOT NULL DEFAULT 0")
        if "prev_status" not in cols:
            DB.execute("ALTER TABLE posts ADD COLUMN prev_status TEXT")
        if "deleted_ts" not in cols:
            DB.execute("ALTER TABLE posts ADD COLUMN deleted_ts REAL")
        if "media_error" not in cols:
            DB.execute("ALTER TABLE posts ADD COLUMN media_error TEXT")   # why a source's video couldn't be saved
        DB.execute("UPDATE posters SET status='failed', message='The server restarted while getting it ready. Upload it again.' "
                   "WHERE status='processing'")
        DB.commit()


def state_get(key, default=None):
    """Small pieces of live state (the current moment, milestones), kept apart from the settings form."""
    with DB_LOCK:
        row = DB.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def state_set(key, value):
    with DB_LOCK:
        DB.execute("INSERT OR REPLACE INTO state (key, value) VALUES (?, ?)", (key, json.dumps(value)))
        DB.commit()


def in_afterglow(r, settings):
    """Whether an approved post goes into the afterglow archive."""
    if r["archive_hide"]:
        return False
    if r["source"] == "submit":
        return r["archive_ok"] == 1
    return bool(settings.get("afterglow_social", True))


def get_settings():
    with DB_LOCK:
        row = DB.execute("SELECT value FROM settings WHERE id=1").fetchone()
    return deep_merge(DEFAULT_SETTINGS, json.loads(row["value"]) if row else {})


def save_settings(s):
    with DB_LOCK:
        DB.execute("INSERT OR REPLACE INTO settings (id, value) VALUES (1, ?)", (json.dumps(s),))
        DB.commit()


def public_post(r):
    media = None
    if r["media_local"]:
        media = "/media/" + r["media_local"]
    elif r["media_url"] and r["media_type"] == "image" and r["source"] != "instagram":
        # a photo that couldn't be saved: its link (Instagram's links expire and won't load on other sites)
        media = r["media_url"]
    poster = None   # video: still frame (.jpg); voice message: animated waveform (.gif)
    if r["media_local"] and r["media_type"] in ("video", "audio"):
        still = r["media_local"].rsplit(".", 1)[0] + (".jpg" if r["media_type"] == "video" else ".gif")
        if (MEDIA_DIR / still).is_file():
            poster = "/media/" + still
    return {
        "id": r["id"], "source": r["source"],
        "author_name": r["author_name"] or "", "author_handle": r["author_handle"] or "",
        "text": r["text"] or "", "media_type": r["media_type"] if media else "none", "media": media, "poster": poster,
        "media_count": r["media_count"], "created_at": r["created_at"], "pinned": bool(r["pinned"]),
    }


def admin_post(r):
    p = public_post(r)
    p.update({
        "status": r["status"], "flagged": bool(r["flagged"]), "flag_reason": r["flag_reason"] or "",
        "permalink": r["permalink"] or "", "hashtag": r["hashtag"] or "", "author_avatar": r["author_avatar"] or "",
        "fetched_at": r["fetched_at"], "moderated_at": r["moderated_at"], "media_remote": r["media_url"] or "",
        "archive_ok": r["archive_ok"], "archive_hide": bool(r["archive_hide"]),
        "media_error": r["media_error"] or "",
    })
    return p


def is_blocked(source, handle):
    if not handle:
        return False
    with DB_LOCK:
        return DB.execute("SELECT 1 FROM blocked_authors WHERE source=? AND lower(handle)=lower(?)",
                          (source, handle)).fetchone() is not None


def blocked_word_hit(text, settings):
    words = [w.strip().lower() for w in re.split(r"[,\n]", settings.get("blocked_words", "")) if w.strip()]
    low = (text or "").lower()
    for w in words:
        if re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", low):
            return w
    return None


def post_exists(pid):
    with DB_LOCK:
        return DB.execute("SELECT 1 FROM posts WHERE id=?", (pid,)).fetchone() is not None


VIDEO_RETRIES = {}     # post id -> attempts so far, for source videos that couldn't be saved
VIDEO_RETRY_MAX = 3


def is_source_video(item):
    return bool(item.get("video_hls") or (item.get("media_url") and item.get("media_type") == "video"))


def save_source_video(item, pid, settings):
    """(file name, None) if the video was saved and converted, else (None, why)."""
    if not video_tools():
        return None, "ffmpeg isn't installed on the server"
    try:
        name = fetch_video(item, pid, source_video_seconds(settings),
                           bool(settings["sources"]["submit"].get("video_sound", True)))
        return (name, None) if name else (None, "the link didn't give a video file")
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if "HTTP Error 403" in msg or "HTTP Error 410" in msg or "expired" in msg.lower():
            msg = "the video link had expired or was refused (" + msg[:80] + ")"
        log(f"video failed for {pid}: {msg}")
        return None, msg[:240]


def retry_video(pid, item, settings):
    """A post already here whose video wasn't saved: try again with the fresh link from this check, a few times."""
    with DB_LOCK:
        row = DB.execute("SELECT media_error, status FROM posts WHERE id=?", (pid,)).fetchone()
    if not row or not row["media_error"] or row["status"] not in ("pending", "approved") or not is_source_video(item):
        return
    n = VIDEO_RETRIES.get(pid, 0)
    if n >= VIDEO_RETRY_MAX:
        return
    VIDEO_RETRIES[pid] = n + 1
    name, why = save_source_video(item, pid, settings)
    with DB_LOCK:
        if name:
            DB.execute("UPDATE posts SET media_local=?, media_type='video', media_error=NULL WHERE id=?", (name, pid))
            log(f"video saved for {pid} on try {n + 2}")
        else:
            DB.execute("UPDATE posts SET media_error=? WHERE id=?",
                       (f"{why} (tried {n + 2} times" + (", gave up)" if n + 1 >= VIDEO_RETRY_MAX else ", trying again)"), pid))
        DB.commit()


def ingest(item, settings, fetch_media=True):
    """Insert a normalized post from a source. Returns True if new."""
    pid = f"{item['source']}:{item['source_id']}"
    if post_exists(pid):
        if fetch_media:
            retry_video(pid, item, settings)
        return False
    status, flagged, reasons = "pending", 0, []
    if item.get("flag_reason"):
        flagged = 1
        reasons.append(item["flag_reason"])
    hit = blocked_word_hit(item.get("text", "") + " " + item.get("author_name", ""), settings)
    if hit:
        flagged = 1
        reasons.append(f'contains blocked word "{hit}"')
    if is_blocked(item["source"], item.get("author_handle")):
        status = "rejected"
        reasons.append("author is blocked")
    media_local, media_type, media_error = None, item.get("media_type", "none"), None
    if item.get("media_local"):
        media_local = item["media_local"]
    elif fetch_media and status != "rejected" and is_source_video(item):
        media_local, media_error = save_source_video(item, pid, settings)
        if media_local:
            media_type = "video"
        else:
            # Not the raw video (if it couldn't be converted, it won't play on the screens either): its still image,
            # if the network sent one, else the caption alone. Later checks try the video again.
            media_type = "none"
            # its still frame: Instagram sends it as poster_url; Bluesky's media_url already is the still
            still = item.get("poster_url") or (item.get("media_url") if item.get("media_type") == "image" else None)
            if still:
                media_local, kind = download_media(still, pid)
                media_type = kind or ("image" if item.get("media_type") == "image" else "none")
            media_error = (media_error or "the video couldn't be saved") + " (trying again at the next checks)"
    elif item.get("media_url") and fetch_media and status != "rejected":
        media_local, kind = download_media(item["media_url"], pid)
        if kind:
            media_type = kind
    with DB_LOCK:
        cur = DB.execute(
            """INSERT OR IGNORE INTO posts (id, source, source_id, hashtag, author_name, author_handle, author_avatar,
               text, permalink, media_type, media_url, media_local, media_count, created_at, fetched_at,
               status, flagged, flag_reason, moderated_at, archive_ok, media_error)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (pid, item["source"], item["source_id"], item.get("hashtag") or settings["hashtag"],
             item.get("author_name", ""), item.get("author_handle", ""), item.get("author_avatar", ""),
             item.get("text", ""), item.get("permalink", ""), media_type if (media_local or item.get("media_url")) else "none",
             item.get("media_url"), media_local, item.get("media_count", 1 if media_local else 0),
             norm_iso(item.get("created_at")), now_iso(), status, flagged, "; ".join(reasons) or None,
             now_iso() if status == "rejected" else None,
             (1 if item["archive_ok"] else 0) if item.get("archive_ok") is not None else None, media_error),
        )
        DB.commit()
        return cur.rowcount > 0


# ---------------------------------------------------------------- sources

SOURCE_STATUS = {}  # name -> {"last_run", "ok", "message", "new"}


def max_audio_seconds(settings):
    try:
        return max(5, min(180, int(settings["sources"]["submit"].get("max_audio_seconds") or 60)))
    except (TypeError, ValueError):
        return 60


def max_upload_bytes(settings):
    """Largest video or recording a phone may send (Settings; at most MAX_VIDEO_UPLOAD_BYTES, which nginx allows).
    Lower it to keep big phone videos off a busy Wi-Fi: the upload page checks before sending anything."""
    try:
        mb = max(10, min(MAX_VIDEO_UPLOAD_BYTES // 1048576, int(settings["sources"]["submit"].get("max_video_mb") or 200)))
    except (TypeError, ValueError):
        mb = MAX_VIDEO_UPLOAD_BYTES // 1048576
    return mb * 1048576


def max_video_seconds(settings):
    try:
        return max(3, min(60, int(settings["sources"]["submit"].get("max_video_seconds") or 20)))
    except (TypeError, ValueError):
        return 20


def tag_in(text, tag, extra_tags=()):
    t = tag.lower()
    if t in [x.lower().lstrip("#") for x in extra_tags]:
        return True
    return re.search(r"#" + re.escape(t) + r"(?!\w)", (text or "").lower()) is not None


SOURCE_WARNINGS = {}  # name -> list of problems that did not stop the whole source


def fetch_mastodon(cfg, tag):
    out, seen, problems = [], set(), []
    servers = [i.strip().replace("https://", "").strip("/") for i in cfg.get("instances", "").split(",") if i.strip()]
    if not servers:
        raise RuntimeError("List at least one Mastodon server, e.g. mastodon.social")
    for inst in servers:
        try:
            data = http_json(f"https://{inst}/api/v1/timelines/tag/{urllib.parse.quote(tag)}?limit=40")
        except Exception as e:  # noqa: BLE001 - one server failing must not stop the others
            msg = str(e)
            if "HTTP 401" in msg or "HTTP 403" in msg or "HTTP 422" in msg:
                msg = "this server only shows hashtag feeds to logged-in users; remove it or try another"
            problems.append(f"{inst}: {msg[:140]}")
            continue
        for s in data:
            if s.get("reblog") or s.get("visibility") not in ("public", "unlisted"):
                continue
            uri = s.get("uri") or s.get("url")
            if uri in seen:
                continue
            seen.add(uri)
            media = [m for m in s.get("media_attachments", []) if m.get("type") in ("image", "gifv", "video")]
            acct = s.get("account", {})
            handle = acct.get("acct", "")
            if handle and "@" not in handle:
                handle += "@" + inst
            first = media[0] if media else None
            out.append({
                "source": "mastodon", "source_id": hashlib.sha1(uri.encode()).hexdigest()[:20],
                "author_name": acct.get("display_name") or acct.get("username", ""),
                "author_handle": "@" + handle if handle else "",
                "author_avatar": acct.get("avatar_static", ""),
                "text": strip_html(s.get("content", "")),
                "permalink": s.get("url") or uri,
                "media_url": first.get("url") if first else None,
                "poster_url": first.get("preview_url") if first and first["type"] != "image" else None,
                "media_type": ("video" if first and first["type"] != "image" else "image") if first else "none",
                "media_count": len(media),
                "created_at": s.get("created_at"),
                "flag_reason": "author marked as sensitive" if s.get("sensitive") else (
                    f'content warning: {s["spoiler_text"]}' if s.get("spoiler_text") else None),
            })
    if problems and len(problems) == len(servers):
        raise RuntimeError("; ".join(problems))
    SOURCE_WARNINGS["mastodon"] = problems
    return out


_BSKY = {"jwt": None, "at": 0, "key": None}
BSKY_FLAG_LABELS = {"porn", "sexual", "nudity", "graphic-media", "gore", "!warn", "!hide"}


def bsky_token(cfg):
    key = (cfg.get("handle"), cfg.get("app_password"))
    if _BSKY["jwt"] and _BSKY["key"] == key and time.time() - _BSKY["at"] < 3600:
        return _BSKY["jwt"]
    res = http_json("https://bsky.social/xrpc/com.atproto.server.createSession",
                    data={"identifier": cfg["handle"].lstrip("@"), "password": cfg["app_password"]})
    _BSKY.update(jwt=res["accessJwt"], at=time.time(), key=key)
    return _BSKY["jwt"]


def fetch_bluesky(cfg, tag):
    q = urllib.parse.urlencode({"q": "#" + tag, "sort": "latest", "limit": 50})
    if cfg.get("handle") and cfg.get("app_password"):
        data = http_json(f"https://bsky.social/xrpc/app.bsky.feed.searchPosts?{q}",
                         headers={"Authorization": "Bearer " + bsky_token(cfg)})
    else:
        # Without an account. Bluesky has restricted anonymous search before; an app password is more reliable.
        data = http_json(f"https://api.bsky.app/xrpc/app.bsky.feed.searchPosts?{q}")
    out = []
    for p in data.get("posts", []):
        rec = p.get("record", {})
        text = rec.get("text", "")
        if not tag_in(text, tag, rec.get("tags", [])):
            continue
        author = p.get("author", {})
        rkey = p.get("uri", "").rsplit("/", 1)[-1]
        embed = p.get("embed") or {}
        if embed.get("$type", "").startswith("app.bsky.embed.recordWithMedia"):
            embed = embed.get("media") or {}
        et = embed.get("$type", "")
        media_url, mtype, count = None, "none", 0
        if et.startswith("app.bsky.embed.images") and embed.get("images"):
            media_url, mtype, count = embed["images"][0].get("fullsize"), "image", len(embed["images"])
        video_hls = None
        if et.startswith("app.bsky.embed.video") and embed.get("thumbnail"):
            # HLS video: converted to MP4 on the Pi when ffmpeg is there, else its poster frame is shown
            media_url, mtype, count, video_hls = embed["thumbnail"], "image", 1, embed.get("playlist")
        labels = {l.get("val") for l in (p.get("labels") or [])}
        bad = labels & BSKY_FLAG_LABELS
        out.append({
            "source": "bluesky", "source_id": hashlib.sha1(p["uri"].encode()).hexdigest()[:20],
            "author_name": author.get("displayName") or author.get("handle", ""),
            "author_handle": "@" + author.get("handle", ""),
            "author_avatar": author.get("avatar", ""),
            "text": text,
            "permalink": f"https://bsky.app/profile/{author.get('handle')}/post/{rkey}",
            "media_url": media_url, "media_type": mtype, "media_count": count, "video_hls": video_hls,
            "created_at": rec.get("createdAt") or p.get("indexedAt"),
            "flag_reason": f"Bluesky label: {', '.join(sorted(bad))}" if bad else None,
        })
    return out


_IG = {}
IG_NO_VIDEO = set()   # Instagram videos Meta sent without the video file (often Reels with licensed music)


def fetch_instagram(cfg, tag):
    if not (cfg.get("user_id") and cfg.get("access_token")):
        raise RuntimeError("Instagram needs a Business/Creator user ID and an access token")
    base = f"https://graph.facebook.com/{cfg.get('graph_version') or 'v23.0'}"
    tok = urllib.parse.quote(cfg["access_token"])
    uid = urllib.parse.quote(cfg["user_id"])
    hid = _IG.get(tag)
    if not hid:
        res = http_json(f"{base}/ig_hashtag_search?user_id={uid}&q={urllib.parse.quote(tag)}&access_token={tok}")
        if not res.get("data"):
            raise RuntimeError(f"Instagram has no hashtag #{tag}")
        hid = _IG[tag] = res["data"][0]["id"]
    fields = "id,caption,media_type,media_url,permalink,timestamp,children{media_type,media_url}"
    res = http_json(f"{base}/{hid}/recent_media?user_id={uid}&fields={urllib.parse.quote(fields)}&limit=50&access_token={tok}")
    out = []
    for m in res.get("data", []):
        url, mtype, count = m.get("media_url"), m.get("media_type"), 1
        if mtype == "VIDEO" and not url:
            IG_NO_VIDEO.add(m["id"])
        if mtype == "CAROUSEL_ALBUM":
            kids = (m.get("children") or {}).get("data", [])
            count = len(kids)
            if kids:
                url, mtype = kids[0].get("media_url"), kids[0].get("media_type")
        out.append({
            "source": "instagram", "source_id": m["id"],
            # The hashtag API does not reveal who posted; the permalink does.
            "author_name": "", "author_handle": "",
            "text": m.get("caption", ""), "permalink": m.get("permalink", ""),
            "media_url": url, "media_type": "video" if mtype == "VIDEO" else "image", "media_count": count,
            "created_at": m.get("timestamp"),
        })
    return out


STUDENTS_MAX = 60
# Meta allows an app like this about 200 Instagram requests an hour, shared by everything below. GradWall stays at 140:
IG_HASHTAG_CALLS_PER_HOUR = 90   # the hashtag search: 1 tag every minute, 3 tags each every 2 minutes, ...
STUDENT_CALLS_PER_HOUR = 50      # Business Discovery: 26 students, each about every half hour
IG_PAUSE_SECONDS = 20 * 60       # after Meta says "request limit reached": leave Instagram alone this long
IG_PACE = {"pause_until": 0.0, "next": {}}
STUDENT_PROBLEMS = {}            # username -> why it can't be read (cleared when it reads fine again)
_STUDENT_TURN = {"i": 0}
STUDENT_DEFAULT_HOURS = 48       # no start date: posts from the last 48 hours


def split_usernames(text):
    """Usernames from a pasted list: one per line or comma separated; '@ana.design' and profile links work too."""
    out = []
    for raw in re.split(r"[\s,;]+", text or ""):
        u = raw.strip()
        m = re.search(r"instagram\.com/([A-Za-z0-9._]+)", u)
        u = (m.group(1) if m else u).lstrip("@").strip("/").lower()
        if u and u not in out:
            out.append(u)
    return out


def student_since(cfg):
    d = (cfg.get("since") or "").strip()
    if d:
        return d + "T00:00:00"     # compared as text with Instagram's "2026-05-01T18:00:00+0000"
    return datetime.fromtimestamp(time.time() - STUDENT_DEFAULT_HOURS * 3600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def is_rate_limit(msg):
    m = re.search(r'"code":\s*(\d+)', msg)
    return (m and int(m.group(1)) in (4, 17, 32, 613)) or "request limit" in msg.lower()


def meta_error_words(msg):
    """Meta's error, in words a moderator can act on."""
    code, text = None, msg
    m = re.search(r"\{.*\}", msg, re.S)
    if m:
        try:
            err = json.loads(m.group(0)).get("error") or {}
            code, text = err.get("code"), err.get("error_user_msg") or err.get("message") or msg
        except ValueError:
            pass
    low = (text or "").lower()
    if code == 110 or "invalid user id" in low or "cannot find user" in low or "cannot be found" in low:
        return "not found, or not a public Creator/Business account (check the spelling and the account type)"
    if code == 190 or "access token" in low or "session has expired" in low:
        return "the Instagram access token has expired or is wrong: make a new one (docs/SOCIAL-SETUP.md, 4 C)"
    if code in (10, 200, 3) or "permission" in low or "not authorized" in low:
        return ("your Meta app isn't allowed to read other accounts yet: Business Discovery needs instagram_basic "
                f"and pages_read_engagement (App Review). Meta says: {text}"[:300])
    if code in (4, 17, 32, 613) or "limit" in low:
        return "Meta's request limit for now; it tries again by itself"
    return f"Meta says: {text}"[:300]


def fetch_students(cfg, tags):
    """A few students' accounts per check (in turn), so 26 accounts stay well inside Meta's hourly limit."""
    ig = get_settings()["sources"]["instagram"]
    if not (ig.get("user_id") and ig.get("access_token")):
        raise RuntimeError("Fill in the Instagram user ID and access token (in Instagram, above) first")
    names = split_usernames(cfg.get("usernames"))
    if not names:
        raise RuntimeError("List the students' Instagram usernames")
    per = max(1, round(STUDENT_CALLS_PER_HOUR * max(15, int(get_settings().get("poll_seconds") or 60)) / 3600))
    start = _STUDENT_TURN["i"] % len(names)
    turn = [names[(start + k) % len(names)] for k in range(min(per, len(names)))]
    _STUDENT_TURN["i"] = start + len(turn)
    base = f"https://graph.facebook.com/{ig.get('graph_version') or 'v23.0'}"
    media = "id,caption,media_type,media_url,thumbnail_url,permalink,timestamp,children{media_type,media_url,thumbnail_url}"
    since = student_since(cfg)
    out = []
    for name in turn:
        fields = f"business_discovery.username({name}){{username,name,profile_picture_url,media.limit(12){{{media}}}}}"
        try:
            res = http_json(f"{base}/{urllib.parse.quote(ig['user_id'])}?fields={urllib.parse.quote(fields)}"
                            f"&access_token={urllib.parse.quote(ig['access_token'])}")
        except Exception as e:  # noqa: BLE001 - one student's account must not stop the others
            if is_rate_limit(str(e)):
                IG_PACE["pause_until"] = time.time() + IG_PAUSE_SECONDS
                break      # don't spend the rest of this round on refusals; the account isn't at fault
            STUDENT_PROBLEMS[name] = meta_error_words(str(e))
            continue
        STUDENT_PROBLEMS.pop(name, None)
        bd = res.get("business_discovery") or {}
        handle = "@" + (bd.get("username") or name)
        for m in (bd.get("media") or {}).get("data", []):
            if (m.get("timestamp") or "") < since:
                continue
            caption = m.get("caption", "")
            if cfg.get("tag_only") and not any(tag_in(caption, t) for t in tags):
                continue
            mtype, url, thumb, count = m.get("media_type"), m.get("media_url"), m.get("thumbnail_url"), 1
            if mtype == "CAROUSEL_ALBUM":
                kids = (m.get("children") or {}).get("data", [])
                count = len(kids)
                if kids:
                    mtype, url, thumb = kids[0].get("media_type"), kids[0].get("media_url"), kids[0].get("thumbnail_url")
            if mtype == "VIDEO" and not url:
                IG_NO_VIDEO.add(m["id"])
                url, mtype = thumb, "IMAGE"        # no video from Meta: show its still frame
            out.append({
                # the same id as the hashtag search would give, so a post found both ways comes in once
                "source": "instagram", "source_id": m["id"],
                "author_name": bd.get("name") or bd.get("username") or name, "author_handle": handle,
                "author_avatar": bd.get("profile_picture_url", ""),
                "text": caption, "permalink": m.get("permalink", ""),
                "media_url": url, "media_type": "video" if mtype == "VIDEO" else "image", "media_count": count,
                "poster_url": thumb if mtype == "VIDEO" else None,   # if the video can't be converted, its still frame
                "created_at": m.get("timestamp"), "hashtag": next((t for t in tags if tag_in(caption, t)), "") or None,
            })
    # A post the hashtag search found first has no name (that API doesn't say who posted): credit it now.
    with DB_LOCK:
        DB.executemany("UPDATE posts SET author_name=?, author_handle=?, author_avatar=COALESCE(author_avatar, ?) "
                       "WHERE id=? AND COALESCE(author_handle, '')=''",
                       [(it["author_name"], it["author_handle"], it["author_avatar"], f"instagram:{it['source_id']}")
                        for it in out])
        DB.commit()
    bad = [n for n in names if n in STUDENT_PROBLEMS]
    why = {}
    for n in bad:
        why.setdefault(STUDENT_PROBLEMS[n], []).append("@" + n)
    note = f"{len(names)} accounts, checked {len(turn)} just now (each about every {max(1, round(len(names) / len(turn) * int(get_settings().get('poll_seconds') or 60) / 60))} min)"
    SOURCE_WARNINGS["students"] = [f"can't read {', '.join(who)}: {reason}" for reason, who in why.items()]
    SOURCE_NOTES["students"] = note
    return out


fetch_students.all_tags = True   # one call with every tag, not one call per tag
SOURCE_NOTES = {}

FETCHERS = {"mastodon": fetch_mastodon, "bluesky": fetch_bluesky, "instagram": fetch_instagram,
            "students": fetch_students}
POLL_NOW = threading.Event()


def poll_once():
    settings = get_settings()
    tags = search_tags(settings)
    if not tags:
        return
    for name, fn in FETCHERS.items():
        cfg = settings["sources"].get(name, {})
        if not cfg.get("enabled"):
            SOURCE_STATUS.pop(name, None)
            continue
        ig = name in ("instagram", "students")
        if ig and time.time() < IG_PACE["pause_until"]:
            until = datetime.fromtimestamp(IG_PACE["pause_until"]).strftime("%H:%M")
            SOURCE_STATUS[name] = {"last_run": now_iso(), "ok": False, "new": 0,
                                   "message": f"Meta's hourly request limit was reached: Instagram is paused until {until}, "
                                              "then checks less often. Nothing to do."}
            continue
        if ig and time.time() < IG_PACE["next"].get(name, 0):
            continue       # not this source's turn yet (it keeps its last status)
        if name == "instagram":
            IG_PACE["next"][name] = time.time() + 3600 * len(tags) / IG_HASHTAG_CALLS_PER_HOUR - 5
        found = new = 0
        problems, seen = [], set()
        for tag in ([tags] if getattr(fn, "all_tags", False) else tags):   # each tag on its own: one failing
            try:                                                           # doesn't stop the others
                SOURCE_WARNINGS[name] = []
                items = fn(cfg, tag)
                if isinstance(tag, list):
                    tag = tags[0]
                for it in items:
                    it.setdefault("hashtag", tag)
                    seen.add(f"{it['source']}:{it['source_id']}")
                n = sum(1 for it in items if ingest(it, settings))
                found, new = found + len(items), new + n
                problems += [(f"#{tag}: " if len(tags) > 1 and not getattr(fn, "all_tags", False) else "") + w
                             for w in SOURCE_WARNINGS.get(name) or []]
                if n:
                    log(f"{name}: {n} new posts for #{tag}")
            except Exception as e:  # noqa: BLE001 - keep polling other tags and sources
                why = meta_error_words(str(e)) if ig and "graph.facebook.com" in str(e) else str(e)[:300]
                problems.append((f"#{tag}: " if len(tags) > 1 else "") + why)
                log(f"{name} failed for #{tag}: {e}")
                if ig and is_rate_limit(str(e)):
                    IG_PACE["pause_until"] = time.time() + IG_PAUSE_SECONDS
                    break      # the other tags would be refused too
        failed_all = len([p for p in problems if p]) >= len(tags) and not found
        msg = f"{found} found, {new} new" + (f" ({len(tags)} tags)" if len(tags) > 1 and name != "students" else "")
        if SOURCE_NOTES.get(name):
            msg = SOURCE_NOTES[name] + ": " + msg
        if name in ("instagram", "students") and IG_NO_VIDEO:
            no_video = len(IG_NO_VIDEO & {s.split(":", 1)[1] for s in seen})
            if no_video:
                msg += f" · {no_video} video{'s' if no_video != 1 else ''} without the video file (Instagram leaves it out, " \
                       "often for Reels with licensed music): caption only"
        kept = deleted_among(seen)
        if kept:
            msg += f" · {kept} of them you deleted, so they're kept out"
        if problems:
            msg = "; ".join(problems)[:300] if failed_all else msg + "; " + "; ".join(problems)
        if ig and time.time() < IG_PACE["pause_until"]:
            msg += " · Meta's hourly request limit was reached: Instagram pauses for 20 minutes, then checks less often"
        SOURCE_STATUS[name] = {"last_run": now_iso(), "ok": not problems, "new": new, "message": msg[:500]}


def poller():
    while True:
        try:
            poll_once()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        wait = max(15, int(get_settings().get("poll_seconds") or 60))
        POLL_NOW.wait(wait)
        POLL_NOW.clear()


def videos_open(s):
    sub = s["sources"]["submit"]
    return bool(sub.get("enabled") and sub.get("video", True) and video_tools())


def audio_open(s):
    sub = s["sources"]["submit"]
    return bool(sub.get("enabled") and sub.get("audio", True) and video_tools())


def booth_open(s):
    """The voice booth works even when the phone upload page is off (e.g. internal uploads only)."""
    return bool(s.get("booth_on", True) and s["sources"]["submit"].get("audio", True) and video_tools())


# The staff network (both network scripts use it). Only screens there can use the voice booth: guests'
# phones are on 10.43.0.x, and nginx sets X-Real-IP itself, so they can't claim otherwise.
STAFF_NET = ipaddress.ip_network("10.42.0.0/24")
BOOTH_LIMIT = 30          # booth messages per 10 minutes (phones: 6). One screen, a queue of guests.


def booth_why(s, ip):
    """Why the voice booth is closed for this screen (None = open), so the booth page can say exactly."""
    if not s.get("booth_on", True):
        return "off"
    if not s["sources"]["submit"].get("audio", True):
        return "audio_off"
    if not video_tools():
        return "no_ffmpeg"
    if not on_staff_network(ip):
        return "network"
    return None


def on_staff_network(ip):
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_loopback or a in STAFF_NET


def process_upload(path, item):
    """Background: convert a guest's video or voice message, then put the post in Pending.
    The uploaded file is always removed."""
    pid = "submit:" + item["source_id"]
    try:
        settings = get_settings()
        sub = settings["sources"]["submit"]
        if item["media_type"] == "audio":
            item["media_local"] = video_job(convert_audio, str(path), pid, max_audio_seconds(settings), settings["accent"])
        else:
            item["media_local"] = video_job(convert_video, str(path), pid, max_video_seconds(settings), "file",
                                            bool(sub.get("video_sound", True)))
        ingest(item, settings, fetch_media=False)
        log(f"{'voice message' if item['media_type'] == 'audio' else 'video'} ready for moderation ({pid})")
    except Exception as e:  # noqa: BLE001
        log(f"upload {pid} could not be converted: {e}")
    finally:
        Path(path).unlink(missing_ok=True)


# ---------------------------------------------------------------- the reels: posters and the projector
# Two reels, each managed in the admin page and played by its own screens, all together by the server's clock
# (server/reel.py), with turns of the live wall in between:
#   posters    the students' motion posters (1080 x 1920, with sound) on the screens opened with ?posters=1 (BrightSigns)
#   projector  1920 x 1080 images and videos (with sound) on the screens opened with ?reel=projector
# Uploads are checked and, if needed, converted so they play smoothly. Images are shown for a set time.

POSTER_MAX_BYTES = 500 * 1024 * 1024      # keep in step with client_max_body_size for /api/admin/posters/upload
POSTER_MAX_SECONDS = 120
POSTER_DEFAULT_SECONDS = 20               # without ffmpeg a video's length can't be read
IMAGE_DEFAULT_SECONDS = 10
POSTER_DELETE_DELAY = 30                  # a deleted item's file stays this long, for screens finishing it
REEL_LEAD = 7                             # changes reach every screen before they happen (the walls poll every 5 s)
REEL_LOCK = threading.Lock()
REELS = {
    "posters": {"w": 1080, "h": 1920, "ratio": "9:16", "sound": True, "copy_bps": 16_000_000, "maxrate": "12M",
                "settings": "reel", "state": "reel", "item": "poster", "screens": "poster screens",
                "title": "Poster reel"},
    # The projector is often a Pi: a little lighter, so it decodes 1080p smoothly. Sound plays on screens with ?sound=1.
    "projector": {"w": 1920, "h": 1080, "ratio": "16:9", "sound": True, "copy_bps": 12_000_000, "maxrate": "10M",
                  "settings": "reel_projector", "state": "reel_projector", "item": "slide", "screens": "projector",
                  "title": "Projector reel"},
}
POSTER_W, POSTER_H = REELS["posters"]["w"], REELS["posters"]["h"]


def reel_key(value):
    rk = str(value or "posters")
    if rk not in REELS:
        raise ApiError(400, "Unknown reel")
    return rk


def poster_public(r):
    return {"id": r["id"], "src": "/media/" + r["file"] if r["file"] else None,
            "still": "/media/" + r["still"] if r["still"] else None, "kind": r["kind"] or "video",
            "audio": bool(r["has_audio"]), "designer": r["designer"], "title": r["title"], "url": r["url"],
            "seconds": r["seconds"]}


def poster_admin(r):
    out = poster_public(r)
    out.update(status=r["status"], message=r["message"], enabled=bool(r["enabled"]), position=r["position"],
               original_name=r["original_name"] or "", width=r["width"], height=r["height"], created_at=r["created_at"],
               reel=r["reel"], progress=POSTER_PROGRESS.get(r["id"]))
    return out


def poster_update(pid, **fields):
    with DB_LOCK:
        DB.execute("UPDATE posters SET " + ", ".join(f"{k}=?" for k in fields) + " WHERE id=?", (*fields.values(), pid))
        DB.commit()


def poster_fps(st):
    try:
        n, _, d = (st.get("avg_frame_rate") or st.get("r_frame_rate") or "0/1").partition("/")
        return float(n) / float(d or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


def process_poster(path, pid, rk="posters", kind="video"):
    """Background: get an upload ready for its reel's screens. The upload is always removed."""
    if kind == "image":
        return process_reel_image(path, pid, rk)
    c = REELS[rk]
    W, H = c["w"], c["h"]
    path = Path(path)
    name, still = f"poster-{pid}.mp4", f"poster-{pid}.jpg"
    out, tmp = MEDIA_DIR / name, MEDIA_DIR / f"poster-{pid}.part.mp4"
    try:
        if not video_tools():
            path.replace(out)
            return poster_update(pid, status="ready", file=name, seconds=POSTER_DEFAULT_SECONDS,
                                 message="Not checked: ffmpeg isn't on the server, so it plays as uploaded, for 20 seconds.")
        info = ffprobe(str(path))
        st = video_stream(info)
        if not st:
            raise ValueError("There's no video in that file.")
        w, h = int(st.get("width") or 0), int(st.get("height") or 0)
        rot = stream_rotation(st)
        if rot in (90, 270):
            w, h = h, w
        dur = float((info.get("format") or {}).get("duration") or st.get("duration") or 0)
        if dur < 0.5:
            raise ValueError("That video is too short to show (under half a second).")
        fps, bps = poster_fps(st), video_bitrate(st, info)
        audio = next((x for x in info.get("streams", []) if x.get("codec_type") == "audio"), None)
        keep_sound = bool(c["sound"] and audio)
        notes = []
        copy = (st.get("codec_name") == "h264" and st.get("pix_fmt") in ("yuv420p", "yuvj420p") and rot == 0
                and 0 < w <= W and 0 < h <= H and abs(w / h - W / H) < 0.02
                and 0 < bps <= c["copy_bps"] and fps <= 60.5)       # the right shape already: smaller ones are scaled up
        cmd = [FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(path), "-t", str(POSTER_MAX_SECONDS),
               "-map", "0:v:0", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1"]
        if keep_sound:
            cmd += ["-map", "0:a:0"] + (["-c:a", "copy"] if audio.get("codec_name") == "aac" and copy else
                                        ["-af", LOUDNORM + ",aresample=48000", "-c:a", "aac", "-b:a", "192k", "-ac", "2"])
        else:
            cmd += ["-an"]
        if copy:
            cmd += ["-c:v", "copy"]
            notes.append("Plays as uploaded.")
        else:
            cmd += ["-vf", f"scale={W}:{H}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                           f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,format=yuv420p",
                    "-fpsmax", "60", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-maxrate", c["maxrate"],
                    "-bufsize", str(int(c["maxrate"][:-1]) * 2) + "M", "-profile:v", "high", "-level", "4.2"]
            why = []
            if st.get("codec_name") != "h264":
                why.append(f"it was {str(st.get('codec_name') or 'an unknown format').upper()}")
            if w > W or h > H:
                why.append(f"it was {w} × {h}")
            if bps > c["copy_bps"]:
                why.append(f"it was {bps / 1e6:.0f} Mbps")
            notes.append("Converted for the screens" + (f" ({', '.join(why)})" if why else "") + ".")
        if w and h and abs(w / h - W / H) > 0.02:
            notes.append(f"Not {c['ratio']}, so it has black bars." if not copy else
                         f"Not {c['ratio']}: the screens show it with black bars.")
        if dur > POSTER_MAX_SECONDS + 0.5:
            notes.append(f"Trimmed to {POSTER_MAX_SECONDS // 60} minutes.")
        if audio and not keep_sound:
            notes.append("Sound left out.")
        elif keep_sound:
            notes.append("With sound (on the screens set up with sound).")
        cmd += ["-movflags", "+faststart", "-f", "mp4", str(tmp)]
        POSTER_PROGRESS[pid] = 0
        run_ffmpeg(cmd, min(dur, POSTER_MAX_SECONDS), lambda pct: POSTER_PROGRESS.__setitem__(pid, pct), 3600)
        got = ffprobe(str(tmp))
        seconds = float((got.get("format") or {}).get("duration") or 0)
        if seconds < 0.5:
            raise ValueError("The converted video came out empty.")
        gst = video_stream(got) or {}
        has_audio = any(x.get("codec_type") == "audio" for x in got.get("streams", []))
        subprocess.run([FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-ss", str(min(1.0, seconds / 2)), "-i", str(tmp),
                        "-frames:v", "1", "-vf", "scale=360:-2", "-q:v", "4", "-update", "1", str(MEDIA_DIR / still)],
                       capture_output=True, timeout=120, check=True)
        tmp.replace(out)
        poster_update(pid, status="ready", file=name, still=still, seconds=round(seconds, 3), has_audio=int(has_audio),
                      width=int(gst.get("width") or w), height=int(gst.get("height") or h), message=" ".join(notes))
        log(f"{c['item']} {pid} ready ({seconds:.1f} s)")
    except subprocess.CalledProcessError as e:
        err = (e.stderr or b"").decode(errors="replace").strip()[-200:]
        poster_update(pid, status="failed", message="That video couldn't be read" + (f": {err}" if err else "."))
    except subprocess.TimeoutExpired:
        poster_update(pid, status="failed", message=f"Converting it took too long. Export it as H.264 MP4, {W} × {H}, and try again.")
    except (ValueError, OSError) as e:
        poster_update(pid, status="failed", message=str(e))
    finally:
        POSTER_PROGRESS.pop(pid, None)
        path.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)


POSTER_PROGRESS = {}    # poster id -> percent converted, while it's being converted (not yet: waiting its turn)


def process_reel_image(path, pid, rk):
    """An image for a reel: at most the screen's size, its hidden details (camera, location) removed.
    PNGs stay PNG (a see-through background shows black); everything else becomes JPEG."""
    c = REELS[rk]
    W, H = c["w"], c["h"]
    path = Path(path)
    with open(path, "rb") as f:
        ext = sniff_media(f.read(16))[0]
    out_ext = "png" if ext == "png" else "jpg"
    name, still = f"poster-{pid}.{out_ext}", f"poster-{pid}-still.jpg"
    tmp = MEDIA_DIR / f"poster-{pid}.part.{out_ext}"
    try:
        if not video_tools():
            if ext not in ("jpg", "png"):
                raise ValueError("Without ffmpeg on the server, only JPEG and PNG images can be used.")
            size = afterglow.image_size(path) or (0, 0)
            path.replace(MEDIA_DIR / name)
            return poster_update(pid, status="ready", file=name, still=name, seconds=IMAGE_DEFAULT_SECONDS,
                                 width=size[0], height=size[1], message="Shown as uploaded (ffmpeg isn't on the server).")
        info = ffprobe(str(path))
        st = video_stream(info) or {}
        w, h = int(st.get("width") or 0), int(st.get("height") or 0)
        if not (w and h):
            raise ValueError("That image couldn't be read.")
        vf = f"scale='min({W},iw)':'min({H},ih)':force_original_aspect_ratio=decrease"
        cmd = [FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(path), "-frames:v", "1",
               "-map_metadata", "-1", "-vf", vf] + (["-q:v", "2"] if out_ext == "jpg" else []) + ["-update", "1", str(tmp)]
        subprocess.run(cmd, capture_output=True, timeout=300, check=True, preexec_fn=nice)
        subprocess.run([FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-i", str(tmp), "-frames:v", "1",
                        "-vf", "scale=360:-2", "-q:v", "4", "-update", "1", str(MEDIA_DIR / still)],
                       capture_output=True, timeout=120, check=True)
        gst = video_stream(ffprobe(str(tmp))) or {}
        tmp.replace(MEDIA_DIR / name)
        notes = []
        if w > W or h > H:
            notes.append(f"Made smaller ({w} × {h} to fit {W} × {H}).")
        if abs(w / h - W / H) > 0.02:
            notes.append(f"Not {c['ratio']}: shown with black bars.")
        elif w < W * 0.75:
            notes.append(f"Only {w} × {h}: it may look soft on the screen. {W} × {H} is best.")
        poster_update(pid, status="ready", file=name, still=still, seconds=IMAGE_DEFAULT_SECONDS,
                      width=int(gst.get("width") or w), height=int(gst.get("height") or h), message=" ".join(notes))
        log(f"{c['item']} {pid} ready (image)")
    except subprocess.CalledProcessError:
        poster_update(pid, status="failed", message="That image couldn't be read. Export it as JPEG or PNG and try again.")
    except subprocess.TimeoutExpired:
        poster_update(pid, status="failed", message="That image took too long to get ready. Export it smaller and try again.")
    except (ValueError, OSError) as e:
        poster_update(pid, status="failed", message=str(e))
    finally:
        path.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)


def delete_poster_files(names):
    for n in set(names):
        if n:
            (MEDIA_DIR / n).unlink(missing_ok=True)


def reel_cycle(settings, rk="posters"):
    r = settings[REELS[rk]["settings"]]
    with DB_LOCK:
        rows = DB.execute("SELECT id, seconds, kind FROM posters WHERE status='ready' AND enabled=1 AND reel=? "
                          "ORDER BY position, created_at", (rk,)).fetchall()
    return reel.build_cycle([(x["id"], x["seconds"] or (IMAGE_DEFAULT_SECONDS if x["kind"] == "image" else POSTER_DEFAULT_SECONDS))
                             for x in rows], r.get("per_turn", 3), r.get("wall_seconds", 30),
                            lanes=reel_lanes(r, rk), videos=int(r.get("videos") or 0),
                            video_seconds=tagged_seconds(settings, rk))


def tagged_seconds(settings, rk="posters"):
    """The longest a tagged video plays in the reel (each turn lasts as long as its video, up to this)."""
    return max(10, min(120, int(settings[REELS[rk]["settings"]].get("video_seconds") or 120)))


def source_video_seconds(settings):
    """How much of a hashtag post's video is kept: the wall's length, or longer when a reel plays tagged videos."""
    longest = max_video_seconds(settings)
    for rk, c in REELS.items():
        r = settings[c["settings"]]
        if r.get("on") and int(r.get("videos") or 0):
            longest = max(longest, tagged_seconds(settings, rk))
    return longest


VIDEO_SECONDS = {}


def video_length(name):
    if name not in VIDEO_SECONDS:
        try:
            VIDEO_SECONDS[name] = float((ffprobe(str(MEDIA_DIR / name)).get("format") or {}).get("duration") or 0)
        except Exception:  # noqa: BLE001
            VIDEO_SECONDS[name] = 0.0
    return VIDEO_SECONDS[name]


def reel_lanes(r, rk):
    return 1 if rk == "projector" else max(1, min(4, int(r.get("lanes") or 1)))


# Tagged videos in the reel: every screen plays the same one, so the server picks each, in turn, and keeps the picks
# (and their lengths) in the reel's schedule


def pick_tagged_video(rk, settings, last):
    """The next approved video, after `last`, for every screen of reel `rk`: [post id, seconds], or [None, 0]."""
    with DB_LOCK:
        rows = DB.execute("SELECT id, media_local FROM posts WHERE status='approved' AND media_type='video' "
                          "AND media_local IS NOT NULL ORDER BY created_at, id").fetchall()
    rows = [(r["id"], video_length(r["media_local"])) for r in rows]
    rows = [x for x in rows if x[1] > 0]
    if not rows:
        return [None, 0]
    ids = [x[0] for x in rows]
    pid, secs = rows[(ids.index(last) + 1) % len(rows)] if last in ids else rows[0]
    return [pid, round(min(max(secs, reel.MIN_SECONDS), tagged_seconds(settings, rk)) + 0.5, 3)]


def fill_picks(st, settings, rk, now):
    """Choose the tagged videos for the coming turns (each lasts as long as its video), in turn."""
    for _ in range(12):
        segs = reel.segments(st, now, horizon=150)
        todo = next((x for x in segs if x["kind"] == "video" and reel.pick_key(x["start"]) not in (st.get("picks") or {})), None)
        if not todo:
            break
        picks = dict(st.get("picks") or {})
        last = st.get("last_pick")
        pick = pick_tagged_video(rk, settings, last)
        picks[reel.pick_key(todo["start"])] = pick
        st = dict(st, picks=picks, last_pick=pick[0] or last)
    return st


def tagged_public(r):
    p = public_post(r)
    who = p["author_name"] or ("@" + p["author_handle"] if p["author_handle"] else "")
    text = " ".join(p["text"].split())
    return {"id": "v:" + r["id"], "src": p["media"], "still": p["poster"], "kind": "video", "audio": True, "tagged": True,
            "designer": who, "title": text[:90] + ("…" if len(text) > 90 else ""), "url": "",
            "kicker": "#" + r["hashtag"] if r["hashtag"] else ""}


def reel_state(settings, rk="posters", now=None):
    """The reel's schedule, brought up to date with its items and settings (and saved if that changed it)."""
    now = time.time() if now is None else now
    key = REELS[rk]["state"]
    with REEL_LOCK:
        st = state_get(key)
        cycle = reel_cycle(settings, rk)
        new = reel.start(cycle, now, REEL_LEAD) if not st else reel.reconcile(st, cycle, now, REEL_LEAD)
        new = dict(new, pre=[x for x in new.get("pre") or [] if x["end"] > now])
        if any(c[0] == "video" for c in cycle):
            new = fill_picks(reel.roll(new, now), settings, rk, now)
        if new != st:
            state_set(key, new)
        return new


def reel_change(fn, *args, rk="posters"):
    """Skip, show, hold or release: applied to the up-to-date schedule and saved."""
    s = get_settings()
    c = REELS[rk]
    if not s[c["settings"]].get("on"):
        raise ApiError(409, f"The {c['title'].lower()} is off. Switch it on first.")
    if s["paused"]:
        raise ApiError(409, "The wall is hidden, and the reels with it. Bring it back first.")
    reel_state(s, rk)
    with REEL_LOCK:
        try:
            st = fn(state_get(c["state"]), *args, time.time(), REEL_LEAD)
        except KeyError:
            raise ApiError(400, f"That {c['item']} isn't in the reel (is it switched on and ready?)") from None
        state_set(c["state"], st)


def posters_by_id(ids):
    if not ids:
        return {}
    with DB_LOCK:
        rows = DB.execute(f"SELECT * FROM posters WHERE id IN ({','.join('?' * len(ids))})", list(ids)).fetchall()
    return {r["id"]: r for r in rows}


def reel_for_wall(settings, rk="posters", lane=1):
    """What a reel's screens need: the next couple of minutes of the schedule, and the items in it. `lane`: which
    poster screen asks (&posters=2: the second), when each shows its own posters."""
    r = settings[REELS[rk]["settings"]]
    if not r.get("on") or settings["paused"]:
        return None
    st = reel_state(settings, rk)
    segs = reel.segments(st, time.time(), horizon=120)
    if not segs:
        return None
    lanes = reel_lanes(r, rk)
    lane = (max(1, int(lane)) - 1) % lanes
    segs = [dict(x, id=reel.lane_id(st.get("cycle") or [], x, lane)) if lanes > 1 else x for x in segs]
    for x in segs:
        if x["kind"] == "video":                      # the same tagged video on every screen
            x.update(kind="poster", id="v:" + x["id"]) if x["id"] else x.update(kind="wall", id=None)
    rows = posters_by_id({x["id"] for x in segs if x["kind"] == "poster"})
    tagged = {x["id"] for x in segs if x["kind"] == "poster" and str(x["id"]).startswith("v:")}
    items = {pid: poster_public(row) for pid, row in rows.items()}
    if tagged:
        with DB_LOCK:
            found = DB.execute(f"SELECT * FROM posts WHERE status='approved' AND media_local IS NOT NULL AND id IN "
                               f"({','.join('?' * len(tagged))})", [t[2:] for t in tagged]).fetchall()
        items.update({"v:" + row["id"]: tagged_public(row) for row in found})
    ms = lambda t: None if t is None else int(t * 1000)  # noqa: E731
    return {"name": rk, "credit": bool(r.get("credit", True)), "qr": bool(r.get("qr")), "sound": bool(r.get("sound", True)),
            "lane": lane + 1, "lanes": lanes,
            "segments": [{"kind": x["kind"], "id": x["id"], "start": ms(x["start"]), "end": ms(x["end"])}
                         for x in segs if x["kind"] == "wall" or x["id"] in items],
            "posters": items}


def reel_admin(settings, rk="posters"):
    c = REELS[rk]
    r = settings[c["settings"]]
    out = {"name": rk, "settings": r, "lead": REEL_LEAD, "now": None, "next": [], "hold": None}
    if not r.get("on"):
        return out
    now = time.time()
    st = reel_state(settings, rk, now)
    segs = reel.segments(st, now, horizon=0, min_count=4)
    rows = posters_by_id({x["id"] for x in segs if x["kind"] == "poster"})

    def label(x):
        if x["kind"] == "video":
            return {"kind": "video", "label": "A tagged video, on every screen together", "starts_in": round(x["start"] - now),
                    "ends_in": round(x["end"] - now)}
        if x["kind"] == "wall":
            return {"kind": "wall", "label": "The live wall", "starts_in": round(x["start"] - now), "ends_in": round(x["end"] - now)}
        row = rows.get(x["id"])
        who = (row["designer"] or row["title"] or row["original_name"]) if row else ""
        return {"kind": "poster", "id": x["id"], "label": who or f"A {c['item']}", "starts_in": round(x["start"] - now),
                "ends_in": None if x["end"] is None else round(x["end"] - now)}
    cur = [x for x in segs if x["start"] <= now]
    out["now"] = label(cur[0]) if cur else None
    out["next"] = [label(x) for x in segs if x["start"] > now][:3]
    out["hold"] = (st.get("hold") or {}).get("id")
    return out


# ---------------------------------------------------------------- afterglow (the archive site)

AFTERGLOW = {"state": "idle", "message": "", "summary": None}
AFTERGLOW_LOCK = threading.Lock()


# ---------------------------------------------------------------- show branding: the logo
LOGO_MAX_BYTES = 5 * 1024 * 1024
LOGO_MAX_SIDE = 6000
# Chunks a logo needs. Everything else (text, dates, EXIF, the author's software...) is dropped, and so is
# animation (the first frame stays).
PNG_KEEP = {b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"sBIT", b"pHYs"}
PNG_SIG = b"\x89PNG\r\n\x1a\n"


def clean_png(data):
    """Check it's a whole, sane PNG and drop its metadata. Returns (png bytes, width, height)."""
    if not data.startswith(PNG_SIG):
        raise ApiError(400, "That isn't a PNG file. Save the logo as PNG and try again.")
    out, pos, w, h, seen = [PNG_SIG], len(PNG_SIG), 0, 0, []
    while True:
        if pos + 12 > len(data):
            raise ApiError(400, "That PNG file is incomplete. Save it again and retry.")
        n = int.from_bytes(data[pos:pos + 4], "big")
        kind = data[pos + 4:pos + 8]
        end = pos + 12 + n
        if n > len(data) or end > len(data):
            raise ApiError(400, "That PNG file is incomplete. Save it again and retry.")
        body = data[pos + 8:pos + 8 + n]
        if zlib.crc32(kind + body) != int.from_bytes(data[pos + 8 + n:end], "big"):
            raise ApiError(400, "That PNG file is damaged. Save it again and retry.")
        if not seen and kind != b"IHDR":
            raise ApiError(400, "That PNG file is damaged. Save it again and retry.")
        if kind == b"IHDR":
            if n != 13:
                raise ApiError(400, "That PNG file is damaged. Save it again and retry.")
            w, h = int.from_bytes(body[0:4], "big"), int.from_bytes(body[4:8], "big")
        seen.append(kind)
        if kind in PNG_KEEP:
            out.append(data[pos:end])
        pos = end
        if kind == b"IEND":
            break
    if b"IDAT" not in seen:
        raise ApiError(400, "That PNG file has no picture in it.")
    if not (0 < w <= LOGO_MAX_SIDE and 0 < h <= LOGO_MAX_SIDE):
        raise ApiError(400, f"The logo can be at most {LOGO_MAX_SIDE} pixels wide and tall.")
    return b"".join(out), w, h


def logo_info():
    """The saved logo: {"w", "h", "v", "bytes"} or None. v changes with every upload (for cache busting)."""
    path = BRAND_DIR / "logo.png"
    try:
        with open(path, "rb") as f:
            head = f.read(24)
        st = path.stat()
    except OSError:
        return None
    if not head.startswith(PNG_SIG) or head[12:16] != b"IHDR":
        return None
    return {"w": int.from_bytes(head[16:20], "big"), "h": int.from_bytes(head[20:24], "big"),
            "v": str(st.st_mtime_ns), "bytes": st.st_size}


def save_logo(b64):
    if not isinstance(b64, str) or not b64:
        raise ApiError(400, "No logo was sent")
    b64 = re.sub(r"^data:image/png;base64,", "", b64.strip())
    if len(b64) > LOGO_MAX_BYTES * 4 // 3 + 8:
        raise ApiError(413, f"The logo is too large: keep it under {LOGO_MAX_BYTES // 1048576} MB.")
    try:
        raw = base64.b64decode(b64, validate=True)
    except ValueError:
        raise ApiError(400, "The logo didn't arrive whole. Try again.") from None
    png, _, _ = clean_png(raw)
    BRAND_DIR.mkdir(parents=True, exist_ok=True)
    tmp = BRAND_DIR / "logo.png.tmp"
    tmp.write_bytes(png)
    os.replace(tmp, BRAND_DIR / "logo.png")
    log(f"logo saved: {max(1, len(png) // 1024)} KB")
    return logo_info()


def afterglow_status():
    st = dict(AFTERGLOW)
    if st["state"] != "building" and not st["summary"]:
        saved = AFTERGLOW_DIR / "last-build.json"
        if saved.is_file():
            try:
                st["summary"] = json.loads(saved.read_text())
            except ValueError:
                pass
    s = st["summary"]
    st["ready"] = bool(s and s.get("zip") and (AFTERGLOW_DIR / s["zip"]).is_file())
    with DB_LOCK:
        rows = DB.execute("SELECT * FROM posts WHERE status='approved'").fetchall()
    settings = get_settings()
    st["would_include"] = sum(1 for r in rows if in_afterglow(r, settings))
    st["approved"] = len(rows)
    return st


def tidy_site_url(url):
    """The afterglow's address as typed ("SCCGRD.com/gradshow/2026") made exact ("https://sccgrd.com/gradshow/2026/").
    The closing slash matters: the afterglow's files are linked relative to its folder."""
    url = (url or "").strip()
    if not url:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        url = "https://" + url.lstrip("/")
    m = re.match(r"^(https?://)([^/?#\s]+)([^?#\s]*)(.*)$", url, re.I)
    if not m:
        return url
    scheme, host, path, rest = m.groups()
    last = path.rsplit("/", 1)[-1]
    if not path:
        path = "/"
    elif not path.endswith("/") and "." not in last:
        path += "/"
    return scheme.lower() + host.lower() + path + rest


def reel_items_for_afterglow(rk):
    with DB_LOCK:
        rows = DB.execute("SELECT * FROM posters WHERE status='ready' AND enabled=1 AND file IS NOT NULL AND reel=? "
                          "ORDER BY position, created_at", (rk,)).fetchall()
    return [{"file": MEDIA_DIR / r["file"], "still": MEDIA_DIR / r["still"] if r["still"] else None, "kind": r["kind"],
             "designer": r["designer"], "title": r["title"], "url": r["url"]} for r in rows]


def build_afterglow():
    try:
        settings = get_settings()
        with DB_LOCK:
            rows = DB.execute("SELECT * FROM posts WHERE status='approved'").fetchall()
        AFTERGLOW_DIR.mkdir(exist_ok=True)

        def say(msg):
            AFTERGLOW["message"] = msg
        posters = reel_items_for_afterglow("posters") if settings.get("afterglow_posters", True) else []
        screen = reel_items_for_afterglow("projector") if settings.get("afterglow_projector", True) else []
        summary = video_job(afterglow.build, rows, settings, MEDIA_DIR, AFTERGLOW_DIR,
                            lambda r: in_afterglow(r, settings), True, say, BRAND_DIR / "logo.png", posters, screen)
        for old in AFTERGLOW_DIR.glob("afterglow-*.zip"):
            if old.name != summary["zip"]:
                old.unlink(missing_ok=True)
        (AFTERGLOW_DIR / "last-build.json").write_text(json.dumps(summary))
        AFTERGLOW.update(state="done", message=f"Built with {summary['posts']} posts", summary=summary)
        log(f"afterglow built: {summary['posts']} posts, {summary['zip_bytes'] // 1048576} MB")
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        AFTERGLOW.update(state="error", message=f"The afterglow couldn't be built: {e}")
    finally:
        AFTERGLOW_LOCK.release()


# ---------------------------------------------------------------- moments: something on every screen at once

# Every wall checks in every 5 seconds, so a moment is scheduled this far ahead: by then every screen
# has heard about it, and they all switch at the same instant (each wall knows the server's clock).
TAKEOVER_LEAD = 7
TAKEOVER_KINDS = ("message", "post", "afterglow", "milestone")
TAKEOVER_LOCK = threading.Lock()


def approved_count():
    with DB_LOCK:
        return DB.execute("SELECT COUNT(*) FROM posts WHERE status='approved'").fetchone()[0]


def parse_milestones(text):
    out = set()
    for part in re.split(r"[,\s]+", text or ""):
        if part.isdigit() and 0 < int(part) <= 1000000:
            out.add(int(part))
    return sorted(out)


def check_milestones():
    """After moderation: if the count on the wall reached a milestone it hadn't reached before, celebrate it."""
    s = get_settings()
    if not s.get("milestones_on"):
        return
    n = approved_count()
    with TAKEOVER_LOCK:
        done = set(state_get("milestones_done", []))
        hit = [m for m in parse_milestones(s.get("milestones")) if m <= n and m not in done]
        if hit:
            state_set("milestones_done", sorted(done | set(hit)))
            state_set("milestone_pending", max(hit))   # several at once (bulk approve): celebrate the biggest


def start_takeover(spec, seconds=None):
    now = time.time()
    t = dict(spec, id=secrets.token_hex(6), starts_at=round(now + TAKEOVER_LEAD, 3),
             ends_at=round(now + TAKEOVER_LEAD + seconds, 3) if seconds else None, created_at=now_iso())
    state_set("takeover", t)
    return t


def current_takeover(settings):
    """The moment now showing or about to start (None if none). A waiting milestone starts once the screens are free."""
    with TAKEOVER_LOCK:
        t = state_get("takeover")
        now = time.time()
        if t and t.get("ends_at") and now > t["ends_at"]:
            t = None
            state_set("takeover", None)
        if t and t["kind"] == "post":
            with DB_LOCK:
                row = DB.execute("SELECT status FROM posts WHERE id=?", (t.get("post_id"),)).fetchone()
            if not row or row["status"] != "approved":   # taken off the wall: the moment ends with it
                t = None
                state_set("takeover", None)
        if not t and not settings["paused"]:
            pending = state_get("milestone_pending")
            if pending:
                state_set("milestone_pending", None)
                t = start_takeover({"kind": "milestone", "n": pending}, seconds=12)
        return t


def takeover_for_wall(t, settings):
    if not t:
        return None
    out = {k: t.get(k) for k in ("id", "kind", "title", "text", "n")}
    out["starts_at"] = int(t["starts_at"] * 1000)
    out["ends_at"] = int(t["ends_at"] * 1000) if t.get("ends_at") else None
    if t["kind"] == "post":
        with DB_LOCK:
            row = DB.execute("SELECT * FROM posts WHERE id=?", (t["post_id"],)).fetchone()
        if not row:
            return None
        out["post"] = public_post(row)
    if t["kind"] == "afterglow":
        out["url"] = settings.get("afterglow_url", "")
        out["line"] = settings.get("afterglow_card_line", "")
    return out


def takeover_admin():
    t = state_get("takeover")
    if not t or (t.get("ends_at") and time.time() > t["ends_at"]):
        return None
    label = {"message": lambda: f'Message: "{t.get("title", "")}"', "post": lambda: "A post",
             "afterglow": lambda: "The afterglow QR code", "milestone": lambda: f'Celebrating {t.get("n")} posts'}[t["kind"]]()
    return {"kind": t["kind"], "label": label, "starts_in": max(0, round(t["starts_at"] - time.time())),
            "ends_in": round(t["ends_at"] - time.time()) if t.get("ends_at") else None, "post_id": t.get("post_id")}


# ---------------------------------------------------------------- HTTP

SUBMIT_HITS = {}  # ip -> [timestamps]
SCREENS = {}      # "name|ip" -> heartbeat info from each wall display
SCREEN_ONLINE_SECONDS = 20


def screens_payload():
    now = time.time()
    for k in [k for k, v in SCREENS.items() if now - v["last_seen"] > 6 * 3600]:
        SCREENS.pop(k, None)
    out = []
    for v in sorted(SCREENS.values(), key=lambda x: x["name"].lower()):
        age = now - v["last_seen"]
        out.append(dict(v, seconds_ago=int(age), online=age <= SCREEN_ONLINE_SECONDS))
    return out
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".woff2": "font/woff2", ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".mp4": "video/mp4", ".webm": "video/webm", ".m4a": "audio/mp4", ".ico": "image/x-icon", ".json": "application/json",
    ".txt": "text/plain; charset=utf-8", ".jpeg": "image/jpeg",
}


class ApiError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


class Handler(BaseHTTPRequestHandler):
    server_version = "GradWall/1.0"
    serve_static = False

    def log_message(self, fmt, *args):  # quieter logs: only errors
        if args and str(args[1]).startswith(("4", "5")) and str(args[1]) not in ("401", "404", "304"):
            log(f"{self.address_string()} {fmt % args}")

    # ---- helpers
    def client_ip(self):
        return self.headers.get("X-Real-IP") or self.client_address[0]

    def send_json(self, obj, code=200, etag=False):
        body = json.dumps(obj, separators=(",", ":")).encode()
        if etag:
            tag = '"' + hashlib.sha1(body).hexdigest()[:16] + '"'
            # nginx's gzip marks the tag weak (W/"..."); the content is the same, so it still matches.
            sent = [re.sub(r"^W/", "", t.strip()) for t in (self.headers.get("If-None-Match") or "").split(",")]
            if tag in sent:
                self.send_response(304)
                self.send_header("X-Server-Time", str(int(time.time() * 1000)))
                self.send_header("ETag", tag)
                self.end_headers()
                return
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Server-Time", str(int(time.time() * 1000)))   # the walls sync moments to this
        if etag:
            self.send_header("ETag", tag)
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY_BYTES:
            raise ApiError(413, "Upload is too large")
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "Invalid JSON") from None

    def is_admin_path(self, path):
        return path == "/admin" or path.startswith("/admin/") or path.startswith("/api/admin/")

    def check_auth(self):
        if not ADMIN_PASSWORD:
            return True
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                _, _, pw = base64.b64decode(h[6:]).decode("utf-8").partition(":")
                if hmac.compare_digest(pw.encode(), ADMIN_PASSWORD.encode()):
                    return True
            except (ValueError, UnicodeDecodeError):
                pass
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="GradWall moderation", charset="UTF-8"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    # ---- dispatch
    def do_GET(self):
        self.dispatch("GET")

    def do_HEAD(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def dispatch(self, method):
        url = urllib.parse.urlsplit(self.path)
        path = url.path
        qs = urllib.parse.parse_qs(url.query)
        if self.is_admin_path(path) and not self.check_auth():
            return
        upload = path == "/api/admin/posters/upload" and self.headers.get("X-GradWall-Upload") == "1"
        if method == "POST" and self.is_admin_path(path) and not upload and \
                not (self.headers.get("Content-Type") or "").startswith("application/json"):
            # A browser only sends JSON from the admin page itself: another web site can't make the
            # moderator's browser post here (with its saved password) without the browser asking first.
            return self.send_json({"error": "Changes must come from the admin page"}, 403)
        try:
            if path.startswith("/api/"):
                return self.route_api(method, path, qs)
            if method == "GET":
                return self.route_static(path)
            raise ApiError(405, "Method not allowed")
        except ApiError as e:
            self.send_json({"error": str(e)}, e.code)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            self.send_json({"error": "Server error"}, 500)

    def route_api(self, method, path, qs):
        key = (method, path)
        if key == ("GET", "/api/health"):
            return self.send_json({"ok": True, "time": now_iso()})
        if key == ("GET", "/api/public-config"):
            return self.api_public_config()
        if key == ("GET", "/api/wall"):
            return self.api_wall(qs)
        if key == ("POST", "/api/submit"):
            return self.api_submit()
        if key == ("POST", "/api/submit-video"):
            return self.api_submit_video()
        if key == ("POST", "/api/react"):
            return self.api_react()
        if key == ("GET", "/api/reactions"):
            try:
                since = int((qs.get("since") or [""])[0])
            except ValueError:
                since = None
            screen = (qs.get("screen") or [""])[0][:40] or self.client_ip()
            note_showing(screen, (qs.get("showing") or [""])[0][:200])
            return self.send_json(reactions_since(since))
        if path.startswith("/api/capture"):
            return self.route_capture(method, path, qs)
        if key == ("GET", "/api/admin/notes"):
            return self.send_json(notes_admin())
        if key == ("POST", "/api/admin/notes/new-link"):
            capture_key(new=True)
            return self.send_json(notes_admin())
        if key == ("POST", "/api/admin/notes/remove"):
            body = self.read_json()
            remove_note(str(body.get("id", "")), bool(body.get("removed", True)))
            return self.send_json(notes_admin())
        if key == ("POST", "/api/admin/notes/settings"):
            return self.api_notes_settings()
        if key == ("GET", "/api/branding/logo.png"):
            # The show's logo, for the wall (it's public anyway: on every screen). Versioned by ?v=, so cached.
            if not logo_info():
                raise ApiError(404, "No logo")
            return self.send_file(BRAND_DIR, "logo.png")
        if key == ("GET", "/api/listen"):
            return self.api_listen()
        if key == ("GET", "/api/admin/posts"):
            return self.api_admin_posts(qs)
        if key == ("GET", "/api/admin/screens"):
            return self.send_json({"screens": screens_payload()})
        if key == ("GET", "/api/admin/reactions"):
            return self.send_json(reactions_report())
        if key == ("POST", "/api/admin/reactions/clear"):
            with DB_LOCK:
                DB.execute("DELETE FROM reactions")
                DB.commit()
            REACT_STATE.update(total=0, by_kind=[0] * REACTION_COUNT)
            return self.send_json(reactions_report())
        if key == ("GET", "/api/admin/reactions.csv"):
            return self.send_reactions_csv()
        if key == ("POST", "/api/admin/screens/forget"):
            SCREENS.clear()
            return self.send_json({"screens": []})
        if key == ("GET", "/api/admin/stats"):
            return self.send_json(stats())
        if method == "POST" and path.startswith("/api/admin/posts/"):
            return self.api_update_post(urllib.parse.unquote(path[len("/api/admin/posts/"):]))
        if key == ("POST", "/api/admin/bulk"):
            return self.api_bulk()
        if key == ("POST", "/api/admin/delete"):
            return self.api_delete()
        if key == ("POST", "/api/admin/forget-deleted"):
            n = forget_deleted((self.read_json().get("source") or None))
            return self.send_json({"forgotten": n})
        if key == ("POST", "/api/admin/restore"):
            body = self.read_json()
            n = restore_posts(body.get("ids") or [])
            return self.send_json({"restored": n, "stats": stats()})
        if key == ("POST", "/api/admin/block"):
            return self.api_block(True)
        if key == ("POST", "/api/admin/unblock"):
            return self.api_block(False)
        if key == ("GET", "/api/admin/settings"):
            return self.send_json(admin_settings_payload())
        if key == ("POST", "/api/admin/settings"):
            return self.api_save_settings()
        if key == ("POST", "/api/admin/takeover"):
            return self.api_takeover()
        if key == ("POST", "/api/admin/takeover/end"):
            return self.api_takeover_end()
        if key == ("GET", "/api/admin/afterglow"):
            return self.send_json(afterglow_status())
        if key == ("POST", "/api/admin/afterglow"):
            if not AFTERGLOW_LOCK.acquire(blocking=False):
                raise ApiError(409, "The afterglow is already being built")
            AFTERGLOW.update(state="building", message="Starting", summary=None)
            threading.Thread(target=build_afterglow, daemon=True).start()
            return self.send_json(afterglow_status(), 202)
        if key == ("GET", "/api/admin/afterglow/download"):
            return self.send_afterglow_zip()
        if key == ("GET", "/api/admin/branding"):
            return self.send_json({"logo": logo_info()})
        if key == ("POST", "/api/admin/branding/logo"):
            return self.send_json({"logo": save_logo(self.read_json().get("png"))})
        if key == ("POST", "/api/admin/branding/logo/remove"):
            (BRAND_DIR / "logo.png").unlink(missing_ok=True)
            return self.send_json({"logo": None})
        if key == ("GET", "/api/admin/branding/logo.png"):
            if not logo_info():
                raise ApiError(404, "No logo yet")
            return self.send_file(BRAND_DIR, "logo.png")
        if key == ("GET", "/api/admin/host"):
            return self.send_json(host_status())
        if key == ("POST", "/api/admin/host/clock"):
            return self.api_host_clock()
        if key == ("POST", "/api/admin/host/backup"):
            if not helper_ready():
                raise ApiError(409, NO_HELPER)
            return self.send_json({**host_status(), "requested": request_backup()}, 202)
        if key == ("POST", "/api/admin/host/shutdown"):
            if self.read_json().get("confirm") != "shut down":
                raise ApiError(400, "Shutting down needs confirming")
            if (host_read("helper.json") or {}).get("shutdown") is False:
                raise ApiError(409, "This server also runs other things, so it isn't shut down from the admin page. "
                                    "Stop GradWall on it with:  cd /opt/gradwall && sudo docker compose stop")
            if not helper_ready():
                raise ApiError(409, "The Pi can't be shut down from here because its host helper isn't running. "
                                    "Shut it down from a terminal instead:  sudo shutdown -h now")
            log("shut down requested from the admin page")
            return self.send_json({**host_status(), "requested": request_backup("shutdown")}, 202)
        if key == ("POST", "/api/admin/fetch"):
            POLL_NOW.set()
            return self.send_json({"ok": True})
        if path.startswith("/api/admin/posters") or path.startswith("/api/admin/reel"):
            return self.route_posters(method, path, qs)
        raise ApiError(404, "Not found")

    # ---- the poster reel (admin)
    def route_posters(self, method, path, qs):
        rk = reel_key((qs.get("reel") or ["posters"])[0])        # ?reel=projector; posters without it
        if (method, path) == ("GET", "/api/admin/posters"):
            return self.send_json(posters_payload(rk))
        if method != "POST":
            raise ApiError(405, "Method not allowed")
        if path == "/api/admin/posters/upload":
            return self.api_poster_upload(rk)
        if path == "/api/admin/posters/order":
            ids = [str(x) for x in (self.read_json().get("ids") or [])]
            with DB_LOCK:
                for n, pid in enumerate(ids):
                    DB.execute("UPDATE posters SET position=? WHERE id=? AND reel=?", (n, pid, rk))
                DB.commit()
            return self.send_json(posters_payload(rk))
        if path == "/api/admin/reel":
            return self.api_reel_settings(rk)
        if path == "/api/admin/reel/skip":
            reel_change(reel.skip, rk=rk)
        elif path == "/api/admin/reel/release":
            reel_change(reel.release, rk=rk)
        elif path in ("/api/admin/reel/show", "/api/admin/reel/hold"):
            pid = self.read_json().get("id")
            reel_change(reel.show if path.endswith("show") else reel.hold, str(pid) if pid else None, rk=rk)
        else:
            m = re.match(r"^/api/admin/posters/([0-9a-f]{12})(/delete)?$", path)
            if not m:
                raise ApiError(404, "Not found")
            rk = self.api_poster_edit(m.group(1), bool(m.group(2)))
        return self.send_json(posters_payload(rk))

    def api_poster_upload(self, rk="posters"):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            raise ApiError(411, "Nothing was received")
        if n > POSTER_MAX_BYTES:
            raise ApiError(413, f"That file is over {POSTER_MAX_BYTES // 1048576} MB. Export it smaller (H.264, about 10 Mbps).")
        pid = secrets.token_hex(6)
        incoming = DATA_DIR / "incoming"
        incoming.mkdir(exist_ok=True)
        path = incoming / f"poster-{pid}.upload"
        original = urllib.parse.unquote(self.headers.get("X-File-Name") or "").strip()[:120]
        try:
            with open(path, "wb") as f:
                left = n
                while left:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        raise ApiError(400, "The upload was cut off. Please try again.")
                    f.write(chunk)
                    left -= len(chunk)
            with open(path, "rb") as f:
                head = f.read(16)
            kind = sniff_media(head)[1]
            if kind not in ("video", "image"):
                raise ApiError(400, "Choose an MP4 video (or MOV), or a JPEG or PNG image.")
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        with DB_LOCK:
            pos = DB.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM posters WHERE reel=?", (rk,)).fetchone()[0]
            DB.execute("INSERT INTO posters (id, position, original_name, status, created_at, reel, kind) "
                       "VALUES (?, ?, ?, 'processing', ?, ?, ?)", (pid, pos, original, now_iso(), rk, kind))
            DB.commit()
        threading.Thread(target=video_job, args=(process_poster, path, pid, rk, kind), daemon=True).start()
        return self.send_json(posters_payload(rk), 202)

    def api_poster_edit(self, pid, delete):
        with DB_LOCK:
            row = DB.execute("SELECT * FROM posters WHERE id=?", (pid,)).fetchone()
        if not row:
            raise ApiError(404, "That one is gone")
        rk = row["reel"] if row["reel"] in REELS else "posters"
        if delete:
            if row["status"] == "processing":
                raise ApiError(409, "It's still being got ready. Delete it once that's done.")
            with DB_LOCK:
                DB.execute("DELETE FROM posters WHERE id=?", (pid,))
                DB.commit()
            reel_state(get_settings(), rk)       # off the screens within a few seconds...
            t = threading.Timer(POSTER_DELETE_DELAY, delete_poster_files, args=([row["file"], row["still"]],))
            t.daemon = True                        # ...and its file goes once they've let go of it
            t.start()
            return rk
        body = self.read_json()
        fields = {}
        for k, lim in (("designer", 80), ("title", 120)):
            if k in body:
                fields[k] = str(body[k]).strip()[:lim]
        if "url" in body:
            url = str(body["url"]).strip()[:300]
            if url and not re.match(r"^https?://", url):
                url = "https://" + url
            if url and not re.match(r"^https?://[^\s<>\"]+\.[^\s<>\"]+$", url):
                raise ApiError(400, "That portfolio link doesn't look like a web address")
            fields["url"] = url
        if "enabled" in body:
            fields["enabled"] = 1 if body["enabled"] else 0
        if "seconds" in body and row["kind"] == "image":      # how long an image stays up
            try:
                fields["seconds"] = max(3, min(300, round(float(body["seconds"]), 1)))
            except (TypeError, ValueError):
                raise ApiError(400, "Seconds must be a number") from None
        if fields:
            poster_update(pid, **fields)
        return rk

    def route_capture(self, method, path, qs):
        """The capture station's calls. The key from the private link comes in a header (or ?k= for a GET)."""
        check_capture_key(self.headers.get("X-Capture-Key") or (qs.get("k") or [""])[0])
        if (method, path) == ("GET", "/api/capture/status"):
            return self.send_json(notes_status())
        if (method, path) == ("POST", "/api/capture"):
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                raise ApiError(400, "Send it from the capture page")
            body = self.read_json()
            m = re.match(r"^data:image/(jpeg|png|webp);base64,(.*)$", str(body.get("image", "")), re.S)
            if not m:
                raise ApiError(400, "No photo came through. Try again.")
            try:
                raw = base64.b64decode(m.group(2), validate=False)
            except ValueError:
                raise ApiError(400, "That photo couldn't be read. Try again.") from None
            note = add_note(raw, str(body.get("name", "")), bool(body.get("archive_ok")), str(body.get("device", "")))
            log(f"post-it wall: {note['spot']} captured")
            return self.send_json(dict(note, **notes_status()))
        if (method, path) == ("POST", "/api/capture/undo"):
            nid = str(self.read_json().get("id", ""))
            with DB_LOCK:
                r = DB.execute("SELECT ts FROM notes WHERE id=? AND removed=0", (nid,)).fetchone()
            if not r or time.time() - r["ts"] > NOTE_UNDO_SECONDS:
                raise ApiError(409, "That one can't be taken back from here any more: ask someone with the admin page.")
            remove_note(nid)
            return self.send_json(notes_status())
        raise ApiError(404, "Not found")

    def api_notes_settings(self):
        body = self.read_json()
        s = get_settings()
        n = notes_settings(s)
        for k in ("rows", "cols"):
            if k in body:
                try:
                    n[k] = int(body[k])
                except (TypeError, ValueError):
                    raise ApiError(400, "Rows and columns must be numbers") from None
                if not 1 <= n[k] <= NOTES_MAX_GRID:
                    raise ApiError(400, f"Rows and columns: 1 to {NOTES_MAX_GRID} each")
        if "order" in body:
            if body["order"] not in ("center", "rows"):
                raise ApiError(400, "Fill order: from the middle, or row by row")
            n["order"] = body["order"]
        if "reveal" in body:
            if body["reveal"] not in ("projector", "off"):
                raise ApiError(400, "New drawings: on the projector, or not")
            n["reveal"] = body["reveal"]
        for k, lo, hi in (("hold", 3, 60), ("every", 0, 60)):
            if k in body:
                try:
                    n[k] = max(lo, min(hi, int(body[k])))
                except (TypeError, ValueError):
                    raise ApiError(400, "Seconds and minutes must be numbers") from None
        with DB_LOCK:
            out = DB.execute("SELECT row, col FROM notes WHERE removed=0 AND (row>=? OR col>=?)",
                             (n["rows"], n["cols"])).fetchall()
        if out:
            raise ApiError(409, f"{len(out)} note{'s are' if len(out) > 1 else ' is'} outside that size "
                                f"(e.g. {spot_label(out[0]['row'], out[0]['col'])}). Keep the grid at least that big.")
        s["notes"] = n
        save_settings(s)
        return self.send_json(notes_admin())

    def api_reel_settings(self, rk="posters"):
        body = self.read_json()
        s = get_settings()
        c = REELS[rk]
        r = s[c["settings"]]
        was_on = bool(r.get("on"))
        for k in ("on", "credit", "qr", "sound"):
            if k in body:
                r[k] = bool(body[k])
        for k, lo, hi in (("per_turn", 1, 50), ("wall_seconds", 0, 600), ("lanes", 1, 4), ("videos", 0, 3),
                          ("video_seconds", 10, 120)):
            if k in body:
                try:
                    r[k] = max(lo, min(hi, int(body[k])))
                except (TypeError, ValueError):
                    raise ApiError(400, "The number per turn and the seconds of the wall must be numbers") from None
        save_settings(s)
        if r["on"] and not was_on:                 # switched on: every screen of this reel starts from the first item
            with REEL_LOCK:
                state_set(c["state"], reel.start(reel_cycle(s, rk), time.time(), REEL_LEAD))
        return self.send_json(posters_payload(rk))

    def api_host_clock(self):
        try:
            laptop = int(self.read_json().get("now"))
        except (TypeError, ValueError):
            raise ApiError(400, "Send this laptop's time as now (milliseconds)") from None
        offset = laptop - int(time.time() * 1000)
        if abs(offset) < 2000:
            return self.send_json({**host_status(), "result": {"ok": True, "message": "The clocks already agree."}})
        if not helper_ready():
            raise ApiError(409, NO_HELPER)
        rid = host_request("clock", offset_ms=offset)
        res = wait_for_host("clock.json", rid, 6)
        if res is None:
            res = {"ok": None, "message": "Asked the Pi. It's busy (probably backing up) and will set its clock as soon as it can."}
        return self.send_json({**host_status(), "result": res})

    # ---- public API
    def api_wall(self, qs):
        s = get_settings()
        cfg = {k: s[k] for k in ("title", "hashtag", "tagline", "accent", "rotate_seconds", "paused",
                                 "pause_message", "show_qr", "submit_url", "guest_wifi_ssid", "guest_wifi_password")}
        if not s["show_qr"]:
            cfg["guest_wifi_password"] = ""   # only reveal it while the QR is meant to be on the wall
        cfg["hashtag"] = clean_tag(cfg["hashtag"])
        cfg["submit_enabled"] = bool(s["sources"]["submit"].get("enabled"))
        cfg["video_enabled"] = videos_open(s)
        cfg["audio_enabled"] = audio_open(s)
        cfg["reactions"] = s.get("reactions_screens", "projector") if s.get("reactions_on") else ""
        logo = logo_info()
        cfg["logo"] = f"/api/branding/logo.png?v={logo['v']}" if logo else None
        cfg["networks"] = [label for key, label in (("instagram", "Instagram"), ("bluesky", "Bluesky"), ("mastodon", "Mastodon"))
                           if s["sources"][key].get("enabled")]
        posts = []
        total = 0
        if not s["paused"]:
            with DB_LOCK:
                rows = DB.execute("SELECT * FROM posts WHERE status='approved' ORDER BY created_at DESC LIMIT 200").fetchall()
                total = DB.execute("SELECT COUNT(*) FROM posts WHERE status='approved'").fetchone()[0]
            posts = [public_post(r) for r in rows]
        takeover = None if s["paused"] else takeover_for_wall(current_takeover(s), s)
        out = {"config": cfg, "posts": posts, "total": total, "takeover": takeover}
        lane = (qs.get("lane") or qs.get("posters") or ["1"])[0]
        lane = int(lane) if lane in ("1", "2", "3", "4") else 1
        rk = (qs.get("reel") or [""])[0] or ("posters" if (qs.get("posters") or [""])[0] in ("1", "2", "3", "4") else "")
        if rk in REELS:          # a reel's screen: ?posters=1 or 2 (the BrightSigns) or ?reel=projector on the wall's address
            out["reel"] = reel_for_wall(s, rk, lane)
        # the post-it wall: on the projector (each new drawing revealed), and on a screen of its own (?notes=1)
        if not s["paused"] and ((qs.get("notes") or [""])[0] == "1" or (rk == "projector" and notes_settings(s)["reveal"] == "projector")):
            out["notes"] = notes_for_wall(s)
        self.record_screen(posts, takeover)
        return self.send_json(out, etag=True)

    def record_screen(self, posts, takeover=None):
        """Each wall polls every few seconds and says who it is in headers, so staff can see every screen."""
        h = self.headers
        ip = self.client_ip()
        name = (h.get("X-Screen-Name") or "").strip()[:40] or ip
        showing_id = (h.get("X-Screen-Showing") or "")[:200]
        showing = next((p for p in posts if p["id"] == showing_id), None)
        if showing_id == "notes" or showing_id.startswith("note:"):
            showing = {"author_handle": "", "author_name": "the post-it wall" + (
                " (a new drawing)" if showing_id.startswith("note:") else "")}
        if showing_id == "moment" and takeover:
            showing = {"author_handle": "", "author_name": "the moment on every screen"}
        if showing_id.startswith("poster:"):
            row = posters_by_id({showing_id[7:]}).get(showing_id[7:])
            item = REELS[row["reel"]]["item"] if row and row["reel"] in REELS else "poster"
            showing = {"author_handle": "", "author_name": f"{item}: " + ((row["designer"] or row["title"] or row["original_name"]) if row else "?")}
        key = f"{name}|{ip}"
        prev = SCREENS.get(key, {})
        SCREENS[key] = {
            "name": name, "ip": ip,
            "layout": (h.get("X-Screen-Layout") or "")[:80],
            "size": (h.get("X-Screen-Size") or "")[:20],
            "showing": (showing["author_handle"] or showing["author_name"] or "a post") if showing else
                       ("title card (wall hidden)" if not posts and get_settings()["paused"] else "waiting for posts" if not posts else ""),
            "last_seen": time.time(),
            "first_seen": prev.get("first_seen", time.time()),
        }

    def api_public_config(self):
        """The little the upload page needs. The guest Wi-Fi can reach this, but not /api/wall."""
        s = get_settings()
        return self.send_json({"config": {
            "title": s["title"], "hashtag": clean_tag(s["hashtag"]), "accent": s["accent"],
            "submit_enabled": bool(s["sources"]["submit"].get("enabled")),
            "video_enabled": videos_open(s),
            "max_video_seconds": max_video_seconds(s),
            "audio_enabled": audio_open(s),
            "max_audio_seconds": max_audio_seconds(s),
            "max_video_mb": max_upload_bytes(s) // 1048576,
            "afterglow_ask": bool(s.get("afterglow_ask", True)),
            "reactions": bool(s.get("reactions_on")),
        }})

    def api_react(self):
        s = get_settings()
        if not s.get("reactions_on"):
            raise ApiError(403, "Reactions are off right now")
        try:
            kind = int(self.read_json().get("r"))
        except (TypeError, ValueError, AttributeError):
            kind = -1
        if not 0 <= kind < REACTION_COUNT:
            raise ApiError(400, "Unknown reaction")
        why = add_reaction(self.client_ip(), kind)
        if why:
            raise ApiError(429, "Easy! One at a time.")
        return self.send_json({"ok": True})

    def api_submit(self):
        s = get_settings()
        if not s["sources"]["submit"].get("enabled"):
            raise ApiError(403, "Submissions are closed right now")
        ip = self.client_ip()
        hits = [t for t in SUBMIT_HITS.get(ip, []) if time.time() - t < 600]
        if len(hits) >= 6:
            raise ApiError(429, "You've shared a lot. Give it a few minutes and try again.")
        body = self.read_json()
        name = str(body.get("name", "")).strip()[:60]
        handle = str(body.get("handle", "")).strip()[:60]
        if handle and not handle.startswith("@"):
            handle = "@" + handle
        text = str(body.get("text", "")).strip()[:500]
        image = str(body.get("image", ""))
        if not image and not text:
            raise ApiError(400, "Add a photo or a message")
        source_id = secrets.token_hex(8)
        media_local, kind = None, None
        if image:
            m = re.match(r"^data:[\w/+.-]+;base64,(.*)$", image, re.S)
            if not m:
                raise ApiError(400, "Photo could not be read")
            try:
                raw = base64.b64decode(m.group(1), validate=False)
            except ValueError:
                raise ApiError(400, "Photo could not be read") from None
            media_local, kind = save_media(raw, "submit:" + source_id)
            if not media_local or kind != "image":
                raise ApiError(400, "Please upload a JPG, PNG, WebP or GIF photo")
        SUBMIT_HITS[ip] = hits + [time.time()]
        ingest({
            "source": "submit", "source_id": source_id, "author_name": name, "author_handle": handle,
            "text": text, "media_local": media_local, "media_type": kind or "none",
            "media_count": 1 if media_local else 0, "created_at": now_iso(),
            "archive_ok": bool(body.get("archive")) if s.get("afterglow_ask", True) else None,
        }, s, fetch_media=False)
        return self.send_json({"ok": True})

    def api_submit_video(self):
        """The phone sends the file itself as the body (no JSON), with the words in X-Post-* headers.
        X-Post-Kind: video (default) or audio (a voice message: only the sound is kept)."""
        s = get_settings()
        kind = "audio" if (self.headers.get("X-Post-Kind") or "").lower() == "audio" else "video"
        ip = self.client_ip()
        booth = self.headers.get("X-Post-Booth") == "1"
        if booth:
            # The voice booth (a shared screen on the staff network): its own, larger allowance.
            if not on_staff_network(ip):
                raise ApiError(403, "The voice booth only works on the show's own screens")
            if not booth_open(s):
                raise ApiError(403, "The voice booth is closed right now")
            kind, limit_key, limit = "audio", "booth:" + ip, BOOTH_LIMIT
        else:
            if kind == "video" and not videos_open(s):
                raise ApiError(403, "Video uploads are closed right now")
            if kind == "audio" and not audio_open(s):
                raise ApiError(403, "Voice messages are closed right now")
            limit_key, limit = ip, 6
        hits = [t for t in SUBMIT_HITS.get(limit_key, []) if time.time() - t < 600]
        if len(hits) >= limit:
            raise ApiError(429, "Lots of messages just now! Give it a few minutes and try again." if booth
                           else "You've shared a lot. Give it a few minutes and try again.")
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            raise ApiError(411, "Nothing was received")
        if n > max_upload_bytes(s):
            raise ApiError(413, f"That file is too big (over {max_upload_bytes(s) // 1048576} MB). Try a shorter one.")
        hdr = lambda k, lim: urllib.parse.unquote(self.headers.get(k) or "").strip()[:lim]  # noqa: E731
        name, handle, text = hdr("X-Post-Name", 60), hdr("X-Post-Handle", 60), hdr("X-Post-Text", 500)
        if handle and not handle.startswith("@"):
            handle = "@" + handle
        source_id = ("booth-" if booth else "") + secrets.token_hex(8)
        incoming = DATA_DIR / "incoming"
        incoming.mkdir(exist_ok=True)
        path = incoming / (source_id + ".upload")
        try:
            with open(path, "wb") as f:
                left = n
                while left:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        raise ApiError(400, "The upload was cut off. Please try again.")
                    f.write(chunk)
                    left -= len(chunk)
            with open(path, "rb") as f:
                head = f.read(16)
            if kind == "video" and sniff_media(head)[1] != "video":
                raise ApiError(400, "Please choose a video (MP4 or MOV)")
            if kind == "audio" and sniff_media(head)[1] != "video" and not sniff_audio(head):
                raise ApiError(400, "That recording couldn't be read. Try recording it again.")
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        SUBMIT_HITS[limit_key] = hits + [time.time()]
        item = {"source": "submit", "source_id": source_id, "author_name": name, "author_handle": handle,
                "text": text, "media_type": kind, "media_count": 1, "created_at": now_iso(),
                "archive_ok": (self.headers.get("X-Post-Archive") == "1") if s.get("afterglow_ask", True) else None}
        threading.Thread(target=process_upload, args=(path, item), daemon=True).start()
        return self.send_json({"ok": True, "processing": True}, 202)

    def api_listen(self):
        """Approved voice messages, for the headphone listening station. Hidden along with the wall."""
        s = get_settings()
        why = booth_why(s, self.client_ip())
        cfg = {"title": s["title"], "hashtag": clean_tag(s["hashtag"]), "accent": s["accent"], "paused": s["paused"],
               "pause_message": s["pause_message"],
               "booth": why is None, "booth_why": why, "max_audio_seconds": max_audio_seconds(s),
               "afterglow_ask": bool(s.get("afterglow_ask", True))}
        posts = []
        if not s["paused"]:
            with DB_LOCK:
                rows = DB.execute("SELECT * FROM posts WHERE status='approved' AND media_type='audio' "
                                  "AND media_local IS NOT NULL ORDER BY pinned DESC, created_at DESC LIMIT 300").fetchall()
            posts = [public_post(r) for r in rows]
        return self.send_json({"config": cfg, "posts": posts}, etag=True)

    # ---- admin API
    def api_admin_posts(self, qs):
        status = (qs.get("status") or ["pending"])[0]
        q = (qs.get("q") or [""])[0].strip()
        source = (qs.get("source") or [""])[0]
        limit = min(500, int((qs.get("limit") or ["200"])[0]))
        where, args = post_filter(status, source, q)
        order = "created_at ASC" if status in ("pending", "flagged") else "COALESCE(moderated_at, created_at) DESC"
        sql = f"SELECT * FROM posts WHERE {where} ORDER BY {order} LIMIT ?"
        with DB_LOCK:
            rows = DB.execute(sql, args + [limit]).fetchall()
        return self.send_json({"posts": [admin_post(r) for r in rows], "stats": stats(), "screens": screens_payload()})

    def api_update_post(self, pid):
        body = self.read_json()
        sets, args = [], []
        if body.get("status") in ("pending", "approved", "rejected"):
            sets += ["status=?", "moderated_at=?"]
            args += [body["status"], now_iso()]
            if body["status"] != "approved":
                sets.append("pinned=0")
        if "pinned" in body:
            sets.append("pinned=?")
            args.append(1 if body["pinned"] else 0)
        if "archive_hide" in body:
            sets.append("archive_hide=?")
            args.append(1 if body["archive_hide"] else 0)
        if not sets:
            raise ApiError(400, "Nothing to change")
        with DB_LOCK:
            cur = DB.execute(f"UPDATE posts SET {', '.join(sets)} WHERE id=? AND status IN ('pending', 'approved', 'rejected')",
                             args + [pid])
            DB.commit()
            if not cur.rowcount:
                raise ApiError(404, "Post not found")
            row = DB.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
        if body.get("status") == "approved":
            check_milestones()
        return self.send_json({"post": admin_post(row), "stats": stats()})

    def api_bulk(self):
        body = self.read_json()
        ids = [str(i) for i in body.get("ids", [])][:1000]
        status = body.get("status")
        if status not in ("pending", "approved", "rejected") or not ids:
            raise ApiError(400, "Need ids and a status")
        with DB_LOCK:
            DB.executemany("UPDATE posts SET status=?, moderated_at=?, pinned=CASE WHEN ?='approved' THEN pinned ELSE 0 END "
                           "WHERE id=? AND status IN ('pending', 'approved', 'rejected')",
                           [(status, now_iso(), status, i) for i in ids])
            DB.commit()
        if status == "approved":
            check_milestones()
        return self.send_json({"ok": True, "stats": stats()})

    def api_delete(self):
        """{ids: [...]} deletes those posts; {all: "pending", source?, q?} deletes everything in that tab (only
        Pending, Flagged and Rejected: the wall's posts go one by one). Undo with /api/admin/restore for 20 s."""
        body = self.read_json()
        if body.get("all"):
            tab = str(body["all"])
            if tab not in ("pending", "flagged", "rejected"):
                raise ApiError(400, "Delete all works in Pending, Flagged and Rejected")
            where, args = post_filter(tab, str(body.get("source") or ""), str(body.get("q") or "").strip())
            with DB_LOCK:
                ids = [r["id"] for r in DB.execute(f"SELECT id FROM posts WHERE {where}", args)]
        else:
            ids = body.get("ids") or []
            if not isinstance(ids, list) or not ids:
                raise ApiError(400, "Choose the posts to delete")
        done = delete_posts(ids)
        return self.send_json({"deleted": done, "undo_seconds": DELETE_UNDO_SECONDS, "stats": stats()})

    def api_block(self, block):
        body = self.read_json()
        source, handle = str(body.get("source", "")), str(body.get("handle", "")).strip()
        if not source or not handle:
            raise ApiError(400, "Need source and handle")
        with DB_LOCK:
            if block:
                DB.execute("INSERT OR IGNORE INTO blocked_authors VALUES (?,?,?)", (source, handle, now_iso()))
                DB.execute("UPDATE posts SET status='rejected', pinned=0, moderated_at=? WHERE source=? AND lower(author_handle)=lower(?) "
                           "AND status IN ('pending', 'approved', 'rejected')",
                           (now_iso(), source, handle))
            else:
                DB.execute("DELETE FROM blocked_authors WHERE source=? AND lower(handle)=lower(?)", (source, handle))
            DB.commit()
        return self.send_json({"ok": True, "stats": stats()})

    def api_save_settings(self):
        body = self.read_json()
        cur = get_settings()
        for k in ("title", "tagline", "pause_message", "submit_url", "blocked_words", "accent",
                  "guest_wifi_ssid", "guest_wifi_password", "afterglow_note", "afterglow_url", "afterglow_card_line",
                  "milestones"):
            if k in body:
                cur[k] = str(body[k])[:2000]
        if "hashtag" in body:
            tag = clean_tag(str(body["hashtag"]))
            if not tag:
                raise ApiError(400, "Hashtag can only contain letters, numbers and _")
            cur["hashtag"] = tag
        if "more_hashtags" in body:
            more = [t for t in split_tags(str(body["more_hashtags"])) if t.lower() != cur["hashtag"].lower()]
            if len(more) > MORE_TAGS_MAX:
                raise ApiError(400, f"Up to {MORE_TAGS_MAX} more hashtags (each one is another search on every check)")
            cur["more_hashtags"] = ", ".join(more)
        cur["guest_wifi_ssid"] = cur["guest_wifi_ssid"].strip()
        if len(cur["guest_wifi_ssid"].encode()) > 32:
            raise ApiError(400, "Wi-Fi names can be at most 32 characters")
        if cur["guest_wifi_password"] and not 8 <= len(cur["guest_wifi_password"]) <= 63:
            raise ApiError(400, "Wi-Fi passwords are 8 to 63 characters (or leave it blank for an open network)")
        if "accent" in body and not re.match(r"^#[0-9a-fA-F]{6}$", cur["accent"]):
            raise ApiError(400, "Accent must be a hex colour like #ff5a1f")
        for k, lo, hi in (("rotate_seconds", 3, 120), ("poll_seconds", 15, 3600)):
            if k in body:
                cur[k] = max(lo, min(hi, int(body[k])))
        cur["afterglow_url"] = tidy_site_url(cur["afterglow_url"])
        if cur["afterglow_url"] and not re.match(r"^https?://[^\s<>\"]+$", cur["afterglow_url"]):
            raise ApiError(400, "That afterglow address doesn't look right. Example: https://example.com/gradshow/2026/")
        if "milestones" in body:
            cur["milestones"] = ", ".join(str(m) for m in parse_milestones(cur["milestones"]))
        for k in ("paused", "show_qr", "afterglow_ask", "afterglow_social", "afterglow_noindex", "afterglow_posters",
                  "afterglow_projector",
                  "milestones_on", "booth_on", "reactions_on"):
            if k in body:
                cur[k] = bool(body[k])
        if "reactions_screens" in body:
            if body["reactions_screens"] not in ("projector", "posters", "all"):
                raise ApiError(400, "Show reactions on: the projector, the poster screens or every screen")
            cur["reactions_screens"] = body["reactions_screens"]
        for src, fields in (body.get("sources") or {}).items():
            if src not in cur["sources"]:
                continue
            for f, v in fields.items():
                if f not in cur["sources"][src]:
                    continue
                if (src, f) in SECRET_FIELDS and (v is None or v == "" or v == "__keep__"):
                    continue  # blank secret field means "keep the saved one"
                if (src, f) in SECRET_FIELDS and v == "__clear__":
                    v = ""
                if f in ("enabled", "video", "video_sound", "audio", "tag_only"):
                    v = bool(v)
                elif (src, f) == ("students", "usernames"):
                    names = split_usernames(str(v))
                    wrong = [n for n in names if not re.match(r"^[a-z0-9._]{1,30}$", n)]
                    if wrong:
                        raise ApiError(400, "These don't look like Instagram usernames: " + ", ".join(wrong[:5]))
                    if len(names) > STUDENTS_MAX:
                        raise ApiError(400, f"Up to {STUDENTS_MAX} student accounts")
                    v = "\n".join(names)
                elif (src, f) == ("students", "since"):
                    v = str(v).strip()
                    if v and not re.match(r"^\d{4}-\d{2}-\d{2}$", v):
                        raise ApiError(400, "The start date must be a date, like 2026-05-01")
                elif f == "max_video_mb":
                    try:
                        v = max(10, min(MAX_VIDEO_UPLOAD_BYTES // 1048576, int(v)))
                    except (TypeError, ValueError):
                        raise ApiError(400, "Largest video upload must be a number of MB (10 to 200)") from None
                elif f in ("max_video_seconds", "max_audio_seconds"):
                    lo, hi = (3, 60) if f == "max_video_seconds" else (5, 180)
                    try:
                        v = max(lo, min(hi, int(v)))
                    except (TypeError, ValueError):
                        what = "video" if f == "max_video_seconds" else "voice message"
                        raise ApiError(400, f"Longest {what} must be a number of seconds ({lo} to {hi})") from None
                else:
                    v = str(v).strip()
                cur["sources"][src][f] = v
        save_settings(cur)
        if any(k in body for k in ("hashtag", "more_hashtags", "sources")):
            POLL_NOW.set()
        return self.send_json(admin_settings_payload())

    def api_takeover(self):
        body = self.read_json()
        kind = body.get("kind")
        if kind not in TAKEOVER_KINDS:
            raise ApiError(400, "Unknown kind of moment")
        try:
            minutes = max(0, min(240, float(body.get("minutes") or 0)))
        except (TypeError, ValueError):
            raise ApiError(400, "Minutes must be a number") from None
        s = get_settings()
        spec = {"kind": kind}
        if kind == "message":
            title = str(body.get("title", "")).strip()[:120]
            if not title:
                raise ApiError(400, "Write the headline for the screens")
            spec.update(title=title, text=str(body.get("text", "")).strip()[:240])
        elif kind == "post":
            pid = str(body.get("post_id", ""))
            with DB_LOCK:
                row = DB.execute("SELECT status FROM posts WHERE id=?", (pid,)).fetchone()
            if not row or row["status"] != "approved":
                raise ApiError(400, "Only a post that's on the wall can go on every screen")
            spec["post_id"] = pid
        elif kind == "afterglow":
            if not re.match(r"^https?://\S+$", s.get("afterglow_url", "")):
                raise ApiError(400, "Add the afterglow's web address in Settings › Afterglow first")
        elif kind == "milestone":
            spec["n"] = approved_count()
            minutes = minutes or 0.2
        if s["paused"]:
            raise ApiError(409, "The wall is hidden right now. Bring it back first (the \"Wall is hidden: resume\" button), then start the moment.")
        with TAKEOVER_LOCK:
            start_takeover(spec, seconds=minutes * 60 if minutes else None)
        return self.send_json({"takeover": takeover_admin(), "stats": stats()})

    def api_takeover_end(self):
        with TAKEOVER_LOCK:
            t = state_get("takeover")
            now = time.time()
            if t:
                if t["starts_at"] > now:
                    state_set("takeover", None)          # not started yet: just cancel it
                else:                                     # end it on every screen at the same moment
                    t["ends_at"] = min(t.get("ends_at") or 1e12, now + TAKEOVER_LEAD)
                    state_set("takeover", t)
        return self.send_json({"takeover": takeover_admin(), "stats": stats()})

    def send_afterglow_zip(self):
        s = afterglow_status()
        if not s["ready"]:
            raise ApiError(404, "Build the afterglow first")
        path = AFTERGLOW_DIR / s["summary"]["zip"]
        size = path.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            shutil.copyfileobj(f, self.wfile, 1 << 20)

    # ---- static (dev mode, or when not using nginx)
    def route_static(self, path):
        if path in ("/", ""):
            return self.redirect("/display/")
        if path in ("/admin", "/display", "/submit", "/listen", "/capture", "/admin/afterglow", "/admin/cards"):
            return self.redirect(path + "/")
        if path.startswith("/admin/afterglow/"):
            # Preview of the last afterglow build (behind the moderator password, like the rest of /admin).
            if AFTERGLOW_LOCK.locked():
                raise ApiError(409, "The afterglow is being built. Try again in a moment.")
            return self.send_file(AFTERGLOW_DIR / "afterglow", path[len("/admin/afterglow/"):] or "index.html")
        if path.startswith("/admin/") or self.serve_static:
            if path.startswith("/media/"):
                return self.send_file(MEDIA_DIR, path[len("/media/"):])
            return self.send_file(WEB_DIR, path.lstrip("/"))
        if not path.startswith(("/api/", "/media/")):
            # Without --static the pages come from nginx; run on its own (a laptop demo), it needs --static.
            raise ApiError(404, "Not found. This server was started without --static, so it serves only the API: "
                                "for a laptop demo, stop it and start it with: python3 server/app.py --static")
        raise ApiError(404, "Not found")

    def send_reactions_csv(self):
        """Every tap, with what each reaction screen showed then (for a spreadsheet)."""
        import csv
        import io
        names = [r[0] for r in GW_REACTION_NAMES]
        with DB_LOCK:
            rows = DB.execute("SELECT ts, kind, screen, item FROM reactions ORDER BY ts").fetchall()
        info = {}
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["time", "reaction", "screen", "where", "row in the admin", "file", "on screen", "details", "item id"])
        for r in rows:
            if r["item"] not in info:
                info[r["item"]] = (dict(reaction_item_info(r["item"]), ref=reaction_item_ref(r["item"])) if r["item"] else
                                   {"label": "(not credited: no reaction screen was on)", "sub": "", "ref": ("", "", "")})
            i = info[r["item"]]
            w.writerow([datetime.fromtimestamp(r["ts"]).strftime("%Y-%m-%d %H:%M:%S"),
                        names[r["kind"]] if 0 <= r["kind"] < len(names) else r["kind"], r["screen"],
                        *i["ref"], i["label"], i["sub"], r["item"]])
        body = ("\ufeff" + buf.getvalue()).encode("utf-8")      # the mark makes Excel read the accents right
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", 'attachment; filename="gradwall-reactions.csv"')
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, base, rel):
        if rel.endswith("/") or rel == "":
            rel += "index.html"
        target = (base / urllib.parse.unquote(rel)).resolve()
        if base.resolve() not in target.parents or not target.is_file():
            raise ApiError(404, "Not found")
        self.send_response(200)
        self.send_header("Content-Type", STATIC_TYPES.get(target.suffix.lower(), "application/octet-stream"))
        self.send_header("Content-Length", str(target.stat().st_size))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-cache" if target.suffix == ".html" else "public, max-age=3600")
        self.end_headers()
        if self.command != "HEAD":
            with open(target, "rb") as f:
                shutil.copyfileobj(f, self.wfile, 1 << 20)

    def redirect(self, to):
        self.send_response(302)
        self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        self.end_headers()


# ---------------------------------------------------------------- deleting posts

DELETE_UNDO_SECONDS = 20      # a delete can be undone this long; then the post's text, names and files are wiped
DELETABLE = ("pending", "approved", "rejected")


def post_filter(status, source="", q=""):
    """The WHERE clause for one admin tab (with its source filter and search): shared by the list and "Delete all"."""
    where, args = [], []
    if status in DELETABLE:
        where.append("status=?")
        args.append(status)
    elif status == "flagged":
        where.append("flagged=1 AND status='pending'")
    elif status == "pinned":
        where.append("pinned=1 AND status='approved'")
    else:
        where.append("status IN ('pending', 'approved', 'rejected')")
    if source:
        where.append("source=?")
        args.append(source)
    if q:
        where.append("(text LIKE ? OR author_name LIKE ? OR author_handle LIKE ?)")
        args += [f"%{q}%"] * 3
    return " AND ".join(where), args


def delete_posts(ids):
    """Move posts to 'deleted' (off the wall at once). Returns the ids that were deleted."""
    ids = [str(i) for i in ids][:5000]
    now = time.time()
    with DB_LOCK:
        done = [r["id"] for r in DB.execute(
            f"SELECT id FROM posts WHERE status IN ('pending', 'approved', 'rejected') AND id IN ({','.join('?' * len(ids))})",
            ids).fetchall()] if ids else []
        DB.executemany("UPDATE posts SET prev_status=status, status='deleted', deleted_ts=?, pinned=0 WHERE id=?",
                       [(now, i) for i in done])
        DB.commit()
    if done:
        log(f"deleted {len(done)} posts (wiped in {DELETE_UNDO_SECONDS} s unless undone)")
        t = threading.Timer(DELETE_UNDO_SECONDS + 1, purge_deleted)
        t.daemon = True
        t.start()
    return done


def restore_posts(ids):
    ids = [str(i) for i in ids][:5000]
    with DB_LOCK:
        n = DB.executemany("UPDATE posts SET status=COALESCE(prev_status, 'pending'), prev_status=NULL, deleted_ts=NULL "
                           "WHERE id=? AND status='deleted'", [(i,) for i in ids]).rowcount
        DB.commit()
    return n


def purge_deleted(force=False):
    """Wipe deleted posts once they can't be undone: their files, text and names. Only a marker stays."""
    cutoff = time.time() + 1 if force else time.time() - DELETE_UNDO_SECONDS
    with DB_LOCK:
        rows = DB.execute("SELECT id, media_local FROM posts WHERE status='deleted' AND COALESCE(deleted_ts, 0) <= ?",
                          (cutoff,)).fetchall()
        if not rows:
            return 0
        DB.executemany("UPDATE posts SET status='gone', prev_status=NULL, text='', author_name='', author_handle='', "
                       "author_avatar=NULL, permalink=NULL, media_url=NULL, media_local=NULL, media_type='none', "
                       "media_count=0, flag_reason=NULL WHERE id=?", [(r["id"],) for r in rows])
        DB.commit()
        files = {r["media_local"] for r in rows if r["media_local"]}
        still_used = {r["media_local"] for r in DB.execute(
            f"SELECT media_local FROM posts WHERE media_local IN ({','.join('?' * len(files))})", list(files))} if files else set()
    removed = 0
    for name in files - still_used:
        stem = name.rsplit(".", 1)[0]
        for f in {name, stem + ".jpg", stem + ".gif"}:
            p = MEDIA_DIR / f
            if "/" not in f and p.is_file():
                p.unlink(missing_ok=True)
                removed += 1
    log(f"wiped {len(rows)} deleted posts ({removed} files)")
    return len(rows)


SOCIAL_SOURCES = ("instagram", "bluesky", "mastodon")


def deleted_among(ids):
    """How many of these post ids were deleted by a moderator (kept out of Pending by their marker)."""
    ids = list(ids)[:2000]
    if not ids:
        return 0
    with DB_LOCK:
        return DB.execute(f"SELECT COUNT(*) FROM posts WHERE status IN ('deleted', 'gone') AND id IN ({','.join('?' * len(ids))})",
                          ids).fetchone()[0]


def deleted_counts():
    with DB_LOCK:
        rows = DB.execute("SELECT source, COUNT(*) n FROM posts WHERE status='gone' GROUP BY source").fetchall()
    return {r["source"]: r["n"] for r in rows if r["source"] in SOCIAL_SOURCES}


def forget_deleted(source=None):
    """Remove the markers of deleted hashtag posts, so the next check can bring them back to Pending if they're
    still online. Guests' uploads can't come back: their only copy was wiped."""
    srcs = [source] if source in SOCIAL_SOURCES else list(SOCIAL_SOURCES)
    with DB_LOCK:
        n = DB.execute(f"DELETE FROM posts WHERE status='gone' AND source IN ({','.join('?' * len(srcs))})", srcs).rowcount
        DB.commit()
    POLL_NOW.set()
    return n


def stats():
    with DB_LOCK:
        rows = DB.execute("SELECT status, COUNT(*) n FROM posts GROUP BY status").fetchall()
        flagged = DB.execute("SELECT COUNT(*) FROM posts WHERE flagged=1 AND status='pending'").fetchone()[0]
        pinned = DB.execute("SELECT COUNT(*) FROM posts WHERE pinned=1 AND status='approved'").fetchone()[0]
    out = {"pending": 0, "approved": 0, "rejected": 0}
    out.update({r["status"]: r["n"] for r in rows if r["status"] in out})
    out.update(flagged=flagged, pinned=pinned, all=out["pending"] + out["approved"] + out["rejected"],
               videos_processing=VIDEO_JOBS["queued"], video_progress=VIDEO_JOBS.get("progress"),
               reactions_total=REACT_STATE["total"],
               takeover=takeover_admin())
    return out


def posters_payload(rk="posters"):
    s = get_settings()
    with DB_LOCK:
        rows = DB.execute("SELECT * FROM posters WHERE reel=? ORDER BY position, created_at", (rk,)).fetchall()
    counts = reaction_counts("poster:")
    out = [poster_admin(r) for r in rows]
    for p in out:
        p["reactions"] = counts.get("poster:" + p["id"])
    return {"posters": out, "reel": reel_admin(s, rk), "video_tools": video_tools(),
            "videos_processing": VIDEO_JOBS["queued"],
            "others_on": {k: bool(s[c["settings"]].get("on")) for k, c in REELS.items()}}


def admin_settings_payload():
    s = get_settings()
    masked = json.loads(json.dumps(s))
    for src, f in SECRET_FIELDS:
        masked["sources"][src][f + "_set"] = bool(s["sources"][src].get(f))
        masked["sources"][src][f] = ""
    with DB_LOCK:
        blocked = [dict(r) for r in DB.execute("SELECT source, handle, created_at FROM blocked_authors ORDER BY created_at DESC")]
    return {"settings": masked, "source_status": SOURCE_STATUS, "blocked_authors": blocked, "stats": stats(),
            "deleted_counts": deleted_counts(),
            "admin_password_set": bool(ADMIN_PASSWORD), "video_tools": video_tools()}


# ---------------------------------------------------------------- the server Pi itself: clock, backups, shut down
# The app can't do these from its sandbox (or container). It leaves a request in data/host/requests/,
# and deploy/host/gradwall-host.py, run as root by gradwall-host.path, does the job and writes the result back.

BACKUP_EVERY = 600                     # seconds between automatic backups to the USB stick
HELPER_FRESH = 2 * BACKUP_EVERY + 120  # the helper answers every backup, so it's "installed" if seen this recently
CLOCK_TOLERANCE_MS = 90_000            # the admin page warns when the Pi and the laptop disagree by more


def snapshot_db():
    """A consistent copy of the database for the backup (the live file can't be copied mid-write)."""
    HOST_DIR.mkdir(exist_ok=True)
    part = HOST_DIR / "snapshot.db.part"
    part.unlink(missing_ok=True)
    dst = sqlite3.connect(part)
    try:
        with DB_LOCK:
            DB.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")   # one self-contained file, no -wal beside it
    finally:
        dst.close()
    part.replace(HOST_DIR / "snapshot.db")


def host_request(action, **extra):
    req_dir = HOST_DIR / "requests"
    req_dir.mkdir(parents=True, exist_ok=True)
    rid = secrets.token_hex(6)
    tmp = HOST_DIR / f".request-{rid}"
    tmp.write_text(json.dumps({"id": rid, "t": int(time.time() * 1000), **extra}))
    tmp.replace(req_dir / action)   # appears in one piece, so the helper never reads half a request
    return rid


def host_read(name):
    try:
        out = json.loads((HOST_DIR / name).read_text())
        return out if isinstance(out, dict) else None
    except (OSError, ValueError):
        return None


def helper_ready():
    seen = (host_read("helper.json") or {}).get("seen")
    try:
        age = time.time() - datetime.fromisoformat(seen).timestamp()
    except (TypeError, ValueError):
        return False
    return age < HELPER_FRESH        # negative after the clock was set back: still fresh


def host_status():
    info = host_read("helper.json") or {}
    return {"helper": helper_ready(), "can_shutdown": info.get("shutdown", True) is not False,
            "backup_label": str(info.get("backup_label") or ""), "backup": host_read("backup.json"), "clock": host_read("clock.json"),
            "shutdown": host_read("shutdown.json"),
            "server_time_ms": int(time.time() * 1000), "backup_every": BACKUP_EVERY,
            "clock_tolerance_ms": CLOCK_TOLERANCE_MS}


def request_backup(action="backup"):
    snapshot_db()
    return host_request(action)


def backup_loop():
    time.sleep(60)
    while True:
        try:
            request_backup()
        except Exception as e:  # noqa: BLE001  (a full SD card must not stop the app)
            log(f"backup request failed: {e}")
        time.sleep(BACKUP_EVERY)


def wait_for_host(name, rid, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        res = host_read(name)
        if res and res.get("id") == rid:
            return res
        time.sleep(0.25)
    return None


NO_HELPER = ("The Pi's host helper isn't running, so this can't be done from here. "
             "On the server Pi run:  sudo systemctl enable --now gradwall-host.path")


# ---------------------------------------------------------------- demo data

DEMO = [
    ("Maya Okafor", "@maya.makes", "Final poster series is UP. Three years of grid obsession in one wall #{tag}", "#1d3cff", "#ffd400", "GRID\nSYSTEMS"),
    ("Jonah Reyes", "@jreyes.design", "Type specimen for my thesis typeface, Halcyon Mono. Come touch the risograph prints! #{tag}", "#111111", "#f4f1ea", "Aa\nHalcyon"),
    ("Priya S.", "@priyadraws", "So proud of everyone in this cohort #{tag}", None, None, None),
    ("Leo Park", "@leo.park", "Brand identity for a fictional botanical lab. The motion version is looping in room 204 #{tag}", "#0f5132", "#b8f2c9", "FLORA\nLAB"),
    ("Sam Whitfield", "@samwhit", "Zine table is stacked. Take one, leave a note #{tag}", "#ff5a1f", "#1a1a1a", "ZINE\nSTACK"),
    ("Ava Lindqvist", "@ava.lq", "Packaging system for a zero-waste tea brand #{tag}", "#e9d8c4", "#6b2d1a", "STEEP"),
    ("Dr. Morales", "@prof_morales", "Every year this show gets better. Congratulations, graduates. #{tag}", None, None, None),
    ("Kai Thompson", "@kaithompson", "Data viz on 10 years of city bike rides #{tag}", "#0b0b2a", "#5ef2ff", "10Y\nRIDES"),
]


def demo_svg(bg, fg, label, w, h):
    lines = label.split("\n")
    size = int(w / max(4.2, max(len(l) for l in lines) * 0.62))
    y0 = h / 2 - (len(lines) - 1) * size * 0.45
    texts = "".join(
        f'<text x="{w * 0.08:.0f}" y="{y0 + i * size * 0.9:.0f}" font-family="Arial Black, Arial, sans-serif" '
        f'font-weight="900" font-size="{size}" fill="{fg}" dominant-baseline="middle">{html.escape(l)}</text>'
        for i, l in enumerate(lines))
    deco = "".join(f'<rect x="{w * 0.08 + i * w * 0.06:.0f}" y="{h * 0.84:.0f}" width="{w * 0.035:.0f}" height="{w * 0.035:.0f}" fill="{fg}" opacity="{1 - i * 0.12:.2f}"/>' for i in range(6))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
            f'<rect width="100%" height="100%" fill="{bg}"/>{texts}{deco}</svg>')


def seed_demo():
    s = get_settings()
    tag = clean_tag(s["hashtag"])
    sizes = [(1600, 1200), (1080, 1350), None, (1600, 900), (1080, 1080), (1200, 1500), None, (1600, 1000)]
    sources = ["submit", "mastodon", "bluesky", "submit", "mastodon", "bluesky", "submit", "instagram"]
    for i, (name, handle, text, bg, fg, label) in enumerate(DEMO):
        sid = f"demo{i}"
        media_local = None
        if bg:
            w, h = sizes[i]
            media_local = f"demo-{i}.svg"
            (MEDIA_DIR / media_local).write_text(demo_svg(bg, fg, label, w, h))
        ingest({"source": sources[i], "source_id": sid, "author_name": name, "author_handle": handle,
                "text": text.format(tag=tag), "media_local": media_local, "media_type": "image" if bg else "none",
                "created_at": datetime.fromtimestamp(time.time() - (len(DEMO) - i) * 600, timezone.utc).isoformat()},
               s, fetch_media=False)
    with DB_LOCK:
        DB.execute("UPDATE posts SET status='approved', moderated_at=? WHERE source_id LIKE 'demo%' AND source_id NOT IN ('demo6','demo7')", (now_iso(),))
        DB.commit()
    log("Demo posts added: 6 approved, 2 pending.")


# ---------------------------------------------------------------- main


def main():
    ap = argparse.ArgumentParser(description="GradWall backend")
    ap.add_argument("--host", default=os.environ.get("GRADWALL_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("GRADWALL_PORT", "8787")))
    ap.add_argument("--static", action="store_true", help="also serve web/ and media/ (no nginx)")
    ap.add_argument("--no-poll", action="store_true", help="do not fetch from social networks")
    ap.add_argument("--seed-demo", action="store_true", help="insert demo posts and exit")
    args = ap.parse_args()

    db_init()
    purge_deleted(force=True)       # deletes left from before a restart can't be undone any more
    if args.seed_demo:
        seed_demo()
        return
    Handler.serve_static = args.static
    if not args.no_poll:
        threading.Thread(target=poller, daemon=True).start()
    threading.Thread(target=backup_loop, daemon=True).start()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    srv.daemon_threads = True
    log(f"GradWall on http://{args.host}:{args.port}  (static={'on' if args.static else 'off'}, "
        f"admin password={'set' if ADMIN_PASSWORD else 'NOT SET'})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
