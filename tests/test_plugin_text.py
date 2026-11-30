"""The plugin's shipped text: its manifest, its three skills, and the paths and names they use.

Run from the repo root: python -m unittest tests.test_plugin_text -v
"""
import json
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
# What a plugin install ships and a reader sees. tests/ is left out: a config test there
# names "postgres" as an unknown backend on purpose.
SHIPPED = ("skills", "orchestration", "ddl", ".claude-plugin", "README.md")
SKILLS = ("learning-loop", "skillhub-log", "dream")
PLUGIN_PATH = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/([^\s\"'`)\]]+)")
# A path into a skills folder under ~/.claude that names a real folder. A placeholder
# (~/.claude/skills/<skill>/SKILL.md, where personal skills live) is a description, not a path.
HOME_SKILL_PATH = re.compile(r"\.claude[/\\]skills[/\\](?!<)")


def shipped_files():
    """Every shipped file as (path relative to the repo, text)."""
    for top in SHIPPED:
        path = os.path.join(ROOT, top)
        if os.path.isfile(path):
            yield top, read(path)
            continue
        for folder, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in files:
                if name.endswith(".pyc"):
                    continue
                full = os.path.join(folder, name)
                yield os.path.relpath(full, ROOT).replace(os.sep, "/"), read(full)


def markdown_files():
    """Every .md file in the repo outside .git and .superpowers, as (relative path, text)."""
    for folder, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in (".git", ".superpowers", "__pycache__")]
        for name in files:
            if name.endswith(".md"):
                full = os.path.join(folder, name)
                yield os.path.relpath(full, ROOT).replace(os.sep, "/"), read(full)


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def frontmatter(text):
    """The frontmatter block's lines, or None when the text does not open with one."""
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---\n", 4)
    return text[4:end].splitlines() if end != -1 else None


class PluginTextTest(unittest.TestCase):
    def test_no_home_skill_paths(self):
        hits = [f"{rel}: {text[m.start():m.start() + 60].splitlines()[0]}"
                for rel, text in shipped_files() for m in HOME_SKILL_PATH.finditer(text)]
        self.assertEqual(hits, [], "shipped text names a path under ~/.claude/skills/")

    def test_every_plugin_path_exists(self):
        missing, found = [], {}
        for rel, text in markdown_files():
            for m in PLUGIN_PATH.finditer(text):
                target = m.group(1).rstrip(".,:;")
                found.setdefault(rel, []).append(target)
                if not os.path.isfile(os.path.join(ROOT, target)):
                    missing.append(f"{rel}: ${{CLAUDE_PLUGIN_ROOT}}/{target}")
        self.assertEqual(missing, [])
        for skill in SKILLS:  # each skill runs its commands from the plugin's own folder
            self.assertIn(f"skills/{skill}/SKILL.md", found, f"{skill} names no plugin path")

    def test_plugin_json(self):
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
            manifest = json.load(fh)
        self.assertEqual(manifest["name"], "learning-loop")
        self.assertEqual(manifest["version"], "1.0.0")
        self.assertEqual(manifest["author"], {"name": "Ben Joslin"})
        self.assertTrue(manifest.get("description"))

    def test_three_skills(self):
        for skill in SKILLS:
            with self.subTest(skill=skill):
                lines = frontmatter(read(os.path.join(ROOT, "skills", skill, "SKILL.md")))
                self.assertIsNotNone(lines, "no frontmatter")
                self.assertIn(f"name: {skill}", lines)
                # YAML ends a plain (unquoted) value at ': ' or ' #', and then the skill loads with
                # no metadata at all; such a value must be quoted.
                for line in lines:
                    key, _, value = line.partition(": ")
                    if value and value[0] not in "\"'[":
                        self.assertNotIn(": ", value, f"unquoted {key} holds ': '")
                        self.assertNotIn(" #", value, f"unquoted {key} holds ' #'")

    def test_no_dropped_backend(self):
        # [b]: the pattern still matches the word, but this file does not contain it (a leak check
        # blocks the word in any file of the repo).
        words = re.compile(r"psql|supa[b]ase|postgres", re.IGNORECASE)
        hits = [f"{rel}: {m.group(0)}" for rel, text in shipped_files() for m in words.finditer(text)]
        self.assertEqual(hits, [])

    def test_lessons_rules_shipped(self):
        path = os.path.join(ROOT, "skills", "skillhub-log", "lessons-rules.md")
        self.assertTrue(os.path.isfile(path))
        self.assertIn("225", read(path))

    def test_audit_folder_name_drops_the_colon(self):
        # A plugin skill's name holds ':' (learning-loop:skillhub-log), which a Windows folder name
        # cannot: where the AUDIT output folder is given, the skill says what to use instead.
        text = read(os.path.join(ROOT, "skills", "learning-loop", "SKILL.md"))
        start = text.index("\n## Inputs")
        inputs = text[start:text.index("\n## ", start + 1)]
        self.assertIn("learning-loop/<skill-name>/", inputs)
        self.assertIn("In the folder name, replace `:` with `-` (so `learning-loop:skillhub-log` becomes "
                      "`learning-loop-skillhub-log`)", inputs)

    def test_skillhub_resyncs_the_skills_file(self):
        # On a first run the list written in step 1 is empty. After the sync it must be written
        # again: step 2b passes that file as --skills-file, and an empty one makes no /command
        # count as a skill load.
        text = read(os.path.join(ROOT, "skills", "skillhub-log", "SKILL.md"))
        start = text.index("\n### 1. ")
        step1 = text[start:text.index("\n### 2. ", start)]
        self.assertIn('tracker.py" skills > <scratch>/skillhub-<session-id>.txt', step1)
        sync = step1.find("sync_skills.py")
        self.assertNotEqual(sync, -1, "step 1 does not run sync_skills.py")
        self.assertNotEqual(step1.find("write the skills list again with the command above", sync), -1,
                            "after sync_skills.py, step 1 does not write the skills list again")


if __name__ == "__main__":
    unittest.main()
