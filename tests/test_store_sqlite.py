"""The SQLite store on a real file in a temp folder."""
import contextlib
import datetime
import io
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "learning-loop", "scripts"))
from store_sqlite import SqliteStore  # noqa: E402

TODAY = "2026-11-30"


def at(h, m, s=0):
    return datetime.datetime(2026, 11, 30, h, m, s)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "sub", "t.db")
        self.st = SqliteStore(self.path)

    def seed(self, *names):
        for n in names:
            self.st.upsert_skill(n, f"{n} does things", "user", TODAY)

    def test_skill_names_ignore_case(self):
        self.seed("foo")
        self.assertEqual(self.st.skill_source("Foo"), "user")
        new_id = self.st.insert_issue("FOO", "t", "w", "correction", TODAY)
        self.assertEqual([i["id"] for i in self.st.issues("foo", "all")], [new_id])
        self.assertEqual(self.st.recount("Foo", TODAY), 1)
        self.assertFalse(self.st.upsert_skill("FOO", "again", "org", TODAY))
        self.assertEqual(len(self.st.skill_names()), 1)
        self.st.upsert_run("foo", "s1", at(10, 0), [5, 5, 5, 5, 5], "", TODAY)
        self.st.upsert_run("FOO", "s1", at(10, 5), [6, 6, 6, 6, 6], "", TODAY)
        self.assertEqual(len(self.st.runs("foo")), 1)

    def test_skills_order_ignores_case(self):
        self.seed("beta", "Alpha", "alpha2", "Cat")  # byte order would put Cat before alpha2
        self.assertEqual([r["skill_name"] for r in self.st.skills(0)], ["Alpha", "alpha2", "beta", "Cat"])

    def test_fresh_file_counts_zero(self):
        self.assertEqual(self.st.counts(), (0, 0))
        self.assertTrue(os.path.isfile(self.path))

    def test_upsert_skill_inserts_then_refreshes(self):
        self.assertTrue(self.st.upsert_skill("a", "one", "user", TODAY))
        self.st.insert_issue("a", "t", "w", "friction", TODAY)
        self.st.recount("a", TODAY)
        self.assertFalse(self.st.upsert_skill("a", "two", "org", TODAY))
        row = self.st.skills(0)[0]
        self.assertEqual(row["source"], "org")
        self.assertEqual(row["open_issues"], 1)
        self.assertEqual(row["stage"], "live")

    def test_insert_and_list_issue(self):
        self.seed("a")
        new_id = self.st.insert_issue("a", "title", None, "friction", TODAY)
        self.assertIsInstance(new_id, int)
        row = self.st.issues("a", "open")[0]
        self.assertEqual(row["date_filed"], "2026-11-30")
        self.assertEqual(row["origin"], "friction")
        self.assertEqual(row["what_to_change"], "")
        self.assertEqual(row["id"], new_id)

    def test_issue_for_unknown_skill_raises(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.st.insert_issue("nope", "t", "w", "correction", TODAY)

    def test_recount(self):
        self.seed("a")
        ids = [self.st.insert_issue("a", f"t{i}", "w", "correction", TODAY) for i in range(3)]
        self.st.close_issue(ids[0], at(12, 0))
        self.assertEqual(self.st.recount("a", TODAY), 2)
        self.assertIsNone(self.st.recount("nope", TODAY))

    def test_close_issue(self):
        self.seed("a")
        new_id = self.st.insert_issue("a", "t", "w", "correction", TODAY)
        self.assertTrue(self.st.close_issue(new_id, at(12, 0)))
        self.assertEqual(self.st.issues("a", "all")[0]["status"], "closed")
        self.assertFalse(self.st.close_issue(999, at(12, 0)))

    def test_highest_open(self):
        self.seed("a", "b")
        self.assertIsNone(self.st.highest_open())
        for s in ("a", "b"):
            self.st.insert_issue(s, "t", "w", "correction", TODAY)
            self.st.recount(s, TODAY)
        self.assertEqual(self.st.highest_open(), ("a", 1))
        self.st.insert_issue("b", "t2", "w", "correction", TODAY)
        self.st.recount("b", TODAY)
        self.assertEqual(self.st.highest_open(), ("b", 2))

    def test_skills_min_open_and_order(self):
        self.seed("a", "b", "c")
        self.st.insert_issue("c", "t", "w", "correction", TODAY)
        self.st.recount("c", TODAY)
        for _ in range(2):
            self.st.insert_issue("b", "t", "w", "correction", TODAY)
        self.st.recount("b", TODAY)
        self.assertEqual([r["skill_name"] for r in self.st.skills(1)], ["b", "c"])
        self.assertEqual([r["skill_name"] for r in self.st.skills(0)], ["b", "c", "a"])

    def test_upsert_run_is_one_row_per_session_and_skill(self):
        self.seed("a")
        self.st.upsert_run("a", "s1", at(10, 0), [1, 2, 3, 4, 5], "first", TODAY)
        self.st.upsert_run("a", "s1", at(10, 5), [6, 7, 8, 9, 10], "second", TODAY)
        runs = self.st.runs("a")
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0][2:7], (6, 7, 8, 9, 10))
        self.assertEqual(runs[0][7], "second")

    def test_runs_newest_first_and_null_scores(self):
        self.seed("a")
        self.st.upsert_run("a", "s1", at(10, 0), [5, None, 5, None, 5], None, TODAY)
        self.st.upsert_run("a", "s2", at(11, 0), [1, 1, 1, 1, 1], "n", TODAY)
        runs = self.st.runs("a")
        self.assertEqual([r[1] for r in runs], ["s2", "s1"])
        self.assertEqual(runs[1][0], "2026-11-30T10:00:00")
        self.assertEqual(runs[1][2:7], (5, None, 5, None, 5))
        self.assertEqual(runs[1][7], "")
        self.assertEqual(runs[1][8], TODAY)

    def test_last_fix_window(self):
        self.seed("a")
        self.assertIsNone(self.st.last_fix("a"))
        ids = [self.st.insert_issue("a", f"t{i}", "w", "correction", TODAY) for i in range(3)]
        self.st.close_issue(ids[0], at(12, 0))
        self.st.close_issue(ids[1], at(12, 5))
        self.st.close_issue(ids[2], at(12, 20))
        self.assertEqual(self.st.last_fix("a"), ("2026-11-30T12:20:00", [ids[2]]))
        self.seed("b")
        b = [self.st.insert_issue("b", f"t{i}", "w", "correction", TODAY) for i in range(2)]
        self.st.close_issue(b[0], at(12, 12))
        self.st.close_issue(b[1], at(12, 20))
        self.assertEqual(self.st.last_fix("b"), ("2026-11-30T12:20:00", b))

    def test_unicode_round_trip(self):
        self.seed("a")
        title = "naïve → “quoted”; DROP TABLE skills;--"
        self.st.insert_issue("a", title, title, "correction", TODAY)
        self.assertEqual(self.st.issues("a", "all")[0]["title"], title)
        self.assertEqual(self.st.counts(), (1, 1))

    def test_two_writers_wait(self):
        self.seed("a")
        holding, errors = threading.Event(), []

        def hold():
            cn = sqlite3.connect(self.path, timeout=30)
            try:
                cn.execute("BEGIN IMMEDIATE")
                holding.set()
                time.sleep(1)
                cn.commit()
            except Exception as e:  # reported by the main thread
                errors.append(e)
                holding.set()
            finally:
                cn.close()

        t = threading.Thread(target=hold)
        t.start()
        self.assertTrue(holding.wait(5))
        started = time.monotonic()
        new_id = SqliteStore(self.path).insert_issue("a", "t", "w", "correction", TODAY)
        waited = time.monotonic() - started
        t.join()
        self.assertEqual(errors, [])
        self.assertIsInstance(new_id, int)
        self.assertGreater(waited, 0.5)

    def skill_row(self, name):
        """Every column of the skill's row, read straight from the file."""
        with contextlib.closing(sqlite3.connect(self.path)) as cn:
            return cn.execute("select * from skills where skill_name = ?;", (name,)).fetchone()

    def test_rename_plain(self):
        self.seed("a")
        with contextlib.closing(sqlite3.connect(self.path)) as cn, cn:
            cn.execute("update skills set stage = 'planned', last_updated = '2026-01-01' where skill_name = 'a';")
        ids = [self.st.insert_issue("a", f"t{i}", "w", "correction", TODAY) for i in range(2)]
        self.st.upsert_run("a", "s1", at(10, 0), [5, 5, 5, 5, 5], "", TODAY)
        self.assertEqual(self.st.rename_skill("a", "p:a", TODAY),
                         {"issues": 2, "runs": 1, "runs_dropped": 0, "merged": False})
        self.assertIsNone(self.st.skill_source("a"))
        self.assertEqual(sorted(i["id"] for i in self.st.issues("p:a", "all")), ids)
        self.assertEqual([r[1] for r in self.st.runs("p:a")], ["s1"])
        self.assertEqual(self.skill_row("p:a"), ("p:a", "a does things", "planned", 2, TODAY, "user"))

    def test_rename_merges_into_existing(self):
        self.st.upsert_skill("p:a", "the plugin's copy", "plugin:p", TODAY)
        own = self.st.insert_issue("p:a", "theirs", "w", "correction", TODAY)
        self.st.upsert_run("p:a", "s1", at(9, 0), [9, 9, 9, 9, 9], "kept", TODAY)
        self.seed("a")
        moved = self.st.insert_issue("a", "mine", "w", "correction", TODAY)
        self.st.upsert_run("a", "s1", at(10, 0), [1, 1, 1, 1, 1], "dropped", TODAY)
        self.st.upsert_run("a", "s2", at(11, 0), [2, 2, 2, 2, 2], "moved", TODAY)
        self.assertEqual(self.st.rename_skill("a", "p:a", TODAY),
                         {"issues": 1, "runs": 1, "runs_dropped": 1, "merged": True})
        self.assertEqual(self.st.skills(0), [{"skill_name": "p:a", "open_issues": 2, "stage": "live", "source": "plugin:p"}])
        self.assertEqual(self.skill_row("p:a")[1], "the plugin's copy")
        self.assertEqual(sorted(i["id"] for i in self.st.issues("p:a", "all")), [own, moved])
        self.assertEqual([(r[1], r[7]) for r in self.st.runs("p:a")], [("s2", "moved"), ("s1", "kept")])
        self.assertEqual(self.st.counts(), (1, 2))

    def test_rename_unknown_raises(self):
        self.seed("b")
        with self.assertRaises(KeyError):
            self.st.rename_skill("nope", "p:nope", TODAY)
        self.assertEqual(self.st.skill_names(), {"b"})

    def test_rename_to_its_own_row_raises(self):
        self.seed("a")
        self.st.upsert_run("a", "s1", at(10, 0), [5, 5, 5, 5, 5], "", TODAY)
        with self.assertRaises(ValueError):
            self.st.rename_skill("a", "A", TODAY)  # names ignore case: the same row
        self.assertEqual((self.st.skill_names(), len(self.st.runs("a"))), ({"a"}, 1))

    def test_rename_is_all_or_nothing(self):
        self.seed("a")
        issue = self.st.insert_issue("a", "t", "w", "correction", TODAY)
        self.st.upsert_run("a", "s1", at(10, 0), [5, 5, 5, 5, 5], "", TODAY)
        with contextlib.closing(sqlite3.connect(self.path)) as cn, cn:  # the last step, deleting a's row, fails
            cn.execute("create trigger no_delete before delete on skills begin select raise(abort, 'boom'); end;")
        with self.assertRaises(sqlite3.Error):
            self.st.rename_skill("a", "p:a", TODAY)
        self.assertEqual(self.st.skill_names(), {"a"})
        self.assertEqual([i["id"] for i in self.st.issues("a", "all")], [issue])
        self.assertEqual(len(self.st.runs("a")), 1)

    def test_a_tracker_folder_that_cannot_be_made_exits_2(self):
        blocker = os.path.join(self.tmp.name, "afile")  # the folder's name is taken by a file
        with open(blocker, "w", encoding="utf-8") as fh:
            fh.write("not a folder\n")
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            SqliteStore(os.path.join(blocker, "t.db"))
        self.assertEqual(cm.exception.code, 2)
        self.assertTrue(err.getvalue().startswith(f"ERROR: cannot create the tracker folder {os.path.abspath(blocker)}: "),
                        err.getvalue())
        self.assertEqual(err.getvalue().count("\n"), 1)

    def test_default_path_uses_config_dir(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": self.tmp.name}):
            SqliteStore().counts()
        self.assertTrue(os.path.isfile(os.path.join(self.tmp.name, "skill-tracker", "tracker.db")))


if __name__ == "__main__":
    unittest.main()
