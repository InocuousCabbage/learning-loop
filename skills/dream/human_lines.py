#!/usr/bin/env python3
"""dream: the person's own words from one project's transcripts, since a time, written to a file.

Usage:
    python human_lines.py --since <unix-seconds> [--out <file>] <folder> [<folder> ...]

Each <folder> is a project folder under ~/.claude/projects: the root first, then its members
(the folders of sessions started in the root's subfolders, whose memory is the root's). Only the
top-level *.jsonl transcripts are read; subagents' transcripts lie deeper and are not the
person's words.

The extract goes to --out, or to a new temp file. For each transcript changed after --since,
oldest first, it holds each thing the person said or answered after --since, with its time and
the end of the agent's reply just before it. Every line is at most LINE_LIMIT characters, so
the Read tool reads it whole.

stdout is three lines, for the dream to act on:
    extract-started <unix-seconds>    the time to write to .last-dream when the dream is done
    extract-file <path>
    extract-size <n> lines, <n> chars

The person's own words are `user` lines whose `origin.kind` is `human` and that are not
`isMeta`, and their answers to AskUserQuestion dialogs (a tool result whose record holds
`answers`), each marked picked (an offered option) or typed (their own words: often a
correction). Other tool results, plugin prompts (context-meter's resume prompt), task
notifications, peer messages and skill bodies are left out. A line with no `origin` (an older
transcript) counts when its text does not open with a tag. A line that is not whole JSON (a
live session's half-written last line) is skipped.

Stdlib only.
"""
import argparse
import datetime
import glob
import json
import os
import sys
import tempfile
import time

LINE_LIMIT = 1500
BEFORE_LIMIT = 300


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def flat(text):
    return " ".join(text.split())


def cut(line):
    return line if len(line) <= LINE_LIMIT else line[: LINE_LIMIT - 1] + "…"


def seconds_of(stamp):
    try:
        return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def answer_items(entry):
    """The person's answers to an AskUserQuestion dialog, which reach the transcript as a tool result."""
    record = entry.get("toolUseResult")
    if not isinstance(record, dict) or not isinstance(record.get("answers"), dict):
        return []
    labels = {o.get("label") for q in record.get("questions") or [] if isinstance(q, dict) for o in q.get("options") or [] if isinstance(o, dict)}
    items = []
    for question, answer in record["answers"].items():
        how = "picked" if answer in labels else "typed"
        items.append(flat(f"(asked) {question} -> ({how}) {answer}"))
    for question, note in (record.get("annotations") or {}).items():
        if isinstance(note, dict) and note.get("notes"):
            items.append(flat(f"(note on) {question} -> {note['notes']}"))
    return items


def human_items(entry):
    """What the person said in this line, as flat strings; [] when the line is not theirs."""
    if entry.get("type") != "user" or entry.get("isMeta"):
        return []
    answers = answer_items(entry)
    if answers:
        return answers
    origin = entry.get("origin")
    kind = origin.get("kind") if isinstance(origin, dict) else None
    if kind not in ("human", None):
        return []
    text = text_of((entry.get("message") or {}).get("content")).strip()
    if text == "" or (kind is None and text.startswith("<")):
        return []
    return [flat(text)]


def extract(folders, since):
    paths = sorted(
        (path for folder in folders for path in glob.glob(os.path.join(folder, "*.jsonl")) if os.path.getmtime(path) > since),
        key=os.path.getmtime,
    )
    out = []
    for path in paths:
        last_reply = ""
        has_header = False
        with open(path, encoding="utf-8", errors="replace") as handle:
            for raw in handle:
                try:
                    entry = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                if entry.get("type") == "assistant":
                    reply = text_of((entry.get("message") or {}).get("content"))
                    if reply.strip():
                        last_reply = reply
                    continue
                items = human_items(entry)
                if not items:
                    continue
                stamp = entry.get("timestamp", "")
                at = seconds_of(stamp)
                if at is not None and at <= since:
                    continue
                if not has_header:
                    out.append(cut(f"=== {os.path.basename(os.path.dirname(path))}/{os.path.basename(path)}"))
                    has_header = True
                before = flat(last_reply)[-BEFORE_LIMIT:]
                if before:
                    out.append(cut(f"  [agent, before] ...{before}"))
                for i, item in enumerate(items):
                    out.append(cut((f"  [{stamp[:16]}] " if i == 0 else "    ") + item))
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description="The person's own words from project transcripts, written to a file.")
    parser.add_argument("--since", type=float, required=True, help="Unix seconds: read only what changed after this")
    parser.add_argument("--out", help="the file to write; a new temp file when left out")
    parser.add_argument("folders", nargs="+", help="the root's project folder, then its members'")
    args = parser.parse_args(argv)
    started = int(time.time())
    lines = extract(args.folders, args.since)
    out_path = args.out
    if not out_path:
        handle, out_path = tempfile.mkstemp(prefix="dream-extract-", suffix=".txt")
        os.close(handle)
    text = "".join(f"{line}\n" for line in lines)
    with open(out_path, "w", encoding="utf-8") as handle:
        handle.write(text)
    print(f"extract-started {started}")
    print(f"extract-file {out_path}")
    print(f"extract-size {len(lines)} lines, {len(text)} chars")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
