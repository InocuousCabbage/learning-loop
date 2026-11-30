# Lessons: the rules

A lesson is what an agent should do instead, written down after a mistake or a correction that no skill covers, so the next session does not repeat it. `skillhub-log` writes lessons (its step 7); the `dream` skill adds to and tidies the shared file. All of them follow this file.

`CLAUDE_DIR` is `$CLAUDE_CONFIG_DIR` when it is set, else `~/.claude`.

## Where a lesson goes

| The lesson is about | It goes to |
|---|---|
| Something that would bite in any folder on this machine: the shells (Bash, PowerShell), Windows, OneDrive, git mechanics, Python on Windows, Claude Code's own tools, permissions and hooks; and how to work with the person wherever they are ("give options with pros and cons", "PowerShell blocks must be safe to paste", "approve commit, push and PR one step at a time") | The shared file, `CLAUDE_DIR/lessons.md`. Every session in every project loads it, through `@~/.claude/lessons.md` in `~/.claude/CLAUDE.md`. |
| One project's files, scripts, services, data or conventions | That project's memory: one memory file, plus its pointer line in `MEMORY.md`. |

When unsure, project memory: it reaches less far if the lesson is wrong.

A project lesson is a native memory file, `type: feedback`, named in the project's own scheme (`feedback_<slug>.md` when its files use `<type>_` names, else a plain kebab-case slug), with **Why:** and **How to apply:** lines. Its history goes in frontmatter fields, never in the body, because the dream keeps a file's fields but may rewrite its body:

```markdown
---
name: <file name less .md>
description: <one line>
metadata:
  type: feedback
  written: 2026-11-04
  seen_again: []
---

<the rule>

**Why:** ...
**How to apply:** ...
```

`flagged: <date>` is added under `metadata` once the lesson is flagged for a hook.

## The bar

A mistake or a correction becomes a lesson only when all three hold:
1. Knowing the lesson beforehand would have prevented it, or cut it short.
2. The agent can act on it. A laptop going to sleep, or a 403 that passed on an identical retry, cannot be acted on.
3. It is not already a rule in `~/.claude/CLAUDE.md`, the shared file or the project's memory. A tool's own description (the Edit tool's "read the file first") does not count: it was loaded when the mistake happened, and did not prevent it.

When it is already a rule and the mistake happened anyway:
- the rule is a lesson or a memory this session loaded at its start: it was in front of the agent and did not prevent the mistake, so it is a repeat (see "Repeats and hook candidates");
- the rule is in `~/.claude/CLAUDE.md`: write nothing, and name it in the report as `already a rule in CLAUDE.md, happened anyway: <rule>`. No agent edits `CLAUDE.md`.

A lesson or memory that is there now but was not loaded at this session's start was added during the session: by this session (the working session saved it when the person corrected it), by a dream agent reading this session's transcript, or by another session. It is this mistake's capture, not a repeat: leave it, and do not write a second copy.

"Loaded at the start" means: in the shared file as this session's instructions imported it (it is in your context, under `~/.claude/CLAUDE.md`), or listed in the project's `MEMORY.md` index as this session loaded it. Compare against that, not against the file as it is now.

Not lessons: facts of one job (a file name, a date, a name for this task), a slip where a skill was clear and right, anything that only mattered to this task, and a step the person told the agent to take as written that failed as they expected (it is not the agent's mistake) - unless the prompt says to treat such steps as mistakes, as a test of this step does.

## The shared file

The file starts with this header:

```markdown
# Lessons

Mistakes made on this machine outside any skill, and corrections that apply in every project,
with what to do instead. skillhub-log adds to this file at each handoff and when asked to log a
chat; the dream tidies it every few handoffs. Every session loads it through
`@~/.claude/lessons.md` in `~/.claude/CLAUDE.md`. Edit or delete any lesson freely.
```

Then one lesson after another, in this shape (an example; this one was seeded from earlier sessions):

```markdown
## Read a file before editing it
Read a file with the Read tool in this conversation before any Edit or Write to it, and Read it
again when anything else may have changed it since. Why: Edit refuses an unread or changed file,
and each refusal costs a turn.
Written 2026-11-04 (seen in 3 sessions before) · seen again: none
```

- One `##` heading per lesson, named for the behaviour. The heading is the lesson's identity: two lessons never share one.
- The body is the rule, as an instruction (what to do instead), ending `Why: ...`. At most 4 lines of about 100 characters.
- The last line is the lesson's history, in exactly this shape:
  `Written <date>[ (seen in N sessions before)] · seen again: none|<date>, <date>[ · flagged for a hook <date>]`
  - `(seen in N sessions before)` only on a lesson seeded or moved from earlier sightings;
  - `seen again: none` until a repeat, then the dates, oldest first;
  - `· flagged for a hook <date>` once flagged.
- Every date is absolute, `YYYY-MM-DD`. A session from 2026-11-04 saying "yesterday" means 2026-11-03.
- A blank line after the header, and between lessons.

## Editing

- Change the shared file and memory files with the Edit tool, one change per Edit, reading the file again just before each change. When an Edit fails because the file changed since you read it, read it again and redo that change. Other agents (a handoff's `skillhub-log`, the dream's agents) may be writing the same file at the same time; this is what keeps their changes.
- Use the Write tool only to create a file that does not exist yet: the shared file (write the header, then add the lesson with Edit), or a new project memory file. Every change to an existing file is an Edit.
- Never write a lesson anywhere else, and never edit `~/.claude/CLAUDE.md`.

## Repeats and hook candidates

Only `skillhub-log` counts repeats: it sees the whole session at its handoff. The dream does not count them.

- A mistake that matches a lesson (its rule would have prevented it) is a repeat only when that lesson was loaded at this session's start (see "The bar"), whatever its `Written` date. Add today's date to its `seen again` (replacing `none`), and reword the body so it stands out more or covers the case it missed. Never a second copy.
- When a lesson's `seen again` has 2 or more dates (a dream merge can leave more) and it has no `flagged` mark, add `· flagged for a hook <today>` to its history line, and put this in the report, as waiting on the person:
  `lesson '<heading>' was missed twice after it was written; a hook or setting could block it. Want one?`
  A lesson is flagged once, whatever the answer. When a hook or setting is built for it, the session that builds it deletes the lesson.
- Sightings from before the lesson existed (the `seen in N sessions before` of a seeded or moved lesson) do not count toward a flag.
- A project lesson counts the same way in its fields: append today to `metadata.seen_again`; at 2 dates with no `metadata.flagged`, add `flagged: <today>` and ask the same question.

## Size limit

The shared file is at most 225 lines, counted with `wc -l`, header included.
- `skillhub-log` adds lessons and does not merge them. After adding, when `wc -l` is over 225, it puts in its report, as waiting on the person: `lessons.md is over 225 lines (<n>); the 3 lessons longest without a sighting are <heading>, <heading>, <heading>. Drop them, or which?` It never drops a lesson by itself. A lesson whose history line ends `· permanent (<who>, <date>)` is never named in that question: pick the 3 from the rest.
- The dream's lessons run merges lessons that say the same thing each time it runs, which normally keeps the file under the limit. When merging cannot, it says so in its report.

Project memory has no limit here; the dream keeps `MEMORY.md` under 200 lines.
