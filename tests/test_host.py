"""The server Pi's host helper (clock, USB backup, shut down) and the app's side of it.
Runs anywhere, without root: the helper is in dry-run mode and the "USB stick" is a folder.
Run: python3 tests/test_host.py"""
import importlib.util, json, os, sqlite3, sys, tempfile, threading, time, unittest, urllib.request, urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = tempfile.mkdtemp()
os.environ.update(GRADWALL_DATA=DATA, GRADWALL_HOST_DRY_RUN="1", GRADWALL_HOST_LOCK=os.path.join(DATA, "lock"),
                  GRADWALL_ADMIN_PASSWORD="")
sys.path.insert(0, str(HERE.parent / "server"))
import app  # noqa: E402

spec = importlib.util.spec_from_file_location("gradwall_host", HERE.parent / "deploy" / "host" / "gradwall-host.py")
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)
app.db_init()


def run_helper(*args):
    sys.argv = ["gradwall-host.py", *args]
    return helper.main()


class Host(unittest.TestCase):
    def setUp(self):
        self.stick = tempfile.mkdtemp()
        self._find = helper.find_stick
        helper.find_stick = lambda: ({"name": "/dev/sdz1", "fstype": "exfat", "label": "GRADWALL", "mountpoint": self.stick}, None)

    def tearDown(self):
        helper.find_stick = self._find

    def test_clock_request_round_trip(self):
        run_helper("status")
        self.assertTrue(app.helper_ready())
        rid = app.host_request("clock", offset_ms=-3 * 86400 * 1000)
        run_helper("run")
        res = app.host_read("clock.json")
        self.assertEqual(res["id"], rid)
        self.assertTrue(res["ok"])
        self.assertIn("back 3.0 days", res["message"])
        self.assertEqual(os.listdir(app.HOST_DIR / "requests"), [])

    def test_clock_refuses_silly_times(self):
        rid = app.host_request("clock", offset_ms=-60 * 365 * 86400 * 1000)   # back to the 1960s
        run_helper("run")
        res = app.host_read("clock.json")
        self.assertEqual((res["id"], res["ok"]), (rid, False))

    def test_old_and_strange_requests_are_ignored(self):
        req = app.HOST_DIR / "requests"
        req.mkdir(parents=True, exist_ok=True)
        (req / "shutdown").write_text(json.dumps({"id": "abcd1234", "t": int(time.time() * 1000) - 10 * 60 * 1000}))
        (req / "rm-rf").write_text("{}")
        os.symlink("/etc/passwd", req / "clock")
        (app.HOST_DIR / "shutdown.json").unlink(missing_ok=True)
        run_helper("run")
        self.assertEqual(os.listdir(req), [])                       # all removed...
        self.assertIsNone(app.host_read("shutdown.json"))          # ...and none acted on

    def test_backup_to_stick(self):
        app.DB.execute("INSERT OR REPLACE INTO posts (id, source, source_id, text, status, created_at, fetched_at) "
                       "VALUES ('submit:bk', 'submit', 'bk', 'backed up', 'approved', '2026-05-01T18:00:00Z', '2026-05-01T18:00:00Z')")
        app.DB.commit()
        (app.MEDIA_DIR / "aaaa.jpg").write_bytes(b"\xff\xd8photo")
        (app.MEDIA_DIR / "bbbb.m4a").write_bytes(b"voice" * 100)
        (app.MEDIA_DIR / "cccc.part.mp4").write_bytes(b"half")      # still converting: skipped
        secret = Path(DATA, "secret.txt"); secret.write_text("not for the stick")
        os.symlink(secret, app.MEDIA_DIR / "dddd.jpg")              # never followed
        app.BRAND_DIR.mkdir(exist_ok=True)
        (app.BRAND_DIR / "logo.png").write_bytes(b"\x89PNG logo")
        rid = app.request_backup()
        run_helper("run")
        res = app.host_read("backup.json")
        self.assertTrue(res["ok"], res)
        self.assertEqual((res["id"], res["files"], res["copied"]), (rid, 2, 2))
        dest = next(Path(self.stick, "GradWall-backup").iterdir())
        self.assertEqual(sorted(os.listdir(dest / "media")), ["aaaa.jpg", "bbbb.m4a"])
        self.assertTrue((dest / "README.txt").exists())
        self.assertEqual((dest / "branding" / "logo.png").read_bytes(), b"\x89PNG logo")
        (app.BRAND_DIR / "logo.png").unlink()
        db = sqlite3.connect(dest / "gradwall.db")
        self.assertEqual(db.execute("SELECT text FROM posts WHERE id='submit:bk'").fetchone()[0], "backed up")
        db.close()
        self.assertFalse((dest / "gradwall.db-wal").exists())
        app.request_backup()
        run_helper("run")
        self.assertEqual(app.host_read("backup.json")["copied"], 0)   # nothing new: nothing copied

    def test_backup_when_stick_is_full(self):
        (app.MEDIA_DIR / "eeee.jpg").write_bytes(b"x" * 10)
        spare = helper.SPARE
        helper.SPARE = 1 << 60
        try:
            app.request_backup()
            run_helper("run")
        finally:
            helper.SPARE = spare
        res = app.host_read("backup.json")
        self.assertFalse(res["ok"])
        self.assertIn("full", res["message"])

    def test_no_stick(self):
        helper.find_stick = lambda: (None, "No USB stick plugged into the server Pi.")
        app.request_backup()
        run_helper("run")
        res = app.host_read("backup.json")
        self.assertEqual((res["ok"], res["stick"]), (False, None))

    def test_shutdown_backs_up_first(self):
        rid = app.request_backup("shutdown")
        run_helper("run")
        self.assertEqual(app.host_read("backup.json")["id"], rid)
        self.assertEqual(app.host_read("shutdown.json")["id"], rid)


class SharedMachine(unittest.TestCase):
    """docker/setup-shared.sh: a machine that also runs other things."""
    def setUp(self):
        helper.ALLOW_SHUTDOWN, helper.BACKUP_LABEL = False, "GRADWALL"

    def tearDown(self):
        helper.ALLOW_SHUTDOWN, helper.BACKUP_LABEL = True, ""

    def test_no_shutdown_but_still_backs_up(self):
        stick = tempfile.mkdtemp()
        real = helper.find_stick
        helper.find_stick = lambda: ({"name": "/dev/sdz1", "fstype": "exfat", "label": "GRADWALL", "mountpoint": stick}, None)
        try:
            rid = app.request_backup("shutdown")
            run_helper("run")
        finally:
            helper.find_stick = real
        self.assertEqual(app.host_read("backup.json")["id"], rid)
        res = app.host_read("shutdown.json")
        self.assertEqual((res["id"], res["ok"]), (rid, False))
        st = app.host_status()
        self.assertEqual((st["can_shutdown"], st["backup_label"]), (False, "GRADWALL"))

    def test_only_the_labelled_stick(self):
        media = {"name": "/dev/sdb", "tran": "usb", "type": "disk",
                 "children": [{"name": "/dev/sdb1", "fstype": "ext4", "label": "MEDIA", "mountpoint": "/mnt/media"}]}
        named = {"name": "/dev/sdc", "tran": "usb", "type": "disk", "children": [{"name": "/dev/sdc1", "fstype": "exfat", "label": "GradWall"}]}
        part, problem = FindStick.lsblk(self, [media])
        self.assertIsNone(part)
        self.assertIn("named GRADWALL", problem)            # the media drive is never used
        self.assertEqual(FindStick.lsblk(self, [media, named])[0]["name"], "/dev/sdc1")


class FindStick(unittest.TestCase):
    def lsblk(self, devices):
        real = helper.subprocess.run

        class R:
            stdout = json.dumps({"blockdevices": devices})
        helper.subprocess.run = lambda *a, **k: R()
        try:
            return helper.find_stick()
        finally:
            helper.subprocess.run = real

    SD = {"name": "/dev/mmcblk0", "tran": None, "type": "disk", "children": [
        {"name": "/dev/mmcblk0p2", "fstype": "ext4", "mountpoint": "/"}]}
    BOOT_SSD = {"name": "/dev/sda", "tran": "usb", "type": "disk", "children": [
        {"name": "/dev/sda1", "fstype": "vfat", "mountpoint": "/boot/firmware"}, {"name": "/dev/sda2", "fstype": "ext4", "mountpoint": "/"}]}

    def test_picks_the_stick_not_the_boot_drive(self):
        stick = {"name": "/dev/sdb", "tran": "usb", "type": "disk", "children": [{"name": "/dev/sdb1", "fstype": "exfat", "label": "PHOTOS"}]}
        named = {"name": "/dev/sdc", "tran": "usb", "type": "disk", "children": [{"name": "/dev/sdc1", "fstype": "vfat", "label": "gradwall"}]}
        self.assertEqual(self.lsblk([self.SD, self.BOOT_SSD, stick])[0]["name"], "/dev/sdb1")
        self.assertEqual(self.lsblk([self.SD, stick, named])[0]["name"], "/dev/sdc1")   # the GRADWALL one wins

    def test_explains_what_is_wrong(self):
        self.assertIn("No USB stick", self.lsblk([self.SD, self.BOOT_SSD])[1])
        ntfs = {"name": "/dev/sdb", "tran": "usb", "type": "disk", "children": [{"name": "/dev/sdb1", "fstype": "ntfs"}]}
        self.assertIn("exFAT", self.lsblk([self.SD, ntfs])[1])


class AdminApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def post(self, path, body, ctype="application/json"):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers={"Content-Type": ctype})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_admin_changes_need_json(self):
        code, out = self.post("/api/admin/host/shutdown", {"confirm": "shut down"}, ctype="text/plain")
        self.assertEqual(code, 403)                              # what a form on another site would send
        code, _ = self.post("/api/admin/settings", {"paused": True}, ctype="application/x-www-form-urlencoded")
        self.assertEqual(code, 403)
        self.assertFalse(app.get_settings()["paused"])

    def test_shutdown_needs_confirming(self):
        code, _ = self.post("/api/admin/host/shutdown", {})
        self.assertEqual(code, 400)

    def test_clock_without_helper_says_how(self):
        (app.HOST_DIR / "helper.json").unlink(missing_ok=True)
        code, out = self.post("/api/admin/host/clock", {"now": int(time.time() * 1000) - 86400000})
        self.assertEqual(code, 409)
        self.assertIn("gradwall-host.path", out["error"])
        code, out = self.post("/api/admin/host/clock", {"now": int(time.time() * 1000)})
        self.assertEqual((code, out["result"]["ok"]), (200, True))   # already right: nothing to do

    def test_wall_revalidates(self):
        """Walls ask "anything new?" with the ETag they have; nginx's gzip turns it into a weak W/"..." tag."""
        with urllib.request.urlopen(self.base + "/api/wall") as r:
            tag = r.headers["ETag"]
        for sent in (tag, "W/" + tag, '"other", W/' + tag):
            req = urllib.request.Request(self.base + "/api/wall", headers={"If-None-Match": sent})
            with self.assertRaises(urllib.error.HTTPError) as cm:   # urllib treats 304 as an error
                urllib.request.urlopen(req)
            self.assertEqual(cm.exception.code, 304)
            self.assertTrue(cm.exception.headers["X-Server-Time"])

    def test_timestamps_from_social_networks(self):
        for raw, want in (("2026-05-01T17:59:59.123456789Z", "2026-05-01T17:59:59Z"),
                          ("2026-05-01T17:59:59.12Z", "2026-05-01T17:59:59Z"),
                          ("2026-05-01T17:59:59+0200", "2026-05-01T15:59:59Z"),
                          ("2026-05-01T17:59:59", "2026-05-01T17:59:59Z")):
            self.assertEqual(app.norm_iso(raw), want, raw)

    def test_status(self):
        with urllib.request.urlopen(self.base + "/api/admin/host") as r:
            h = json.loads(r.read())
        self.assertAlmostEqual(h["server_time_ms"] / 1000, time.time(), delta=5)
        self.assertIn("helper", h)


def png(w=40, h=20, extra=b""):
    """A tiny real PNG (grey, w x h), with optional extra chunks (e.g. text metadata) before the picture."""
    import struct, zlib

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    raw = b"".join(b"\x00" + b"\x80" * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)) + extra
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def text_chunk(key, val):
    import struct, zlib
    body = key + b"\x00" + val
    return struct.pack(">I", len(body)) + b"tEXt" + body + struct.pack(">I", zlib.crc32(b"tEXt" + body))


class Logo(unittest.TestCase):
    def test_clean_png_keeps_the_picture_and_drops_metadata(self):
        out, w, h = app.clean_png(png(extra=text_chunk(b"Author", b"Somebody Private")))
        self.assertEqual((w, h), (40, 20))
        self.assertNotIn(b"Somebody Private", out)
        self.assertEqual(out, png())                                  # exactly the picture, nothing else

    def test_bad_files_are_refused(self):
        good = png()
        bad = {"not a png": b"GIF89a" + good[6:], "cut short": good[:-20], "no picture": good[:33] + good[-12:]}
        damaged = bytearray(good); damaged[40] ^= 0xFF
        bad["damaged"] = bytes(damaged)
        bad["huge"] = png(7000, 1)
        for why, data in bad.items():
            with self.subTest(why), self.assertRaises(app.ApiError) as e:
                app.clean_png(data)
            if why == "huge":
                self.assertIn("at most 6000 pixels", str(e.exception))


class LogoApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        (app.BRAND_DIR / "logo.png").unlink(missing_ok=True)

    def call(self, path, body=None, ctype="application/json"):
        data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": ctype})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_upload_show_remove_and_afterglow(self):
        import base64
        code, _ = self.call("/api/admin/branding/logo", png(), ctype="image/png")
        self.assertEqual(code, 403)                                   # only JSON from the admin page
        code, out = self.call("/api/admin/branding/logo", {"png": base64.b64encode(b"not a png").decode()})
        self.assertEqual(code, 400)
        img = png(300, 120, text_chunk(b"GPS", b"somewhere"))
        code, out = self.call("/api/admin/branding/logo", {"png": "data:image/png;base64," + base64.b64encode(img).decode()})
        self.assertEqual(code, 200, out)
        logo = json.loads(out)["logo"]
        self.assertEqual((logo["w"], logo["h"]), (300, 120))
        code, body = self.call("/api/admin/branding/logo.png")
        self.assertEqual((code, body), (200, png(300, 120)))
        # the wall gets it, versioned, from a public address
        cfg = json.loads(self.call("/api/wall")[1])["config"]
        self.assertTrue(cfg["logo"].startswith("/api/branding/logo.png?v="), cfg["logo"])
        self.assertEqual(self.call(cfg["logo"]), (200, png(300, 120)))

        # the afterglow puts it in the header
        out_dir = Path(tempfile.mkdtemp())
        s = app.get_settings()
        afterglow = sys.modules["afterglow"]
        afterglow.build([], s, app.MEDIA_DIR, out_dir, lambda r: True, False, None, app.BRAND_DIR / "logo.png")
        page = (out_dir / "afterglow" / "index.html").read_text()
        self.assertIn('<img class="logo" src="assets/logo.png" width="300" height="120"', page)
        self.assertEqual((out_dir / "afterglow" / "assets" / "logo.png").read_bytes(), png(300, 120))

        code, out = self.call("/api/admin/branding/logo/remove", {})
        self.assertEqual((code, json.loads(out)["logo"]), (200, None))
        self.assertEqual(self.call("/api/admin/branding/logo.png")[0], 404)
        self.assertIsNone(json.loads(self.call("/api/wall")[1])["config"]["logo"])
        self.assertEqual(self.call("/api/branding/logo.png")[0], 404)
        afterglow.build([], s, app.MEDIA_DIR, out_dir, lambda r: True, False, None, app.BRAND_DIR / "logo.png")
        self.assertNotIn('class="logo"', (out_dir / "afterglow" / "index.html").read_text())
        self.assertFalse((out_dir / "afterglow" / "assets" / "logo.png").exists())


class DeletePosts(unittest.TestCase):
    def item(self, n, **kw):
        return dict({"source": "bluesky", "source_id": f"del{n}", "author_name": f"Person {n}", "author_handle": f"p{n}",
                     "text": f"post {n} #gradshow", "created_at": app.now_iso()}, **kw)

    def test_delete_undo_wipe_and_no_comeback(self):
        s = app.get_settings()
        (app.MEDIA_DIR / "delpic.jpg").write_bytes(b"x")
        (app.MEDIA_DIR / "delpic.gif").write_bytes(b"x")          # a sidecar with the same name goes too
        app.ingest(self.item(1, source="submit", media_local="delpic.jpg", media_type="image"), s, False)
        app.ingest(self.item(2), s, False)
        app.ingest(self.item(3), s, False)
        with app.DB_LOCK:
            ids = {r["source_id"]: r["id"] for r in app.DB.execute("SELECT id, source_id FROM posts WHERE source_id LIKE 'del%'")}
            app.DB.execute("UPDATE posts SET status='approved' WHERE id=?", (ids["del3"],))
            app.DB.commit()
        before = app.stats()
        done = app.delete_posts([ids["del1"], ids["del2"], "nope"])
        self.assertEqual(sorted(done), sorted([ids["del1"], ids["del2"]]))
        self.assertEqual(app.stats()["pending"], before["pending"] - 2)
        self.assertNotIn("deleted", app.stats())
        # undo puts them back where they were
        self.assertEqual(app.restore_posts([ids["del2"]]), 1)
        with app.DB_LOCK:
            self.assertEqual(app.DB.execute("SELECT status FROM posts WHERE id=?", (ids["del2"],)).fetchone()[0], "pending")
        # "Delete all" only takes what the tab shows
        where, args = app.post_filter("pending", "bluesky", "post 2")
        with app.DB_LOCK:
            self.assertEqual([r[0] for r in app.DB.execute(f"SELECT id FROM posts WHERE {where}", args)], [ids["del2"]])
        # wiped: no text, names or files; still deleted when the hashtag check sees it again
        self.assertEqual(app.purge_deleted(), 0)                     # not yet: it can still be undone
        self.assertEqual(app.purge_deleted(force=True), 1)
        with app.DB_LOCK:
            r = app.DB.execute("SELECT * FROM posts WHERE id=?", (ids["del1"],)).fetchone()
        self.assertEqual((r["status"], r["text"], r["author_name"], r["media_local"]), ("gone", "", "", None))
        self.assertFalse((app.MEDIA_DIR / "delpic.jpg").exists())
        self.assertFalse((app.MEDIA_DIR / "delpic.gif").exists())
        self.assertFalse(app.ingest(self.item(1, source="submit"), s, False))
        self.assertEqual(app.restore_posts([ids["del1"]]), 0)       # too late to undo
        # a deleted post can't be approved by a stale card
        app.delete_posts([ids["del3"]])
        with app.DB_LOCK:
            cur = app.DB.execute("UPDATE posts SET status='approved' WHERE id=? AND status IN ('pending', 'approved', 'rejected')",
                                 (ids["del3"],))
        self.assertEqual(cur.rowcount, 0)


class SiteUrl(unittest.TestCase):
    def test_afterglow_address_is_made_exact(self):
        t = app.tidy_site_url
        self.assertEqual(t("SCCGRD.com/gradshow/2026"), "https://sccgrd.com/gradshow/2026/")
        self.assertEqual(t(" https://SCCGRD.com/gradshow/2026 "), "https://sccgrd.com/gradshow/2026/")
        self.assertEqual(t("https://sccgrd.com/gradshow/2026/"), "https://sccgrd.com/gradshow/2026/")
        self.assertEqual(t("sccgrd.com"), "https://sccgrd.com/")
        self.assertEqual(t("https://example.com/show/index.html"), "https://example.com/show/index.html")
        self.assertEqual(t("http://example.com/Show/2026?x=1"), "http://example.com/Show/2026/?x=1")   # path case kept
        self.assertEqual(t(""), "")


class BoothWhy(unittest.TestCase):
    def test_says_why_the_booth_is_closed(self):
        s = json.loads(json.dumps(app.DEFAULT_SETTINGS))
        saved = app.FFMPEG, app.FFPROBE
        try:
            app.FFMPEG = app.FFPROBE = "/usr/bin/true"
            self.assertIsNone(app.booth_why(s, "127.0.0.1"))
            self.assertIsNone(app.booth_why(s, "10.42.0.55"))
            self.assertEqual(app.booth_why(s, "10.43.0.20"), "network")       # a guest's phone
            self.assertEqual(app.booth_why(s, "192.168.1.20"), "network")     # home network, by IP
            app.FFMPEG = None
            self.assertEqual(app.booth_why(s, "127.0.0.1"), "no_ffmpeg")
            s["sources"]["submit"]["audio"] = False
            self.assertEqual(app.booth_why(s, "127.0.0.1"), "audio_off")
            s["booth_on"] = False
            self.assertEqual(app.booth_why(s, "127.0.0.1"), "off")
        finally:
            app.FFMPEG, app.FFPROBE = saved


if __name__ == "__main__":
    unittest.main()
