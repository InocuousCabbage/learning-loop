"""Tests for skills/dream/human_lines.py. Run from the repo root: python -m unittest tests.test_human_lines -v"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "skills", "dream")
sys.path.insert(0, SRC)
import human_lines  # noqa: E402

SINCE = datetime.datetime(2026, 10, 1, tzinfo=datetime.timezone.utc).timestamp()


def user(content, kind="human", stamp="2026-10-10T12:00:00Z", **extra):
    entry = {"type": "user", "message": {"role": "user", "content": content}, "timestamp": stamp}
    if kind is not None:
        entry["origin"] = {"kind": kind}
    entry.update(extra)
    return json.dumps(entry)


def assistant(text, stamp="2026-10-10T11:59:00Z"):
    return json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}, "timestamp": stamp})


class ExtractTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="dream-test-")
        self.owner = os.path.join(self.root, "C--Users-X-work")
        self.member = os.path.join(self.root, "C--Users-X-work-apps-web")
        os.makedirs(os.path.join(self.owner, "s1", "subagents"))
        os.makedirs(self.member)

    def tearDown(self):
        shutil.rmtree(self.root)

    def write(self, path, lines, mtime=None, tail=""):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n" + tail)
        if mtime is not None:
            os.utime(path, (mtime, mtime))

    def test_keeps_the_persons_words_and_answers_and_leaves_out_the_rest(self):
        answers = {
            "questions": [{"question": "Indent?", "options": [{"label": "Spaces"}, {"label": "Tabs"}]}],
            "answers": {"Indent?": "Spaces", "Why?": "because I said so"},
        }
        self.write(os.path.join(self.owner, "s1.jsonl"), [
            assistant("I used tabs."),
            user("No, use spaces."),
            user("skill body", isMeta=True),
            user("Continue the work from the handoff", kind="plugin"),
            user("<task-notification>done</task-notification>", kind="task-notification"),
            user([{"type": "tool_result", "content": "tool output"}], kind=None),
            user([{"type": "tool_result", "content": "The user answered"}], kind=None, toolUseResult=answers),
            user("plain old line", kind=None),
            user("<command-name>/clear</command-name>", kind=None),
        ])
        text = "\n".join(human_lines.extract([self.owner], SINCE))
        self.assertIn("[agent, before] ...I used tabs.", text)
        self.assertIn("No, use spaces.", text)
        self.assertIn("(asked) Indent? -> (picked) Spaces", text)
        self.assertIn("(asked) Why? -> (typed) because I said so", text)
        self.assertIn("plain old line", text)
        for absent in ("skill body", "Continue the work", "<task-notification>", "tool output", "<command-name>"):
            self.assertNotIn(absent, text)

    def test_the_window_leaves_out_older_files_and_older_lines(self):
        old = SINCE - 86400
        self.write(os.path.join(self.owner, "old.jsonl"), [user("from an old file")], mtime=old)
        self.write(os.path.join(self.owner, "new.jsonl"), [
            user("an old line", stamp="2026-09-30T12:00:00Z"),
            user("a new line"),
        ])
        text = "\n".join(human_lines.extract([self.owner], SINCE))
        self.assertNotIn("from an old file", text)
        self.assertNotIn("an old line", text)
        self.assertIn("a new line", text)

    def test_several_folders_are_one_extract_and_subagents_are_not_read(self):
        self.write(os.path.join(self.owner, "s1.jsonl"), [user("from the root")])
        self.write(os.path.join(self.member, "s2.jsonl"), [user("from the subfolder session")])
        self.write(os.path.join(self.owner, "s1", "subagents", "agent-1.jsonl"), [user("from a subagent")])
        text = "\n".join(human_lines.extract([self.owner, self.member], SINCE))
        self.assertIn("from the root", text)
        self.assertIn("from the subfolder session", text)
        self.assertNotIn("from a subagent", text)

    def test_every_line_is_at_most_the_limit(self):
        self.write(os.path.join(self.owner, "s1.jsonl"), [assistant("x" * 4000), user("y" * 5000)])
        lines = human_lines.extract([self.owner], SINCE)
        self.assertTrue(lines)
        self.assertTrue(all(len(line) <= human_lines.LINE_LIMIT for line in lines))

    def test_a_half_written_last_line_is_skipped_and_the_lines_before_kept(self):
        self.write(os.path.join(self.owner, "s1.jsonl"), [user("before the cut")], tail='{"type": "user", "message": {"content": "half')
        text = "\n".join(human_lines.extract([self.owner], SINCE))
        self.assertIn("before the cut", text)
        self.assertNotIn("half", text)

    def test_the_command_writes_the_file_and_prints_three_lines(self):
        self.write(os.path.join(self.owner, "s1.jsonl"), [user("No, use spaces.")])
        out = os.path.join(self.root, "extract.txt")
        before = int(time.time())
        run = subprocess.run(
            [sys.executable, os.path.join(SRC, "human_lines.py"), "--since", str(SINCE), "--out", out, self.owner, self.member],
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        after = int(time.time())
        lines = run.stdout.strip().splitlines()
        self.assertEqual(len(lines), 3)
        started = int(lines[0].split()[1])
        self.assertEqual(lines[0], f"extract-started {started}")
        self.assertTrue(before <= started <= after)
        self.assertEqual(lines[1], f"extract-file {out}")
        with open(out, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("No, use spaces.", text)
        self.assertEqual(lines[2], f"extract-size {len(text.splitlines())} lines, {len(text)} chars")


if __name__ == "__main__":
    unittest.main()
