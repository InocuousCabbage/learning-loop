"""The SQL Server store without a database: pyodbc is replaced by FakeServer, which counts connects
and records every statement exactly as it is sent."""
import contextlib
import datetime
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "learning-loop", "scripts"))
import store_sqlserver  # noqa: E402
import sync_skills  # noqa: E402
import tracker  # noqa: E402
import tracker_config  # noqa: E402

FAKE_CONN = "Driver={fake};Server=nowhere"  # SKILL_TRACKER_CONN: the store never reaches az
UPDATE = "update skilltracker.skills set what_it_does = ?, source = ? where skill_name = ?;"
INSERT = ("insert into skilltracker.skills (skill_name, what_it_does, stage, open_issues, last_updated, source) "
          "values (?, ?, 'live', 0, ?, ?);")


class FakeError(Exception):
    pass


class FakeServer:
    """Stands in for the pyodbc module and the database behind it. Answers only the statements the
    tests expect; any other statement fails the test."""
    Error = FakeError

    def __init__(self, skills):
        self.skills = set(skills)
        self.connects = 0
        self.statements = []  # (sql exactly as sent, params)
        self.log = []  # 'sql' per statement, and each autocommit change, commit and rollback, in order
        self.fail_on = None  # a statement prefix that raises FakeError
        self.fail_at = None  # or the number (1 = the first) of the statement that raises FakeError
        self.fail_commit = False
        self.fail_autocommit_off = False  # turning autocommit off raises FakeError
        self.fail_rollback = False  # a rollback raises FakeError (after it is logged)
        self.rowcounts = {}  # statement prefix -> the rowcount it reports
        self.open_issues = 0  # what a recount's output returns

    def connect(self, cs, autocommit, timeout):
        assert cs == FAKE_CONN and autocommit, (cs, autocommit)
        self.connects += 1
        return FakeConnection(self)

    def answer(self, sql, params):
        """(rows, or None when the statement returns no result set; rowcount)."""
        s = " ".join(sql.split()).lower()
        if (self.fail_on and s.startswith(self.fail_on)) or self.fail_at == len(self.statements):
            raise FakeError("boom")
        if s.startswith("select skill_name from skilltracker.skills;"):
            return [(n,) for n in sorted(self.skills)], -1
        if s.startswith("select skill_name from skilltracker.skills where skill_name = ?"):
            key = params[0].rstrip().lower()  # as SQL Server's default collation: case and trailing spaces ignored
            return [(n,) for n in sorted(self.skills) if n.rstrip().lower() == key], -1
        for prefix, n in self.rowcounts.items():
            if s.startswith(prefix):
                return None, n
        if s.startswith("delete from skilltracker.skills where skill_name = ?"):
            self.skills.discard(params[0])
            return None, 1
        if s.startswith("update skilltracker.skills set open_issues"):
            return [(self.open_issues,)], 1
        if s.startswith("update skilltracker.skills set what_it_does"):
            return None, int(params[2] in self.skills)
        if s.startswith("insert into skilltracker.skills"):
            self.skills.add(params[0])
            return None, 1
        if s.startswith("select (select count(*)"):
            return [(len(self.skills), 0)], -1
        if s.startswith("select coalesce(source, n'unknown') from skilltracker.skills"):
            return ([("user",)] if params[0] in self.skills else []), -1
        if s.startswith("merge skilltracker.runs"):
            return None, 1
        raise AssertionError(f"unexpected statement: {sql}")


class FakeConnection:
    def __init__(self, server):
        self.server = server
        self._autocommit = True

    @property
    def autocommit(self):
        return self._autocommit

    @autocommit.setter
    def autocommit(self, on):
        self.server.log.append(f"autocommit {'on' if on else 'off'}")
        if not on and self.server.fail_autocommit_off:
            raise FakeError("autocommit refused")
        self._autocommit = on

    def commit(self):
        self.server.log.append("commit")
        if self.server.fail_commit:
            raise FakeError("commit lost")

    def rollback(self):
        self.server.log.append("rollback")
        if self.server.fail_rollback:
            raise FakeError("rollback lost")

    def cursor(self):
        return FakeCursor(self.server)

    def close(self):
        pass


class FakeCursor:
    def __init__(self, server):
        self.server, self.rows, self.description, self.rowcount = server, [], None, -1

    def execute(self, sql, params):
        self.server.statements.append((sql, tuple(params)))
        self.server.log.append("sql")
        rows, self.rowcount = self.server.answer(sql, params)
        self.description = None if rows is None else [("column",)]
        self.rows = rows or []
        return self

    def fetchall(self):
        return self.rows


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.server = FakeServer(skills=("a-skill", "b-skill", "c-skill"))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.dict(sys.modules, {"pyodbc": self.server}),
                  mock.patch.dict(os.environ, {"SKILL_TRACKER_CONN": FAKE_CONN, "CLAUDE_CONFIG_DIR": tmp.name})):
            p.start()
            self.addCleanup(p.stop)

    def test_sync_runs_one_update_per_tracked_skill_on_one_connection(self):
        found = {"a-skill": ("A", "user"), "b-skill": ("B", "user"), "c-skill": ("C", "plugin:p"),
                 "d-skill": ("D", "user")}
        out = io.StringIO()
        with mock.patch.object(sync_skills, "discover", lambda *a: found), \
                mock.patch.object(sys, "argv", ["sync_skills.py"]), contextlib.redirect_stdout(out):
            sync_skills.main()
        self.assertEqual(self.server.connects, 1)
        self.assertEqual(self.server.statements, [
            ("select skill_name from skilltracker.skills;", ()),
            (UPDATE, ("A", "user", "a-skill")),
            (UPDATE, ("B", "user", "b-skill")),
            (UPDATE, ("C", "plugin:p", "c-skill")),
            (UPDATE, ("D", "user", "d-skill")),  # 0 rows: d-skill is new
            (INSERT, ("d-skill", "D", datetime.date.today().isoformat(), "user")),
        ])
        self.assertFalse([s for s, _ in self.server.statements if s.startswith("select 1")])
        self.assertIn("added 1, refreshed 3", out.getvalue())

    def test_upsert_skill_says_whether_it_inserted(self):
        st = store_sqlserver.SqlServerStore({})
        self.assertFalse(st.upsert_skill("a-skill", "A", "user", "2026-11-30"))
        self.assertTrue(st.upsert_skill("new-skill", "N", "user", "2026-11-30"))
        self.assertEqual([p for s, p in self.server.statements if s == INSERT],
                         [("new-skill", "N", "2026-11-30", "user")])

    def test_one_store_keeps_one_connection(self):
        st = tracker_config.store()  # SKILL_TRACKER_CONN chooses SQL Server
        self.assertIsInstance(st, store_sqlserver.SqlServerStore)
        st.counts()  # what ping asks
        st.skill_source("a-skill")  # what record-run asks
        st.upsert_run("a-skill", "s1", datetime.datetime(2026, 11, 30, 12), [9, 8, None, 7, 9], "", "2026-11-30")
        self.assertEqual((self.server.connects, len(self.server.statements)), (1, 3))

    def test_a_command_with_two_statements_connects_once(self):
        argv = ["tracker.py", "record-run", "a-skill", "--session", "s1", "--started", "2026-11-30T12:00:00Z",
                "--trigger", "9", "--steps", "8", "--refs", "na", "--exec", "7", "--output", "9"]
        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out):
            tracker.main()
        self.assertEqual(out.getvalue(), "recorded a-skill run for session s1: 33/40 (82.5%)\n")
        self.assertEqual((self.server.connects, len(self.server.statements)), (1, 2))

    # rename_skill: the statements, in order, as one transaction. Each is (normalised sql, params).
    def rename_statements(self, merged):
        read = "select skill_name from skilltracker.skills where skill_name = ?;"
        copy = ("insert into skilltracker.skills (skill_name, what_it_does, stage, open_issues, last_updated, source) "
                "select ?, what_it_does, stage, open_issues, last_updated, source from skilltracker.skills "
                "where skill_name = ?;")
        return [
            (read, ("a",)),
            (read, ("p:a",)),
            *([] if merged else [(copy, ("p:a", "a"))]),
            ("update skilltracker.issues set skill_name = ? where skill_name = ?;", ("p:a", "a")),
            ("delete from skilltracker.runs where skill_name = ? and session_id in "
             "(select session_id from skilltracker.runs where skill_name = ?);", ("a", "p:a")),
            ("update skilltracker.runs set skill_name = ? where skill_name = ?;", ("p:a", "a")),
            ("delete from skilltracker.skills where skill_name = ?;", ("a",)),
            ("update skilltracker.skills set open_issues = (select count(*) from skilltracker.issues "
             "where skill_name = ? and status = 'open'), last_updated = ? output inserted.open_issues "
             "where skill_name = ?;", ("p:a", "2026-11-30", "p:a")),
        ]

    def sent(self):
        return [(" ".join(sql.split()), params) for sql, params in self.server.statements]

    def rename(self, skills, issues, runs, dropped):
        """rename_skill('a', 'p:a') against a server holding skills; the moves report these rowcounts."""
        self.server.skills = set(skills)
        self.server.rowcounts = {"update skilltracker.issues": issues, "update skilltracker.runs": runs,
                                 "delete from skilltracker.runs": dropped}
        self.server.open_issues = 2
        return store_sqlserver.SqlServerStore({}).rename_skill("a", "p:a", "2026-11-30")

    def test_rename_plain_statements_in_one_transaction(self):
        self.assertEqual(self.rename({"a"}, issues=2, runs=1, dropped=0),
                         {"issues": 2, "runs": 1, "runs_dropped": 0, "merged": False})
        self.assertEqual(self.sent(), self.rename_statements(merged=False))
        self.assertEqual(self.server.log, ["autocommit off"] + ["sql"] * 8 + ["commit", "autocommit on"])
        self.assertEqual(self.server.skills, {"p:a"})

    def test_rename_merge_statements_in_one_transaction(self):
        # a: issues #1 (open) and #2 (closed), runs s1 and s2; p:a: issue #3 (open), a run for s1.
        self.assertEqual(self.rename({"a", "p:a"}, issues=2, runs=1, dropped=1),
                         {"issues": 2, "runs": 1, "runs_dropped": 1, "merged": True})
        self.assertEqual(self.sent(), self.rename_statements(merged=True))
        self.assertEqual(self.server.log, ["autocommit off"] + ["sql"] * 7 + ["commit", "autocommit on"])
        self.assertEqual(self.server.connects, 1)

    def test_rename_rolls_back_when_the_third_statement_fails(self):
        for merged, skills in ((False, {"a"}), (True, {"a", "p:a"})):
            with self.subTest(merged=merged):
                self.server.statements, self.server.log, self.server.fail_at = [], [], 3
                err = io.StringIO()
                with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
                    self.rename(skills, issues=2, runs=1, dropped=0)
                self.assertEqual(cm.exception.code, 3)
                self.assertEqual(err.getvalue(), "ERROR: query failed: boom\n")
                self.assertEqual(self.sent(), self.rename_statements(merged)[:3])
                self.assertEqual(self.server.log, ["autocommit off", "sql", "sql", "sql", "rollback", "autocommit on"])

    def test_rename_exits_3_when_autocommit_cannot_be_turned_off(self):
        self.server.fail_autocommit_off = True
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            self.rename({"a"}, issues=2, runs=1, dropped=0)
        self.assertEqual(cm.exception.code, 3)
        self.assertEqual(err.getvalue(), "ERROR: query failed: autocommit refused\n")
        self.assertEqual(self.server.statements, [])
        self.assertNotIn("commit", self.server.log)

    def test_rename_reports_the_statement_error_when_the_rollback_fails_too(self):
        self.server.fail_at, self.server.fail_rollback = 3, True
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            self.rename({"a"}, issues=2, runs=1, dropped=0)
        self.assertEqual(cm.exception.code, 3)
        self.assertEqual(err.getvalue(), "ERROR: query failed: boom\nERROR: the rollback failed too: rollback lost\n")
        # autocommit stays off after a failed rollback, so nothing left open is committed
        self.assertEqual(self.server.log, ["autocommit off", "sql", "sql", "sql", "rollback"])

    def test_rename_rolls_back_when_the_commit_fails(self):
        self.server.fail_commit = True
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            self.rename({"a", "p:a"}, issues=2, runs=1, dropped=1)
        self.assertEqual(cm.exception.code, 3)
        self.assertEqual(err.getvalue(), "ERROR: query failed: commit lost\n")
        self.assertEqual(self.server.log[-3:], ["commit", "rollback", "autocommit on"])

    def test_rename_unknown_or_same_row_changes_nothing(self):
        st = store_sqlserver.SqlServerStore({})
        with self.assertRaises(KeyError):
            st.rename_skill("nope", "p:nope", "2026-11-30")
        with self.assertRaises(ValueError):  # SQL Server ignores case and trailing spaces: the same row
            st.rename_skill("a-skill", "A-Skill ", "2026-11-30")
        self.assertEqual([" ".join(s.split()).split(" where")[0] for s, _ in self.server.statements],
                         ["select skill_name from skilltracker.skills"] * 3)
        self.assertEqual(self.server.log, ["autocommit off", "sql", "rollback", "autocommit on",
                                           "autocommit off", "sql", "sql", "rollback", "autocommit on"])
        self.assertEqual(self.server.skills, {"a-skill", "b-skill", "c-skill"})

    def test_a_query_error_exits_3(self):
        self.server.fail_on = "select (select count(*)"
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            store_sqlserver.SqlServerStore({}).counts()
        self.assertEqual(cm.exception.code, 3)
        self.assertEqual(err.getvalue(), "ERROR: query failed: boom\n")


if __name__ == "__main__":
    unittest.main()
