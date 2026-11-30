# Dream

Memory consolidation for Claude Code, one project at a time. It ships in the `learning-loop` plugin.

Claude Code keeps a memory folder for each project and loads its index at the start of every session there. Over many sessions that memory collects duplicates, stale facts, relative dates and contradictions, and it misses things the person said but nobody saved.

The dream reads a project's recent transcripts for what the person said: corrections, preferences, decisions and recurring patterns. It merges them into that project's memory, one fact per file, with `MEMORY.md` as the index. It removes duplicates, makes every date absolute and resolves contradictions. Lessons that apply in every project go to the shared lessons file, `~/.claude/lessons.md`, instead. A lessons run tidies that file.

## How it runs

- **By hand.** `/learning-loop:dream` dreams the current project. `/learning-loop:dream <project folder> [<member folder> ...]` dreams a named one. `/learning-loop:dream <path to lessons.md>` tidies the shared lessons file.
- **By context-meter**, if you use it. context-meter is an optional mod: https://github.com/InocuousCabbage/claude-mods. Every N handoffs (default 5) it starts one background agent per project with something new, and one lessons agent when the shared lessons file changed.

There is no setup, Stop hook or flag file.

## What it reads and writes

- It reads the project's transcripts under `~/.claude/projects/`, the project's memory, the shared lessons file, and the lessons rules (`skills/skillhub-log/lessons-rules.md` in this plugin).
- It writes only the project's `memory/` folder, a backup of that folder on its first dream (`memory-backup-YYYYMMDD/`), a temporary extract file, and the shared lessons file and its stamp (`~/.claude/lessons.last-dream`).
- A project with no memory yet is left alone. The dream never starts one.

`SKILL.md` has the full steps.

## Files

| File | What it is |
|---|---|
| `SKILL.md` | the skill |
| `human_lines.py` | pulls the person's own words out of a project's transcripts since a given time, into one file the skill reads; Python standard library only |
| `README.md` | this file |
| `NOTICE` | where the original came from, and its licence line |

The tests for `human_lines.py` are in `tests/test_human_lines.py` at the root of the repository.

## Where it came from

Adapted on 2026-10-12 from Dream, https://github.com/grandamenium/dream-skill (MIT; see `NOTICE`). What changed:

- There is no onboarding and no detection of other memory systems. It writes Claude Code's native memory format.
- A handoff count in context-meter, or a run by hand, replaces the original's 24-hour Stop hook. The original's `install.sh`, `should-dream.sh`, `dream-hook.sh` and `test-dream.sh` are not included.
- It dreams one project per run, using the real transcript paths and line format.
- `human_lines.py` reads the transcripts, so the skill never reads a whole transcript itself.
- Lessons that apply in every project go to the shared lessons file, which `skillhub-log` in this plugin also writes.
