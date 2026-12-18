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


if __name__ == "__main__":
    unittest.main(verbosity=2)
