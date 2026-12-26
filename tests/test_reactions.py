"""Live reactions: taken, limited per phone, thinned in a flood, off when switched off. Run: python3 tests/test_reactions.py"""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
os.environ["GRADWALL_DATA"] = tempfile.mkdtemp()
import app  # noqa: E402


class Reactions(unittest.TestCase):
    def setUp(self):
        app.REACT_LOG.clear(); app.REACT_HITS.clear()
        app.REACT_STATE.update(seq=0, total=0, by_kind=[0] * app.REACTION_COUNT)

    def test_taken_and_limited(self):
        t = 1000.0
        start = app.reactions_since(None, t)
        self.assertEqual(start, {"seq": 0, "items": []})                 # a new screen starts from now
        self.assertIsNone(app.add_reaction("a", 0, t))
        self.assertEqual(app.add_reaction("a", 1, t + 0.1), "slow down")  # too quick from the same phone
        self.assertIsNone(app.add_reaction("b", 2, t + 0.1))              # another phone is fine
        self.assertIsNone(app.add_reaction("a", 3, t + 0.5))
        self.assertEqual(app.reactions_since(0, t + 1), {"seq": 3, "items": [0, 2, 3]})
        self.assertEqual(app.reactions_since(2, t + 1)["items"], [3])
        self.assertEqual(app.reactions_since(0, t + 20)["items"], [])     # older than 10 s: not shown late
        for n in range(60):                                               # 40 a minute per phone at most
            app.add_reaction("c", 0, t + 30 + n * 0.5)
        self.assertEqual(app.REACT_STATE["by_kind"][0], 1 + 40)
        self.assertEqual(app.REACT_STATE["total"], 3 + 40)

    def test_flood_thinned(self):
        for n in range(300):
            app.add_reaction(f"p{n}", n % 6, 2000.0 + n * 0.01)
        got = app.reactions_since(0, 2004.0)
        self.assertEqual(got["seq"], 300)
        self.assertLessEqual(len(got["items"]), 60)
        self.assertEqual(set(got["items"]), set(range(6)))

    def test_settings(self):
        if app.DB is None:
            app.db_init()
        s = app.get_settings()
        self.assertEqual((s["reactions_on"], s["reactions_screens"]), (False, "projector"))   # off until switched on


class Credited(unittest.TestCase):
    def test_what_was_on_screen(self):
        if app.DB is None:
            app.db_init()
        app.REACT_HITS.clear(); app.SCREEN_SHOWING.clear()
        app.DB.execute("DELETE FROM reactions")
        app.DB.execute("INSERT INTO posters (id, position, original_name, status, created_at, reel, kind, file, still, designer, title) "
                       "VALUES ('sl1',0,'a','ready','x','projector','image','sl1.jpg',NULL,'Ana Ruiz','Typeface')")
        app.DB.execute("INSERT INTO posts (id, source, source_id, author_name, text, media_type, media_local, status) "
                       "VALUES ('upload:g1','upload','g1','Mo','Opening night!','image','g1.jpg','approved')")
        app.DB.commit()
        t = 5000.0
        app.note_showing("Projector", "poster:sl1", t)
        app.note_showing("BrightSign 1", "upload:g1", t)
        app.note_showing("Projector", "poster:sl1", t + 9)
        app.note_showing("Projector", "upload:g1", t + 10)          # the slide changes at t+10
        app.note_showing("BrightSign 1", "upload:g1", t + 10)
        app.add_reaction("phone1", 0, t + 10.5)                       # half a second after the change: still the slide
        app.add_reaction("phone2", 1, t + 12)                         # well after: the post
        rows = app.DB.execute("SELECT screen, item, kind FROM reactions ORDER BY ts, screen").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("BrightSign 1", "upload:g1", 0), ("Projector", "poster:sl1", 0),
                                                    ("BrightSign 1", "upload:g1", 1), ("Projector", "upload:g1", 1)])
        rep = app.reactions_report()
        self.assertEqual(rep["total"], 2)                             # two taps (each credited on both screens)
        top = {x["item"]: x for x in rep["items"]}
        self.assertEqual(top["upload:g1"]["count"], 3)
        self.assertEqual((top["poster:sl1"]["label"], top["poster:sl1"]["by_kind"][0]), ("Ana Ruiz", 1))
        self.assertEqual(top["upload:g1"]["label"], "Mo")
        self.assertEqual(top["upload:g1"]["thumb"], "/media/g1.jpg")
        self.assertEqual(app.reaction_item_info("poster:v:upload:g1")["label"], "Mo")   # a tagged video: its post
        self.assertEqual(app.reaction_item_ref("poster:sl1"), ("Projector reel", 1, "a"))   # where to find it: reel, row, file
        self.assertEqual(app.reaction_item_ref("upload:g1"), ("Wall post", "", ""))
        self.assertEqual(app.reaction_counts("poster:"), {"poster:sl1": [1, 0, 0, 0, 0, 0]})  # the counts on its admin row
        app.SCREEN_SHOWING.clear()
        app.add_reaction("phone3", 2, t + 40)                         # no reaction screen on: counted, credited to nothing
        self.assertEqual(app.reactions_report()["total"], 3)

if __name__ == "__main__":
    unittest.main()
