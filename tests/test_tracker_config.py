"""tracker_config without a database: where the settings live and which store they choose."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "learning-loop", "scripts"))
import tracker_config  # noqa: E402


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)  # restores SKILL_TRACKER_CONN too, if it was set
        os.environ.pop("SKILL_TRACKER_CONN", None)

    def write_config(self, content):
        """Write config.json (a dict as JSON, a str as it is); return its path."""
        folder = os.path.join(self.tmp.name, "skill-tracker")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "config.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content if isinstance(content, str) else json.dumps(content))
        return path

    def exits(self, fn):
        """Call fn() expecting it to exit; return (exit code, stderr)."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            fn()
        return cm.exception.code, err.getvalue()

    def test_no_config_file_is_sqlite(self):
        self.assertEqual(tracker_config.load_config(), {})
        self.assertEqual(tracker_config.backend_name({}), "sqlite")

    def test_conn_env_wins(self):
        self.write_config({"backend": "sqlite"})
        os.environ["SKILL_TRACKER_CONN"] = "x"
        self.assertEqual(tracker_config.backend_name(tracker_config.load_config()), "sqlserver")

    def test_bad_json_exits_2(self):
        path = self.write_config("{oops")
        code, err = self.exits(tracker_config.load_config)
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("ERROR:"), err)
        self.assertIn(path, err)

    def test_unknown_backend_exits_2(self):
        self.write_config({"backend": "postgres"})
        code, err = self.exits(tracker_config.store)
        self.assertEqual(code, 2)
        for word in ("postgres", "sqlite", "sqlserver"):
            self.assertIn(word, err)

    def test_sqlserver_missing_keys_exits_2(self):
        self.write_config({"backend": "sqlserver"})
        code, err = self.exits(tracker_config.store)
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("ERROR:"), err)
        self.assertIn('needs "server"', err)

    def test_sqlserver_without_pyodbc_exits_2(self):
        self.write_config({"backend": "sqlserver", "server": "s", "database": "d", "login": "l"})
        os.environ["SKILL_TRACKER_CONN"] = "Driver={none};Server=nowhere"
        with mock.patch.dict(sys.modules, {"pyodbc": None}):  # any `import pyodbc` now raises
            code, err = self.exits(lambda: tracker_config.store().counts())
        self.assertEqual(code, 2)
        self.assertEqual(err.count("\n"), 1, err)
        self.assertTrue(err.startswith("ERROR:"), err)
        self.assertIn("pyodbc", err)
        self.assertNotIn("Traceback", err)

    def test_sqlite_never_imports_pyodbc(self):
        with mock.patch.dict(sys.modules, {"pyodbc": None}):  # any `import pyodbc` now raises
            st = tracker_config.store()
        self.assertEqual(type(st).__name__, "SqliteStore")

    def test_own_plugin_path(self):
        self.write_config({"own_plugins": {"learning-loop": "C:/x"}})
        cfg = tracker_config.load_config()
        self.assertEqual(tracker_config.own_plugin_path(cfg, "learning-loop"), "C:/x")
        self.assertIsNone(tracker_config.own_plugin_path(cfg, "other-plugin"))


if __name__ == "__main__":
    unittest.main()
