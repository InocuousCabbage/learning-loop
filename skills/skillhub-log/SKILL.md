---
name: skillhub-log
description: Capture every correction from a conversation, and every time an agent ran into trouble running a skill, and file each against the skill that should have handled it. When the user says we're done, "log this chat", "log this", "capture my corrections", or asks to record what they had to correct, read back over the whole conversation and the session's transcripts (subagents and workflow agents too), find every correction, stated preference or repeated ask, and every failed skill step, wrong or unclear instruction, retry, workaround or missing prerequisite an agent hit, route each to the right skill in the Skill Tracker, dedupe against open issues, and file them. Also scores every skill run in the session on a 5-dimension rubric (right trigger, steps followed, right references, clean execution, output delivered) into the tracker, so each fix to a skill can be proven against the runs after it. A mistake or correction that no skill covers becomes a lesson instead, in `~/.claude/lessons.md` (which every session loads) or the project's memory, so the same mistake with a tool call or a shell command is not made again. Runs unattended at a context-meter handoff (files corrections and agent trouble, records scores, writes lessons). Use this at the end of any working session, even if the user only says "we're done" or "log it" - a mistake not written down is one you will make again next time.
triggers: ["log this chat", "log this", "we're done", "log this conversation", "capture my corrections", "file issues from this chat", "record what i corrected", "skillhub log", "log our chat", "score this session's skills", "was the skill used correctly"]
effort: medium
---

# skillhub-log

The capture half of the skill-improvement loop. It reads a finished conversation and the session's transcripts, finds every correction the user made and every time an agent ran into trouble running a skill, and turns each into a routed, deduped Issue row in the Skill Tracker - so the next session starts from what was learned instead of repeating the mistake. It also scores how well every skill in the session was used, so a fix can be proven by the runs that follow it. A mistake or correction that no skill covers - a Bash or PowerShell quirk, a Windows path, how the person wants to work - goes nowhere in the tracker: it becomes a lesson (step 7), in `~/.claude/lessons.md` when it applies in every project, else in the project's memory, by the rules in `lessons-rules.md` beside this file.

This skill only CAPTURES. Fixing a skill from its issues is `learning-loop` (apply + prove). Keeping them apart is deliberate: reading a chat for corrections is different work from rewriting a skill and proving the rewrite helped, and an issue should be filed by whoever read the conversation and closed by whoever can prove the fix.

---

## The Skill Tracker

Two tables (`skills`, `issues`), in a local SQLite file by default (`~/.claude/skill-tracker/tracker.db`, made on first use), or in SQL Server when `~/.claude/skill-tracker/config.json` says so, reached through one helper shared with learning-loop:

```bash
python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/tracker.py" ping              # verify the connection first
python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/tracker.py" skills            # every skill_name + open_issues + stage
python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/tracker.py" issues <skill>    # that skill's OPEN issues (JSON, each with its origin)
python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/tracker.py" file-issue <skill> --title "..." --what "..." --origin correction|friction
python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/tracker.py" recount <skill>   # open_issues = count(open); last_updated = today
python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/tracker.py" record-run <skill> --session <id> --started <ISO> --trigger S --steps S --refs S --exec S --output S --notes "..."
                                                                                         # upsert one scored run; each S is 1-10 or na
python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/tracker.py" runs <skill>      # its scored runs;  trend <skill>: before vs after the last fix
```

Shell variables do not survive between your Bash calls: write the full paths in each command. Use `python3` where `python` is missing.

If `ping` fails, the tracker is not reachable (often a `config.json` that is not valid, or a SQL Server that cannot be reached; with the optional SQL Server backend, most likely an expired `az login` when its password comes from Key Vault): file and score nothing, say so rather than guessing, and still write lessons (step 0).

Every issue has an `origin`: `correction` (the user corrected you) or `friction` (an agent ran into trouble running a skill). Both are filed straight into the tracker, in every mode. Scored runs live in the `runs` table, one row per skill per session.

---

## Two modes

- **attended** (the default): the user invoked you. Corrections and agent trouble are filed directly, scores recorded and lessons written; the report lists every row and lesson, so the user can close or delete any they disagree with.
- **unattended**: your prompt says nobody is watching - context-meter's learning fork runs this skill that way at every handoff. Corrections and agent trouble are filed directly, scores recorded and lessons written, exactly as attended; never wait on a question. What would wait on the person goes in the report, first.

---

## What counts as a correction

Read back over the whole conversation. Anchor to what was actually said, not to your memory of how it went - if a transcript is available, that is the record. Keep only what would change how you behave NEXT time. For each candidate, ask: would a different agent, six months from now, behave differently because this was written down?

**Capture these:**
- The user corrected an output ("no, do it this way").
- The user stated a preference ("always ask for the deadline first").
- The user repeated themselves to get what they wanted - a repetition is a correction the first ask did not land.
- A default of yours that the user had to override - including an answer to a question you asked (AskUserQuestion) that turned down your recommended option or typed its own, when it says how to work next time rather than picking for this one job.
- The user refused a tool call (a `denied` candidate in step 2b) - that is a correction of what you were about to do.

**Skip these (one-off, not behavioural):**
- Facts specific to this one job (a filename, a date, a person's name for this task).
- Something you got right the first time.
- Praise with no change attached.
- Text that arrives in the user's place but is not the user's words: a plugin's message (a context-meter report), a task notification, a subagent's hand-back.

---

## What counts as agent trouble

An agent - you, a subagent, or a Dynamic Workflow agent - ran into trouble while running a skill. The user may never have said a word about it; the transcript is the witness. The bar is the same as for a correction: would a change to the skill's files have prevented it, or cut it short?

**Capture these:**
- A command, script, path, flag or API call the skill prescribes errored.
- The agent deviated from the skill, guessed at an ambiguous step, or found a fact in the skill out of date - even when nothing errored.
- A step needed retries or a workaround the skill does not mention.
- An environment or prerequisite failure the skill could have checked for or explained (an expired CLI login, a missing package, a missing permission).
- A gap the run's scoring finds (step 2c): a step skipped, reordered or added; a wrong tool, flag or script; an output that does not match what the skill promises; the skill loaded for the wrong reason.
- A miss: a skill that should have fired and did not. Flag it only on evidence in the session - the user invoked it by hand after you did not, the user asked why it was not used, or an agent did the skill's exact job without loading it. File it against the missed skill, as a fix to its description or triggers.

**Skip these:**
- Failures the tooling already absorbs (`tracker.py`'s connect retry while the serverless DB wakes; a network blip that passed on an identical retry).
- Trouble the skill already covers, handled the way the skill says.
- Trouble with no skill active (Bash collapsing backslashes, a PowerShell quoting quirk during ad-hoc work): not filed in the tracker: it goes to step 7, Write lessons.
- A slip in the agent's own work where the skill was clear and right - unless the same slip happened again in the session, which means the step needs to stand out more.
- A defect in a skill's text that no agent hit in this session, seen only while reading the file to score it: the transcript is the witness, so it waits until a run hits it.

A session with zero corrections and zero trouble is a valid result. Do not manufacture issues to look productive - filing noise buries the real ones.

---

## Scoring a skill run

A run is one skill in one session: all of its invocations, in the main conversation, subagents and workflow agents, scored together. Score each dimension 1-10 from what the transcript shows, against the skill's file as it is now (the rubric skill-optimizer and learning-loop AUDIT use):

| Dimension (`flag`) | Question | 10 vs 1 |
|---|---|---|
| trigger (`--trigger`) | Was the right skill loaded, for the right reason? | perfect match vs wrong skill |
| step coverage (`--steps`) | Were the skill's steps all followed, in order? | all, in order vs most skipped |
| reference accuracy (`--refs`) | Right tools, flags, arguments, scripts? | all correct vs wrong tools |
| execution quality (`--exec`) | Clean run, errors handled as the skill says? | clean vs unhandled failures |
| output match (`--output`) | Did the output match what the skill promises? | exact vs missing or wrong |

- A dimension that does not apply is `na`, never 10: output match for a skill that only guides how to work; steps and references for a built-in with no file. A run needs at least one scored dimension.
- A skill loaded only for reference (its knowledge, not its job) is a valid load: do not mark trigger down for it. Score steps against what applied (usually its bootstrap or read-first steps), and output match `na`.
- Every dimension under 10 gets one line in `--notes` naming its evidence (`steps 6: skipped step 4, the dry run`).
- Score from evidence, not impression: which tool, which flags, which errors, which step.
- Each gap that passes the bar above also becomes an agent-trouble item. A low score with nothing a skill edit could fix (the user changed the plan mid-run) is recorded, not filed.
- Never score your own run in progress: in the main transcript that is the last `learning-loop:skillhub-log` load (an earlier `learning-loop:skillhub-log` run in the session is scored like any other). The scan already leaves out context-meter's own agents.
- Scores are measurements, not fix requests: record them straight away, in every mode.

---

## The workflow

Run these steps in order. Show your reasoning as you go; the user will want to see what you routed where and what you skipped.

### 0. Connect, and find the session

```bash
python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/tracker.py" ping
```

A `ping` that passes on an identical retry means the tracker is reachable. If it still fails, skip steps 1 to 6: nothing is filed or scored. Still read the conversation for corrections (2a) and run the step 2b scan, without `--skills-file` (it is optional), and route each item (step 3) by the skills the session loaded. Take the no-skill items to step 7. Name each item a skill would take in the report as `not filed (tracker unreachable): <skill>: <title>`, so it can be filed by a later run; it never becomes a lesson. Say in the report that the tracker was unreachable.

The session id: if your prompt names one, use it - context-meter's fork prompt does, because `/clear` gives the new conversation a new id. Otherwise use `$CLAUDE_CODE_SESSION_ID`.

### 1. Pull the skill list

```bash
python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/tracker.py" skills > <scratch>/skillhub-<session-id>.txt   # skill_name is the routing key
```

`<scratch>` is your scratchpad directory if your system prompt names one, else the system temp folder. On Windows write it as a Windows path (`C:/Users/...`): Python and the Read tool cannot open a Git Bash `/tmp/...` path.

Every skill installed on this machine (user, plugin, org-synced, built-in, saved workflow) should have a row. If one you can see in your own skill list is missing, or the skills list is empty, run `python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/sync_skills.py"` before routing - that is a sync, not inventing a row. After a sync, write the skills list again with the command above, before step 2, so the file step 2b passes as `--skills-file` holds the synced list.

### 2. Extract

**a. Corrections.** List every correction you found, in the user's own words where possible.

**b. Agent trouble.** Scan the whole session, subagents and workflow agents included:

```bash
python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/parse_transcript.py" --session <session-id> --with-subagents --trouble --self-check --skills-file <scratch>/skillhub-<session-id>.txt --json > <scratch>/skillhub-<session-id>-trouble.json
```

Each candidate has `source` (`main`, `agent:<id> (<description>)` or `workflow:<run>/<id> (<label>)`), `skill` (the skill loaded most recently - a guess, see step 3), `tool`, `input`, `result`, `signal` (`error`, `denied`, `retry`, `text`, `deviation`) and `note` (the agent's next words, which may come many calls later). The scan over-collects on purpose:
- For each candidate, read what happened around it - the conversation for `main`; for a subagent, `python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/parse_transcript.py" --session <session-id> --with-subagents` (no `--trouble`) prints its full event log - and apply the bar above.
- Most `text` and `deviation` hits are not trouble: drop them quietly.
- An error and its retries are ONE item, not three.
- A `denied` candidate belongs to 2a.

If `--session` exits 2 (no transcript) or `--self-check` exits 3, carry on with corrections only and say in the report that the trouble scan did not run and why. Never report "no trouble" from a scan that did not run.

For each trouble item you keep, write:
- a **title**: the change as an instruction to the skill ("Check the login is current before the first API call");
- a **what**: standalone - the trigger, what happened with the error text, and exactly what the skill should say instead;
- an **evidence** line: source, tool, error excerpt (`workflow:wf_abc/a1 (fetch:leads) Bash: Exit code 1 FileNotFoundError scripts/pull.py`).

**c. Score each skill run.** The same scan output has a `skills` list: one entry per skill that ran, with its `file`, `first_ts`, `sources`, `tool_calls` and `errors`. Leave out your own run in progress. For each other run, read its `file` (if it is null or cannot be read — bundled skills such as plugin-authoring never write their SKILL.md to disk — score against the skill's text in the transcript instead: the meta message right after its load, starting `Base directory for this skill:`; only when neither exists, score `--steps na --refs na` with the note `skill file not found: <path>`), read the run's events (the conversation for `main`; `python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/parse_transcript.py" --session <session-id> --with-subagents` for the rest), score it per "Scoring a skill run", and record it. A run's events are the calls that carry out the skill's instructions or its job. The scan's `tool_calls` and `errors` count everything after the load until another skill or a `/clear`, so they overcount when two skills were loaded together or the session moved on to other work: count from the transcript, not from them. Record the run:

```bash
python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/tracker.py" record-run <skill_name> --session <session-id> --started <first_ts> --trigger 9 --steps 6 --refs 10 --exec 8 --output na --notes "steps 6: skipped step 4 (dry run); exec 8: one retry on the token read"
```

If `record-run` fails, name the run and the error in the report and carry on - a missing score never blocks filing. Then add a trouble item for each gap that passes the bar, and one for each miss (section "What counts as agent trouble").

### 3. Route each item to a skill

For each correction, pick the ONE skill from the Skills table whose `skill_name` should have handled it. Match on what the skill does, not on keywords.

The candidate's `skill` is only the skill loaded most recently: the scan cannot tell whether the failing step came from it. Route agent trouble to that skill only when the step came from its text or was its job; when the session had moved on to other work, it is "no skill". When the broken instruction belongs to another skill, it goes to the skill whose text is wrong. (`deploy-checklist` tells the agent to run `tracker.py` with a flag that does not exist: file against `deploy-checklist` if its text is wrong, against `learning-loop:learning-loop` if `tracker.py`'s own help is wrong.) Trouble inside a Dynamic Workflow's agents goes to the workflow's own skill row. `skill: null` means the scan found no active skill: route by content when the agent's description or steps clearly come from a skill (an agent described `/code-review ...`), else it is a no-skill item for step 7.

Plugin, org-synced and built-in skills get issues like any other: their files are overwritten on update, so learning-loop APPLY writes their fix as a rule in `~/.claude/CLAUDE.md`. The exception is a plugin the person owns (`tracker.py skill-exists` prints a `working_copy=` for its skills): APPLY fixes its skill in that working copy instead.

**If no skill covers it:** file nothing in the tracker for that item, and take it to step 7 as a no-skill item. If a new skill would cover it, also tell the user what skill you would create (name + one-line purpose) and let them decide. Do not invent a skill row.

### 4. Dedupe against open issues

Before filing against a skill, read its open issues:

```bash
python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/tracker.py" issues <skill_name>
```

If an open issue already asks for the same change, even worded differently, say so and file nothing for it. Also skip any correction or trouble the user said not to file earlier in the conversation (or answered "none" to in an earlier sweep of it). Two rows asking for the same fix is exactly the pile that makes the tracker useless.

### 5. File

In every mode, file each correction and each trouble item that survived steps 3 and 4. Nothing waits for the user's OK:

```bash
python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/tracker.py" file-issue <skill_name> --title "..." --what "..." --origin correction
python "${CLAUDE_PLUGIN_ROOT}/skills/learning-loop/scripts/tracker.py" file-issue <skill_name> --title "..." --what "... Evidence: <the evidence line from step 2b>" --origin friction
```

`what_to_change` (the `--what`) must stand alone: the trigger, the user's wording or the error text, and the concrete behaviour. If a reader would have to ask "what did they actually want?", it is not specific enough yet.

### 6. Recount

Run `recount <skill_name>` for each skill you filed against.

### 7. Write lessons

Read `lessons-rules.md` (beside this file, `${CLAUDE_PLUGIN_ROOT}/skills/skillhub-log/lessons-rules.md`) first; it is the one statement of the rules, shared with the dream. Then take every no-skill item: each trouble item set aside as "no skill active" (step 2b, "What counts as agent trouble") or routed to no skill (step 3), and each correction no skill covers (step 3). For each:

1. **The bar.** Apply the rules' "The bar". Below it: a "skipped" line in the report, nothing written.
2. **The place.** The shared file `~/.claude/lessons.md`, or this project's memory (the memory folder your system prompt names), by "Where a lesson goes". When unsure, project memory.
3. **Already there?** Read the shared file and the project's memory. A lesson or memory that already covers it is a repeat, or this session's own memory, by "The bar" and "Repeats and hook candidates": add the date and reword, or leave it. Never a second copy.
4. **Write it**, in the rules' format, by "Editing": `Written <today> · seen again: none` for a new shared lesson; `written: <today>` and `seen_again: []` for a new project memory, with its pointer in `MEMORY.md`.
5. **Flag** a lesson whose `seen again` reached 2 dates, once, by "Repeats and hook candidates".

Then check the shared file's size by "Size limit".

After writing to the shared file, check that sessions load it: look in `~/.claude/CLAUDE.md` for a line containing `@~/.claude/lessons.md`. When it is missing (or there is no `CLAUDE.md`), put this first in the report: `lessons.md is not loaded yet: add the line "@~/.claude/lessons.md" to ~/.claude/CLAUDE.md`. Never add the line yourself.

This step does not move existing memory files (the dream does) and never edits `CLAUDE.md`. In unattended mode it never waits: a flag or an over-the-limit question goes in the report, first.

### 8. Report

Finish with, in this order, so that what matters survives when the report must be short (context-meter's fork reports in at most 8 lines, and the new session sums it up in 3):
1. each line waiting on the person: first the `lessons.md is not loaded yet` line (step 7), then a hook question, or the file over its limit, in the rules' words;
2. the lesson changes, one line each, or several on one line when they must share: `lessons.md created` (the first time), `lesson added: <heading> → lessons.md`, `lesson reworded (seen again): <heading>`, `lesson flagged: <heading>`, `memory added: <file>`, `memory updated (seen again): <file>`;
3. one line per Issue row filed (id, skill, origin, title);
4. one line per item skipped and why (one-off / already open / already a rule in CLAUDE.md, happened anyway / below the bar), with any proposed new skill named;
5. one line per scored run: skill, total/max (%), and its lowest dimension with the reason.

When the tracker was unreachable, say so on the first line after the waiting ones.

---

## Rules

- One Issue row per real correction or trouble item. Never two rows for the same change - dedupe in step 4.
- `what_to_change` must stand alone. Someone who was not in the chat has to be able to act on it.
- Route on what a skill does, not on a keyword in its name.
- No skill covers it -> file nothing in the tracker and write it as a lesson (step 7); propose a new skill when one would cover it. Never invent a skill row to have somewhere to put it.
- Lessons go only to `~/.claude/lessons.md` or project memory, never to `CLAUDE.md`, and follow `lessons-rules.md`.
- Trouble is filed directly, like corrections, once it passes the bar, routes to a skill and is not already open.
- Every trouble issue names its evidence in its `--what`: transcript source, tool, and error text.
- Score every skill run in the session except your own, from evidence. A dimension that does not apply is `na`, never 10.
- A session with nothing to file is a real, valid result. Do not pad.
- This skill files issues; it does not fix skills. Handing an issue to a fix is `learning-loop`.
