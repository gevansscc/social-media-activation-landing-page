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


if __name__ == "__main__":
    unittest.main()
