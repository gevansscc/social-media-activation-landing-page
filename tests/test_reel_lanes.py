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
        app.video_length = lambda name: {"t1.mp4": 30.0, "t2.mp4": 95.0}[name]       # no real files here
        s = app.get_settings()
        s["reel"].update(on=True, per_turn=1, wall_seconds=10, lanes=2, videos=1, video_seconds=120)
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
        # each tagged video's turn lasts as long as the video: 30 s, then 95 s; the wall follows right after
        segs = app.reel_for_wall(s, "posters", 1)["segments"]
        for n, x in enumerate(segs[:-1]):
            if x["id"] in ("v:t1", "v:t2"):
                self.assertEqual(x["end"] - x["start"], {"v:t1": 30500, "v:t2": 95500}[x["id"]])
                self.assertEqual(segs[n + 1]["start"], x["end"])
        # the same picks a minute later (kept in the schedule, so the screens never disagree)
        st = app.reel_state(s, "posters")
        later = app.reel.roll(st, app.time.time() + 60)
        self.assertEqual(app.reel.segments(later, app.time.time() + 60, horizon=30)[0]["start"],
                         [x for x in app.reel.segments(st, app.time.time() + 60, horizon=30)][0]["start"])
        self.assertEqual(app.source_video_seconds(s), 120)                    # hashtag videos kept up to 2 minutes
        self.assertEqual(app.source_video_seconds(dict(s, reel=dict(s["reel"], videos=0))), 20)   # else the wall's 20 s
        # set to 60 s: the 95-second video gets its first minute
        s["reel"]["video_seconds"] = 60
        self.assertEqual(app.pick_tagged_video("posters", s, "t1")[1], 60.5)
        s["reel"]["video_seconds"] = 120
        # no approved videos: their turn goes to the wall
        app.DB.execute("UPDATE posts SET status='pending'"); app.DB.commit()     # a moderator takes them off:
        later = app.reel_for_wall(s, "posters", 1)
        self.assertFalse(any(str(x["id"]).startswith("v:") for x in later["segments"]))
        self.assertIn("wall", [x["kind"] for x in later["segments"]])


class Progress(unittest.TestCase):
    @unittest.skipUnless(app.video_tools(), "needs ffmpeg")
    def test_percent_while_converting(self):
        seen = []
        out = os.path.join(os.environ["GRADWALL_DATA"], "p.mp4")
        app.run_ffmpeg([app.FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
                        "-t", "6", "-c:v", "libx264", "-preset", "slow", out], 6, seen.append, 120)
        self.assertTrue(seen and seen == sorted(seen) and max(seen) <= 99 and len(set(seen)) > 1)
        with self.assertRaises(app.subprocess.CalledProcessError) as e:              # errors still come back with ffmpeg's words
            app.run_ffmpeg([app.FFMPEG, "-nostdin", "-loglevel", "error", "-i", "/nonexistent.mp4", out], 6, seen.append, 120)
        self.assertIn(b"nonexistent", e.exception.stderr)
        # the wall's videos: the admin page sees the current one's percent
        got = []
        old = app.run_ffmpeg
        app.run_ffmpeg = lambda cmd, secs, report, timeout: (report(50), got.append(app.VIDEO_JOBS["progress"]), old(cmd, secs, report, timeout))
        try:
            app.video_job(app.convert_video, out, "k1", 20)
        finally:
            app.run_ffmpeg = old
        self.assertEqual(got, [50])
        self.assertIsNone(app.VIDEO_JOBS["progress"])                         # cleared when done

if __name__ == "__main__":
    unittest.main()
