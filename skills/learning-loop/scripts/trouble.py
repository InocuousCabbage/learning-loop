#!/usr/bin/env python3
"""Agent-trouble scan over a whole Claude Code session.

Reads the main transcript plus every subagent and Dynamic Workflow agent transcript, tags
each event with the skill that was active, and raises trouble candidates. Behind
parse_transcript.py's --session / --with-subagents / --skills-file / --trouble flags,
which skillhub-log runs to find trouble an agent hit while running a skill.

Layout read (Claude Code 2.1):
  <config>/projects/<project>/<session>.jsonl                        main transcript
  <config>/projects/<project>/<session>/subagents/agent-<id>.jsonl    Agent-tool subagents
      agent-<id>.meta.json   {"toolUseId": the parent's tool_use id, "description": ...}
      agent-<id>.forked-skill.json   {"skillName": ...} when the agent is a fork-context skill
  <config>/projects/<project>/<session>/subagents/workflows/wf_<run>/agent-<id>.jsonl
  <config>/projects/<project>/<session>/workflows/wf_<run>.json      {"script": "...name: '<x>'..."}

Signals (a candidate carries one):
  error      the tool_result has is_error
  denied     the person refused the tool call
  retry      the same tool again within the next RETRY_WINDOW calls after an error
  text       a non-error result with a failure marker (Traceback, ERROR:, HTTP 4xx/5xx,
             Exception, not found, denied, a timeout); never for tools that return file content
  deviation  assistant text saying it departs from instructions ("the skill says", ...)
The scan over-collects on purpose: the model judges each candidate against skillhub-log's bar.

It also lists one `skills` entry per skill that ran (its file, first and last time, agents, tool
calls, errors): the runs skillhub-log scores. Subagents a mod spawned (.meta.json
"pluginSteered": true, such as context-meter's learning fork) are skipped, so the sweep never
reads itself.

Stdlib only.
"""
import glob
import json
import os
import re

BUILTIN_COMMANDS = {"clear", "exit", "config", "compact", "resume", "model", "help"}
CONTENT_TOOLS = {"Read", "Grep", "Glob", "NotebookRead", "Skill", "ToolSearch", "WebFetch"}
COMMAND_RE = re.compile(r"<command-name>/?([^<\s]+)</command-name>")
BASE_DIR_RE = re.compile(r"Base directory for this skill:\s*([^\r\n]+)")
WORKFLOW_NAME_RE = re.compile(r"""\bname:\s*['"]([^'"]+)['"]""")
DENIED_RE = re.compile(r"(?i)user doesn't want to proceed|tool use was rejected|permission to use \S+ (?:has been|was) denied")
FAILURE_RE = re.compile(r"(?i)Traceback \(most recent call last\)|\bERROR:|\bHTTP[ /]?[45]\d\d\b|\bException\b"
                        r"|\bnot found\b|\bdenied\b|did not complete within its \d+s timeout")
DEVIATION_RE = re.compile(r"(?i)\bthe skill says\b|\bthe skill'?s (?:instructions?|steps?)\b|\bdoesn't exist\b"
                          r"|\bdoes not exist\b|\bno longer\b|\bworkaround\b|\binstead of\b|\boutdated\b"
                          r"|\bnot documented\b")
RETRY_WINDOW = 3
NOTE_CAP = 300


def config_dir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def find_session(session_id):
    """The main transcript for a session id, or None."""
    hits = glob.glob(os.path.join(config_dir(), "projects", "*", f"{session_id}.jsonl"))
    return max(hits, key=os.path.getmtime) if hits else None


def load_skill_names(path):
    """Skill names from `tracker.py skills` output (its first tab-separated column); None without a file."""
    if not path:
        return None
    with open(path, encoding="utf-8") as fh:
        return {line.split("\t")[0].strip() for line in fh if line.strip()}


def _read(path):
    """Every entry that parses; a half-written last line (a session still being written) is skipped."""
    entries = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue
    return entries


def _blocks(entry):
    content = (entry.get("message") or {}).get("content", [])
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _flat(value):
    """A tool input or result as one whitespace-collapsed string, uncut; non-text blocks are left out."""
    if isinstance(value, list):
        value = " ".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in value)
    elif isinstance(value, dict):
        value = json.dumps(value, ensure_ascii=False)
    return " ".join(str(value).split())


def _cap(text, cap):
    return text if len(text) <= cap else text[: cap - 1] + "…"


def _base_owner(folder, loads, active):
    """The skill a "Base directory" line belongs to: the loaded skill named after the folder (two
    skills loaded together both come before their lines), else the active skill."""
    leaf = os.path.basename(folder.replace("\\", "/").rstrip("/"))
    return next((name for name in loads if name.split(":")[-1] == leaf), active)


def walk(entries, source, start_skill, skill_names, cap, first_i=0, loads=None):
    """One transcript's ordered events: tool calls (with result, error, denied) and assistant text.

    `skill` is the active skill: a Skill tool call sets it, a /command sets it when the name is in
    skill_names (or, without skill_names, is not a built-in), and /clear resets it. `note` on a
    tool event is the start of the next assistant text after its result. `_full` (internal) is
    the uncut result or text the signals read; `_raw` (internal) is a tool call's input as given.
    When `loads` is a dict it collects every skill loaded here as {skill: {"file", "first_ts"}};
    the file comes from the "Base directory for this skill:" line Claude Code adds after a load
    (the first one seen for a skill wins).
    """
    events, by_tuid, awaiting_note = [], {}, []
    skill = start_skill

    def loaded(name, ts):
        if loads is not None:
            loads.setdefault(name, {"file": None, "first_ts": ts})

    for entry in entries:
        etype, ts = entry.get("type"), entry.get("timestamp")
        for block in _blocks(entry):
            btype = block.get("type")
            if etype == "user" and btype == "text":
                text = block.get("text", "")
                for name in COMMAND_RE.findall(text):
                    if name == "clear":
                        skill = None
                    elif (name in skill_names) if skill_names is not None else (name not in BUILTIN_COMMANDS):
                        skill = name
                        loaded(name, ts)
                base = BASE_DIR_RE.search(text)
                if base and loads is not None:
                    folder = base.group(1).strip()
                    owner = _base_owner(folder, loads, skill)
                    if owner is not None:
                        loaded(owner, ts)
                        if loads[owner]["file"] is None:
                            loads[owner]["file"] = os.path.join(folder, "SKILL.md")
            elif etype == "assistant" and btype == "tool_use":
                inp = block.get("input") or {}
                if block.get("name") == "Skill" and isinstance(inp, dict) and inp.get("skill"):
                    skill = inp["skill"]
                    loaded(skill, ts)
                ev = {"i": first_i + len(events), "source": source, "ts": ts, "skill": skill, "kind": "tool",
                      "tool": block.get("name", "?"), "input": _cap(_flat(inp), cap), "result": None,
                      "error": False, "denied": False, "tool_use_id": block.get("id"), "note": None, "_full": "",
                      "_raw": inp}
                events.append(ev)
                if ev["tool_use_id"]:
                    by_tuid[ev["tool_use_id"]] = ev
            elif etype == "user" and btype == "tool_result":
                ev = by_tuid.get(block.get("tool_use_id"))
                if ev is None:
                    continue
                full = _flat(block.get("content", ""))
                error = bool(block.get("is_error"))
                # A real refusal is always an error result; file content quoting one is not.
                ev.update(result=_cap(full, cap), error=error,
                          denied=error and bool(DENIED_RE.search(full)), _full=full)
                awaiting_note.append(ev)
            elif etype == "assistant" and btype == "text":
                text = " ".join(block.get("text", "").split())
                if not text:
                    continue
                for ev in awaiting_note:
                    ev["note"] = _cap(text, NOTE_CAP)
                awaiting_note = []
                events.append({"i": first_i + len(events), "source": source, "ts": ts, "skill": skill,
                               "kind": "text", "tool": None, "input": None, "result": None, "error": False,
                               "denied": False, "tool_use_id": None, "note": _cap(text, NOTE_CAP), "_full": text})
    return events


def signals(events):
    """One transcript's trouble candidates: each event with a signal, plus `signal` and `retry_of`."""
    found, recent = [], []  # recent: the last RETRY_WINDOW tool events, oldest first
    for ev in events:
        if ev["kind"] == "text":
            if DEVIATION_RE.search(ev["_full"]):
                found.append(dict(ev, signal="deviation", retry_of=None))
            continue
        retry_of = next((p["i"] for p in reversed(recent)
                         if p["tool"] == ev["tool"] and p["error"] and not p["denied"]), None)
        if ev["denied"]:
            signal = "denied"
        elif ev["error"]:
            signal = "error"
        elif ev["result"] is not None and ev["tool"] not in CONTENT_TOOLS and FAILURE_RE.search(ev["_full"]):
            signal = "text"
        elif retry_of is not None:
            signal = "retry"
        else:
            signal = None
        if signal:
            found.append(dict(ev, signal=signal, retry_of=retry_of))
        recent = (recent + [ev])[-RETRY_WINDOW:]
    return found


def _sidecar(path, session_dir, suffix):
    """An agent's agent-<id><suffix> JSON file, or {}. An agent still running at a /clear goes on
    writing its transcript under the new session while its side files stay with the session that
    started it, so a sibling session's file for the same agent id counts too."""
    name = os.path.basename(path)[: -len(".jsonl")] + suffix
    sibling = os.path.join(os.path.dirname(session_dir), "*", "subagents", name)
    for meta_path in [os.path.join(os.path.dirname(path), name)] + sorted(glob.glob(sibling)):
        try:
            with open(meta_path, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            continue
    return {}


def _workflow_name(session_dir, run_id):
    try:
        with open(os.path.join(session_dir, "workflows", f"{run_id}.json"), encoding="utf-8") as fh:
            match = WORKFLOW_NAME_RE.search(json.load(fh).get("script", ""))
        return match.group(1) if match else None
    except (OSError, ValueError, AttributeError):
        return None


def _first_ts(entries):
    return next((e.get("timestamp") for e in entries if e.get("timestamp")), "")


def _tool_index(events):
    return {e["tool_use_id"]: e for e in events if e["kind"] == "tool" and e["tool_use_id"]}


def summarize(events, candidates, loads):
    """One entry per skill that ran (loaded, or active for any event), ordered by first_ts."""
    runs = {}

    def entry(name):
        return runs.setdefault(name, {"skill": name, "file": None, "first_ts": None, "last_ts": None,
                                      "sources": [], "tool_calls": 0, "errors": 0, "candidates": 0})

    def seen(run, ts):
        if ts and (run["first_ts"] is None or ts < run["first_ts"]):
            run["first_ts"] = ts
        if ts and (run["last_ts"] is None or ts > run["last_ts"]):
            run["last_ts"] = ts

    for name, load in loads.items():
        run = entry(name)
        run["file"] = load["file"]
        seen(run, load["first_ts"])
    for ev in events:
        if ev["skill"] is None:
            continue
        run = entry(ev["skill"])
        seen(run, ev["ts"])
        if ev["source"] not in run["sources"]:
            run["sources"].append(ev["source"])
        if ev["kind"] == "tool":
            run["tool_calls"] += 1
            run["errors"] += 1 if ev["error"] else 0
    for c in candidates:
        if c["skill"] in runs:
            runs[c["skill"]]["candidates"] += 1
    return sorted(runs.values(), key=lambda r: (r["first_ts"] or "", r["skill"]))


def _workflow_file(name, parent):
    """The workflow's script: the Workflow call's scriptPath, else a saved workflow by that name."""
    raw = parent.get("_raw") if parent else None
    if isinstance(raw, dict) and raw.get("scriptPath"):
        return raw["scriptPath"]
    saved = os.path.join(config_dir(), "workflows", f"{name}.js")
    return saved if os.path.exists(saved) else None


def scan(main_path, with_subagents=False, skill_names=None, cap=300):
    """Every event, every trouble candidate and every skill run of a session; see the module docstring."""
    session_dir = main_path[: -len(".jsonl")]
    main_entries = _read(main_path)
    loads = {}
    events = walk(main_entries, "main", None, skill_names, cap, loads=loads)
    files = [{"source": "main", "path": main_path, "start_skill": None, "lines": len(main_entries),
              "tool_use": sum(1 for e in events if e["kind"] == "tool")}]
    candidates = signals(events)
    if with_subagents:
        subs = [(p, None) for p in glob.glob(os.path.join(session_dir, "subagents", "agent-*.jsonl"))]
        subs += [(p, os.path.basename(os.path.dirname(p)))
                 for p in glob.glob(os.path.join(session_dir, "subagents", "workflows", "wf_*", "agent-*.jsonl"))]
        loaded = []
        for path, run_id in subs:
            entries = _read(path)
            loaded.append((_first_ts(entries), path, run_id, entries))
        loaded.sort(key=lambda t: (t[0], t[1]))  # a parent agent before the agents it started
        tools = _tool_index(events)
        for first_ts, path, run_id, entries in loaded:
            agent_id = os.path.basename(path)[len("agent-"): -len(".jsonl")]
            meta = _sidecar(path, session_dir, ".meta.json")
            desc = f" ({meta['description']})" if meta.get("description") else ""
            source = f"agent:{agent_id}{desc}" if run_id is None else f"workflow:{run_id}/{agent_id}{desc}"
            if meta.get("pluginSteered"):
                # A mod's own background agent (context-meter's learning fork, a dream agent):
                # not skill work, and reading it would have the sweep read itself.
                files.append({"source": source, "path": path, "start_skill": None, "lines": len(entries),
                              "tool_use": 0, "skipped": "plugin agent"})
                continue
            if run_id is None:
                # A fork-context skill (/code-review) runs in its own agent, named in a side file;
                # its meta has no toolUseId, so the parent rule alone would leave it skill-less.
                forked = _sidecar(path, session_dir, ".forked-skill.json").get("skillName")
                if forked and (skill_names is None or forked in skill_names):
                    start = forked
                    loads.setdefault(forked, {"file": None, "first_ts": first_ts})
                else:
                    parent = tools.get(meta.get("toolUseId"))
                    start = parent["skill"] if parent else None
            else:
                name = _workflow_name(session_dir, run_id)
                parent = next((e for e in tools.values() if e["tool"] == "Workflow" and run_id in e["_full"]), None)
                if name and (skill_names is None or name in skill_names):
                    start = name
                    load = loads.setdefault(name, {"file": None, "first_ts": first_ts})
                    if load["file"] is None:
                        load["file"] = _workflow_file(name, parent)
                else:
                    start = parent["skill"] if parent else None
            sub_events = walk(entries, source, start, skill_names, cap, first_i=len(events), loads=loads)
            events += sub_events
            tools.update(_tool_index(sub_events))
            files.append({"source": source, "path": path, "start_skill": start, "lines": len(entries),
                          "tool_use": sum(1 for e in sub_events if e["kind"] == "tool")})
            candidates += signals(sub_events)

    def public(evs):
        return [{k: v for k, v in e.items() if k not in ("_full", "_raw")} for e in evs]

    return {"transcript": main_path, "files": files,
            "stats": {"files": len(files), "tool_use": sum(f["tool_use"] for f in files),
                      "errors": sum(1 for e in events if e["error"]), "candidates": len(candidates)},
            "skills": summarize(events, candidates, loads),
            "events": public(events), "candidates": public(candidates)}
