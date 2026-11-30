"""The session trouble scan: trouble.py, and parse_transcript.py's flags that drive it."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "skills", "learning-loop", "scripts")
sys.path.insert(0, SCRIPTS)
import trouble  # noqa: E402

SESSION = "11111111-2222-3333-4444-555555555555"


def user_text(text, ts):
    return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": text}}


def tool_use(tuid, name, inp, ts):
    return {"type": "assistant", "timestamp": ts, "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": tuid, "name": name, "input": inp}]}}


def tool_result(tuid, content, ts, is_error=False):
    return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tuid, "content": content, "is_error": is_error}]}}


def say(text, ts):
    return {"type": "assistant", "timestamp": ts, "message": {"role": "assistant", "content": [
        {"type": "text", "text": text}]}}


def write_jsonl(path, entries):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for e in entries:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")


def write_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(value, fh)


RN_DIR = "C:/Users/X/.claude/skills/release-notes"
INV_DIR = "C:/Users/X/.claude/plugins/cache/inv/skills/invoice-export"
WF_PATH = "C:/Users/X/.claude/workflows/weekly-status-report.js"


def skill_body(base_dir, ts):
    """The meta message Claude Code adds after a skill loads, naming its folder."""
    return {"type": "user", "isMeta": True, "timestamp": ts, "message": {"role": "user", "content": [
        {"type": "text", "text": f"Base directory for this skill: {base_dir}\n\n# The skill body"}]}}


MAIN = [
    user_text("<command-name>/release-notes</command-name>", "2026-10-14T10:00:00Z"),
    skill_body(RN_DIR, "2026-10-14T10:00:00Z"),
    tool_use("tu1", "Bash", {"command": "python scripts/pull.py"}, "2026-10-14T10:00:01Z"),
    tool_result("tu1", "Exit code 1\nTraceback (most recent call last): FileNotFoundError", "2026-10-14T10:00:02Z", is_error=True),
    say("The skill says scripts/pull.py but it doesn't exist; trying scripts/fetch.py.", "2026-10-14T10:00:03Z"),
    tool_use("tu2", "Bash", {"command": "python scripts/fetch.py"}, "2026-10-14T10:00:04Z"),
    tool_result("tu2", "fetched 120 rows → done", "2026-10-14T10:00:05Z"),
    tool_use("tu3", "Agent", {"description": "Map owners", "prompt": "map them"}, "2026-10-14T10:00:06Z"),
    tool_result("tu3", "owners mapped", "2026-10-14T10:00:30Z"),
    tool_use("tu4", "Workflow", {"scriptPath": WF_PATH}, "2026-10-14T10:00:31Z"),
    tool_result("tu4", "Workflow launched in background. Transcript dir: C:/x/subagents/workflows/wf_abc-123", "2026-10-14T10:00:32Z"),
    tool_use("tu5", "Skill", {"skill": "invoice-export"}, "2026-10-14T10:01:00Z"),
    tool_result("tu5", "Launching skill: invoice-export", "2026-10-14T10:01:01Z"),
    skill_body(INV_DIR, "2026-10-14T10:01:01Z"),
    tool_use("tu6", "Bash", {"command": "curl https://example.com/api"}, "2026-10-14T10:01:02Z"),
    tool_result("tu6", "HTTP 500 Internal Server Error", "2026-10-14T10:01:03Z"),
    tool_use("tu7", "Bash", {"command": "rm -rf build"}, "2026-10-14T10:01:04Z"),
    tool_result("tu7", "The user doesn't want to proceed with this tool use. The tool use was rejected.", "2026-10-14T10:01:05Z", is_error=True),
    tool_use("tu8", "Read", {"file_path": "notes.md"}, "2026-10-14T10:01:06Z"),
    tool_result("tu8", "ERROR: this line is file content, not a failure", "2026-10-14T10:01:07Z"),
    user_text("<command-name>/clear</command-name>", "2026-10-14T10:02:00Z"),
    tool_use("tu9", "Bash", {"command": "ls"}, "2026-10-14T10:02:01Z"),
    tool_result("tu9", "Exit code 2", "2026-10-14T10:02:02Z", is_error=True),
]

AGENT = [
    user_text("Map owners", "2026-10-14T10:00:07Z"),
    tool_use("sa1", "Read", {"file_path": "owners.csv"}, "2026-10-14T10:00:08Z"),
    tool_result("sa1", "File does not exist.", "2026-10-14T10:00:09Z", is_error=True),
]

WF_AGENT = [
    user_text("fetch leads", "2026-10-14T10:00:33Z"),
    tool_use("wa1", "Bash", {"command": "python fetch_leads.py"}, "2026-10-14T10:00:34Z"),
    tool_result("wa1", "Exit code 1", "2026-10-14T10:00:35Z", is_error=True),
]

WF_SCRIPT = "export const meta = {\n  name: 'weekly-status-report',\n  description: 'x',\n}\n"
SKILLS = "release-notes\t0\tlive\ninvoice-export\t0\tlive\nweekly-status-report\t0\tlive\n"


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        project = os.path.join(self.tmp.name, "projects", "C--work")
        self.main = os.path.join(project, f"{SESSION}.jsonl")
        sdir = os.path.join(project, SESSION)
        write_jsonl(self.main, MAIN)
        self.agent_meta = os.path.join(sdir, "subagents", "agent-a1.meta.json")
        write_jsonl(os.path.join(sdir, "subagents", "agent-a1.jsonl"), AGENT)
        write_json(self.agent_meta, {"agentType": "general-purpose", "description": "Map owners", "toolUseId": "tu3"})
        wf = os.path.join(sdir, "subagents", "workflows", "wf_abc-123")
        write_jsonl(os.path.join(wf, "agent-w1.jsonl"), WF_AGENT)
        write_json(os.path.join(wf, "agent-w1.meta.json"), {"agentType": "workflow-subagent", "description": "fetch:leads"})
        write_jsonl(os.path.join(wf, "journal.jsonl"), [{"type": "launched"}])
        write_json(os.path.join(sdir, "workflows", "wf_abc-123.json"), {"runId": "wf_abc-123", "script": WF_SCRIPT})
        self.skills_file = os.path.join(self.tmp.name, "skills.txt")
        with open(self.skills_file, "w", encoding="utf-8") as fh:
            fh.write(SKILLS)

    def scan(self, **kw):
        kw.setdefault("skill_names", trouble.load_skill_names(self.skills_file))
        return trouble.scan(self.main, **kw)

    @staticmethod
    def candidate(result, tool_use_id):
        return next(c for c in result["candidates"] if c["tool_use_id"] == tool_use_id)


class SignalTests(Fixture):
    def test_find_session(self):
        self.assertEqual(os.path.normcase(trouble.find_session(SESSION)), os.path.normcase(self.main))
        self.assertIsNone(trouble.find_session("no-such-session"))

    def test_a_failed_skill_step_is_an_error_with_the_agents_next_words(self):
        c = self.candidate(self.scan(), "tu1")
        self.assertEqual((c["signal"], c["skill"], c["source"]), ("error", "release-notes", "main"))
        self.assertIn("doesn't exist", c["note"])

    def test_a_retry_after_an_error(self):
        r = self.scan()
        self.assertEqual(self.candidate(r, "tu2")["signal"], "retry")
        self.assertEqual(self.candidate(r, "tu2")["retry_of"], self.candidate(r, "tu1")["i"])

    def test_the_agent_saying_it_departs_from_the_skill_is_a_deviation(self):
        devs = [c for c in self.scan()["candidates"] if c["signal"] == "deviation"]
        self.assertEqual(len(devs), 1)
        self.assertEqual((devs[0]["kind"], devs[0]["skill"]), ("text", "release-notes"))

    def test_failure_text_in_a_successful_result_after_a_skill_switch(self):
        c = self.candidate(self.scan(), "tu6")
        self.assertEqual((c["signal"], c["skill"]), ("text", "invoice-export"))

    def test_a_refused_tool_call_is_denied(self):
        c = self.candidate(self.scan(), "tu7")
        self.assertEqual((c["signal"], c["retry_of"]), ("denied", None))

    def test_file_contents_do_not_raise_the_text_signal(self):
        self.assertFalse(any(c["tool_use_id"] == "tu8" for c in self.scan()["candidates"]))

    def test_a_command_that_timed_out_is_a_text_candidate(self):
        # A timeout never carries is_error, though it is often the costliest trouble in a session.
        entries = [tool_use("t1", "Bash", {"command": "powershell.exe -File export.ps1"}, "t"),
                   tool_result("t1", "Command did not complete within its 240s timeout and was moved to the "
                                     "background (ID: bs7dwed1o). Output is being written to: C:/x.output", "t")]
        (c,) = trouble.signals(trouble.walk(entries, "main", None, None, 300))
        self.assertEqual(c["signal"], "text")

    def test_file_content_quoting_a_refusal_is_not_denied(self):
        entries = [tool_use("t1", "Read", {"file_path": "plan.md"}, "t"),
                   tool_result("t1", "The user doesn't want to proceed with this tool use. The tool use was rejected.", "t")]
        self.assertFalse(trouble.walk(entries, "main", None, None, 300)[0]["denied"])

    def test_clear_resets_the_active_skill(self):
        c = self.candidate(self.scan(), "tu9")
        self.assertEqual((c["signal"], c["skill"], c["retry_of"]), ("error", None, None))

    def test_a_command_not_in_the_skills_file_leaves_the_skill_alone(self):
        entries = [tool_use("t0", "Skill", {"skill": "invoice-export"}, "t"), tool_result("t0", "ok", "t"),
                   user_text("<command-name>/config</command-name>", "t"),
                   user_text("<command-name>/unlisted-thing</command-name>", "t"),
                   tool_use("t1", "Bash", {}, "t")]
        self.assertEqual(trouble.walk(entries, "main", None, {"invoice-export"}, 300)[-1]["skill"], "invoice-export")
        # With no skills file, any command but a built-in counts as a skill load.
        self.assertEqual(trouble.walk(entries, "main", None, None, 300)[-1]["skill"], "unlisted-thing")

    def test_a_plugin_skill_loaded_by_slash_command(self):
        entries = [user_text("<command-name>/superpowers:brainstorming</command-name>", "t"),
                   tool_use("t1", "Bash", {}, "t")]
        evs = trouble.walk(entries, "main", None, {"superpowers:brainstorming"}, 300)
        self.assertEqual(evs[-1]["skill"], "superpowers:brainstorming")

    def test_result_content_with_an_image_block(self):
        entries = [tool_use("t1", "Bash", {}, "t"),
                   tool_result("t1", [{"type": "image", "source": {"type": "base64", "data": "xx"}},
                                      {"type": "text", "text": "Exit code 1"}], "t", is_error=True)]
        self.assertEqual(trouble.walk(entries, "main", None, None, 300)[0]["result"], "Exit code 1")

    def test_a_half_written_last_line_is_skipped(self):
        with open(self.main, "a", encoding="utf-8") as fh:
            fh.write('{"type": "assistant", "message": {"content": [{"type": "tool_')
        self.assertEqual(self.candidate(self.scan(), "tu1")["signal"], "error")


class SubagentTests(Fixture):
    def test_main_only_by_default(self):
        r = self.scan()
        self.assertEqual(len(r["files"]), 1)
        self.assertTrue(all(c["source"] == "main" for c in r["candidates"]))

    def test_a_subagent_inherits_the_skill_active_at_its_agent_call(self):
        c = self.candidate(self.scan(with_subagents=True), "sa1")
        self.assertEqual((c["signal"], c["skill"], c["source"]), ("error", "release-notes", "agent:a1 (Map owners)"))

    def test_a_workflow_agent_takes_the_workflow_name(self):
        c = self.candidate(self.scan(with_subagents=True), "wa1")
        self.assertEqual((c["skill"], c["source"]), ("weekly-status-report", "workflow:wf_abc-123/w1 (fetch:leads)"))

    def test_a_workflow_not_in_the_skills_file_falls_back_to_the_parent(self):
        c = self.candidate(self.scan(with_subagents=True, skill_names={"release-notes", "invoice-export"}), "wa1")
        self.assertEqual(c["skill"], "release-notes")

    def test_a_subagent_without_meta_has_no_skill(self):
        os.remove(self.agent_meta)
        c = self.candidate(self.scan(with_subagents=True), "sa1")
        self.assertEqual((c["skill"], c["source"]), (None, "agent:a1"))

    def test_the_journal_is_not_read_as_an_agent(self):
        self.assertEqual(len(self.scan(with_subagents=True)["files"]), 3)

    def test_a_mod_agent_is_skipped(self):
        sdir = os.path.join(self.tmp.name, "projects", "C--work", SESSION, "subagents")
        write_jsonl(os.path.join(sdir, "agent-f1.jsonl"), [
            {"type": "fork-context-ref", "timestamp": "2026-10-14T10:03:00Z"},
            tool_use("fa1", "Skill", {"skill": "skillhub-log"}, "2026-10-14T10:03:01Z"),
            tool_result("fa1", "Exit code 1", "2026-10-14T10:03:02Z", is_error=True)])
        write_json(os.path.join(sdir, "agent-f1.meta.json"),
                   {"agentType": "fork", "isFork": True, "pluginSteered": True, "description": "learn: skillhub-log"})
        r = self.scan(with_subagents=True)
        self.assertFalse(any(c["tool_use_id"] == "fa1" for c in r["candidates"]))
        self.assertNotIn("skillhub-log", [s["skill"] for s in r["skills"]])
        skipped = [(f["source"], f["skipped"]) for f in r["files"] if f.get("skipped")]
        self.assertEqual(skipped, [("agent:f1 (learn: skillhub-log)", "plugin agent")])

    def write_forked_skill(self, session_folder, with_skill_file=True):
        """A /code-review fork: no toolUseId in its meta, the skill named in agent-<id>.forked-skill.json."""
        project = os.path.join(self.tmp.name, "projects", "C--work")
        write_jsonl(os.path.join(project, SESSION, "subagents", "agent-k1.jsonl"), [
            user_text("/code-review xhigh", "2026-10-14T10:04:00Z"),
            tool_use("ka1", "Bash", {"command": "git diff main"}, "2026-10-14T10:04:01Z"),
            tool_result("ka1", "Exit code 128", "2026-10-14T10:04:02Z", is_error=True)])
        sub = os.path.join(project, session_folder, "subagents")
        write_json(os.path.join(sub, "agent-k1.meta.json"),
                   {"agentType": "general-purpose", "description": "/code-review xhigh", "name": "code-review"})
        if with_skill_file:
            write_json(os.path.join(sub, "agent-k1.forked-skill.json"), {"skillName": "code-review"})

    def test_a_forked_skill_agent_runs_that_skill(self):
        self.write_forked_skill(SESSION)
        r = self.scan(with_subagents=True, skill_names=None)
        self.assertEqual(self.candidate(r, "ka1")["skill"], "code-review")
        run = next(s for s in r["skills"] if s["skill"] == "code-review")
        self.assertEqual(run["sources"], ["agent:k1 (/code-review xhigh)"])

    def test_a_forked_skill_agent_still_running_at_a_clear_keeps_its_skill(self):
        self.write_forked_skill("99999999-0000-0000-0000-000000000000")
        self.assertEqual(self.candidate(self.scan(with_subagents=True, skill_names=None), "ka1")["skill"], "code-review")

    def test_a_mod_agent_still_running_at_a_clear_is_skipped(self):
        # After a /clear the fork goes on writing under the new session; its meta stays with the old one.
        project = os.path.join(self.tmp.name, "projects", "C--work")
        write_jsonl(os.path.join(project, SESSION, "subagents", "agent-f2.jsonl"), [
            tool_use("fb1", "Skill", {"skill": "skillhub-log"}, "2026-10-14T10:03:01Z"),
            tool_result("fb1", "Exit code 1", "2026-10-14T10:03:02Z", is_error=True)])
        write_json(os.path.join(project, "99999999-0000-0000-0000-000000000000", "subagents", "agent-f2.meta.json"),
                   {"agentType": "fork", "isFork": True, "pluginSteered": True, "description": "learn: skillhub-log"})
        r = self.scan(with_subagents=True)
        self.assertFalse(any(c["tool_use_id"] == "fb1" for c in r["candidates"]))
        self.assertNotIn("skillhub-log", [s["skill"] for s in r["skills"]])


class SummaryTests(Fixture):
    def skills(self, **kw):
        return {s["skill"]: s for s in self.scan(**kw)["skills"]}

    def test_each_skill_that_ran_is_listed_with_its_file(self):
        s = self.skills()
        self.assertEqual(list(s), ["release-notes", "invoice-export"])
        self.assertEqual(s["release-notes"]["file"], os.path.join(RN_DIR, "SKILL.md"))
        self.assertEqual(s["invoice-export"]["file"], os.path.join(INV_DIR, "SKILL.md"))
        self.assertEqual(s["release-notes"]["first_ts"], "2026-10-14T10:00:00Z")
        self.assertEqual((s["release-notes"]["tool_calls"], s["release-notes"]["errors"]), (4, 1))
        self.assertEqual((s["invoice-export"]["tool_calls"], s["invoice-export"]["errors"]), (4, 1))

    def test_a_workflow_run_is_listed_with_its_script(self):
        s = self.skills(with_subagents=True)
        self.assertEqual(s["weekly-status-report"]["file"], WF_PATH)
        self.assertEqual(s["weekly-status-report"]["sources"], ["workflow:wf_abc-123/w1 (fetch:leads)"])

    def test_a_skill_loaded_twice_is_one_run(self):
        entries = [tool_use("t0", "Skill", {"skill": "invoice-export"}, "2026-10-14T09:00:00Z"),
                   tool_result("t0", "ok", "2026-10-14T09:00:01Z"),
                   tool_use("t1", "Skill", {"skill": "invoice-export"}, "2026-10-14T11:00:00Z"),
                   tool_result("t1", "ok", "2026-10-14T11:00:01Z")]
        loads = {}
        events = trouble.walk(entries, "main", None, None, 300, loads=loads)
        runs = trouble.summarize(events, [], loads)
        self.assertEqual([(r["skill"], r["first_ts"], r["last_ts"], r["tool_calls"]) for r in runs],
                         [("invoice-export", "2026-10-14T09:00:00Z", "2026-10-14T11:00:00Z", 2)])

    def test_a_skill_loaded_with_no_tool_calls_still_counts(self):
        entries = [user_text("<command-name>/dataviz</command-name>", "2026-10-14T09:00:00Z"),
                   skill_body("C:/Users/X/.claude/skills/dataviz", "2026-10-14T09:00:00Z"),
                   say("Here is the chart plan.", "2026-10-14T09:00:05Z")]
        loads = {}
        events = trouble.walk(entries, "main", None, {"dataviz"}, 300, loads=loads)
        runs = trouble.summarize(events, [], loads)
        self.assertEqual([(r["skill"], r["file"], r["tool_calls"]) for r in runs],
                         [("dataviz", os.path.join("C:/Users/X/.claude/skills/dataviz", "SKILL.md"), 0)])

    def test_two_skills_loaded_together_each_get_their_own_file(self):
        entries = [tool_use("t0", "Skill", {"skill": "superpowers:executing-plans"}, "2026-10-14T09:00:00Z"),
                   tool_use("t1", "Skill", {"skill": "superpowers:test-driven-development"}, "2026-10-14T09:00:00Z"),
                   tool_result("t0", "Launching skill: superpowers:executing-plans", "2026-10-14T09:00:01Z"),
                   skill_body("C:/p/skills/executing-plans", "2026-10-14T09:00:01Z"),
                   tool_result("t1", "Launching skill: superpowers:test-driven-development", "2026-10-14T09:00:01Z"),
                   skill_body("C:/p/skills/test-driven-development", "2026-10-14T09:00:01Z")]
        loads = {}
        trouble.walk(entries, "main", None, None, 300, loads=loads)
        self.assertEqual({name: load["file"] for name, load in loads.items()}, {
            "superpowers:executing-plans": os.path.join("C:/p/skills/executing-plans", "SKILL.md"),
            "superpowers:test-driven-development": os.path.join("C:/p/skills/test-driven-development", "SKILL.md")})

    def test_a_built_in_command_has_no_file(self):
        entries = [user_text("<command-name>/init</command-name>", "t"), tool_use("t1", "Bash", {}, "t")]
        loads = {}
        events = trouble.walk(entries, "main", None, {"init"}, 300, loads=loads)
        self.assertEqual([(r["skill"], r["file"]) for r in trouble.summarize(events, [], loads)], [("init", None)])


class CliTests(Fixture):
    def run_cli(self, *args):
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "parse_transcript.py"), *args],
                           capture_output=True, env=env)
        return r.returncode, r.stdout.decode("utf-8"), r.stderr.decode("utf-8", "replace")

    def test_default_output_is_unchanged(self):
        code, out, err = self.run_cli(self.main, "--json")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(set(data), {"transcript", "stats", "events"})
        self.assertEqual(set(data["stats"]), {"lines", "assistant", "user", "tool_use", "tool_result", "errors", "text_blocks"})
        self.assertEqual(set(data["events"][0]), {"i", "kind", "tool", "input", "result", "error"})

    def test_trouble_by_session_id(self):
        code, out, err = self.run_cli("--session", SESSION, "--with-subagents", "--trouble",
                                      "--skills-file", self.skills_file, "--json")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertNotIn("events", data)
        self.assertTrue({"tu1", "tu2", "tu6", "tu7", "tu9", "sa1", "wa1"} <= {c["tool_use_id"] for c in data["candidates"]})
        self.assertEqual([s["skill"] for s in data["skills"]],
                         ["release-notes", "weekly-status-report", "invoice-export"])

    def test_trouble_human_output(self):
        code, out, err = self.run_cli("--session", SESSION, "--trouble", "--skills-file", self.skills_file)
        self.assertEqual(code, 0, err)
        self.assertIn("run: release-notes | first 2026-10-14T10:00:00Z | tools 4 | errors 1 | file ", out)
        self.assertIn("skill=release-notes | Bash [error]", out)
        self.assertIn("fetched 120 rows → done", out)

    def test_latest_reads_the_config_dir(self):
        # --latest looks under CLAUDE_CONFIG_DIR (the fixture's), not under the home folder (an empty one here).
        home = os.path.join(self.tmp.name, "home")
        os.makedirs(home)
        with mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}):
            code, out, err = self.run_cli("--latest", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(os.path.normcase(json.loads(out)["transcript"]), os.path.normcase(self.main))

    def test_an_unknown_session_exits_2(self):
        self.assertEqual(self.run_cli("--session", "no-such-session", "--trouble")[0], 2)

    def test_self_check_with_trouble(self):
        empty = os.path.join(self.tmp.name, "projects", "C--work", "22222222-0000-0000-0000-000000000000.jsonl")
        write_jsonl(empty, [user_text("hello", "2026-10-14T09:00:00Z")])
        code, _, err = self.run_cli(empty, "--trouble", "--self-check")
        self.assertEqual(code, 3)
        self.assertIn("SELF-CHECK FAILED", err)


if __name__ == "__main__":
    unittest.main()
