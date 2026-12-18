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


if __name__ == "__main__":
    unittest.main(verbosity=2)
