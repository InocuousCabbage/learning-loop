"""tracker.py on the SQL Server store without a database: the store's run is replaced by FakeDB,
which records every statement."""
import contextlib
import datetime
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "learning-loop", "scripts"))
import store_sqlserver  # noqa: E402
import tracker  # noqa: E402
import tracker_config  # noqa: E402


class FakeDB:
    """Stands in for SqlServerStore.run: records every statement, answers the few the tests need."""

    def __init__(self, skills=("alpha-skill", "beta-skill")):
        self.skills = set(skills)
        self.calls = []
        self.next_id = 100
        self.answers = []

    def __call__(self, sql, *params):
        self.calls.append((sql, params))
        s = " ".join(sql.split()).lower()
        for prefix, rows in self.answers:
            if s.startswith(prefix):
                return rows
        if s.startswith("select coalesce(source, n'unknown') from skilltracker.skills"):
            return [("user",)] if params[0] in self.skills else []
        if s.startswith("insert into skilltracker.issues"):
            self.next_id += 1
            return [(self.next_id,)]
        if s.startswith("update skilltracker.skills set open_issues"):
            return [(3,)] if params[0] in self.skills else []
        if s.startswith("select id, title"):
            return [(1, "t", "w", "open", "2026-10-14", "friction")]
        return []

    def inserts(self):
        return [p for sql, p in self.calls if sql.lower().lstrip().startswith("insert")]


def use_fake_db(test, db):
    """For this test, tracker.py gets the SQL Server store, with db standing in for its run."""
    st = store_sqlserver.SqlServerStore({"server": "s", "database": "d", "login": "l"})
    st.run = db
    p = mock.patch.object(tracker_config, "store", lambda: st)
    p.start()
    test.addCleanup(p.stop)


def cli(*argv):
    """Run tracker.main with argv; return (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with mock.patch.object(sys, "argv", ["tracker.py", *argv]), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            tracker.main()
        except SystemExit as e:
            code = e.code or 0
    return code, out.getvalue(), err.getvalue()


class OriginTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        use_fake_db(self, self.db)

    def test_file_issue_defaults_to_correction(self):
        code, out, _ = cli("file-issue", "beta-skill", "--title", "T", "--what", "W", "--date", "2026-10-14")
        self.assertEqual(code, 0)
        self.assertIn("filed issue id=101 against beta-skill", out)
        self.assertEqual(self.db.inserts(), [("beta-skill", "T", "W", "2026-10-14", "correction")])

    def test_file_issue_takes_friction(self):
        cli("file-issue", "beta-skill", "--title", "T", "--what", "W", "--origin", "friction", "--date", "2026-10-14")
        self.assertEqual(self.db.inserts()[0][-1], "friction")

    def test_file_issue_rejects_an_unknown_origin(self):
        code, _, err = cli("file-issue", "beta-skill", "--title", "T", "--what", "W", "--origin", "bogus")
        self.assertEqual(code, 2)
        self.assertIn("invalid choice", err)
        self.assertEqual(self.db.inserts(), [])

    def test_issues_json_includes_origin(self):
        code, out, _ = cli("issues", "beta-skill")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)[0]["origin"], "friction")

    def test_recount_reports_the_new_count(self):
        self.assertEqual(cli("recount", "beta-skill")[1].strip(), "beta-skill open_issues=3, last_updated=today")
        code, _, err = cli("recount", "no-such-skill")
        self.assertEqual(code, 1)
        self.assertIn("no skill named no-such-skill", err)


SESSION = "b10f5256-3d3f-48fc-bc91-fabc940582c4"
OTHER = "3a3d58fd-f851-4dcd-83e7-9f1dd6fa9a37"


class HeldTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        use_fake_db(self, self.db)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        project = os.path.join(self.tmp.name, "projects", "C--work")
        os.makedirs(project)
        open(os.path.join(project, f"{SESSION}.jsonl"), "w").close()

    def pending(self, session=SESSION):
        path = os.path.join(self.tmp.name, "skill-tracker", "pending", f"{session}.json")
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    def hold(self, skill="alpha-skill", title="Check az login first", session=SESSION):
        return cli("hold", skill, "--title", title, "--what", "W",
                   "--evidence", "main Bash: az: login expired", "--session", session)

    def test_held_with_nothing_ever_held(self):
        self.assertEqual(cli("held")[1].strip(), "no held items")
        self.assertEqual(json.loads(cli("held", "--json")[1]), [])

    def test_hold_writes_an_item_with_an_id(self):
        code, out, _ = self.hold()
        self.assertEqual(code, 0)
        self.assertIn("held b10f5256-1 against alpha-skill", out)
        data = self.pending()
        self.assertEqual(data["project"], "C--work")
        self.assertEqual(data["items"][0]["id"], "b10f5256-1")
        self.assertEqual(data["items"][0]["held_on"], tracker.today())
        self.assertEqual(self.db.inserts(), [])  # holding never touches the issues table

    def test_hold_skips_the_same_item_twice(self):
        self.hold()
        _, out, _ = self.hold(title="  check AZ login first. ")
        self.assertIn("already held as b10f5256-1", out)
        self.assertEqual(len(self.pending()["items"]), 1)

    def test_hold_refuses_an_unknown_skill(self):
        code, _, err = self.hold(skill="no-such-skill")
        self.assertEqual(code, 1)
        self.assertIn("no skill named no-such-skill", err)
        self.assertIsNone(self.pending())

    def test_hold_refuses_a_session_that_is_not_an_id(self):
        code, _, _ = self.hold(session="../escape")
        self.assertEqual(code, 1)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "skill-tracker")))

    def test_held_lists_every_session_and_skips_a_bad_file(self):
        self.hold()
        self.hold(title="Second", session=OTHER)
        bad = os.path.join(self.tmp.name, "skill-tracker", "pending", "broken.json")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        _, out, err = cli("held", "--json")
        self.assertEqual(sorted(i["id"] for i in json.loads(out)), ["3a3d58fd-1", "b10f5256-1"])
        self.assertIn("skipping unreadable pending file", err)
        with open(bad, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "{not json")  # named and skipped, never overwritten

    def test_file_held_files_as_friction_removes_and_recounts(self):
        self.hold()
        code, out, _ = cli("file-held", "b10f5256-1")
        self.assertEqual(code, 0)
        self.assertEqual(self.db.inserts(),
                         [("alpha-skill", "Check az login first", "W", tracker.today(), "friction")])
        self.assertIsNone(self.pending())  # nothing held, nothing dropped: the file is removed
        self.assertIn("filed issue id=101 against alpha-skill (was held b10f5256-1)", out)
        self.assertIn("alpha-skill open_issues=3", out)

    def test_file_held_with_a_repeated_id_files_once(self):
        self.hold()
        cli("file-held", "b10f5256-1", "b10f5256-1")
        self.assertEqual(len(self.db.inserts()), 1)

    def test_file_held_with_an_unknown_id_changes_nothing(self):
        self.hold()
        code, _, err = cli("file-held", "b10f5256-1", "b10f5256-9")
        self.assertEqual(code, 1)
        self.assertIn("b10f5256-9", err)
        self.assertEqual(self.db.inserts(), [])
        self.assertEqual(len(self.pending()["items"]), 1)

    def test_drop_held_remembers_the_item_so_it_is_not_held_again(self):
        self.hold()
        code, out, _ = cli("drop-held", "b10f5256-1")
        self.assertEqual(code, 0)
        self.assertIn("dropped b10f5256-1: Check az login first", out)
        self.assertEqual(self.pending()["items"], [])
        _, out, _ = self.hold()
        self.assertIn("already dropped", out)
        self.assertEqual(self.pending()["items"], [])

    def test_held_dropped_lists_what_the_person_declined(self):
        # A re-sweep words its titles afresh, so the model must see what was declined to dedupe by meaning.
        self.assertEqual(json.loads(cli("held", "--dropped")[1]), [])
        self.hold()
        cli("drop-held", "b10f5256-1")
        self.assertEqual(json.loads(cli("held", "--dropped")[1]),
                         [{"session": SESSION, "skill": "alpha-skill", "title": "check az login first"}])

    def test_ids_are_not_reused_after_a_removal(self):
        self.hold()
        self.hold(title="Second")
        cli("drop-held", "b10f5256-1")
        self.hold(title="Third")
        self.assertEqual([i["id"] for i in self.pending()["items"]], ["b10f5256-2", "b10f5256-3"])

    def test_held_text_output_shows_evidence(self):
        self.hold()
        out = cli("held")[1]
        self.assertIn("b10f5256-1\talpha-skill\t", out)
        self.assertIn("\tmain Bash: az: login expired", out)


def run_row(started, *scores, session=SESSION):
    """One row as fetch_runs selects it: run_started, session_id, the 5 scores, notes, scored_on."""
    return (started, session, *scores, "", "2026-10-14")


class RunTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        use_fake_db(self, self.db)

    def record(self, *extra, skill="beta-skill", session=SESSION):
        return cli("record-run", skill, "--session", session, "--started", "2026-10-14T15:00:00Z",
                   "--trigger", "9", "--steps", "8", "--refs", "na", "--exec", "7", "--output", "9",
                   "--notes", "steps: skipped the dry run", *extra)

    def merges(self):
        return [p for sql, p in self.db.calls if sql.lower().lstrip().startswith("merge")]

    def test_record_run_upserts_one_row_per_session_and_skill(self):
        code, out, _ = self.record()
        self.assertEqual(code, 0)
        self.assertIn("recorded beta-skill run for session b10f5256: 33/40 (82.5%)", out)
        (params,) = self.merges()
        started = datetime.datetime(2026, 10, 14, 15, 0, 0)
        self.assertEqual(params[:2], (SESSION, "beta-skill"))
        self.assertEqual(params[2:8], (started, 9, 8, None, 7, 9))
        self.assertEqual(params[8:12], ("steps: skipped the dry run", tracker.today(), "beta-skill", SESSION))
        self.assertEqual(params[12:20], (started, 9, 8, None, 7, 9, "steps: skipped the dry run", tracker.today()))

    def test_record_run_converts_an_offset_to_utc(self):
        cli("record-run", "beta-skill", "--session", SESSION, "--started", "2026-10-14T11:00:00-04:00",
            "--trigger", "9", "--steps", "na", "--refs", "na", "--exec", "na", "--output", "na", "--notes", "")
        self.assertEqual(self.merges()[0][2], datetime.datetime(2026, 10, 14, 15, 0, 0))

    def test_record_run_needs_one_score(self):
        code, _, err = cli("record-run", "beta-skill", "--session", SESSION, "--started", "2026-10-14T15:00:00Z",
                           "--trigger", "na", "--steps", "na", "--refs", "na", "--exec", "na", "--output", "na",
                           "--notes", "")
        self.assertEqual(code, 1)
        self.assertIn("at least one score", err)
        self.assertEqual(self.merges(), [])

    def test_record_run_rejects_a_score_out_of_range(self):
        code, _, err = self.record("--trigger", "11")
        self.assertEqual(code, 2)
        self.assertIn("a score is 1-10 or na", err)

    def test_record_run_refuses_an_unknown_skill_or_a_bad_session(self):
        self.assertEqual(self.record(skill="no-such-skill")[0], 1)
        self.assertEqual(self.record(session="../escape")[0], 1)
        self.assertEqual(self.merges(), [])

    def test_runs_shows_totals_and_na(self):
        self.db.answers.append(("select convert(char(19), run_started", [
            (*run_row("2026-10-14T15:00:00", 9, 8, None, 7, 9)[:7], "steps: skipped the dry run", "2026-10-14"),
            run_row("2026-10-13T09:00:00", 10, 10, 10, 10, 10, session=OTHER)]))
        self.assertIn("2026-10-14T15:00:00Z\tb10f5256\t33/40\t82.5%\t[9 8 - 7 9]", cli("runs", "beta-skill")[1])
        rows = json.loads(cli("runs", "beta-skill", "--json")[1])
        self.assertEqual([(r["total"], r["max"], r["pct"]) for r in rows], [(33, 40, 82.5), (50, 50, 100.0)])

    def trend(self, closed_at, runs):
        self.db.answers.append(("select convert(char(19), run_started", runs))
        self.db.answers.append(("select convert(char(19), max(closed_at)", [(closed_at,)]))
        self.db.answers.append(("select id from skilltracker.issues", [(4,), (5,)]))
        return cli("trend", "beta-skill")[1].strip()

    def test_trend_moved(self):
        out = self.trend("2026-10-12T12:00:00", [run_row("2026-10-14T09:00:00", 9, 9, 9, 9, 9),
                                                 run_row("2026-10-10T09:00:00", 6, 6, 6, 6, 6)])
        self.assertIn("last fix closed 2026-10-12T12:00:00Z (issues #4, #5)", out)
        self.assertTrue(out.endswith("before: 1 runs, avg 60.0%; after: 1 runs, avg 90.0% - MOVED +30.0"), out)

    def test_trend_regressed(self):
        out = self.trend("2026-10-12T12:00:00", [run_row("2026-10-14T09:00:00", 6, 6, 6, 6, 6),
                                                 run_row("2026-10-10T09:00:00", 9, 9, 9, 9, 9)])
        self.assertTrue(out.endswith("- REGRESSED -30.0"), out)

    def test_trend_flat(self):
        out = self.trend("2026-10-12T12:00:00", [run_row("2026-10-14T09:00:00", 8, 8, 8, 8, 9),
                                                 run_row("2026-10-10T09:00:00", 8, 8, 8, 8, 8)])
        self.assertTrue(out.endswith("- FLAT +2.0"), out)

    def test_trend_splits_on_the_exact_close_time(self):
        out = self.trend("2026-10-14T12:00:00", [run_row("2026-10-14T12:30:00", 9, 9, 9, 9, 9),
                                                 run_row("2026-10-14T11:30:00", 5, 5, 5, 5, 5)])
        self.assertTrue(out.endswith("before: 1 runs, avg 50.0%; after: 1 runs, avg 90.0% - MOVED +40.0"), out)

    def test_trend_not_enough_runs(self):
        out = self.trend("2026-10-12T12:00:00", [run_row("2026-10-14T09:00:00", 9, 9, 9, 9, 9)])
        self.assertTrue(out.endswith("before: 0 runs, after: 1 runs - not enough runs"), out)

    def test_trend_with_no_fix_closed(self):
        self.db.answers.append(("select convert(char(19), run_started", [run_row("2026-10-14T09:00:00", 8, 8, 8, 8, 8)]))
        self.db.answers.append(("select convert(char(19), max(closed_at)", [(None,)]))
        self.assertEqual(cli("trend", "beta-skill")[1].strip(), "beta-skill: no fix closed yet; 1 runs, average 80.0%")

    def test_close_issue_stamps_closed_at(self):
        self.db.answers.append(("update skilltracker.issues set status", [(7,)]))
        before = tracker.utc_now()
        code, out, _ = cli("close-issue", "7")
        self.assertEqual((code, out.strip()), (0, "closed issue id=7"))
        sql, params = next((s, p) for s, p in self.db.calls if s.lower().lstrip().startswith("update skilltracker.issues"))
        self.assertIn("closed_at = ?", sql)
        self.assertEqual(params[1], 7)
        self.assertLessEqual(abs((params[0] - before).total_seconds()), 5)


if __name__ == "__main__":
    unittest.main()
