---
name: dream
description: "Memory consolidation for Claude Code, one project at a time. Reads a project's recent session transcripts for the person's corrections, preferences, decisions and recurring patterns, and merges them into that project's native memory (one fact per file, MEMORY.md as the index); lessons that apply in every project go to the shared lessons file (~/.claude/lessons.md) instead, which a lessons run keeps tidy. context-meter starts it every N handoffs, one background agent per project with something new, plus one lessons agent when the shared file changed; by hand: /learning-loop:dream [<project folder> [<member folder> ...]] or /learning-loop:dream <path to lessons.md>."
tags: [memory, maintenance, consolidation]
---

# Dream - Memory Consolidation for Claude Code

> Sleep consolidates memory. So does this: it turns what the person said in a project's recent sessions into lasting memory, without duplicates, stale dates or contradictions.

Adapted on 2026-10-12 from the original, https://github.com/grandamenium/dream-skill (see `README.md` beside this file):
- there is no onboarding;
- context-meter's handoff count replaces the 24-hour Stop-hook trigger;
- one project per run;
- the transcript paths and line format are the real ones;
- memory is written in Claude Code's native format.

---

## When it runs

- **By context-meter** (an optional mod, https://github.com/InocuousCabbage/claude-mods; without it, run this skill by hand), every N handoffs (`Dream every N handoffs` in `/config`, default 5), counted across every session on the machine. context-meter plans the dream and starts one background agent per project with something new, at most 8, each on Sonnet. Each agent runs this skill with that project's folders as args.
  - Nobody watches these runs: never wait for a confirmation.
  - Do what this file allows unattended, and put anything you would have asked in the report.
  - When the shared lessons file changed since its stamp, the same run also starts one lessons agent, which runs this skill with the file's path as its one arg ("The lessons run").
- **By hand**: `/learning-loop:dream` dreams the current project, `/learning-loop:dream <project folder> [<member folder> ...]` dreams a named one, and `/learning-loop:dream <path to lessons.md>` tidies the shared lessons file. An arg that is a file, not a folder, means the lessons run.
  - There is no `all`. A dream over every project comes from context-meter, one agent per project, because one context cannot hold every project's extract.
- There is no setup, Stop hook or flag file.

## Where things are

`CLAUDE_DIR` is `$CLAUDE_CONFIG_DIR` when it is set, else `~/.claude`. Each project has a folder under `CLAUDE_DIR/projects/`, named for its path with every character other than a letter or digit turned into `-`. For example, `C:\Users\Sam\Documents\my-app` is `C--Users-Sam-Documents-my-app`.

| What | Where |
|---|---|
| A root folder | A project folder with a `memory/` folder, even an empty one. Claude Code makes one for every project root. |
| A member folder | A folder with no `memory/`. It holds the transcripts of sessions started in a root's subfolder, whose memory is the root's. It belongs to the root with the longest name that its own name extends with `-`, so `…-my-repo-apps-web` belongs to `…-my-repo`. The home folder's own project (the folder named for the person's home directory) takes no members: a folder whose longest root is home belongs to no project. |
| Transcripts | `<folder>/<session-id>.jsonl` at the top of a root or member folder, one per session, often several MB. Subagents' transcripts, deeper under `<session-id>/subagents/`, are not the person's words. |
| Memory | `<root>/memory/`: `MEMORY.md` (the index) and one `.md` file per memory. |
| The last dream | `<root>/memory/.last-dream`: Unix seconds, the time the last finished dream's extract started. |
| The shared lessons file | `CLAUDE_DIR/lessons.md`: lessons that apply in every project, loaded by every session through `@~/.claude/lessons.md` in `~/.claude/CLAUDE.md`. `skillhub-log` adds lessons at each handoff; project runs add to it; only the lessons run merges or rewrites it. |
| Its stamp | `CLAUDE_DIR/lessons.last-dream`: Unix seconds, the file's change time as the last lessons run left it. context-meter starts a lessons agent when the file changed after it. |
| The lessons rules | `${CLAUDE_PLUGIN_ROOT}/skills/skillhub-log/lessons-rules.md`: where a lesson goes, the bar, the file's format, editing, repeats, the 225-line limit. Read it before touching the shared file. |

## The transcript format

One JSON object per line. The extractor (step 4) does the reading. Read a transcript yourself only when the extract leaves unclear what was corrected, and then only around that moment. What matters:
- **The person's own words** are `"type":"user"` lines whose `origin.kind` is `"human"` and that are not `"isMeta": true`. Their text is in `message.content`.
- **The person's answers to questions** asked with AskUserQuestion arrive as a tool result whose `toolUseResult.answers` maps each question to its answer. An answer that is not one of the offered labels was typed, and is often a correction.
- **Not the person**: other tool results, `origin.kind` of `plugin` (context-meter's resume prompt), `task-notification` or `peer`, and `isMeta` lines (skill bodies, hook context).
- **The agent**: `"type":"assistant"` lines.
- **Time**: every line has a `timestamp` (ISO 8601, UTC).

## Claude Code's native memory format

Each memory is one file holding one fact:

```markdown
---
name: <the file name less .md>
description: <one-line summary, used to decide relevance during recall>
metadata:
  type: user | feedback | project | reference
---

<the fact; for feedback and project, follow with **Why:** and **How to apply:** lines. Link related memories with [[their-name]].>
```

- **The four types:**
  - `user`: who the person is.
  - `feedback`: how to work, corrections and confirmed approaches alike, with the why.
  - `project`: ongoing work, goals or constraints that the code and git history do not record, with absolute dates.
  - `reference`: pointers to outside resources.
- **Naming.** Follow the project's own scheme, which you read from its files in step 3. It is one of:
  - `<type>_<slug>.md`, with `name:` the file name less `.md` (`feedback_source-every-metric.md`, `name: feedback_source-every-metric`);
  - a plain kebab-case slug (`git-commit-style.md`, `name: git-commit-style`).
  
  Use the plain slug only in a project whose files show no `<type>_` scheme.
- **`MEMORY.md`.** It is the index Claude Code loads into every session in that project. It has one line per memory, `- [Title](file.md) — hook`, no frontmatter, and never a memory's content. Keep it under 200 lines.
- **Fields to keep.** Keep the fields a file already carries (`node_type`, `originSessionId`, `modified`, ...).
- **Not memories:** what the repo already records (code structure, past fixes, git history, CLAUDE.md), and facts that only mattered to one task.

## The run

**The args** are the root's folder, then its members' folders, as absolute paths. With no args, take the current project: the root whose `memory/` holds this session's memory (the folder named for the session's repo root), with its members by the rule above. To find them, list `CLAUDE_DIR/projects/` and take each folder that has no `memory/` and whose longest root by name is this one. When this project is the home folder's own, take no members.

1. **Scope.** If the root's `memory/` holds no memory file (an `.md` other than `MEMORY.md`), report `no memory yet` and stop: the dream consolidates memory and never starts one.
2. **Window.** `since` is the number in `memory/.last-dream`, or 7 days before now when the file is missing, does not hold a number, or holds one later than now (`date +%s`). If the file is missing, this is a first dream: before anything else, unless a `memory-backup-*` folder is already beside `memory/`, copy `memory/` to `memory-backup-YYYYMMDD/` beside it. A backup already there means an earlier first dream stopped before its stamp; it holds the memory as it was before any dream, so keep it and copy nothing.
3. **Orient.** Read `MEMORY.md` and every memory file. Note:
   - duplicates and contradictions;
   - relative dates ("yesterday", "last week");
   - pointers to missing files, and files the index does not list. A `[[name]]` link with no `name.md` in this folder is not missing when it names an installed skill of that name (such as `CLAUDE_DIR/skills/<name>/`, or a plugin's) or a memory in another project (`CLAUDE_DIR/projects/*/memory/<name>.md`); leave such links alone;
   - the naming scheme.

   Also read the lessons rules and `CLAUDE_DIR/lessons.md` (when it exists). Note each memory file that belongs in the shared file by the rules' "Where a lesson goes" (a tool, shell, Windows, OneDrive, git or Claude Code lesson, or how to work with the person wherever they are): it moves in step 6.
4. **Extract.** Run `human_lines.py`, beside this file:
   ```bash
   python "${CLAUDE_PLUGIN_ROOT}/skills/dream/human_lines.py" --since <since> "<root>" "<member>" ...
   ```
   Use `python3` where `python` is missing. It prints three lines:
   - `extract-started <unix>`: keep this for step 7;
   - `extract-file <path>`;
   - `extract-size <n> lines, <n> chars`.
   
   Never print the extract itself: the Bash tool cuts a result at 30,000 characters.
5. **Gather.** Read the extract file with the Read tool, 150 lines at a time (offset and limit), to the end. If Read says a page is too large, read that page again in two halves. Each `[agent, before]` line is the end of the agent's reply just before what the person said. Look for:
   - **corrections**: "no", "actually", "that's wrong", "I said", "I meant", "stop doing", "don't", a typed answer instead of an offered one, a request repeated because the first one did not land;
   - **preferences**: "I prefer", "always", "never", "from now on", "remember", "default to", "make sure";
   - **decisions**: "let's go with", "we're using", "I decided", "switch to", "the plan is";
   - **recurring patterns**: "again", "every time", "as usual", "like last time";
   - **confirmed approaches**: "yes, exactly", "perfect, keep doing that", the person accepting an unusual choice without pushback.
   
   For each candidate, note the fact, its date, how explicit it was, and whether it contradicts a memory. Keep only what would change how an agent works next time, in this project or for this person. Note its place by the rules' "Where a lesson goes": the shared file, or this project's memory.
6. **Consolidate and index.** Live sessions write memory too, so:
   - **Edits.** Read a file again just before you change it, and make each change one Edit. When an Edit fails because the file changed since you read it, read it again and redo that change.
   - **New memories.** Create a new memory with Write, named in the project's scheme, then add its pointer to `MEMORY.md` with one Edit.
   - **No duplicates.** Update the memory that already covers a fact.
   - **Absolute dates only.** A session from 2026-10-12 saying "yesterday" means 2026-10-11.
   - **Contradictions.** Rewrite a contradicted memory with the new fact and a line `(Updated YYYY-MM-DD; previously: <old fact>)`.
   - **Links.** Link related memories with `[[name]]`.
   - **The index.** Make `MEMORY.md` list each memory file once: add missing pointers, drop pointers to missing files, and rewrite a hook that no longer matches its file. Merge memories that say the same thing. Over 200 lines, merge further and shorten hooks.
   - **Removals.** Remove a memory only when it was contradicted (and rewritten) or its subject is gone, or it moved to the shared file (below). Never remove one for its age alone. Name every removal in the report.
   - **The shared file.** A fact whose place is the shared file is added there as a new lesson, in the rules' format (`Written <the date it was said> · seen again: none`) and by the rules' "Editing", unless a lesson already says it. It is never saved as a project memory. A project run only adds to the shared file: it does not count repeats, merge or rewrite lessons (apart from carrying a moved memory's history, below); the lessons run does that.
   - **Moves.** Each memory file noted in step 3 moves to the shared file: add it as one lesson, `Written` from its `metadata.written`, else its `modified` date, else today, with its `metadata.seen_again` dates as `seen again` and its `metadata.flagged` as `flagged for a hook`. When a lesson already says it, add no copy: carry the memory's history into that lesson instead (its `seen_again` dates joined into the lesson's `seen again`, oldest first, and its `flagged` mark), the one change a project run makes to an existing lesson. Then remove its file and its `MEMORY.md` pointer, and in this project's other memories replace each `[[<its name>]]` with `lessons.md "<the lesson's heading>"`, so no link points at nothing. Name every move in the report; a move counts as one removed.
   - **History fields.** When you merge two memories that carry `metadata.written`, `metadata.seen_again` or `metadata.flagged`, keep the earliest `written`, join the `seen_again` lists, and keep `flagged`.
   - **`Last consolidated:`** A `Last consolidated: YYYY-MM-DD` line in `MEMORY.md` gets today's date. Do not add one.
7. **Stamp.** Last, write the `extract-started` number from step 4 to `memory/.last-dream`:
   ```bash
   printf '%s\n' <extract-started> > "<root>/memory/.last-dream"
   ```
   Write that number, not the time now, so that what the person typed while you worked is read by the next dream. Then delete the extract file.
8. **Report.** At most 8 lines:
   - first, exactly `<n> added, <n> updated, <n> merged, <n> removed` (context-meter shows it as the run's one line);
   - then what changed;
   - then anything you would have asked.

A run that stops before step 7 leaves `.last-dream` where it was, so the next dream reads the same window again.

## The lessons run

When the one arg is a file (`CLAUDE_DIR/lessons.md`, or a copy named for a test), tidy that file alone. Read no transcripts, and write nothing but the file and its stamp, `lessons.last-dream` in the file's folder.

1. **Read** the lessons rules, then the file. If the file does not exist, report `no lessons yet` and stop.
2. **Merge** lessons that say the same thing, even in different words: one lesson, with the clearest rule, the earliest `Written` (and the larger `seen in N sessions before`, if any), the `seen again` dates of both, oldest first, and a `flagged for a hook` mark if either had one.
3. **Contradictions.** Where a newer lesson contradicts an older one, keep the newer rule, in the older one's place, with `(Updated YYYY-MM-DD; previously: <old rule>)` at the end of its body; the history line keeps the earliest `Written` and every date.
4. **Clean up.** Make every relative date absolute ("yesterday", in a lesson written 2026-11-04, is 2026-11-03), and tighten any body over 4 lines. Keep the rules' format: the header, one `##` heading per lesson, the history line last.
5. **Removals.** Remove a lesson only when it was contradicted (and rewritten) or its subject is gone. Never for its age, and never to make room. Name every removal in the report.
6. **Size.** `wc -l` on the file is at most 225 (the lessons rules' limit). When merging cannot get it there, say so in the report; the next handoff's `skillhub-log` asks the person what to drop.
7. **Stamp**, after the last edit: `date -r "<file>" +%s > "<file's folder>/lessons.last-dream"`. The file's own change time, so this run's edits do not start the next lessons run.
8. **Report**, at most 8 lines: first, exactly `<n> added, <n> updated, <n> merged, <n> removed`, then what changed and each removal. Two lessons merged into one count as one merged, nothing else; a contradiction resolved into one lesson counts as one updated; `removed` is only for step 5. Do not flag lessons, even when a merge leaves 2 or more `seen again` dates: `skillhub-log` flags at the next repeat.

Each change is one Edit, read again just before, as the rules' "Editing" says: `skillhub-log` and the project runs may add lessons while you work.

## Safety

- Write nothing outside this root's `memory/`, its `memory-backup-YYYYMMDD/`, the extract's temp file, and the shared lessons file and its stamp (`CLAUDE_DIR/lessons.md`, `CLAUDE_DIR/lessons.last-dream`). The shared file changes by Edit, or by Write only to create it with the rules' header. Never edit settings, hooks, skills, CLAUDE.md or a project's files.
- Unattended, never wait for a confirmation. By hand, on a project's first dream, show what you would change and ask before writing.

## Verification

1. `wc -l MEMORY.md` is under 200.
2. Every file `MEMORY.md` points to exists, and every memory file is listed once.
3. No relative dates remain.
4. `.last-dream` holds the `extract-started` number.

After a lessons run:
1. `wc -l` on the file is at most 225, or the report says it is not.
2. No two lessons share a `##` heading, and each ends with its history line.
3. No relative dates remain.
4. `lessons.last-dream` equals `date -r <file> +%s`.
