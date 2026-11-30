#!/usr/bin/env python3
"""Sync the Skill Tracker's skills table with every skill this machine's Claude Code can use.

The tracker only files issues against skills that already have a row, so a skill
without a row is a skill whose corrections get dropped. Run this after installing
or removing skills, plugins, or saved workflows.

Discovers, with the name Claude Code invokes each one by (<config> = CLAUDE_CONFIG_DIR or ~/.claude):
  user           <config>/skills/<dir>/SKILL.md              -> <dir>
  workflow       <config>/workflows/<file>.js (meta.name)     -> <name>   (skipped if a skill has the name)
  org            <config>/skills/synced/*/<dir>/SKILL.md      -> anthropic-skills:<dir>
  plugin:<p>     <plugin installPath>/skills/<dir>/SKILL.md   -> <p>:<dir>   (from <config>/plugins/installed_plugins.json)
                 <plugin installPath>/commands/<file>.md      -> <p>:<file>
  built-in       BUILT_INS below (they ship inside Claude Code, not on disk)
A folder or file that is not there is skipped: a fresh machine finds only the built-ins.

Upserts: a new skill gets a row (stage 'live', open_issues 0); an existing row
gets its what_it_does and source refreshed. Never deletes a row and never touches
open_issues or stage - rows for skills no longer found are only reported.

  sync_skills.py [--dry-run]
"""
import argparse
import datetime
import json
import re
import sys
from pathlib import Path

import tracker_config

ORG_PREFIX = "anthropic-skills"

# Claude Code's bundled skills: not on disk, so listed by hand. Update when Claude Code adds one.
BUILT_INS = {
    "artifact-capabilities": "Runtime capabilities a published Artifact page can be granted: live data, shared state, viewer identity, stored files, asking Claude.",
    "artifact-design": "Design guidance and fundamentals for Artifacts; load before writing any artifact.",
    "artifact-diagramming": "Diagramming know-how for Artifacts: when a picture earns its place, and inline-SVG mechanics that stay legible in both themes.",
    "claude-api": "Reference for the Claude API / Anthropic SDK: model ids, pricing, params, streaming, tool use, MCP, agents, caching.",
    "claude-in-chrome": "Automate the Chrome browser: click elements, fill forms, take screenshots, read console logs, navigate.",
    "code-review": "Review the current diff, or a PR / branch / path target, for correctness bugs at a chosen effort level.",
    "dataviz": "Design guidance for any chart, graph, plot, dashboard, stat tile or data visualization, in any output medium.",
    "fewer-permission-prompts": "Scan transcripts for common read-only tool calls and add a prioritized allowlist to project settings.",
    "init": "Initialize a new CLAUDE.md file with codebase documentation.",
    "keybindings-help": "Customize Claude Code keyboard shortcuts and chord bindings in ~/.claude/keybindings.json.",
    "loop": "Run a prompt or slash command on a recurring interval, or self-paced.",
    "plugin-authoring": "Make a Claude Code mod (pane, band, status line, toast or hook) as a hot-reloading plugin of function hooks.",
    "run": "Launch and drive the project's app to see a change working in the real app.",
    "schedule": "Create, update, list or run scheduled cloud agents (routines) on a cron schedule.",
    "security-review": "Security review of the pending changes on the current branch.",
    "simplify": "Review changed code for reuse, simplification, efficiency and altitude cleanups, then apply the fixes.",
    "update-config": "Configure the Claude Code harness via settings.json: hooks, permissions, env vars.",
    "workflow-authoring": "Reference for writing a Dynamic Workflow script: script API, resume, quality patterns, worked examples.",
}


def frontmatter(path):
    """(name, description) from a SKILL.md / command .md; description falls back to the first prose line."""
    text = path.read_text(encoding="utf-8", errors="replace")
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    fm = m.group(1) if m else ""
    name = re.search(r"(?m)^name:\s*(.+)$", fm)
    desc = re.search(r"(?ms)^description:\s*(.+?)(?=^[\w-]+:|\Z)", fm)
    d = re.sub(r"\s+", " ", desc.group(1)).strip().strip("'\"") if desc else ""
    if not d:
        body = text[m.end():] if m else text
        d = next((ln.strip() for ln in body.splitlines()
                  if ln.strip() and not ln.lstrip().startswith(("#", "```", "-", "*", "|"))), "")
    return (name.group(1).strip().strip("'\"") if name else None), d


def discover(claude_dir: Path) -> dict:
    """{name: (what_it_does, source)} for every skill under the config folder claude_dir."""
    found = {}

    def add(name, what, source):
        found.setdefault(name, (what, source))

    skills = claude_dir / "skills"
    for d in sorted(skills.iterdir()) if skills.is_dir() else []:
        if d.is_dir() and not d.name.startswith(".") and d.name != "synced" and (d / "SKILL.md").exists():
            add(d.name, frontmatter(d / "SKILL.md")[1], "user")

    for f in sorted((claude_dir / "workflows").glob("*.js")):  # glob finds nothing in a missing folder
        text = f.read_text(encoding="utf-8", errors="replace")
        n = re.search(r"\bname:\s*['\"]([^'\"]+)['\"]", text)
        ds = re.search(r"\bdescription:\s*['\"]([^'\"]+)['\"]", text)
        if n:
            add(n.group(1), ds.group(1) if ds else "", "workflow")

    for f in sorted((claude_dir / "skills" / "synced").glob("*/*/SKILL.md")):
        add(f"{ORG_PREFIX}:{f.parent.name}", frontmatter(f)[1], "org")

    plugins_file = claude_dir / "plugins" / "installed_plugins.json"
    installed = json.loads(plugins_file.read_text(encoding="utf-8")) if plugins_file.is_file() else {}
    for key, entries in sorted(installed.get("plugins", {}).items()):
        plugin = key.split("@", 1)[0]
        for e in entries if isinstance(entries, list) else [entries]:
            if not e.get("installPath"):
                continue  # Path("") would search the current folder
            root = Path(e["installPath"])
            for f in sorted(root.glob("skills/*/SKILL.md")):
                add(f"{plugin}:{f.parent.name}", frontmatter(f)[1], f"plugin:{plugin}")
            for f in sorted(root.glob("commands/*.md")):
                if not f.stem.startswith("_"):
                    add(f"{plugin}:{f.stem}", frontmatter(f)[1], f"plugin:{plugin}")

    for name, what in BUILT_INS.items():
        add(name, what, "built-in")
    return found


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Upsert every skill on this machine into skilltracker.skills.")
    ap.add_argument("--dry-run", action="store_true", help="show what would change; write nothing")
    a = ap.parse_args()

    found = discover(Path(tracker_config.config_dir()))
    by_source = {}
    for _, (_, src) in found.items():
        key = "plugin" if src.startswith("plugin:") else src
        by_source[key] = by_source.get(key, 0) + 1
    print(f"discovered {len(found)} skills: " + ", ".join(f"{k} {v}" for k, v in sorted(by_source.items())))

    st = tracker_config.store()
    existing = st.skill_names()
    new = sorted(set(found) - existing)
    gone = sorted(existing - set(found))
    print(f"new: {len(new)}   already tracked: {len(set(found) & existing)}   tracked but not found here: {len(gone)}")
    for n in gone:
        print(f"  not found on this machine (row kept): {n}")
    if a.dry_run:
        for n in new:
            print(f"  would add: {n}  [{found[n][1]}]")
        return

    today = datetime.date.today().isoformat()
    for name, (what, source) in sorted(found.items()):
        st.upsert_skill(name, what, source, today)
    print(f"added {len(new)}, refreshed {len(found) - len(new)}")


if __name__ == "__main__":
    main()
