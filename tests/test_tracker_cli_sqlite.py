"""tracker.py on the default SQLite store: a fresh config folder, no config file."""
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
import store_sqlite  # noqa: E402
import tracker  # noqa: E402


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


class CliSqliteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("SKILL_TRACKER_CONN", None)

    def seed(self, *names):
        st = store_sqlite.SqliteStore()
        for n in names:
            st.upsert_skill(n, f"{n} does things", "user", "2026-11-30")

    def test_ping_on_a_fresh_machine(self):
        code, out, _ = cli("ping")
        self.assertEqual(code, 0)
        self.assertEqual(out, "ok, 0 skills, 0 issues\n")

    def test_file_issue_unknown_skill(self):
        code, _, err = cli("file-issue", "nope", "--title", "T", "--what", "W")
        self.assertEqual(code, 3)
        self.assertTrue(err.startswith("ERROR:"), err)
        self.assertIn("nope", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(len(err.strip().splitlines()), 1)

    def test_full_cycle(self):
        self.seed("a", "b")
        ids = []
        for t in ("one", "two"):
            code, out, _ = cli("file-issue", "a", "--title", t, "--what", "W")
            self.assertEqual(code, 0)
            ids.append(int(out.split("id=")[1].split()[0]))
        code, out, _ = cli("issues", "a")
        self.assertEqual(len(json.loads(out)), 2)
        self.assertEqual(cli("recount", "a")[1], "a open_issues=2, last_updated=today\n")
        self.assertEqual(cli("close-issue", str(ids[0]))[0], 0)
        cli("recount", "a")
        self.assertEqual(cli("highest-open")[1], "a\t1\n")

    def test_skill_exists(self):
        self.seed("a")
        code, out, _ = cli("skill-exists", "a")
        self.assertEqual((code, out), (0, "exists\tsource=user\n"))
        code, out, _ = cli("skill-exists", "zzz")
        self.assertEqual((code, out), (1, "absent\n"))

    def test_skill_exists_working_copy(self):
        store_sqlite.SqliteStore().upsert_skill("learning-loop:skillhub-log", "logs", "plugin:learning-loop", "2026-11-30")
        code, out, _ = cli("skill-exists", "learning-loop:skillhub-log")
        self.assertEqual((code, out), (0, "exists\tsource=plugin:learning-loop\n"))
        with open(os.path.join(self.tmp.name, "skill-tracker", "config.json"), "w", encoding="utf-8") as fh:
            json.dump({"own_plugins": {"learning-loop": "C:/x"}}, fh)
        code, out, _ = cli("skill-exists", "learning-loop:skillhub-log")
        self.assertEqual((code, out), (0, "exists\tsource=plugin:learning-loop\tworking_copy=C:/x\n"))
        self.seed("a")  # not from a plugin: no third field, whatever the config says
        self.assertEqual(cli("skill-exists", "a")[1], "exists\tsource=user\n")

    def test_rename_skill_cli(self):
        self.seed("a")
        for t in ("one", "two"):
            cli("file-issue", "a", "--title", t, "--what", "W")
        cli(*self.run_args("aaaaaaaa-1", "2026-11-30T10:00:00Z", "7"))
        code, out, _ = cli("rename-skill", "a", "p:a")
        self.assertEqual((code, out), (0, "renamed a -> p:a: 2 issues, 1 runs moved\n"))
        self.assertEqual(cli("skill-exists", "a")[0], 1)
        code, out, err = cli("rename-skill", "zzz", "p:zzz")
        self.assertEqual((code, out, err), (1, "", "no skill named zzz\n"))

    def test_rename_skill_cli_merged(self):
        self.seed("a", "p:a")
        cli("file-issue", "a", "--title", "T", "--what", "W")
        for skill in ("a", "p:a"):
            cli("record-run", skill, "--session", "aaaaaaaa-1", "--started", "2026-11-30T10:00:00Z", "--trigger", "7",
                "--steps", "7", "--refs", "7", "--exec", "7", "--output", "7")
        code, out, _ = cli("rename-skill", "a", "p:a")
        self.assertEqual((code, out), (0, "renamed a -> p:a: 1 issues, 0 runs moved "
                                          "(merged into the existing row; 1 duplicate runs dropped)\n"))

    def test_rename_skill_same_name(self):
        code, out, err = cli("rename-skill", "Foo", "foo")
        self.assertEqual((code, out, err), (1, "", "Foo and foo are the same name\n"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "skill-tracker", "tracker.db")))  # store untouched

    def run_args(self, session, started, score):
        return ["record-run", "a", "--session", session, "--started", started, "--trigger", score,
                "--steps", score, "--refs", score, "--exec", score, "--output", score]

    def test_record_run_runs_trend(self):
        self.seed("a")
        code, out, _ = cli("record-run", "a", "--session", "12345678-aaaa", "--started", "2026-11-30T10:00:00Z",
                           "--trigger", "9", "--steps", "8", "--refs", "8", "--exec", "8", "--output", "na")
        self.assertEqual(code, 0)
        self.assertEqual(out, "recorded a run for session 12345678: 33/40 (82.5%)\n")
        code, out, _ = cli("runs", "a")
        self.assertIn("12345678", out)
        self.assertEqual(cli("trend", "a")[1], "a: no fix closed yet; 1 runs, average 82.5%\n")

    def test_trend_moved(self):
        self.seed("a")
        now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None, microsecond=0)
        before = (now - datetime.timedelta(hours=2)).isoformat() + "Z"
        after = (now + datetime.timedelta(hours=2)).isoformat() + "Z"
        cli(*self.run_args("aaaaaaaa-1", before, "6"))
        _, out, _ = cli("file-issue", "a", "--title", "T", "--what", "W")
        issue_id = out.split("id=")[1].split()[0]
        self.assertEqual(cli("close-issue", issue_id)[0], 0)
        cli(*self.run_args("bbbbbbbb-2", after, "9"))
        code, out, _ = cli("trend", "a")
        self.assertEqual(code, 0)
        self.assertTrue(out.strip().endswith("MOVED +30.0"), out)

    def test_hold_then_file_held(self):
        self.seed("a")
        code, out, _ = cli("hold", "a", "--title", "T", "--what", "W", "--evidence", "E", "--session", "12345678")
        self.assertEqual(out, "held 12345678-1 against a\n")
        code, out, _ = cli("file-held", "12345678-1")
        self.assertEqual(code, 0)
        self.assertIn("filed issue id=1 against a", out)
        self.assertIn("a open_issues=1", out)
        self.assertEqual(json.loads(cli("issues", "a")[1])[0]["origin"], "friction")


if __name__ == "__main__":
    unittest.main()
