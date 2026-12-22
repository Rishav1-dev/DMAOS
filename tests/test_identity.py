"""Unit tests for board_identity.py (the 20-character ID library). Throwaway database; the live board is untouched.
    python3 tests/test_identity.py
"""
import glob
import inspect
import os
import shutil
import stat
import sys
import tempfile
import unittest

T = tempfile.mkdtemp(prefix="board-identity-tests-")
os.environ.update(BOARD_DB=os.path.join(T, "b.db"), BOARD_OUT=os.path.join(T, "out"),
                  BOARD_ROOT=os.path.join(T, "proj"), BOARD_CONTAINER_LOG=os.path.join(T, "log.txt"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import board as core  # noqa: E402
import board_identity as I  # noqa: E402

I.core = core


class IdentityTests(unittest.TestCase):
    def setUp(self):
        for f in glob.glob(core.DB_PATH + "*"):
            os.remove(f)
        self.con = core.connect()
        I.migrate(self.con)

    def tearDown(self):
        self.con.close()

    # format and labels
    def test_id_is_20_letters_or_digits(self):
        full = I.issue(self.con, "A1")
        self.assertEqual(len(full), 20)
        self.assertTrue(full.isascii() and full.isalnum())

    def test_labels_a1_a2_and_o9(self):
        self.assertEqual(I.issue(self.con, "A1")[-2:], "A1")
        self.assertEqual(I.issue(self.con, "A2")[-2:], "A2")
        self.assertEqual(I.issue(self.con, "owner", owner=True)[-2:], "O9")

    def test_label_sequence_and_the_36th_agent_is_refused(self):
        labels = [I.issue(self.con, "N%d" % i)[-2:] for i in range(35)]
        self.assertEqual(labels[:9], ["A%d" % i for i in range(1, 10)])
        self.assertEqual(labels[9:], ["A" + c for c in "abcdefghijklmnopqrstuvwxyz"])
        with self.assertRaises(core.Refuse):
            I.issue(self.con, "N35")

    # randomness
    def test_random_parts_differ_and_use_the_whole_alphabet(self):
        parts = [I.random_part() for _ in range(5000)]
        self.assertEqual(len(set(parts)), 5000)
        for pos in range(I.RAND_LEN):
            used = {p[pos] for p in parts}
            self.assertGreaterEqual(len(used), 58, "position %d used only %d characters" % (pos, len(used)))
            self.assertTrue(used <= set(I.ALPHABET))

    def test_random_part_takes_no_input(self):
        self.assertEqual(len(inspect.signature(I.random_part).parameters), 0)

    def test_a_repeated_random_part_is_redrawn(self):
        first = I.issue(self.con, "A1")
        draws = iter([first[:18], first[:18], "Z" * 18])
        orig = I.random_part
        I.random_part = lambda: next(draws)
        try:
            second = I.issue(self.con, "A2")
        finally:
            I.random_part = orig
        self.assertEqual(second, "Z" * 18 + "A2")

    # storage
    def test_only_the_hash_is_stored(self):
        full = I.issue(self.con, "A1")
        self.con.execute("PRAGMA wal_checkpoint(FULL)")
        for f in glob.glob(core.DB_PATH + "*"):
            with open(f, "rb") as fh:
                data = fh.read()
            self.assertNotIn(full.encode(), data, f)
            self.assertNotIn(full[:18].encode(), data, f)
        row = self.con.execute("SELECT id_hash FROM identities WHERE name='A1'").fetchone()
        self.assertEqual(row["id_hash"], I.sha(full))

    # checking an ID
    def test_right_id_from_the_right_os_user_is_accepted(self):
        full = I.issue(self.con, "A1", os_user="agent1")
        self.assertEqual(I.verify(self.con, full, os_user="agent1"), ("A1", None))

    def test_changed_ending_is_refused(self):
        I.issue(self.con, "A1", os_user="agent1")
        I.issue(self.con, "A2", os_user="agent2")
        full = I.issue(self.con, "A3", os_user="agent3")
        for ending in ("A1", "A2", "O9"):
            name, why = I.verify(self.con, full[:18] + ending, os_user="agent3")
            self.assertIsNone(name, ending)

    def test_another_agents_random_part_with_my_label_is_refused(self):
        a1 = I.issue(self.con, "A1", os_user="agent1")
        I.issue(self.con, "A2", os_user="agent2")
        self.assertEqual(I.verify(self.con, a1[:18] + "A2", os_user="agent2")[0], None)

    def test_id_from_the_wrong_os_user_is_refused(self):
        full = I.issue(self.con, "A1", os_user="agent1")
        name, why = I.verify(self.con, full, os_user="agent2")
        self.assertIsNone(name)
        self.assertIn("wrong OS user", why)

    def test_odd_ids_are_refused(self):
        full = I.issue(self.con, "A1", os_user="agent1")
        for odd in (None, "", 42, full[:-1], full + "x", full[:19] + "!", full[:19] + "é", " " + full[1:]):
            name, why = I.verify(self.con, odd, os_user="agent1")
            self.assertIsNone(name, repr(odd))

    # failures
    def test_failures_are_logged_without_the_presented_string(self):
        full = I.issue(self.con, "A1", os_user="agent1")
        wrong = full[:17] + ("b" if full[17] != "b" else "c") + "A1"
        I.verify(self.con, wrong, os_user="agent1", cmd="status")
        rows = [dict(r) for r in self.con.execute("SELECT * FROM auth_failures")]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["os_user"], rows[0]["label"], rows[0]["cmd"]), ("agent1", "A1", "status"))
        flat = repr(rows)
        self.assertNotIn(wrong, flat)
        self.assertNotIn(wrong[:18], flat)

    def test_three_failures_raise_exactly_one_flag(self):
        I.issue(self.con, "A1", os_user="agent1")
        for _ in range(5):
            I.verify(self.con, "x" * 18 + "A1", os_user="agent1")
        I.verify(self.con, "y" * 18 + "A2", os_user="agent2")
        flags = self.con.execute("SELECT detail FROM events WHERE kind='auth_flag'").fetchall()
        self.assertEqual(len(flags), 1)
        self.assertIn("agent1", flags[0]["detail"])

    # regeneration
    def test_regen_new_random_part_old_id_dead_label_kept(self):
        old = I.issue(self.con, "A1", os_user="agent1")
        new = I.issue(self.con, "A1", regen=True)
        self.assertNotEqual(old[:18], new[:18])
        self.assertEqual(new[-2:], "A1")
        self.assertIsNone(I.verify(self.con, old, os_user="agent1")[0])
        self.assertEqual(I.verify(self.con, new, os_user="agent1")[0], "A1")
        row = self.con.execute("SELECT rotations FROM identities WHERE name='A1'").fetchone()
        self.assertEqual(row["rotations"], 1)

    def test_regen_without_identity_is_refused(self):
        with self.assertRaises(core.Refuse):
            I.issue(self.con, "A7", regen=True)

    # the ID file
    def test_id_file_has_mode_600(self):
        path = os.path.join(T, "ids", "a1.id")
        I.write_secret(path, "secret-value")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with open(path) as fh:
            self.assertEqual(fh.read(), "secret-value\n")


class OneListForAllProjects(unittest.TestCase):
    """BOARD_IDENTITIES: one list outside of every project's board. Nothing is copied between projects."""
    def setUp(self):
        self.path = os.path.join(T, "identities.db")
        self.a, self.b = os.path.join(T, "a.db"), os.path.join(T, "b2.db")
        for f in [self.path] + glob.glob(self.a + "*") + glob.glob(self.b + "*"):
            if os.path.exists(f):
                os.remove(f)

    def tearDown(self):
        os.environ.pop("BOARD_IDENTITIES", None)

    def board(self, db):
        import sqlite3
        con = sqlite3.connect(db, isolation_level=None)
        con.row_factory = sqlite3.Row
        I.migrate(con)
        self.addCleanup(con.close)
        return con

    def share(self):
        I.share(self.path, self.a, os.getgid())
        os.environ["BOARD_IDENTITIES"] = self.path

    def test_a_new_id_counts_in_every_project_at_once(self):
        self.share()
        a, b = self.board(self.a), self.board(self.b)
        old = I.issue(a, "A1", os_user="agent1")
        self.assertEqual(I.verify(b, old, os_user="agent1", strict=True)[0], "A1")
        new = I.issue(b, "A1", regen=True)
        self.assertEqual(I.verify(a, new, os_user="agent1", strict=True)[0], "A1")
        self.assertIsNone(I.verify(a, old, os_user="agent1", strict=True)[0])

    def test_a_board_has_no_list_of_its_own(self):
        self.share()
        self.assertFalse(self.board(self.b).execute("SELECT 1 FROM sqlite_master WHERE name='identities'").fetchone())

    def test_a_list_planted_in_a_board_is_not_read(self):
        planted = I.issue(self.board(self.b), "owner", owner=True)  # a board with a table of its own
        self.share()
        self.assertIsNone(I.verify(self.board(self.b), planted, strict=True)[0])

    def test_an_older_install_moves_over_once(self):
        a = self.board(self.a)
        one, own = I.issue(a, "A1", os_user="agent1"), I.issue(a, "owner", owner=True)
        self.share()
        b = self.board(self.b)
        self.assertEqual(I.verify(b, one, os_user="agent1", strict=True)[0], "A1")
        self.assertEqual(I.verify(b, own, strict=True)[0], "owner")
        new = I.issue(b, "A1", regen=True)
        self.share()  # the next start of the service: the list is there, the old copy must not come back
        self.assertEqual(I.verify(b, new, os_user="agent1", strict=True)[0], "A1")

    def test_only_the_service_may_read_it_and_nobody_but_root_writes(self):
        self.share()
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o640)
        self.assertEqual(glob.glob(self.path + ".*"), [])


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        shutil.rmtree(T, ignore_errors=True)
