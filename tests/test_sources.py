"""Parser tests with sample API payloads (no network). Run: python3 tests/test_sources.py"""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
os.environ["GRADWALL_DATA"] = tempfile.mkdtemp()
import app  # noqa: E402

MASTO = [{
    "id": "1", "uri": "https://mastodon.art/users/ana/statuses/1", "url": "https://mastodon.art/@ana/1",
    "created_at": "2026-05-01T18:00:00.000Z", "visibility": "public", "sensitive": False, "spoiler_text": "",
    "content": "<p>Opening night! <a href=\"x\">#<span>GradShow2026</span></a></p><p>Second line &amp; more</p>",
    "account": {"acct": "ana", "username": "ana", "display_name": "Ana", "avatar_static": "a.png"},
    "media_attachments": [{"type": "image", "url": "https://files/x.jpg"}], "reblog": None,
}, {"id": "2", "uri": "u2", "visibility": "public", "reblog": {"id": "x"}, "content": "", "account": {}, "media_attachments": []},
   {"id": "3", "uri": "u3", "url": "u3", "visibility": "direct", "content": "secret", "account": {}, "media_attachments": []}]

BSKY = {"posts": [{
    "uri": "at://did:plc:abc/app.bsky.feed.post/3kxyz", "indexedAt": "2026-05-01T18:00:00Z",
    "author": {"handle": "leo.bsky.social", "displayName": "Leo", "avatar": "av"},
    "record": {"text": "Room 204 is wild #gradshow2026", "createdAt": "2026-05-01T17:59:59.123456789Z"},
    "embed": {"$type": "app.bsky.embed.images#view", "images": [{"fullsize": "https://cdn/full.jpg"}, {"fullsize": "b"}]},
    "labels": [{"val": "nudity"}],
}, {"uri": "at://d/app.bsky.feed.post/2", "author": {"handle": "x"}, "record": {"text": "gradshow2026 without hash"}}]}


class T(unittest.TestCase):
    def test_mastodon(self):
        app.http_json = lambda url, **kw: MASTO
        out = app.fetch_mastodon({"instances": "mastodon.art"}, "gradshow2026")
        self.assertEqual(len(out), 1)               # reblog and direct message dropped
        p = out[0]
        self.assertEqual(p["author_handle"], "@ana@mastodon.art")
        self.assertEqual(p["text"], "Opening night! #GradShow2026\n\nSecond line & more")
        self.assertEqual(p["media_url"], "https://files/x.jpg")

    def test_mastodon_one_server_down(self):
        def fake(url, **kw):
            if "locked.example" in url:
                raise RuntimeError("HTTP 401 from locked.example: {}")
            return MASTO
        app.http_json = fake
        app.SOURCE_WARNINGS["mastodon"] = []
        out = app.fetch_mastodon({"instances": "locked.example, mastodon.art"}, "gradshow2026")
        self.assertEqual(len(out), 1)
        self.assertIn("logged-in users", app.SOURCE_WARNINGS["mastodon"][0])
        app.http_json = lambda url, **kw: (_ for _ in ()).throw(RuntimeError("HTTP 401 from x"))
        with self.assertRaises(RuntimeError):
            app.fetch_mastodon({"instances": "locked.example"}, "gradshow2026")

    def test_bluesky(self):
        app.http_json = lambda url, **kw: BSKY
        out = app.fetch_bluesky({}, "gradshow2026")
        self.assertEqual(len(out), 1)               # second post lacks the actual hashtag
        p = out[0]
        self.assertEqual(p["permalink"], "https://bsky.app/profile/leo.bsky.social/post/3kxyz")
        self.assertEqual(p["media_count"], 2)
        self.assertIn("nudity", p["flag_reason"])
        self.assertEqual(app.norm_iso(p["created_at"]), "2026-05-01T17:59:59Z")

    def test_ingest_flags_and_blocks(self):
        app.db_init()
        s = app.get_settings(); s["blocked_words"] = "bad"
        item = {"source": "mastodon", "source_id": "z1", "author_handle": "@troll", "text": "so BAD", "created_at": None}
        self.assertTrue(app.ingest(item, s, fetch_media=False))
        self.assertFalse(app.ingest(item, s, fetch_media=False))      # duplicate ignored
        row = app.DB.execute("SELECT * FROM posts WHERE id='mastodon:z1'").fetchone()
        self.assertEqual((row["status"], row["flagged"]), ("pending", 1))
        app.DB.execute("INSERT INTO blocked_authors VALUES ('mastodon','@troll','')")
        app.ingest(dict(item, source_id="z2", text="hi"), s, fetch_media=False)
        self.assertEqual(app.DB.execute("SELECT status FROM posts WHERE id='mastodon:z2'").fetchone()[0], "rejected")

    def test_sniff(self):
        self.assertEqual(app.sniff_media(b"\xff\xd8\xff\xe0" + b"0" * 12), ("jpg", "image"))
        self.assertEqual(app.sniff_media(b"<svg onload=alert(1)>"), (None, None))

    def test_bluesky_video(self):
        vid = {"posts": [{
            "uri": "at://did:plc:v/app.bsky.feed.post/9", "author": {"handle": "mo.bsky.social"},
            "record": {"text": "Motion reel #gradshow2026"},
            "embed": {"$type": "app.bsky.embed.video#view", "thumbnail": "https://video.bsky.app/t.jpg",
                      "playlist": "https://video.bsky.app/watch/did/abc/playlist.m3u8"}}]}
        app.http_json = lambda url, **kw: vid
        p = app.fetch_bluesky({}, "gradshow2026")[0]
        self.assertEqual(p["video_hls"], "https://video.bsky.app/watch/did/abc/playlist.m3u8")
        self.assertEqual((p["media_type"], p["media_url"]), ("image", "https://video.bsky.app/t.jpg"))  # fallback still

    def test_hls_best_variant(self):
        master = (b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=600000,RESOLUTION=640x360\n360p/video.m3u8\n"
                  b"#EXT-X-STREAM-INF:BANDWIDTH=2500000,RESOLUTION=1280x720\n720p/video.m3u8\n"
                  b"#EXT-X-STREAM-INF:BANDWIDTH=9000000,RESOLUTION=3840x2160\n2160p/video.m3u8\n")
        app.http_request = lambda url, **kw: (master, {})
        self.assertEqual(app.hls_best_variant("https://video.bsky.app/watch/a/playlist.m3u8"),
                         "https://video.bsky.app/watch/a/720p/video.m3u8")   # largest up to 1080p
        app.http_request = lambda url, **kw: (b"#EXTM3U\n#EXTINF:4,\nseg0.ts\n", {})
        self.assertEqual(app.hls_best_variant("https://v/x.m3u8"), "https://v/x.m3u8")  # already a media playlist

    def test_video_copy_or_convert(self):
        h264 = {"codec_name": "h264", "pix_fmt": "yuv420p", "width": 1920, "height": 1080}
        self.assertTrue(app.can_copy_video(h264))                                    # Android: trim only
        self.assertFalse(app.can_copy_video({**h264, "codec_name": "hevc"}))         # iPhone HEVC: convert
        self.assertFalse(app.can_copy_video({**h264, "width": 3840, "height": 2160}))  # 4K: shrink
        self.assertFalse(app.can_copy_video({**h264, "side_data_list": [{"rotation": -90}]}))  # sideways phone clip
        self.assertTrue(app.can_copy_video({**h264, "bit_rate": "4000000"}))                  # light enough to keep
        self.assertFalse(app.can_copy_video({**h264, "bit_rate": "15000000"}))                # phone bitrate: re-encode
        self.assertFalse(app.can_copy_video(h264, {"format": {"bit_rate": "15000000"}}))       # file-level rate counts too
        self.assertEqual(app.stream_rotation({"tags": {"rotate": "90"}}), 90)

    def test_video_falls_back_without_ffmpeg(self):
        app.FFMPEG = None
        saved = []
        app.download_media = lambda url, key: (saved.append(url), ("still.jpg", "image"))[1]
        settings = app.get_settings()
        app.ingest({"source": "bluesky", "source_id": "vid1", "text": "x #gradshow2026", "media_url": "https://v/t.jpg",
                    "media_type": "image", "video_hls": "https://video.bsky.app/p.m3u8", "media_count": 1}, settings)
        self.assertEqual(saved, ["https://v/t.jpg"])
        self.assertFalse(app.videos_open(settings))   # upload page offers photos only

    def test_sniff_audio(self):
        self.assertEqual(app.sniff_audio(b"ID3\x04\x00" + b"\x00" * 11), "audio")               # MP3
        self.assertEqual(app.sniff_audio(b"RIFF\x00\x00\x00\x00WAVEfmt "), "audio")             # WAV
        self.assertEqual(app.sniff_audio(b"OggS\x00\x02" + b"\x00" * 10), "audio")
        self.assertEqual(app.sniff_audio(b"#!AMR\n" + b"\x00" * 10), "audio")                    # Android recorder
        self.assertIsNone(app.sniff_audio(b"<html><body>hi</b"))
        self.assertIsNone(app.sniff_audio(b"\xff"))

    def test_waveform_filter_uses_accent(self):
        f = app.waveform_gif_filter(12.5, "#1D3CFF")
        self.assertIn("colors=0x1D3CFF", f)
        self.assertIn("t/12.500", f)                     # fills over exactly the message's length
        self.assertIn("colors=0xff5a1f", app.waveform_gif_filter(3, "not-a-colour"))

    def test_image_size(self):
        import afterglow, struct, zlib
        d = tempfile.mkdtemp()
        def chunk(t, b): return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b))
        png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 40, 30, 8, 2, 0, 0, 0))
        gif = b"GIF89a" + struct.pack("<HH", 12, 7) + b"\0" * 10
        jpg = b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 16) + b"\0" * 14 + b"\xff\xc0" + struct.pack(">HBHH", 17, 8, 480, 640) + b"\0" * 12
        for name, data, size in (("a.png", png, (40, 30)), ("a.gif", gif, (12, 7)), ("a.jpg", jpg, (640, 480))):
            with open(os.path.join(d, name), "wb") as f:
                f.write(data)
            self.assertEqual(tuple(afterglow.image_size(os.path.join(d, name))), size, name)
        self.assertIsNone(afterglow.image_size(os.path.join(d, "missing.png")))

    def test_afterglow_who_goes_in(self):
        app.db_init()
        s = app.get_settings()
        base = {"text": "hello", "created_at": "2026-05-01T18:00:00Z"}
        app.ingest(dict(base, source="submit", source_id="yes", archive_ok=True), s, fetch_media=False)
        app.ingest(dict(base, source="submit", source_id="no", archive_ok=False), s, fetch_media=False)
        app.ingest(dict(base, source="bluesky", source_id="soc", author_handle="@b"), s, fetch_media=False)
        app.DB.execute("UPDATE posts SET status='approved'"); app.DB.commit()
        row = lambda i: app.DB.execute("SELECT * FROM posts WHERE id=?", (i,)).fetchone()  # noqa: E731
        self.assertTrue(app.in_afterglow(row("submit:yes"), s))
        self.assertFalse(app.in_afterglow(row("submit:no"), s))           # the guest said no
        self.assertTrue(app.in_afterglow(row("bluesky:soc"), s))
        self.assertFalse(app.in_afterglow(row("bluesky:soc"), dict(s, afterglow_social=False)))
        app.DB.execute("UPDATE posts SET archive_hide=1 WHERE id='submit:yes'"); app.DB.commit()
        self.assertFalse(app.in_afterglow(row("submit:yes"), s))          # a moderator left it out

    def test_afterglow_page_escapes(self):
        import afterglow
        app.db_init()
        s = app.get_settings()
        app.ingest({"source": "submit", "source_id": "xss", "archive_ok": True, "created_at": "2026-05-01T18:00:00Z",
                    "author_name": "<b>Eve</b>", "text": '<img src=x onerror=alert(1)> javascript:alert(1) https://ok.example/?a="1" #tag'},
                   s, fetch_media=False)
        app.DB.execute("UPDATE posts SET status='approved' WHERE id='submit:xss'"); app.DB.commit()
        rows = app.DB.execute("SELECT * FROM posts WHERE id='submit:xss'").fetchall()
        out = tempfile.mkdtemp()
        summary = afterglow.build(rows, s, app.MEDIA_DIR, out, lambda r: app.in_afterglow(r, s), make_zip=True)
        self.assertEqual(summary["counts"]["words"], 1)
        page = open(os.path.join(out, "afterglow", "index.html"), encoding="utf-8").read()
        self.assertNotIn("<img src=x", page)
        self.assertNotIn("<b>Eve</b>", page)
        self.assertNotIn('href="javascript', page)
        self.assertIn('href="https://ok.example/?a=&quot;1&quot;"', page)
        self.assertTrue(os.path.isfile(os.path.join(out, summary["zip"])))


    def _fresh(self, n_approved, milestones="5, 10, 25"):
        app.db_init()
        app.DB.execute("DELETE FROM posts"); app.DB.execute("DELETE FROM state"); app.DB.commit()
        s = dict(app.get_settings(), milestones=milestones, milestones_on=True, paused=False)
        app.save_settings(s)
        for i in range(n_approved):
            app.ingest({"source": "submit", "source_id": f"m{i}", "text": "hi", "created_at": "2026-05-01T18:00:00Z"}, s, fetch_media=False)
        app.DB.execute("UPDATE posts SET status='approved'"); app.DB.commit()
        return s

    def test_booth_only_on_staff_network(self):
        self.assertTrue(app.on_staff_network("10.42.0.57"))      # a screen on the staff Wi-Fi
        self.assertTrue(app.on_staff_network("127.0.0.1"))       # the laptop try-out
        self.assertFalse(app.on_staff_network("10.43.0.57"))     # a guest's phone on the upload Wi-Fi
        self.assertFalse(app.on_staff_network("192.168.1.5"))    # the venue network
        self.assertFalse(app.on_staff_network("not-an-ip"))

    def test_parse_milestones(self):
        self.assertEqual(app.parse_milestones("50, 25 25,x, 0, -3 100"), [25, 50, 100])
        self.assertEqual(app.parse_milestones(""), [])

    def test_milestone_celebrates_the_biggest_once(self):
        s = self._fresh(12)                                   # bulk approve passed 5 and 10 at once
        app.check_milestones()
        t = app.current_takeover(s)
        self.assertEqual((t["kind"], t["n"]), ("milestone", 10))
        self.assertAlmostEqual(t["starts_at"] - app.time.time(), app.TAKEOVER_LEAD, delta=1)
        app.state_set("takeover", None)
        app.check_milestones()                                # same count again: no second party
        self.assertIsNone(app.current_takeover(s))

    def test_milestone_waits_for_a_moment_and_a_paused_wall(self):
        s = self._fresh(6)
        msg = app.start_takeover({"kind": "message", "title": "Speeches"}, seconds=60)
        app.check_milestones()
        self.assertEqual(app.current_takeover(s)["id"], msg["id"])     # the message keeps the screens
        app.state_set("takeover", dict(msg, ends_at=app.time.time() - 1))
        self.assertIsNone(app.current_takeover(dict(s, paused=True)))  # paused: it keeps waiting
        self.assertEqual(app.current_takeover(s)["n"], 5)               # then it runs

    def test_milestones_off(self):
        s = self._fresh(30)
        app.save_settings(dict(s, milestones_on=False))
        app.check_milestones()
        self.assertIsNone(app.current_takeover(s))

    def test_post_moment_ends_when_unapproved(self):
        s = self._fresh(1, milestones="")
        app.start_takeover({"kind": "post", "post_id": "submit:m0"}, seconds=None)
        wall = app.takeover_for_wall(app.current_takeover(s), s)
        self.assertEqual(wall["post"]["id"], "submit:m0")
        self.assertIsNone(wall["ends_at"])                    # "until I end it"
        app.DB.execute("UPDATE posts SET status='rejected'"); app.DB.commit()
        self.assertIsNone(app.current_takeover(s))

    def test_afterglow_moment_carries_the_url(self):
        s = self._fresh(0, milestones="")
        s = dict(s, afterglow_url="https://example.edu/show/")
        t = app.start_takeover({"kind": "afterglow"}, seconds=60)
        wall = app.takeover_for_wall(t, s)
        self.assertEqual(wall["url"], "https://example.edu/show/")
        self.assertEqual(wall["starts_at"], int(t["starts_at"] * 1000))
        self.assertEqual(app.takeover_admin()["label"], "The afterglow QR code")


class MoreTags(unittest.TestCase):
    def test_split_and_limit(self):
        self.assertEqual(app.split_tags("#SCCGRD, gdshow26  #gd-show; sccgrd"), ["SCCGRD", "gdshow26", "gdshow"])
        s = dict(app.DEFAULT_SETTINGS, hashtag="GradShow2026", more_hashtags="gradshow2026, SCCGRD")
        self.assertEqual(app.search_tags(s), ["GradShow2026", "SCCGRD"])   # the main tag isn't searched twice

    def test_poll_every_tag(self):
        calls = []
        post = lambda sid, tag: {"source": "mastodon", "source_id": sid, "author_name": "A", "author_handle": "@a",
                                 "text": f"hi #{tag}", "permalink": "", "media_url": None, "media_type": "none",
                                 "media_count": 0, "created_at": "2026-05-01T18:00:00Z"}

        def fake(cfg, tag):
            calls.append(tag)
            if tag == "broken":
                raise RuntimeError("Instagram has no hashtag #broken")
            # "both" carries both tags, so both searches find it: it must come in once
            return [post("m-" + tag, tag), post("both", tag)]
        if app.DB is None:
            app.db_init()
        old = dict(app.FETCHERS)
        app.FETCHERS.clear(); app.FETCHERS["mastodon"] = fake
        try:
            s = app.get_settings()
            s.update(hashtag="mainTag", more_hashtags="extra, broken")
            s["sources"]["mastodon"]["enabled"] = True
            app.save_settings(s)
            app.poll_once()
        finally:
            app.FETCHERS.clear(); app.FETCHERS.update(old)
        self.assertEqual(calls, ["mainTag", "extra", "broken"])
        rows = {r["source_id"]: r["hashtag"] for r in app.DB.execute("SELECT source_id, hashtag FROM posts WHERE source='mastodon'")}
        self.assertEqual(rows.get("m-mainTag"), "mainTag")
        self.assertEqual(rows.get("m-extra"), "extra")
        self.assertEqual(rows.get("both"), "mainTag")                       # once, under the first tag that found it
        st = app.SOURCE_STATUS["mastodon"]
        self.assertFalse(st["ok"])
        self.assertIn("3 new", st["message"]); self.assertIn("#broken: Instagram has no hashtag", st["message"])

    def test_deleted_kept_out_then_back(self):
        if app.DB is None:
            app.db_init()
        item = lambda sid: {"source": "bluesky", "source_id": sid, "author_name": "B", "author_handle": "@b",
                            "text": "#gradshow2026", "permalink": "", "media_url": None, "media_type": "none",
                            "media_count": 0, "created_at": "2026-05-01T18:00:00Z"}
        fake = lambda cfg, tag: [item("k1"), item("k2")]
        old = dict(app.FETCHERS)
        app.FETCHERS.clear(); app.FETCHERS["bluesky"] = fake
        try:
            s = app.get_settings(); s.update(hashtag="gradshow2026", more_hashtags="")
            s["sources"]["bluesky"]["enabled"] = True; s["sources"]["mastodon"]["enabled"] = False
            app.save_settings(s)
            app.poll_once()
            app.delete_posts(["bluesky:k1", "bluesky:k2"]); app.purge_deleted(force=True)
            app.poll_once()
            self.assertIn("2 found, 0 new · 2 of them you deleted", app.SOURCE_STATUS["bluesky"]["message"])
            self.assertEqual(app.deleted_counts().get("bluesky"), 2)
            self.assertEqual(app.forget_deleted("bluesky"), 2)
            app.poll_once()
            self.assertEqual(app.SOURCE_STATUS["bluesky"]["message"], "2 found, 2 new")
            self.assertEqual(app.DB.execute("SELECT status FROM posts WHERE id='bluesky:k1'").fetchone()[0], "pending")
        finally:
            app.FETCHERS.clear(); app.FETCHERS.update(old)

class Students(unittest.TestCase):
    def test_students(self):
        if app.DB is None:
            app.db_init()
        self.assertEqual(app.split_usernames("@Ana.Design, leo_makes\nhttps://www.instagram.com/mira.studio/ ana.design"),
                         ["ana.design", "leo_makes", "mira.studio"])
        media = lambda i, ts, cap: {"id": i, "caption": cap, "media_type": "IMAGE", "media_url": "https://cdn/x.jpg",
                                    "permalink": "https://instagram.com/p/" + i, "timestamp": ts}
        urls = []

        def fake(url, **kw):
            urls.append(url)
            if "leo_makes" in url:
                raise RuntimeError('HTTP 400 from graph.facebook.com: {"error":{"message":"Invalid user id","code":110}}')
            return {"business_discovery": {"username": "ana.design", "name": "Ana Ruiz", "media": {"data": [
                media("s1", "2026-05-02T18:00:00+0000", "Setting up my table #gradshow2026"),
                media("s2", "2026-05-02T19:00:00+0000", "No tag on this one"),
                media("old", "2025-01-01T10:00:00+0000", "old portfolio piece")]}}}
        old_http, old_dl = app.http_json, app.download_media
        app.http_json = fake
        app.download_media = lambda url, key: (None, None)   # no network in tests
        app._STUDENT_TURN["i"] = 0
        old = dict(app.FETCHERS)
        app.FETCHERS.clear(); app.FETCHERS["students"] = app.fetch_students
        try:
            s = app.get_settings(); s.update(hashtag="gradshow2026", more_hashtags="", poll_seconds=150)
            s["sources"]["instagram"].update(user_id="17840000", access_token="tok")
            s["sources"]["students"].update(enabled=True, usernames="ana.design\nleo_makes", since="2026-05-01", tag_only=False)
            app.save_settings(s)
            # the hashtag search found s1 first, without a name
            app.ingest({"source": "instagram", "source_id": "s1", "author_name": "", "author_handle": "", "text": "x",
                        "permalink": "", "media_url": None, "media_type": "none", "media_count": 0,
                        "created_at": "2026-05-02T18:00:00Z"}, app.get_settings(), fetch_media=False)
            app.poll_once()
            self.assertEqual(len(urls), 2)                                       # 2 accounts, 2 per check at 150 s
            self.assertIn("business_discovery.username(ana.design)", app.urllib.parse.unquote(urls[0]))
            row = lambda i: app.DB.execute("SELECT * FROM posts WHERE id=?", (i,)).fetchone()  # noqa: E731
            self.assertEqual(row("instagram:s1")["author_handle"], "@ana.design")  # credited now
            self.assertEqual(row("instagram:s2")["author_name"], "Ana Ruiz")
            self.assertIsNone(row("instagram:old"))                               # before the start date
            st = app.SOURCE_STATUS["students"]
            self.assertFalse(st["ok"])
            self.assertIn("can't read @leo_makes: not found, or not a public Creator/Business account", st["message"])
            self.assertIn("2 accounts", st["message"])
            # only posts with the hashtag
            s = app.get_settings(); s["sources"]["students"]["tag_only"] = True; app.save_settings(s)
            app.DB.execute("DELETE FROM posts WHERE id='instagram:s2'"); app.DB.commit()
            app.poll_once()
            self.assertIsNone(row("instagram:s2"))
        finally:
            app.http_json, app.download_media = old_http, old_dl
            app.FETCHERS.clear(); app.FETCHERS.update(old)

    def test_instagram_video_without_file(self):
        if app.DB is None:
            app.db_init()
        def fake(url, **kw):
            if "ig_hashtag_search" in url:
                return {"data": [{"id": "h1"}]}
            if "recent_media" in url:
                return {"data": [{"id": "rv1", "media_type": "VIDEO", "caption": "reel with music #gradshow2026",
                                  "permalink": "https://instagram.com/reel/x", "timestamp": "2026-05-02T18:00:00+0000"}]}
            return {"business_discovery": {"username": "ana.design", "media": {"data": [
                {"id": "rv2", "media_type": "VIDEO", "thumbnail_url": "https://cdn/thumb.jpg", "caption": "my reel",
                 "permalink": "p", "timestamp": "2026-05-02T19:00:00+0000"}]}}}
        old_http, old_dl = app.http_json, app.download_media
        app.http_json, app.download_media = fake, (lambda url, key: (None, None))
        old = dict(app.FETCHERS)
        app.FETCHERS.clear(); app.FETCHERS.update(instagram=app.fetch_instagram, students=app.fetch_students)
        try:
            s = app.get_settings(); s.update(hashtag="gradshow2026", more_hashtags="")
            s["sources"]["instagram"].update(enabled=True, user_id="1", access_token="t")
            s["sources"]["students"].update(enabled=True, usernames="ana.design", since="2026-05-01", tag_only=False)
            app.save_settings(s)
            app.poll_once()
            self.assertIn("1 video without the video file", app.SOURCE_STATUS["instagram"]["message"])
            self.assertIn("1 video without the video file", app.SOURCE_STATUS["students"]["message"])
            r = app.DB.execute("SELECT media_type, media_url FROM posts WHERE id='instagram:rv2'").fetchone()
            self.assertEqual((r["media_type"], r["media_url"]), ("image", "https://cdn/thumb.jpg"))   # its still frame
        finally:
            app.http_json, app.download_media = old_http, old_dl
            app.FETCHERS.clear(); app.FETCHERS.update(old)

    def test_meta_error_words(self):
        e = lambda code, m: 'HTTP 400 from graph.facebook.com: {"error":{"message":"%s","code":%d}}' % (m, code)  # noqa: E731
        self.assertIn("isn't allowed", app.meta_error_words(e(10, "(#10) Application does not have permission for this action")))
        self.assertIn("expired", app.meta_error_words(e(190, "Error validating access token")))
        self.assertIn("not found", app.meta_error_words(e(110, "Invalid user id")))
        self.assertIn("Meta says: odd", app.meta_error_words(e(1, "odd")))

class VideoRetry(unittest.TestCase):
    def test_failed_video_is_explained_then_retried(self):
        if app.DB is None:
            app.db_init()
        tries = []

        def fake_fetch_video(item, key, secs, sound=False):
            tries.append(item["media_url"])
            if "old" in item["media_url"]:
                raise RuntimeError("HTTP Error 403: Forbidden")
            return "saved.mp4"
        old = app.fetch_video, app.video_tools, app.download_media
        app.fetch_video, app.video_tools = fake_fetch_video, (lambda: True)
        app.download_media = lambda url, key: ("still.jpg", "image")
        try:
            s = app.get_settings()
            item = lambda url: {"source": "instagram", "source_id": "vr1", "author_name": "", "author_handle": "",  # noqa: E731
                                "text": "reel", "permalink": "p", "media_url": url, "media_type": "video",
                                "poster_url": "https://cdn/still.jpg", "media_count": 1, "created_at": "2026-05-02T18:00:00Z"}
            self.assertTrue(app.ingest(item("https://cdn/old.mp4"), s))
            r = app.DB.execute("SELECT * FROM posts WHERE id='instagram:vr1'").fetchone()
            self.assertEqual((r["media_type"], r["media_local"]), ("image", "still.jpg"))   # its still, not the raw video
            self.assertIn("expired or was refused", r["media_error"])
            self.assertIn("Video", "Video")   # admin shows media_error
            self.assertEqual(app.admin_post(r)["media_error"], r["media_error"])
            # the next check brings a fresh link: saved
            self.assertFalse(app.ingest(item("https://cdn/fresh.mp4"), s))
            r = app.DB.execute("SELECT * FROM posts WHERE id='instagram:vr1'").fetchone()
            self.assertEqual((r["media_type"], r["media_local"], r["media_error"]), ("video", "saved.mp4", None))
            app.ingest(item("https://cdn/fresh.mp4"), s)
            self.assertEqual(len(tries), 2)                                    # not tried again once saved
            # the wall never gets a remote video link
            fake = dict(r); fake.update(media_local=None, media_url="https://cdn/x.mp4", media_type="video")
            self.assertIsNone(app.public_post(fake)["media"])
        finally:
            app.fetch_video, app.video_tools, app.download_media = old

class InstagramPace(unittest.TestCase):
    def test_rate_limit_pauses_and_pacing(self):
        if app.DB is None:
            app.db_init()
        calls = []
        limit = {"hit": True}

        def fake(url, **kw):
            calls.append(url)
            if limit["hit"]:
                raise RuntimeError('HTTP 403 from graph.facebook.com: {"error":{"message":"(#4) Application request limit '
                                   'reached","code":4,"type":"OAuthException","is_transient":true}}')
            if "ig_hashtag_search" in url:
                return {"data": [{"id": "h"}]}
            return {"data": []}
        old_http = app.http_json
        app.http_json = fake
        old = dict(app.FETCHERS)
        app.FETCHERS.clear(); app.FETCHERS["instagram"] = app.fetch_instagram
        app.IG_PACE.update(pause_until=0.0, next={}); app._IG.clear()
        try:
            s = app.get_settings(); s.update(hashtag="one", more_hashtags="two, three")
            s["sources"]["instagram"].update(enabled=True, user_id="1", access_token="t")
            app.save_settings(s)
            app.poll_once()
            self.assertEqual(len(calls), 1)                              # stopped at the first refusal
            st = app.SOURCE_STATUS["instagram"]["message"]
            self.assertIn("request limit", st); self.assertNotIn("fbtrace", st); self.assertNotIn("{", st)
            app.poll_once()
            self.assertEqual(len(calls), 1)                              # paused: no requests
            self.assertIn("paused until", app.SOURCE_STATUS["instagram"]["message"])
            # after the pause: 3 tags are checked, then not again until their turn (3 tags: every 2 minutes)
            limit["hit"] = False; app.IG_PACE.update(pause_until=0.0, next={})
            app.poll_once(); n = len(calls)
            self.assertEqual(n, 1 + 6)                                   # 3 x (search + recent media)
            app.poll_once()
            self.assertEqual(len(calls), n)
            self.assertGreater(app.IG_PACE["next"]["instagram"] - app.time.time(), 100)
        finally:
            app.http_json = old_http
            app.FETCHERS.clear(); app.FETCHERS.update(old)
            app.IG_PACE.update(pause_until=0.0, next={})

if __name__ == "__main__":
    unittest.main(verbosity=2)
