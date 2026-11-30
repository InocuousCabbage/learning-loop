# learning-loop

A Claude Code plugin with three skills that learn from finished sessions:

- **skillhub-log** reads a finished conversation and its transcripts. It files each correction you made, and each time an agent ran into trouble running a skill, as an issue against the skill that should have handled it. It scores every skill run in the session. A mistake or correction that no skill covers becomes a lesson instead.
- **learning-loop** fixes skills. APPLY mode takes a skill's open issues, rewrites its `SKILL.md` to handle them, shows you the before and after, and closes an issue only when the change that handles it can be pointed at. AUDIT mode scores one skill run from its transcript, runs a four-question after action review, writes a lesson and a fix plan, and on the next run shows whether the fix moved the score.
- **dream** consolidates one project's memory from its recent transcripts: it adds what you said, removes duplicates, makes dates absolute and resolves contradictions. It also tidies the shared lessons file. See [skills/dream/README.md](skills/dream/README.md).

Run them as `/learning-loop:skillhub-log`, `/learning-loop:learning-loop` and `/learning-loop:dream`, or ask in plain words ("log this chat", "fix skill X's issues").

## How they connect

```
finished session
  |
  +-- skillhub-log --> Skill Tracker: issues and scored runs --> learning-loop APPLY: rewrite the skill, close on proof
  |        |
  |        +-------> lessons: ~/.claude/lessons.md, or the project's memory
  |                       ^
  +-- dream --------------+  merges the project's memory, tidies lessons.md
```

- skillhub-log fills the tracker's issue queue; learning-loop APPLY works it down. Every later skillhub-log run scores the skill's runs, and `tracker.py trend` compares the runs before and after a fix, so you can see whether the fix helped.
- skillhub-log writes lessons; the dream tidies them. Both follow [skills/skillhub-log/lessons-rules.md](skills/skillhub-log/lessons-rules.md).
- [context-meter](https://github.com/InocuousCabbage/claude-mods), an optional mod, runs skillhub-log at each handoff and the dream every few handoffs. Without it, run the skills by hand.

## Install

```bash
claude plugin marketplace add InocuousCabbage/claude-mods
claude plugin install learning-loop@claude-mods
```

If you have no SSH key set up for GitHub, set the environment variable `CLAUDE_CODE_PLUGIN_PREFER_HTTPS=1` before running these commands.

### Load the lessons

Lessons are written to `~/.claude/lessons.md`. Claude Code only loads that file if your `~/.claude/CLAUDE.md` imports it. Add this line to `~/.claude/CLAUDE.md`:

```
@~/.claude/lessons.md
```

When skillhub-log writes a lesson and the line is missing, it says so first in its report. No skill edits `CLAUDE.md` for you.

### Requirements

- Claude Code, and Python 3 on the path as `python` (or `python3`). The default setup uses only Python's standard library.
- A SQL Server tracker (optional, below) also needs `pyodbc`, the Microsoft ODBC Driver 18 for SQL Server and, for a Key Vault password, the `az` CLI.

## The Skill Tracker

The tracker holds three tables: `skills` (one row per skill), `issues` (one row per correction or trouble item) and `runs` (one scored run per skill per session).

**Default: SQLite.** The tracker is one file, `~/.claude/skill-tracker/tracker.db` (under `CLAUDE_CONFIG_DIR` when that is set). It is made on first use, and there is nothing to install. It lives outside the plugin, so updating or removing the plugin keeps your history. On a new machine, `ping` prints `ok, 0 skills, 0 issues`; skillhub-log runs `sync_skills.py` to add a row for each skill when the list is empty.

**Optional: SQL Server or Azure SQL.** Create the tables with [ddl/sqlserver.sql](ddl/sqlserver.sql), then write `~/.claude/skill-tracker/config.json`:

```json
{
  "backend": "sqlserver",
  "server": "<host>",
  "database": "<db>",
  "login": "<sql login>",
  "schema": "skilltracker",
  "keyvault": { "vault": "<vault name>", "secret": "<secret name>" }
}
```

The SQL password is read at call time from that Azure Key Vault secret through the `az` CLI, so you need an `az login` that can read the secret. Instead, you can set `SKILL_TRACKER_CONN` to a full ODBC connection string; it chooses SQL Server whatever the file says, and then `server`, `database`, `login` and `keyvault` are not needed. `schema` defaults to `skilltracker`. With no file at all, the tracker uses SQLite.

**A plugin you maintain.** learning-loop APPLY does not edit an installed plugin's files, because an update replaces them; it writes the fix as a rule in `~/.claude/CLAUDE.md` instead. If you maintain a plugin, name its working copy in `config.json`:

```json
{
  "own_plugins": { "learning-loop": "C:/path/to/your/clone" }
}
```

`skill-exists` then prints `working_copy=<path>` for that plugin's skills, and APPLY edits the skill in your working copy. It ends its report with what is left for you: commit, bump the version in `.claude-plugin/plugin.json`, push.

### tracker.py commands

From a clone of this repository: `python skills/learning-loop/scripts/tracker.py <command>`.

| Command | What it does |
|---|---|
| `ping` | Check the connection; prints `ok, <n> skills, <n> issues`. |
| `skills [--json] [--min N]` | Every skill: name, open issues, stage. `--min N` keeps those with at least N open. |
| `skill-exists <name>` | Exit 0 and print `exists`, a tab, `source=<source>` if the row exists; a plugin named in `own_plugins` adds a tab and `working_copy=<path>`. Otherwise print `absent` and exit 1. |
| `rename-skill <old> <new>` | Move old's issues and runs to new, then delete old's row. Merges into new when it has a row (new's duplicate runs win). |
| `highest-open` | The skill with the most open issues. |
| `issues <skill> [--status open\|all]` | That skill's issues as JSON, with origin (default: open only). |
| `file-issue <skill> --title T --what W [--origin correction\|friction] [--date YYYY-MM-DD]` | File one open issue. |
| `close-issue <id>` | Close one issue (stamps `closed_at`, UTC). |
| `recount <skill>` | `open_issues` = count of open issues; `last_updated` = today. |
| `hold <skill> --title T --what W --evidence E --session ID` | Hold agent trouble for the person's OK, in a local file. |
| `held [--json \| --dropped]` | Every held item, all sessions, oldest first. `--dropped`: what the person declined, per session. |
| `file-held <id>...` | File held items as `friction`, remove them, recount. |
| `drop-held <id>...` | Drop held items; that session will not hold them again. |
| `record-run <skill> --session ID --started ISO8601 --trigger S --steps S --refs S --exec S --output S --notes TEXT` | Add or replace one scored run. Each S is 1-10 or `na`. |
| `runs <skill> [--json]` | That skill's scored runs, newest first. |
| `trend <skill>` | Its runs before and after the last closed fix: `MOVED`, `FLAT` or `REGRESSED`, or "not enough runs". |

Held items live in `~/.claude/skill-tracker/pending/`, one file per session.

### The other scripts

In `skills/learning-loop/scripts/`:

| Script | What it does |
|---|---|
| `sync_skills.py [--dry-run]` | Adds a tracker row for every skill Claude Code can use on this machine: personal skills, saved workflows, org skills, plugin skills (named `<plugin>:<skill>`) and built-ins. Never deletes a row. |
| `parse_transcript.py` | Turns a session transcript into an ordered log of tool calls. With `--session <id> --with-subagents --trouble` it scans a whole session, subagents included, for agent trouble. |
| `trouble.py` | The agent-trouble scan behind those flags. |
| `append_lesson.py` | AUDIT: appends a lesson to a `LESSONS.md`. |
| `score_history.py` | AUDIT: records scores in a `history.json` and judges whether the last fix moved them. |
| `tracker_config.py`, `store_sqlite.py`, `store_sqlserver.py` | `config.json`, and the two databases behind `tracker.py`. |

`skills/dream/human_lines.py` pulls your own words out of a project's transcripts for the dream.

### Surfacing skills that need work

```bash
bash orchestration/skill-tracker-surface.sh 3
```

lists the skills with at least 3 open issues: the candidates for a learning-loop APPLY pass. It only reads. It exits 0 with a list or "nothing to work", and 2 when `tracker.py ping` fails, which is a gap to report, not a clear result.

## Layout

```
.claude-plugin/plugin.json               the plugin manifest
skills/skillhub-log/SKILL.md             capture: corrections, agent trouble, run scores, lessons
skills/skillhub-log/lessons-rules.md     the rules for lessons, shared with the dream
skills/learning-loop/SKILL.md            AUDIT and APPLY
skills/learning-loop/scripts/            tracker.py and the scripts above
skills/dream/                            SKILL.md, human_lines.py, README.md, NOTICE
ddl/sqlserver.sql                        the tracker's tables on SQL Server or Azure SQL
orchestration/skill-tracker-surface.sh   lists skills with a backlog worth a rewrite
tests/                                   unit tests
```

## Tests

From the root of the repository:

```bash
python -m unittest discover -s tests -v
```

They use temporary folders and SQLite files, and need no network or SQL Server.

## Platform

Built and tested on Windows 11 (Git Bash and PowerShell, Python 3.14). Not tested on macOS or Linux.

## Credits

The dream is adapted from [grandamenium/dream-skill](https://github.com/grandamenium/dream-skill), which is MIT licensed. See [skills/dream/NOTICE](skills/dream/NOTICE).

## Licence

MIT. See [LICENSE](LICENSE).
