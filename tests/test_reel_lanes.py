"""Two poster screens with their own posters, and tagged videos on both together. Run: python3 tests/test_reel_lanes.py"""
import os, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
os.environ["GRADWALL_DATA"] = tempfile.mkdtemp()
import app  # noqa: E402
import reel  # noqa: E402


class Lanes(unittest.TestCase):
    def test_build_cycle(self):
        c = reel.build_cycle([("a", 10), ("b", 6), ("c", 8)], 2, 30, lanes=2, videos=1, video_seconds=21)
        self.assertEqual(c, [["poster", "a", 10.0, ["a", "b"]], ["poster", "c", 10.0, ["c", "a"]],   # the odd one: from the start
                             ["video", None, 21.0], ["wall", None, 30.0]])
        self.assertEqual(reel.build_cycle([("a", 10)], 3, 30), [["poster", "a", 10.0], ["wall", None, 30.0]])  # as before
        self.assertEqual(reel._index_of(c, "b"), 0)          # "show now" finds screen 2's poster too

    def test_two_screens(self):
        app.db_init()
        now = app.now_iso()
        for n, pid in enumerate("pqrs"):
            app.DB.execute("INSERT INTO posters (id, position, original_name, status, created_at, reel, kind, file, seconds) "
                           "VALUES (?,?,?,?,?,?,?,?,?)", (pid, n, pid, "ready", now, "posters", "video", pid + ".mp4", 6))
        for n, pid in enumerate(("t1", "t2")):
            app.DB.execute("INSERT INTO posts (id, source, source_id, hashtag, author_name, text, media_type, media_local, "
                           "status, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (pid, "upload", pid, "gradshow2026", "Mo", "look", "video", pid + ".mp4", "approved", f"2026-05-0{n + 1}"))
        app.DB.commit()
        s = app.get_settings()
        s["reel"].update(on=True, per_turn=1, wall_seconds=10, lanes=2, videos=1)
        app.save_settings(s)
        one, two = app.reel_for_wall(s, "posters", 1), app.reel_for_wall(s, "posters", 2)
        self.assertEqual([x["start"] for x in one["segments"]], [x["start"] for x in two["segments"]])   # same timing
        pairs = [(a["id"], b["id"]) for a, b in zip(one["segments"], two["segments"])]
        self.assertIn(("p", "q"), pairs)                                       # their own posters at the same time
        self.assertIn(("r", "s"), pairs)
        vids = [a for a, b in pairs if a and a.startswith("v:")]
        self.assertTrue(vids and all((a, a) in pairs for a in vids))           # the same tagged video on both
        self.assertEqual(vids[:2], ["v:t1", "v:t2"])                           # taking turns
        v = one["posters"]["v:t1"]
        self.assertEqual((v["src"], v["tagged"], v["audio"], v["kicker"], v["designer"]),
                         ("/media/t1.mp4", True, True, "#gradshow2026", "Mo"))
        self.assertEqual(app.reel_for_wall(s, "posters", 3)["lane"], 1)       # a 3rd screen with 2 lanes: like screen 1
        # no approved videos: their turn goes to the wall
        app.DB.execute("UPDATE posts SET status='pending'"); app.DB.commit()
        app.TAGGED_PICKS.clear()
        later = app.reel_for_wall(s, "posters", 1)
        self.assertFalse(any(str(x["id"]).startswith("v:") for x in later["segments"]))
        self.assertIn("wall", [x["kind"] for x in later["segments"]])


if __name__ == "__main__":
    unittest.main()
