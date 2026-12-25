"""The poster reel: its timeline (server/reel.py), and the server's side (upload, convert, schedule, controls).
Run: python3 tests/test_posters.py   (the upload tests need ffmpeg; they're skipped without it)"""
import json, os, shutil, subprocess, sys, tempfile, threading, time, unittest, urllib.error, urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = tempfile.mkdtemp()
os.environ.update(GRADWALL_DATA=DATA, GRADWALL_ADMIN_PASSWORD="")
sys.path.insert(0, str(HERE.parent / "server"))
import app  # noqa: E402
import reel  # noqa: E402

app.db_init()
LEAD = 7


def plan(st, now, horizon=60):
    return [(s["kind"], s["id"], round(s["start"] - now, 2), None if s["end"] is None else round(s["end"] - now, 2))
            for s in reel.segments(st, now, horizon)]


class Timeline(unittest.TestCase):
    def setUp(self):
        self.cycle = reel.build_cycle([("a", 15), ("b", 20), ("c", 17), ("d", 2)], 2, 30)
        self.st = reel.start(self.cycle, 1000, LEAD)

    def test_cycle_has_wall_turns_and_a_minimum_length(self):
        self.assertEqual(self.cycle, [["poster", "a", 15.0], ["poster", "b", 20.0], ["wall", None, 30.0],
                                      ["poster", "c", 17.0], ["poster", "d", 4], ["wall", None, 30.0]])
        self.assertEqual(reel.build_cycle([("a", 10), ("b", 10)], 3, 0), [["poster", "a", 10.0], ["poster", "b", 10.0]])

    def test_starts_after_the_lead_and_repeats(self):
        self.assertEqual(plan(self.st, 1000)[:2], [("poster", "a", 7, 22), ("poster", "b", 22, 42)])
        total = 15 + 20 + 30 + 17 + 4 + 30
        later = 1000 + LEAD + 50 * total + 3
        self.assertEqual(plan(self.st, later)[0], ("poster", "a", -3, 12))
        self.assertEqual(reel.current(self.st, 1010)["id"], "a")

    def test_skip_show_hold_release(self):
        st = reel.skip(self.st, 1010, LEAD)                  # a is on: b comes in 7 s
        self.assertEqual(plan(st, 1010)[:2], [("poster", "a", -3, 7), ("poster", "b", 7, 27)])
        st = reel.show(self.st, "c", 1010, LEAD)
        self.assertEqual(plan(st, 1010)[:3], [("poster", "a", -3, 7), ("poster", "c", 7, 24), ("poster", "d", 24, 28)])
        st = reel.hold(self.st, None, 1010, LEAD)            # the poster on now stays, without a restart
        self.assertEqual(plan(st, 1500), [("poster", "a", -493, None)])
        st = reel.release(st, 1500, LEAD)
        self.assertEqual(plan(st, 1500)[:2], [("poster", "a", -493, 7), ("poster", "b", 7, 27)])
        st = reel.hold(self.st, "c", 1010, LEAD)             # another poster: in 7 s
        self.assertEqual(plan(st, 1010), [("poster", "a", -3, 7), ("poster", "c", 7, None)])
        with self.assertRaises(KeyError):
            reel.show(self.st, "zz", 1010, LEAD)

    def test_no_slivers(self):
        """A change just before a turn ends never flashes a split second of the next thing."""
        cyc = reel.build_cycle([("a", 6), ("b", 4)], 1, 10)
        st = reel.start(cyc, 0, LEAD)
        st = reel.show(st, "b", 6.4, LEAD)                   # a ends at 13, the cut is at 13.4
        self.assertEqual(plan(st, 6.4, 20)[:3], [("poster", "a", 0.6, 7), ("poster", "b", 7, 11), ("wall", None, 11, 21)])

    def test_change_just_after_switching_on(self):
        st = reel.show(self.st, "c", 1000.2, LEAD)          # a would have started at 1007, the cut is 1007.2
        self.assertEqual(plan(st, 1000.2)[:2], [("poster", "c", 7, 24), ("poster", "d", 24, 28)])

    def test_new_order_and_deleted_posters(self):
        st = reel.reconcile(self.st, reel.build_cycle([("a", 15), ("c", 17), ("b", 20)], 2, 30), 1010, LEAD)
        self.assertEqual(plan(st, 1010)[:3], [("poster", "a", -3, 12), ("poster", "c", 12, 29), ("wall", None, 29, 59)])
        st = reel.reconcile(self.st, reel.build_cycle([("b", 20), ("c", 17)], 2, 30), 1010, LEAD)
        self.assertEqual(plan(st, 1010)[:2], [("poster", "a", -3, 7), ("poster", "b", 7, 27)])   # a comes off in 7 s
        held = reel.hold(self.st, None, 1010, LEAD)
        st = reel.reconcile(held, reel.build_cycle([("b", 20)], 2, 0), 1500, LEAD)
        self.assertEqual(plan(st, 1500)[:2], [("poster", "a", -493, 7), ("poster", "b", 7, 27)])
        self.assertEqual(reel.reconcile(self.st, [], 1010, LEAD)["cycle"], [])
        self.assertEqual(reel.segments(reel.reconcile(self.st, [], 1010, LEAD), 1020), [])

    def test_long_running_is_quick(self):
        t = time.time()
        reel.segments(self.st, 1000 + 86400 * 60)
        self.assertLess(time.time() - t, 0.05)


def make_video(path, size, seconds, codec="libx264", audio=False):
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=25:duration={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=duration={seconds}", "-c:a", "aac", "-shortest"]
    cmd += ["-c:v", codec, "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True, capture_output=True)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class PosterApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        app.Handler.serve_static = True
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.tmp = Path(tempfile.mkdtemp())
        make_video(cls.tmp / "portrait.mp4", "1080x1920", 3, audio=True)
        make_video(cls.tmp / "wide.mp4", "640x360", 2)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def call(self, path, body=None, headers=None):
        data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
        h = {"Content-Type": "application/json"} if body is not None and not isinstance(body, bytes) else {}
        h.update(headers or {})
        req = urllib.request.Request(self.base + path, data=data, headers=h)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def upload(self, name, data):
        return self.call("/api/admin/posters/upload", data,
                         {"X-GradWall-Upload": "1", "X-File-Name": name, "Content-Type": "video/mp4"})

    def wait_ready(self):
        for _ in range(240):
            d = self.call("/api/admin/posters")[1]
            if not any(p["status"] == "processing" for p in d["posters"]):
                return d
            time.sleep(0.25)
        self.fail("posters never got ready")

    def test_the_whole_reel(self):
        raw = (self.tmp / "portrait.mp4").read_bytes()
        # only from the admin page: the plain upload without its header is refused, like any non-JSON admin request
        code, _ = self.call("/api/admin/posters/upload", raw, {"Content-Type": "video/mp4"})
        self.assertEqual(code, 403)
        self.assertEqual(self.upload("notes.txt", b"hello, not a video")[0], 400)
        self.assertEqual(self.upload("portrait.mp4", raw)[0], 202)
        self.assertEqual(self.upload("wide%20one.mp4", (self.tmp / "wide.mp4").read_bytes())[0], 202)
        d = self.wait_ready()
        a, b = d["posters"]
        self.assertEqual((a["status"], a["original_name"], a["width"], a["height"]), ("ready", "portrait.mp4", 1080, 1920))
        self.assertIn("Plays as uploaded", a["message"])
        self.assertIn("With sound", a["message"])
        self.assertAlmostEqual(a["seconds"], 3, delta=0.2)
        self.assertEqual((b["status"], b["original_name"], b["width"], b["height"]), ("ready", "wide one.mp4", 1080, 1920))
        self.assertIn("black bars", b["message"])
        info = app.ffprobe(str(app.MEDIA_DIR / f"poster-{a['id']}.mp4"))
        self.assertTrue(any(s["codec_type"] == "audio" for s in info["streams"]))       # posters keep their sound
        self.assertTrue((app.MEDIA_DIR / f"poster-{a['id']}.jpg").is_file())
        self.assertFalse(list((Path(DATA) / "incoming").glob("*")))                    # uploads cleaned up

        # names, links
        self.assertEqual(self.call(f"/api/admin/posters/{a['id']}", {"url": "not a link"})[0], 400)
        code, d = self.call(f"/api/admin/posters/{a['id']}", {"designer": "Ada Lovelace", "title": "Engine", "url": "ada.example.com"})
        self.assertEqual(code, 200)
        self.assertEqual(d["posters"][0]["url"], "https://ada.example.com")

        # off: no reel for the screens
        self.assertIsNone(self.call("/api/wall?posters=1")[1]["reel"])
        code, d = self.call("/api/admin/reel", {"on": True, "per_turn": 1, "wall_seconds": 10, "qr": True})
        self.assertEqual((code, d["reel"]["settings"]["on"]), (200, True))
        self.assertEqual(d["reel"]["next"][0]["label"], "Ada Lovelace")
        self.assertEqual(d["reel"]["next"][0]["starts_in"], app.REEL_LEAD)
        w = self.call("/api/wall?posters=1")[1]["reel"]
        self.assertEqual([s["kind"] for s in w["segments"][:4]], ["poster", "wall", "poster", "wall"])
        self.assertEqual(w["posters"][a["id"]]["designer"], "Ada Lovelace")
        self.assertTrue(w["posters"][a["id"]]["src"].startswith("/media/poster-"))
        self.assertTrue(w["qr"])
        self.assertNotIn("reel", self.call("/api/wall")[1])            # only the poster screens get it

        # controls
        time.sleep(0.1)
        code, d = self.call("/api/admin/reel/show", {"id": b["id"]})
        self.assertEqual(code, 200)
        self.assertEqual(d["reel"]["next"][0]["id"], b["id"])
        self.assertEqual(self.call("/api/admin/reel/show", {"id": "nope"})[0], 400)
        self.assertEqual(self.call("/api/admin/reel/hold", {"id": a["id"]})[1]["reel"]["hold"], a["id"])
        self.assertIsNone(self.call("/api/admin/reel/release", {})[1]["reel"]["hold"])
        self.assertEqual(self.call("/api/admin/reel/skip", {})[0], 200)

        # order, switched off, hidden wall
        d = self.call("/api/admin/posters/order", {"ids": [b["id"], a["id"]]})[1]
        self.assertEqual([p["id"] for p in d["posters"]], [b["id"], a["id"]])
        self.call(f"/api/admin/posters/{b['id']}", {"enabled": False})
        later = [s for s in self.call("/api/wall?posters=1")[1]["reel"]["segments"] if s["start"] > (time.time() + 30) * 1000]
        self.assertTrue(later)
        self.assertNotIn(b["id"], {s["id"] for s in later})
        self.call("/api/admin/settings", {"paused": True})
        self.assertIsNone(self.call("/api/wall?posters=1")[1]["reel"])
        self.assertEqual(self.call("/api/admin/reel/skip", {})[0], 409)
        self.call("/api/admin/settings", {"paused": False})

        # the afterglow: the posters in the reel, credited, above the posts
        import afterglow
        out = Path(tempfile.mkdtemp())
        posters = [{"file": app.MEDIA_DIR / f"poster-{a['id']}.mp4", "still": app.MEDIA_DIR / f"poster-{a['id']}.jpg",
                    "designer": "Ada <Lovelace>", "title": "Engine", "url": "https://ada.example.com"}]
        s = afterglow.build([], app.get_settings(), app.MEDIA_DIR, out, lambda r: True, False, None, None, posters)
        page = (out / "afterglow" / "index.html").read_text()
        self.assertEqual(s["posters"], 1)
        self.assertIn('<video src="posters/poster-001.mp4" poster="posters/poster-001.jpg"', page)
        self.assertIn("Ada &lt;Lovelace&gt;", page)
        self.assertIn('href="https://ada.example.com"', page)
        self.assertTrue((out / "afterglow" / "posters" / "poster-001.mp4").is_file())

        # delete: off the list now, the file a little later (screens finishing it)
        saved = app.POSTER_DELETE_DELAY
        app.POSTER_DELETE_DELAY = 0.2
        try:
            d = self.call(f"/api/admin/posters/{a['id']}/delete", {})[1]
            self.assertEqual([p["id"] for p in d["posters"]], [b["id"]])
            time.sleep(0.6)
            self.assertFalse((app.MEDIA_DIR / f"poster-{a['id']}.mp4").exists())
        finally:
            app.POSTER_DELETE_DELAY = saved
        self.call("/api/admin/reel", {"on": False})


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class ProjectorApi(PosterApi):
    """The projector reel: 1920 x 1080 images and videos (with sound), kept apart from the posters."""
    def test_the_whole_reel(self):                        # (the posters' own test runs in PosterApi)
        pass

    def upload_to(self, rk, name, data):
        return self.call(f"/api/admin/posters/upload?reel={rk}", data,
                         {"X-GradWall-Upload": "1", "X-File-Name": name, "Content-Type": "application/octet-stream"})

    def test_projector(self):
        tmp = self.tmp
        make_video(tmp / "land.mp4", "1920x1080", 2, audio=True)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=3840x2160", "-frames:v", "1",
                        "-metadata", "comment=secret place", str(tmp / "big.jpg")], check=True, capture_output=True)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:size=1920x1080", "-frames:v", "1",
                        str(tmp / "card.png")], check=True, capture_output=True)
        before = len(self.call("/api/admin/posters")[1]["posters"])
        self.assertEqual(self.upload_to("nope", "x.mp4", b"x")[0], 400)
        for f in ("land.mp4", "big.jpg", "card.png"):
            self.assertEqual(self.upload_to("projector", f, (tmp / f).read_bytes())[0], 202, f)
        for _ in range(240):
            d = self.call("/api/admin/posters?reel=projector")[1]
            if not any(p["status"] == "processing" for p in d["posters"]):
                break
            time.sleep(0.25)
        v, big, card = d["posters"]
        self.assertEqual((v["kind"], v["status"], v["audio"], v["width"], v["height"]), ("video", "ready", True, 1920, 1080))
        self.assertIn("With sound", v["message"])
        self.assertEqual((big["kind"], big["status"], big["width"], big["height"], big["seconds"]), ("image", "ready", 1920, 1080, 10))
        self.assertTrue(big["src"].endswith(".jpg") and card["src"].endswith(".png"))
        self.assertNotIn(b"secret place", (app.MEDIA_DIR / big["src"].rsplit("/", 1)[1]).read_bytes())
        self.assertEqual(len(self.call("/api/admin/posters")[1]["posters"]), before)          # the posters are apart

        # an image's time on screen; a video's can't be changed
        d = self.call(f"/api/admin/posters/{big['id']}?reel=projector", {"seconds": 6})[1]
        self.assertEqual(d["posters"][1]["seconds"], 6)
        self.call(f"/api/admin/posters/{v['id']}?reel=projector", {"seconds": 99})
        self.assertAlmostEqual(self.call("/api/admin/posters?reel=projector")[1]["posters"][0]["seconds"], 2, delta=0.2)

        # on: only the projector's screens get it, the poster screens stay off
        d = self.call("/api/admin/reel?reel=projector", {"on": True, "per_turn": 3, "wall_seconds": 0})[1]
        self.assertTrue(d["reel"]["settings"]["on"])
        self.assertEqual(d["reel"]["name"], "projector")
        self.assertFalse(d["others_on"]["posters"])
        w = self.call("/api/wall?reel=projector")[1]["reel"]
        self.assertEqual(w["name"], "projector")
        self.assertEqual([s["id"] for s in w["segments"][:3]], [v["id"], big["id"], card["id"]])
        self.assertEqual(round((w["segments"][1]["end"] - w["segments"][1]["start"]) / 1000), 6)
        self.assertTrue(w["posters"][v["id"]]["audio"])
        self.assertEqual(w["posters"][big["id"]]["kind"], "image")
        self.assertIsNone(self.call("/api/wall?posters=1")[1]["reel"])
        self.assertNotIn("reel", self.call("/api/wall")[1])
        self.assertEqual(self.call("/api/admin/reel/show?reel=projector", {"id": card["id"]})[0], 200)
        self.assertEqual(self.call("/api/admin/reel/show", {"id": card["id"]})[0], 409)        # the poster reel is off

        # the afterglow: "On the big screen"
        import afterglow
        out = Path(tempfile.mkdtemp())
        sumry = afterglow.build([], app.get_settings(), app.MEDIA_DIR, out, lambda r: True, False, None, None, [],
                                app.reel_items_for_afterglow("projector"))
        page = (out / "afterglow" / "index.html").read_text()
        self.assertEqual(sumry["screen"], 3)
        self.assertIn("On the big screen", page)
        self.assertIn('<img src="screen/slide-002.jpg"', page)
        self.assertIn('<video src="screen/slide-001.mp4"', page)
        self.call("/api/admin/reel?reel=projector", {"on": False})


if __name__ == "__main__":
    unittest.main()
