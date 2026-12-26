"""The post-it wall: spots on the grid, the private capture link, captures, undo, taking one off.
Run: python3 tests/test_notes.py"""
import base64, json, os, shutil, subprocess, sys, tempfile, threading, time, unittest, urllib.error, urllib.request
from http.server import ThreadingHTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
os.environ["GRADWALL_DATA"] = tempfile.mkdtemp()
os.environ.pop("GRADWALL_ADMIN_PASSWORD", None)
import app  # noqa: E402

app.db_init()


class Spots(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(app.spot_label(0, 0), "A-1")
        self.assertEqual(app.spot_label(2, 13), "C-14")
        self.assertEqual(app.spot_label(25, 0), "Z-1")
        self.assertEqual(app.spot_label(26, 0), "AA-1")
        self.assertEqual(app.spot_label(27, 4), "AB-5")

    def test_orders(self):
        rows = app.spot_order(3, 4, "rows")
        self.assertEqual(rows[:5], [(0, 0), (0, 1), (0, 2), (0, 3), (1, 0)])
        mid = app.spot_order(5, 7, "center")
        self.assertEqual(mid[0], (2, 3))                                 # the very middle first
        self.assertEqual(set(mid[1:3]), {(2, 2), (2, 4)})                # then left and right of it, as a pair
        self.assertEqual(sorted(mid), sorted(app.spot_order(5, 7, "rows")))   # every spot, once
        first9 = set(mid[:9])
        self.assertTrue(all(abs(r - 2) <= 1 and abs(c - 3) <= 1 for r, c in first9))   # grows as a block


def jpeg(color="white"):
    return subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={color}:s=640x640", "-frames:v", "1",
                           "-f", "mjpeg", "-"], capture_output=True, check=True).stdout


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class CaptureApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        app.Handler.serve_static = True
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.img = "data:image/jpeg;base64," + base64.b64encode(jpeg()).decode()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def call(self, path, body=None, key=None):
        h = {"Content-Type": "application/json"} if body is not None else {}
        if key is not None:
            h["X-Capture-Key"] = key
        req = urllib.request.Request(self.base + path, None if body is None else json.dumps(body).encode(), h)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_capture(self):
        self.assertEqual(self.call("/api/admin/notes/settings", {"rows": 3, "cols": 3, "order": "center"})[0], 200)
        d = self.call("/api/admin/notes")[1]
        key = d["key"]
        self.assertGreaterEqual(len(key), 12)
        self.assertEqual((d["count"], d["spots"], d["next"]), (0, 9, "B-2"))

        # without the key, or with a wrong one: nothing
        self.assertEqual(self.call("/api/capture/status")[0], 403)
        self.assertEqual(self.call("/api/capture", {"image": self.img}, key="nope")[0], 403)
        self.assertEqual(self.call(f"/api/capture/status?k={key}")[0], 200)

        # a capture: squared drawing stored, metadata-free JPEG + thumbnail, spot given
        code, n = self.call("/api/capture", {"image": self.img, "name": "<b>Mo</b>", "archive_ok": True}, key=key)
        self.assertEqual(code, 200, n)
        self.assertEqual((n["spot"], n["name"], n["count"]), ("B-2", "Mo", 1))
        self.assertTrue((app.MEDIA_DIR / n["image"][7:]).is_file() and (app.MEDIA_DIR / n["thumb"][7:]).is_file())
        self.assertEqual(self.call("/api/capture", {"image": "data:text/plain;base64,aGk="}, key=key)[0], 400)

        # the next goes beside it; undo frees the spot again
        n2 = self.call("/api/capture", {"image": self.img}, key=key)[1]
        self.assertIn(n2["spot"], ("B-1", "B-3"))
        self.assertEqual(self.call("/api/capture/undo", {"id": n2["id"]}, key=key)[1]["next"], n2["spot"])
        n2 = self.call("/api/capture", {"image": self.img}, key=key)[1]

        # can't shrink the grid under a note; can't put back a note whose spot was taken
        self.assertEqual(self.call("/api/admin/notes/settings", {"rows": 1, "cols": 1})[0], 409)
        self.assertEqual(self.call("/api/admin/notes/remove", {"id": n["id"]})[0], 200)
        n3 = self.call("/api/capture", {"image": self.img}, key=key)[1]
        self.assertEqual(n3["spot"], "B-2")                                   # the freed spot is reused
        self.assertEqual(self.call("/api/admin/notes/remove", {"id": n["id"], "removed": False})[0], 409)
        d = self.call("/api/admin/notes")[1]
        self.assertEqual(d["count"], 2)
        self.assertEqual([x["removed"] for x in d["notes"] if x["id"] == n["id"]], [True])

        # undo only for a few minutes
        with app.DB_LOCK:
            app.DB.execute("UPDATE notes SET ts=? WHERE id=?", (time.time() - 3600, n3["id"]))
            app.DB.commit()
        self.assertEqual(self.call("/api/capture/undo", {"id": n3["id"]}, key=key)[0], 409)

        # a full wall says so
        for _ in range(7):
            self.call("/api/capture", {"image": self.img}, key=key)
        code, full = self.call("/api/capture", {"image": self.img}, key=key)
        self.assertEqual(code, 409)
        self.assertIn("full", full["error"])

        # a new link: the old key stops working at once
        new = self.call("/api/admin/notes/new-link", {})[1]["key"]
        self.assertNotEqual(new, key)
        self.assertEqual(self.call("/api/capture/status", key=key)[0], 403)
        self.assertEqual(self.call("/api/capture/status", key=new)[0], 200)

    def test_screens(self):
        """The wall's data reaches the projector (when reveals are on) and ?notes=1 screens, and no other."""
        key = self.call("/api/admin/notes")[1]["key"]
        self.call("/api/admin/notes/settings", {"rows": 6, "cols": 6, "reveal": "projector", "hold": 5, "every": 2})
        self.call("/api/capture", {"image": self.img, "name": "Wall"}, key=key)
        wall = lambda q: self.call("/api/wall" + q)[1]
        self.assertNotIn("notes", wall(""))
        self.assertNotIn("notes", wall("?posters=1"))
        n = wall("?reel=projector&lane=1")["notes"]
        self.assertEqual((n["rows"], n["cols"], n["hold"], n["every"]), (6, 6, 5, 2))
        self.assertTrue(n["items"] and n["items"][-1]["image"].startswith("/media/note-"))
        self.assertIn("notes", wall("?notes=1"))
        self.call("/api/admin/notes/settings", {"reveal": "off"})
        self.assertNotIn("notes", wall("?reel=projector"))
        self.assertIn("notes", wall("?notes=1"))                      # a wall screen of its own still shows it
        self.assertEqual(self.call("/api/admin/notes/settings", {"reveal": "everywhere"})[0], 400)
        self.call("/api/admin/notes/settings", {"rows": 12, "cols": 20, "reveal": "projector"})
        nid = n["items"][-1]["id"]
        self.assertEqual(app.reaction_item_info("note:" + nid)["label"], "Wall")
        self.assertEqual(app.reaction_item_ref("note:" + nid)[0], "Post-it wall")

    def test_page(self):
        with urllib.request.urlopen(self.base + "/capture/") as r:
            self.assertIn(b"capture.js", r.read())

    def test_not_on_the_guest_site(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "deploy", "guest", "nginx-gradwall-guest.conf")) as f:
            guest = f.read()
        self.assertNotIn("capture", guest)
        self.assertNotIn("location /api/ ", guest)


if __name__ == "__main__":
    unittest.main()
