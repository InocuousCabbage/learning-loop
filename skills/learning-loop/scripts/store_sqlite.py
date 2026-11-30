#!/usr/bin/env python3
"""The Skill Tracker's Store on SQLite: the default, from Python's standard library only.

tracker_config.store() returns a SqliteStore unless config.json (or SKILL_TRACKER_CONN)
chooses SQL Server. The data is one file, <config>/skill-tracker/tracker.db
(<config> = CLAUDE_CONFIG_DIR or ~/.claude); the tables are made on first use.

Every statement takes user text as a ? parameter, so a title with quotes, semicolons or a
DROP is always data, never SQL. Dates are stored as text, 'YYYY-MM-DD'; instants (run starts,
close times) as 'YYYY-MM-DDTHH:MM:SS' UTC, so text order is time order.

A store keeps no connection: each method opens one, commits, and closes it, so nothing is left
open for a temp folder or an antivirus scan to trip over. Connections wait up to 30 seconds for
another writer's lock. Database errors (an unknown skill, a failed CHECK) are raised as
sqlite3.Error; tracker.py turns them into one ERROR: line.
"""
import contextlib
import datetime
import os
import sqlite3

from tracker_config import DIMENSIONS, fail, tracker_dir

INSTANT = "%Y-%m-%dT%H:%M:%S"
FIX_WINDOW = datetime.timedelta(minutes=10)

# Columns and constraints of the three tables: skills, the issues filed against them, scored runs.
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS skills (
    skill_name    TEXT COLLATE NOCASE PRIMARY KEY,  -- NOCASE: names ignore case, as on SQL Server
    what_it_does  TEXT,
    stage         TEXT CHECK (stage IN ('planned', 'live')),
    open_issues   INTEGER NOT NULL DEFAULT 0,
    last_updated  TEXT,
    source        TEXT
);
CREATE TABLE IF NOT EXISTS issues (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_name     TEXT COLLATE NOCASE NOT NULL REFERENCES skills (skill_name),
    title          TEXT NOT NULL,
    what_to_change TEXT,
    status         TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    date_filed     TEXT NOT NULL DEFAULT (date('now', 'localtime')),
    origin         TEXT NOT NULL DEFAULT 'correction' CHECK (origin IN ('correction', 'friction')),
    closed_at      TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_name  TEXT COLLATE NOCASE NOT NULL REFERENCES skills (skill_name),
    session_id  TEXT NOT NULL,
    run_started TEXT NOT NULL,
    {", ".join(f"{d} INTEGER CHECK ({d} IS NULL OR {d} BETWEEN 1 AND 10)" for d in DIMENSIONS)},
    notes       TEXT,
    scored_on   TEXT NOT NULL,
    UNIQUE (session_id, skill_name),
    CHECK (COALESCE({", ".join(DIMENSIONS)}) IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_runs_skill_started ON runs (skill_name, run_started);
CREATE INDEX IF NOT EXISTS idx_issues_skill_status ON issues (skill_name, status);
"""


class SqliteStore:
    """The Store interface over sqlite3; path is the database file (default: <tracker_dir>/tracker.db)."""

    def __init__(self, path=None):
        self.path = path or os.path.join(tracker_dir(), "tracker.db")
        folder = os.path.dirname(os.path.abspath(self.path))
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:  # not a sqlite3.Error: a read-only place, or a file where the folder goes
            fail(f"cannot create the tracker folder {folder}: {e.strerror or e}", 2)
        with self._connect() as cn:
            cn.executescript(SCHEMA)

    @contextlib.contextmanager
    def _connect(self):
        """One connection for one method: commits on success, rolls back on an error, always closes."""
        cn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        try:
            cn.execute("PRAGMA foreign_keys = ON")
            cn.execute("BEGIN IMMEDIATE")  # take the write lock now, so a second writer waits instead of failing
            yield cn
            if cn.in_transaction:  # executescript (the schema) has already committed its own
                cn.execute("COMMIT")
        except BaseException:
            if cn.in_transaction:
                cn.execute("ROLLBACK")
            raise
        finally:
            cn.close()

    def run(self, sql, *params):
        """Execute one statement; return its rows (empty list if it returns none)."""
        with self._connect() as cn:
            return cn.execute(sql, params).fetchall()

    def counts(self):
        """(skills, issues)."""
        return self.run("select (select count(*) from skills), (select count(*) from issues);")[0]

    def skills(self, min_open):
        """Every skill with open_issues >= min_open, most open issues first, then by name."""
        return [{"skill_name": r[0], "open_issues": r[1], "stage": r[2], "source": r[3]} for r in self.run(
            "select skill_name, open_issues, stage, source from skills "
            "where open_issues >= ? order by open_issues desc, skill_name;", int(min_open))]

    def skill_source(self, name):
        """The skill's source ('unknown' when it has none), or None when there is no such skill."""
        rows = self.run("select coalesce(source, 'unknown') from skills where skill_name = ?;", name)
        return rows[0][0] if rows else None

    def highest_open(self):
        """(skill, open_issues) for the skill with the most open issues, or None when none has any."""
        rows = self.run("select skill_name, open_issues from skills where open_issues > 0 "
                        "order by open_issues desc, skill_name limit 1;")
        return rows[0] if rows else None

    def issues(self, skill, status):
        """The skill's issues with that status ('all': any), oldest filed first."""
        sql = ("select id, title, coalesce(what_to_change, '') as what_to_change, status, "
               "date_filed, origin from issues where skill_name = ?")
        params = [skill]
        if status != "all":
            sql += " and status = ?"
            params.append(status)
        keys = ("id", "title", "what_to_change", "status", "date_filed", "origin")
        return [dict(zip(keys, r)) for r in self.run(sql + " order by date_filed, id;", *params)]

    def insert_issue(self, skill, title, what, origin, filed):
        """Insert one open issue; return its id. An unknown skill raises sqlite3.IntegrityError."""
        with self._connect() as cn:
            return cn.execute("insert into issues (skill_name, title, what_to_change, status, date_filed, origin) "
                              "values (?, ?, ?, 'open', ?, ?);", (skill, title, what, filed, origin)).lastrowid

    def close_issue(self, issue_id, at):
        """Close one issue, stamping closed_at; False when there is no such id."""
        with self._connect() as cn:
            return cn.execute("update issues set status = 'closed', closed_at = ? where id = ?;",
                              (at.strftime(INSTANT), issue_id)).rowcount > 0

    def recount(self, skill, today):
        """open_issues = count(open), last_updated = today; return the new count, or None for no such skill."""
        with self._connect() as cn:
            changed = cn.execute(
                "update skills set open_issues = (select count(*) from issues where skill_name = ? and status = 'open'), "
                "last_updated = ? where skill_name = ?;", (skill, today, skill)).rowcount
            if not changed:
                return None
            return cn.execute("select open_issues from skills where skill_name = ?;", (skill,)).fetchone()[0]

    def upsert_run(self, skill, session, started, scores, notes, today):
        """One row per (session, skill): insert it, or replace its start, scores, notes and scored_on."""
        cols = ", ".join(DIMENSIONS)
        sets = ", ".join(f"{d} = excluded.{d}" for d in DIMENSIONS)
        self.run(f"insert into runs (skill_name, session_id, run_started, {cols}, notes, scored_on) "
                 f"values (?, ?, ?, {', '.join('?' * len(DIMENSIONS))}, ?, ?) "
                 f"on conflict (session_id, skill_name) do update set run_started = excluded.run_started, "
                 f"{sets}, notes = excluded.notes, scored_on = excluded.scored_on;",
                 skill, session, started.strftime(INSTANT), *scores, notes, today)

    def runs(self, skill):
        """The skill's runs, newest first: (run_started, session_id, the 5 scores, notes, scored_on)."""
        return self.run(f"select run_started, session_id, {', '.join(DIMENSIONS)}, coalesce(notes, ''), scored_on "
                        "from runs where skill_name = ? order by run_started desc;", skill)

    def last_fix(self, skill):
        """(latest closed_at, the ids closed in the 10 minutes up to it), or None when no issue was closed."""
        closed = self.run("select max(closed_at) from issues "
                          "where skill_name = ? and status = 'closed' and closed_at is not null;", skill)
        fix_at = closed[0][0]
        if fix_at is None:
            return None
        since = (datetime.datetime.strptime(fix_at, INSTANT) - FIX_WINDOW).strftime(INSTANT)
        ids = [r[0] for r in self.run("select id from issues where skill_name = ? and status = 'closed' "
                                      "and closed_at >= ? order by id;", skill, since)]
        return fix_at, ids

    def skill_names(self):
        """Every skill name with a row."""
        return {r[0] for r in self.run("select skill_name from skills;")}

    def upsert_skill(self, name, what, source, today):
        """Refresh a skill's what_it_does and source, or add it (stage 'live', open_issues 0) and return True."""
        with self._connect() as cn:
            if cn.execute("update skills set what_it_does = ?, source = ? where skill_name = ?;",
                          (what, source, name)).rowcount > 0:
                return False
            cn.execute("insert into skills (skill_name, what_it_does, stage, open_issues, last_updated, source) "
                       "values (?, ?, 'live', 0, ?, ?);", (name, what, today, source))
            return True

    # rename_skill, in order, in one transaction (any error rolls it all back):
    #   1. read old's row (none: KeyError) and new's (when that is old's own row: ValueError)
    #   2. no row named new: insert one, a copy of old's row (every column); the foreign keys need it first
    #   3. move old's issues to new (ids unchanged)
    #   4. delete old's runs for a session new already has a run for
    #   5. move old's other runs to new
    #   6. delete old's row
    #   7. recount new's open issues; last_updated = today
    def rename_skill(self, old, new, today):
        """Move old's issues and runs to new and delete old's row: {'issues', 'runs', 'runs_dropped', 'merged'}.
        A row named new is kept as it is (what_it_does, source, stage) and the move is a merge."""
        with self._connect() as cn:
            found = cn.execute("select skill_name from skills where skill_name = ?;", (old,)).fetchone()
            if found is None:
                raise KeyError(old)
            target = cn.execute("select skill_name from skills where skill_name = ?;", (new,)).fetchone()
            if target is not None and target[0] == found[0]:
                raise ValueError(f"{old} and {new} name the same skill")
            if target is None:
                cn.execute("insert into skills (skill_name, what_it_does, stage, open_issues, last_updated, source) "
                           "select ?, what_it_does, stage, open_issues, last_updated, source from skills "
                           "where skill_name = ?;", (new, old))
            issues = cn.execute("update issues set skill_name = ? where skill_name = ?;", (new, old)).rowcount
            dropped = cn.execute("delete from runs where skill_name = ? and session_id in "
                                 "(select session_id from runs where skill_name = ?);", (old, new)).rowcount
            runs = cn.execute("update runs set skill_name = ? where skill_name = ?;", (new, old)).rowcount
            cn.execute("delete from skills where skill_name = ?;", (old,))
            cn.execute("update skills set open_issues = (select count(*) from issues where skill_name = ? "
                       "and status = 'open'), last_updated = ? where skill_name = ?;", (new, today, new))
        return {"issues": issues, "runs": runs, "runs_dropped": dropped, "merged": target is not None}
