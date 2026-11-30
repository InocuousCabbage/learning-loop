"""sync_skills.py on a temp config folder: what it discovers, and filling a fresh SQLite tracker."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "learning-loop", "scripts"))
import store_sqlite  # noqa: E402
import sync_skills  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def skill_md(name, description):
    return f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n"


class SyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("SKILL_TRACKER_CONN", None)

    def sync(self):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["sync_skills.py"]), contextlib.redirect_stdout(out):
            sync_skills.main()
        return out.getvalue()

    def test_empty_config_dir(self):
        self.assertEqual(sync_skills.discover(self.dir),
                         {name: (what, "built-in") for name, what in sync_skills.BUILT_INS.items()})

    def test_discovers_user_plugin_and_workflow(self):
        write(self.dir / "skills" / "foo" / "SKILL.md", skill_md("foo", "Foo does things"))
        write(self.dir / "workflows" / "flow.js", "export const meta = { name: 'my-flow', description: 'Flows along' };\n")
        root = self.dir / "plugins" / "cache" / "market" / "p" / "1.0.0"
        write(root / "skills" / "bar" / "SKILL.md", skill_md("bar", "Bar does things"))
        write(self.dir / "plugins" / "installed_plugins.json",
              json.dumps({"version": 2, "plugins": {"p@market": [{"installPath": str(root)}]}}))
        found = sync_skills.discover(self.dir)
        self.assertEqual(found["foo"], ("Foo does things", "user"))
        self.assertEqual(found["p:bar"], ("Bar does things", "plugin:p"))
        self.assertEqual(found["my-flow"], ("Flows along", "workflow"))

    def test_sync_fills_an_empty_tracker(self):
        write(self.dir / "skills" / "foo" / "SKILL.md", skill_md("foo", "Foo does things"))
        found = sync_skills.discover(self.dir)
        out = self.sync()
        self.assertIn(f"added {len(found)}, refreshed 0", out)
        self.assertEqual(store_sqlite.SqliteStore().skill_names(), set(found))
        self.assertIn("added 0, refreshed", self.sync())


if __name__ == "__main__":
    unittest.main()
