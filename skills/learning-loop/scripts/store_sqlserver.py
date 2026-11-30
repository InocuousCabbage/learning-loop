#!/usr/bin/env python3
"""The Skill Tracker's Store on SQL Server / Azure SQL: the T-SQL behind each Store method.

tracker_config.store() returns a SqlServerStore when config.json says
"backend": "sqlserver" or SKILL_TRACKER_CONN is set. The schema is config.json's
"schema", skilltracker when it is not given.

Connection: the server, database and SQL login named in config.json, with the
password read at call time from the Key Vault vault and secret it names
(keyvault.vault, keyvault.secret) through the az CLI, so the caller needs an
`az login` with secret read on that vault. The password is never printed or
written to disk. SKILL_TRACKER_CONN (a full ODBC connection string) overrides
all of this when set.

Talks to SQL Server through pyodbc with ? parameters, so user-supplied text
(a title with quotes, semicolons, or a DROP) is always data, never SQL.
A store opens one connection, on its first statement, and keeps it until the
process ends, so callers keep the store they get. Retries that connect,
because the serverless database auto-pauses and rejects the first login
while it wakes up.

Requires pyodbc, the Microsoft ODBC Driver 18 for SQL Server, and (unless
SKILL_TRACKER_CONN is set) the az CLI.
"""
import os
import shutil
import subprocess
import time

from tracker_config import DIMENSIONS, config_path, fail

AZ_WINDOWS = r"C:\Program Files\Microsoft SDKs\Azure\CLI2\wbin\az.cmd"
CONNECT_ATTEMPTS = 4
CONNECT_WAIT_SECONDS = 20
REQUIRED = ("server", "database", "login")  # unless SKILL_TRACKER_CONN gives the whole connection string


def kv_password(cfg):
    kv = cfg.get("keyvault") if isinstance(cfg.get("keyvault"), dict) else {}
    vault, secret = kv.get("vault"), kv.get("secret")
    if not (vault and secret):
        fail(f'{config_path()}: backend sqlserver needs "keyvault": {{"vault": ..., "secret": ...}} '
             "for the SQL password, or set SKILL_TRACKER_CONN", 2)
    az = shutil.which("az") or (AZ_WINDOWS if os.path.exists(AZ_WINDOWS) else None)
    if not az:
        fail("the az CLI is not installed; it is needed to read the SQL password from Key Vault.", 2)
    r = subprocess.run([az, "keyvault", "secret", "show", "--vault-name", vault, "--name", secret,
                        "--query", "value", "-o", "tsv"], capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip():
        fail(f"could not read secret {secret} from {vault} (run `az login`; you need secret read "
             f"on the vault): {r.stderr.strip().splitlines()[-1] if r.stderr.strip() else 'empty value'}", 2)
    return r.stdout.strip()


def conn_str(cfg):
    cs = os.environ.get("SKILL_TRACKER_CONN")
    if cs:
        return cs
    pwd = kv_password(cfg).replace("}", "}}")
    return (f"Driver={{ODBC Driver 18 for SQL Server}};Server=tcp:{cfg['server']},1433;Database={cfg['database']};"
            f"Uid={cfg['login']};Pwd={{{pwd}}};Encrypt=yes;TrustServerCertificate=no")


class SqlServerStore:
    """The Store interface over pyodbc; cfg is config.json's content."""

    def __init__(self, cfg):
        if not os.environ.get("SKILL_TRACKER_CONN"):
            missing = [k for k in REQUIRED if not cfg.get(k)]
            if missing:
                fail(f'{config_path()}: backend sqlserver needs "{missing[0]}" '
                     f"({', '.join(REQUIRED)} are all needed unless SKILL_TRACKER_CONN is set)", 2)
        self.cfg = cfg
        self.schema = cfg.get("schema", "skilltracker")
        self._cn = None  # the one connection, opened by the first statement

    def connect(self):
        """The store's connection, opened on first use and reused after that."""
        if self._cn is not None:
            return self._cn
        try:
            import pyodbc
        except ImportError:
            fail("pyodbc is not installed (pip install pyodbc).", 2)
        cs = conn_str(self.cfg)
        for attempt in range(1, CONNECT_ATTEMPTS + 1):
            try:
                self._cn = pyodbc.connect(cs, autocommit=True, timeout=30)
                return self._cn
            except pyodbc.Error as e:
                if attempt == CONNECT_ATTEMPTS:
                    fail(f"connect failed after {attempt} attempts: {e}", 3)
                # Serverless auto-pause: the first login after idle fails while the DB resumes.
                time.sleep(CONNECT_WAIT_SECONDS)

    def run(self, sql, *params):
        """Execute one statement; return its rows (empty list if it returns none)."""
        return self._execute(sql, params, lambda cur: [tuple(r) for r in cur.fetchall()] if cur.description else [])

    def _execute(self, sql, params, read):
        """Execute one statement on the store's connection; return read(cursor)."""
        cn = self.connect()  # exits with a clear message if pyodbc, az, or the connection is missing
        import pyodbc
        try:
            cur = cn.cursor()
            cur.execute(sql, params)
            return read(cur)
        except pyodbc.Error as e:
            fail(f"query failed: {e}", 3)

    def counts(self):
        """(skills, issues)."""
        return self.run(f"select (select count(*) from {self.schema}.skills), "
                        f"(select count(*) from {self.schema}.issues);")[0]

    def skills(self, min_open):
        """Every skill with open_issues >= min_open, most open issues first, then by name."""
        return [{"skill_name": r[0], "open_issues": r[1], "stage": r[2], "source": r[3]} for r in self.run(
            f"select skill_name, open_issues, stage, source from {self.schema}.skills "
            "where open_issues >= ? order by open_issues desc, skill_name;", int(min_open))]

    def skill_source(self, name):
        """The skill's source ('unknown' when it has none), or None when there is no such skill."""
        rows = self.run(f"select coalesce(source, N'unknown') from {self.schema}.skills where skill_name = ?;", name)
        return rows[0][0] if rows else None

    def highest_open(self):
        """(skill, open_issues) for the skill with the most open issues, or None when none has any."""
        rows = self.run(f"select top 1 skill_name, open_issues from {self.schema}.skills where open_issues > 0 "
                        "order by open_issues desc, skill_name;")
        return rows[0] if rows else None

    def issues(self, skill, status):
        """The skill's issues with that status ('all': any), oldest filed first."""
        sql = (f"select id, title, coalesce(what_to_change, N'') as what_to_change, status, "
               f"convert(char(10), date_filed, 23) as date_filed, origin from {self.schema}.issues where skill_name = ?")
        params = [skill]
        if status != "all":
            sql += " and status = ?"
            params.append(status)
        keys = ("id", "title", "what_to_change", "status", "date_filed", "origin")
        return [dict(zip(keys, r)) for r in self.run(sql + " order by date_filed, id;", *params)]

    def insert_issue(self, skill, title, what, origin, filed):
        """Insert one open issue; return its id."""
        rows = self.run(f"insert into {self.schema}.issues (skill_name, title, what_to_change, status, date_filed, origin) "
                        "output inserted.id values (?, ?, ?, 'open', ?, ?);",
                        skill, title, what, filed, origin)
        return rows[0][0]

    def close_issue(self, issue_id, at):
        """Close one issue, stamping closed_at; False when there is no such id."""
        return bool(self.run(f"update {self.schema}.issues set status = 'closed', closed_at = ? output inserted.id where id = ?;",
                             at, issue_id))

    def recount(self, skill, today):
        """open_issues = count(open), last_updated = today; return the new count, or None for no such skill."""
        rows = self.run(
            f"update {self.schema}.skills set open_issues = (select count(*) from {self.schema}.issues "
            "where skill_name = ? and status = 'open'), last_updated = ? "
            "output inserted.open_issues where skill_name = ?;",
            skill, today, skill)
        return rows[0][0] if rows else None

    def upsert_run(self, skill, session, started, scores, notes, today):
        """One row per (session, skill): insert it, or replace its start, scores, notes and scored_on."""
        sets = ", ".join(f"{d} = ?" for d in DIMENSIONS)
        self.run(f"merge {self.schema}.runs as t using (select ? as session_id, ? as skill_name) as s "
                 "on t.session_id = s.session_id and t.skill_name = s.skill_name "
                 f"when matched then update set run_started = ?, {sets}, notes = ?, scored_on = ? "
                 f"when not matched then insert (skill_name, session_id, run_started, {', '.join(DIMENSIONS)}, "
                 "notes, scored_on) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
                 session, skill,
                 started, *scores, notes, today,
                 skill, session, started, *scores, notes, today)

    def runs(self, skill):
        """The skill's runs, newest first: (run_started, session_id, the 5 scores, notes, scored_on)."""
        return self.run(f"select convert(char(19), run_started, 126), session_id, {', '.join(DIMENSIONS)}, "
                        f"coalesce(notes, N''), convert(char(10), scored_on, 23) from {self.schema}.runs "
                        "where skill_name = ? order by run_started desc;", skill)

    def last_fix(self, skill):
        """(latest closed_at, the ids closed in the 10 minutes up to it), or None when no issue was closed."""
        closed = self.run(f"select convert(char(19), max(closed_at), 126) from {self.schema}.issues "
                          "where skill_name = ? and status = 'closed' and closed_at is not null;", skill)
        fix_at = closed[0][0] if closed and closed[0][0] else None
        if fix_at is None:
            return None
        ids = [r[0] for r in self.run(f"select id from {self.schema}.issues where skill_name = ? and status = 'closed' "
                                      "and closed_at >= dateadd(minute, -10, convert(datetime2(0), ?, 126)) order by id;",
                                      skill, fix_at)]
        return fix_at, ids

    def skill_names(self):
        """Every skill name with a row."""
        return {r[0] for r in self.run(f"select skill_name from {self.schema}.skills;")}

    def upsert_skill(self, name, what, source, today):
        """Refresh a skill's what_it_does and source, or add it (stage 'live', open_issues 0) and return True."""
        updated = self._execute(f"update {self.schema}.skills set what_it_does = ?, source = ? where skill_name = ?;",
                                (what, source, name), lambda cur: cur.rowcount)
        if updated > 0:  # an unknown count (-1) inserts: an existing row then fails loudly on the key
            return False
        self.run(f"insert into {self.schema}.skills "
                 "(skill_name, what_it_does, stage, open_issues, last_updated, source) "
                 "values (?, ?, 'live', 0, ?, ?);", name, what, today, source)
        return True

    # rename_skill, in order, in one transaction (pyodbc's manual-commit mode, committed once at the end):
    #   1. read old's row (none: KeyError) and new's (when that is old's own row: ValueError)
    #   2. no row named new: insert one, a copy of old's row (every column); the foreign keys need it first
    #   3. move old's issues to new (ids unchanged)
    #   4. delete old's runs for a session new already has a run for
    #   5. move old's other runs to new
    #   6. delete old's row
    #   7. recount new's open issues; last_updated = today (the recount statement above)
    # Any error rolls the whole transaction back (a failed statement then exits 3, as every statement does),
    # and the connection is left in autocommit, as it was. A rollback that fails too is named in an ERROR: line
    # and swallowed, so the first error still decides the exit; autocommit then stays off, so nothing left
    # open is committed, and closing the connection rolls it back.
    def rename_skill(self, old, new, today):
        """Move old's issues and runs to new and delete old's row: {'issues', 'runs', 'runs_dropped', 'merged'}.
        A row named new is kept as it is (what_it_does, source, stage) and the move is a merge."""
        cn = self.connect()
        import pyodbc
        try:
            cn.autocommit = False
            moved = self._rename(old, new, today)
            cn.commit()
        except BaseException as e:
            note = ""
            try:
                cn.rollback()
            except pyodbc.Error as r:
                note = f"the rollback failed too: {r}"
            else:
                cn.autocommit = True
            if isinstance(e, pyodbc.Error):  # turning autocommit off, or the commit, failed
                fail(f"query failed: {e}" + (f" ({note})" if note else ""), 3)
            if note and isinstance(e, SystemExit):  # a failed statement has already reported itself (exit 3)
                fail(note, 3)
            raise
        cn.autocommit = True
        return moved

    def _rename(self, old, new, today):
        """rename_skill's statements, on the store's connection inside the caller's transaction."""
        s = self.schema
        found = self.run(f"select skill_name from {s}.skills where skill_name = ?;", old)
        if not found:
            raise KeyError(old)
        target = self.run(f"select skill_name from {s}.skills where skill_name = ?;", new)
        if target and target[0][0] == found[0][0]:  # the collation matched new to old's own row
            raise ValueError(f"{old} and {new} name the same skill")
        if not target:
            self.run(f"insert into {s}.skills (skill_name, what_it_does, stage, open_issues, last_updated, source) "
                     f"select ?, what_it_does, stage, open_issues, last_updated, source from {s}.skills "
                     "where skill_name = ?;", new, old)
        rowcount = lambda cur: cur.rowcount  # noqa: E731
        issues = self._execute(f"update {s}.issues set skill_name = ? where skill_name = ?;", (new, old), rowcount)
        dropped = self._execute(f"delete from {s}.runs where skill_name = ? and session_id in "
                                f"(select session_id from {s}.runs where skill_name = ?);", (old, new), rowcount)
        runs = self._execute(f"update {s}.runs set skill_name = ? where skill_name = ?;", (new, old), rowcount)
        self.run(f"delete from {s}.skills where skill_name = ?;", old)
        self.recount(new, today)
        return {"issues": issues, "runs": runs, "runs_dropped": dropped, "merged": bool(target)}
