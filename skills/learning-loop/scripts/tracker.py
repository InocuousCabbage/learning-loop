#!/usr/bin/env python3
"""Skill Tracker helper - read/write the Skills and Issues tables.

Shared by skillhub-log (capture) and learning-loop (apply+prove). Both skills
touch the same two tables, so the DB access lives in one place to keep the
schema knowledge from drifting between them.

Backend: SQLite by default; SQL Server when config.json or SKILL_TRACKER_CONN
says so. tracker_config.py reads <config>/skill-tracker/config.json and picks
the store; each store holds its own SQL, always with ? parameters, so
user-supplied text (a title with quotes, semicolons, or a DROP) is always
data, never SQL. The SQL Server store (store_sqlserver.py) says how it connects.

Dates (date_filed, last_updated) are the caller's LOCAL date, passed in
explicitly - GETDATE() on Azure SQL is UTC, which would stamp tomorrow's
date on anything filed in the evening.

Every issue has an origin: correction (the person corrected the agent, the default)
or friction (an agent ran into trouble running the skill, found by skillhub-log).

Held items are agent trouble waiting for the person's OK. They live in local files,
<config>/skill-tracker/pending/<session-id>.json (<config> = CLAUDE_CONFIG_DIR or
~/.claude), one per session, so parallel sessions never write the same file. The
tracker DB only ever holds issues the person approved.

Commands:
  tracker.py skills [--json]                     every skill: name, open_issues, stage
  tracker.py skill-exists <name>                 exit 0 (and print its source) if the row exists, 1 if not;
                                                  a plugin named in config.json's own_plugins adds working_copy=<path>
  tracker.py rename-skill <old> <new>            move old's issues and runs to new, then delete old's row;
                                                  merges into new when it has a row (new's duplicate runs win)
  tracker.py highest-open                         the skill with the most open issues
  tracker.py issues <skill> [--status open|all]  that skill's issues (default: open only), with origin
  tracker.py file-issue <skill> --title T --what W [--origin correction|friction] [--date YYYY-MM-DD]
  tracker.py close-issue <id>                     set one issue to closed (stamps closed_at, UTC)
  tracker.py recount <skill>                      open_issues = count(open); last_updated = today
  tracker.py ping                                 verify the connection
  tracker.py hold <skill> --title T --what W --evidence E --session ID
                                                  hold agent trouble for the person's OK (a local file)
  tracker.py held [--json | --dropped]            every held item, all sessions, oldest first;
                                                  --dropped: what the person declined, per session
  tracker.py file-held <id>...                    file held items as origin=friction, remove them, recount
  tracker.py drop-held <id>...                    drop held items; that session will not hold them again
  tracker.py record-run <skill> --session ID --started ISO8601 --trigger S --steps S --refs S
             --exec S --output S --notes TEXT      upsert one scored run (each S is 1-10 or na)
  tracker.py runs <skill> [--json]                that skill's scored runs, newest first
  tracker.py trend <skill>                        its runs before vs after the last closed fix

A run is one skill in one session, scored by skillhub-log on the 5-dimension rubric
(trigger, step coverage, reference accuracy, execution quality, output match), 1-10
each, NULL where a dimension does not apply. Run and close times are UTC instants, so
trend splits exactly on the moment a fix was closed.

SQLite needs only Python. SQL Server needs pyodbc, the Microsoft ODBC Driver 18
for SQL Server, and the az CLI (unless SKILL_TRACKER_CONN is set).
"""
import argparse
import datetime
import glob
import json
import os
import re
import sqlite3
import sys
import tempfile

import tracker_config
from tracker_config import DIMENSIONS, config_dir, fail

ORIGINS = ("correction", "friction")
TREND_POINTS = 5  # a change of this many percentage points or more is MOVED or REGRESSED


def today():
    return datetime.date.today().isoformat()


def utc_now():
    """Now as a naive UTC datetime, whole seconds (DATETIME2(0) columns)."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None, microsecond=0)


def cmd_ping(a):
    n_skills, n_issues = tracker_config.store().counts()
    print(f"ok, {n_skills} skills, {n_issues} issues")


def cmd_skills(a):
    rows = tracker_config.store().skills(int(a.min))
    if a.json:
        print(json.dumps(rows, indent=2))
    else:
        for r in rows:
            print(f"{r['skill_name']}\t{r['open_issues']}\t{r['stage']}")


def cmd_skill_exists(a):
    source = tracker_config.store().skill_source(a.skill)
    if source is not None:
        # A plugin the person owns: name its working copy, where a fix to the skill is made.
        path = (tracker_config.own_plugin_path(tracker_config.load_config(), source[len("plugin:"):])
                if source.startswith("plugin:") else None)
        print(f"exists\tsource={source}" + (f"\tworking_copy={path}" if path else "")); sys.exit(0)
    print("absent"); sys.exit(1)


def cmd_rename_skill(a):
    if a.old.casefold() == a.new.casefold():  # skill names ignore case
        print(f"{a.old} and {a.new} are the same name", file=sys.stderr); sys.exit(1)
    try:
        moved = tracker_config.store().rename_skill(a.old, a.new, today())
    except KeyError:
        print(f"no skill named {a.old}", file=sys.stderr); sys.exit(1)
    except ValueError:  # the database matched both names to one row (SQL Server also ignores trailing spaces)
        print(f"{a.old} and {a.new} are the same name", file=sys.stderr); sys.exit(1)
    line = f"renamed {a.old} -> {a.new}: {moved['issues']} issues, {moved['runs']} runs moved"
    if moved["merged"]:
        line += f" (merged into the existing row; {moved['runs_dropped']} duplicate runs dropped)"
    print(line)


def cmd_highest_open(a):
    top = tracker_config.store().highest_open()
    if not top:
        print("no skill has any open issues"); sys.exit(1)
    print(f"{top[0]}\t{top[1]}")


def cmd_issues(a):
    print(json.dumps(tracker_config.store().issues(a.skill, a.status), indent=2))


def cmd_file_issue(a):
    filed = a.date or today()
    try:
        datetime.date.fromisoformat(filed)
    except ValueError:
        print(f"ERROR: --date must be YYYY-MM-DD, got {filed!r}", file=sys.stderr); sys.exit(1)
    new_id = tracker_config.store().insert_issue(a.skill, a.title, a.what, a.origin, filed)
    print(f"filed issue id={new_id} against {a.skill}")


def cmd_close_issue(a):
    try:
        issue_id = int(a.id)
    except ValueError:
        print(f"no issue with id={a.id}", file=sys.stderr); sys.exit(1)
    if tracker_config.store().close_issue(issue_id, utc_now()):
        print(f"closed issue id={issue_id}")
    else:
        print(f"no issue with id={a.id}", file=sys.stderr); sys.exit(1)


def cmd_recount(a):
    n = tracker_config.store().recount(a.skill, today())
    if n is None:
        print(f"no skill named {a.skill}", file=sys.stderr); sys.exit(1)
    print(f"{a.skill} open_issues={n}, last_updated=today")


# --- Held items: agent trouble waiting for the person's OK (local files, never the DB) -----

SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*$")


def pending_dir():
    return os.path.join(tracker_config.tracker_dir(), "pending")


def item_key(skill, title):
    """Same skill and same title (case, spacing and a trailing full stop ignored) is the same item."""
    return f"{skill}|{' '.join(title.lower().split()).rstrip('.')}"


def project_of(session):
    """The projects folder holding this session's transcript, or '' when it cannot be found."""
    hits = glob.glob(os.path.join(config_dir(), "projects", "*", f"{session}.jsonl"))
    return os.path.basename(os.path.dirname(hits[0])) if hits else ""


def read_pending(path):
    """A pending file's content; raises ValueError when it is not one."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)  # a JSONDecodeError is a ValueError
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError("not a pending file")
    data.setdefault("dropped", [])
    data.setdefault("next", 1 + max([int(i["id"].rsplit("-", 1)[1]) for i in data["items"]] or [0]))
    return data


def write_pending(path, data):
    """Replace the file in one step; delete it once it holds nothing worth keeping."""
    if not data["items"] and not data["dropped"]:
        if os.path.exists(path):
            os.remove(path)
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def all_pending():
    """[(path, data)] for every readable pending file; an unreadable one is named on stderr and skipped."""
    found = []
    for path in sorted(glob.glob(os.path.join(pending_dir(), "*.json"))):
        try:
            found.append((path, read_pending(path)))
        except (OSError, ValueError) as e:
            print(f"skipping unreadable pending file {path}: {e}", file=sys.stderr)
    return found


def held_items():
    """Every held item, oldest first, each with its session and (internal) the path of its file."""
    items = [dict(item, session=data["session"], _path=path)
             for path, data in all_pending() for item in data["items"]]
    return sorted(items, key=lambda i: (i["held_on"], i["session"], int(i["id"].rsplit("-", 1)[1])))


def pick_held(ids):
    """The held items named by ids, each once; exits 1 naming any unknown id before anything changes."""
    by_id = {i["id"]: i for i in held_items()}
    ids = list(dict.fromkeys(ids))
    unknown = [i for i in ids if i not in by_id]
    if unknown:
        fail(f"no held item with id {', '.join(unknown)} (see `tracker.py held`)", 1)
    return [by_id[i] for i in ids]


def remove_held(item, drop):
    data = read_pending(item["_path"])
    data["items"] = [i for i in data["items"] if i["id"] != item["id"]]
    if drop:
        data["dropped"].append(item_key(item["skill"], item["title"]))
    write_pending(item["_path"], data)


def cmd_hold(a):
    if not SESSION_RE.match(a.session):
        fail(f"--session must be a session id (letters, digits, dashes), got {a.session!r}", 1)
    if tracker_config.store().skill_source(a.skill) is None:
        fail(f"no skill named {a.skill}; route to an existing skill row (run sync_skills.py if it is missing)", 1)
    path = os.path.join(pending_dir(), f"{a.session}.json")
    try:
        data = read_pending(path) if os.path.exists(path) else {
            "session": a.session, "project": project_of(a.session), "items": [], "dropped": [], "next": 1}
    except (OSError, ValueError) as e:
        fail(f"pending file {path} cannot be read ({e}); fix or remove it by hand", 1)
    key = item_key(a.skill, a.title)
    if key in data["dropped"]:
        print(f"skipped: already dropped for this session: {a.title}")
        return
    for item in data["items"]:
        if item_key(item["skill"], item["title"]) == key:
            print(f"skipped: already held as {item['id']}: {a.title}")
            return
    item_id = f"{a.session[:8]}-{data['next']}"
    data["next"] += 1
    data["items"].append({"id": item_id, "skill": a.skill, "title": a.title, "what": a.what,
                          "evidence": a.evidence, "held_on": today()})
    write_pending(path, data)
    print(f"held {item_id} against {a.skill}")


def cmd_held(a):
    if a.dropped:
        # What the person declined, per session: a re-sweep words its titles afresh, so the
        # model dedupes against these by meaning (the exact key only catches the same title).
        print(json.dumps([dict(zip(("skill", "title"), key.split("|", 1)), session=data["session"])
                          for _, data in all_pending() for key in data["dropped"]], indent=2, ensure_ascii=False))
        return
    items = [{k: v for k, v in i.items() if k != "_path"} for i in held_items()]
    if a.json:
        print(json.dumps(items, indent=2, ensure_ascii=False))
        return
    if not items:
        print("no held items")
        return
    for i in items:
        print(f"{i['id']}\t{i['skill']}\t{i['held_on']}\t{i['title']}\n\t{i['evidence']}")


def cmd_file_held(a):
    items = pick_held(a.ids)
    st = tracker_config.store()
    skills = []
    for item in items:
        new_id = st.insert_issue(item["skill"], item["title"], item["what"], "friction", today())
        remove_held(item, drop=False)
        print(f"filed issue id={new_id} against {item['skill']} (was held {item['id']})")
        if item["skill"] not in skills:
            skills.append(item["skill"])
    for skill in skills:
        print(f"{skill} open_issues={st.recount(skill, today())}")


def cmd_drop_held(a):
    for item in pick_held(a.ids):
        remove_held(item, drop=True)
        print(f"dropped {item['id']}: {item['title']}")


# --- Scored runs: skillhub-log's 5-dimension score of each skill run, and the trend ----------

def score_arg(text):
    """argparse type: 1-10, or 'na' (None) for a dimension that does not apply."""
    if text.lower() == "na":
        return None
    try:
        n = int(text)
    except ValueError:
        n = 0
    if not 1 <= n <= 10:
        raise argparse.ArgumentTypeError(f"a score is 1-10 or na, got {text!r}")
    return n


def utc_arg(text):
    """argparse type: an ISO 8601 instant (a trailing Z is fine), as a naive UTC datetime."""
    try:
        t = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"--started must be ISO 8601, got {text!r}")
    if t.tzinfo is not None:
        t = t.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return t.replace(microsecond=0)


def pct(scores):
    """(total, max, percent) over the scored dimensions; percent is None when nothing is scored."""
    got = [s for s in scores if s is not None]
    total, top = sum(got), 10 * len(got)
    return total, top, (round(100 * total / top, 1) if top else None)


def fetch_runs(st, skill):
    """The skill's runs, newest first, each with total, max and pct."""
    keys = ("run_started", "session_id") + DIMENSIONS + ("notes", "scored_on")
    runs = []
    for r in st.runs(skill):
        d = dict(zip(keys, r))
        d["total"], d["max"], d["pct"] = pct([d[k] for k in DIMENSIONS])
        runs.append(d)
    return runs


def mean_pct(runs):
    return round(sum(r["pct"] for r in runs) / len(runs), 1)


def cmd_record_run(a):
    scores = [a.trigger, a.steps, a.refs, a.exec_, a.output]
    if not SESSION_RE.match(a.session):
        fail(f"--session must be a session id (letters, digits, dashes), got {a.session!r}", 1)
    if all(s is None for s in scores):
        fail("a run needs at least one score (all five were na)", 1)
    st = tracker_config.store()
    if st.skill_source(a.skill) is None:
        fail(f"no skill named {a.skill}", 1)
    st.upsert_run(a.skill, a.session, a.started, scores, a.notes, today())
    total, top, p = pct(scores)
    print(f"recorded {a.skill} run for session {a.session[:8]}: {total}/{top} ({p}%)")


def cmd_runs(a):
    runs = fetch_runs(tracker_config.store(), a.skill)
    if a.json:
        print(json.dumps(runs, indent=2, ensure_ascii=False))
        return
    if not runs:
        print(f"no runs recorded for {a.skill}")
        return
    for r in runs:
        dims = " ".join("-" if r[k] is None else str(r[k]) for k in DIMENSIONS)
        print(f"{r['run_started']}Z\t{r['session_id'][:8]}\t{r['total']}/{r['max']}\t{r['pct']}%\t[{dims}]")


def cmd_trend(a):
    st = tracker_config.store()
    runs = fetch_runs(st, a.skill)
    fix = st.last_fix(a.skill)
    if fix is None:
        print(f"{a.skill}: no fix closed yet; {len(runs)} runs" + (f", average {mean_pct(runs)}%" if runs else ""))
        return
    fix_at, ids = fix
    before = [r for r in runs if r["run_started"] < fix_at]
    after = [r for r in runs if r["run_started"] >= fix_at]
    head = f"{a.skill}: last fix closed {fix_at}Z (issues {', '.join(f'#{i}' for i in ids)})"
    if not before or not after:
        print(f"{head}; before: {len(before)} runs, after: {len(after)} runs - not enough runs")
        return
    b, f = mean_pct(before), mean_pct(after)
    d = round(f - b, 1)
    verdict = f"MOVED +{d}" if d >= TREND_POINTS else f"REGRESSED {d}" if d <= -TREND_POINTS else f"FLAT {d:+}"
    print(f"{head}; before: {len(before)} runs, avg {b}%; after: {len(after)} runs, avg {f}% - {verdict}")


def main():
    # Titles and skill descriptions can carry non-ASCII; don't let a cp1252 console crash a print.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Read/write the Skill Tracker (Skills + Issues).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ping").set_defaults(func=cmd_ping)
    s = sub.add_parser("skills"); s.add_argument("--json", action="store_true")
    s.add_argument("--min", type=int, default=0, help="only skills with open_issues >= N (surfacing)")
    s.set_defaults(func=cmd_skills)
    s = sub.add_parser("skill-exists"); s.add_argument("skill"); s.set_defaults(func=cmd_skill_exists)
    s = sub.add_parser("rename-skill"); s.add_argument("old"); s.add_argument("new"); s.set_defaults(func=cmd_rename_skill)
    sub.add_parser("highest-open").set_defaults(func=cmd_highest_open)
    s = sub.add_parser("issues"); s.add_argument("skill"); s.add_argument("--status", default="open"); s.set_defaults(func=cmd_issues)
    s = sub.add_parser("file-issue"); s.add_argument("skill")
    s.add_argument("--title", required=True); s.add_argument("--what", required=True)
    s.add_argument("--origin", choices=ORIGINS, default="correction")
    s.add_argument("--date", default=""); s.set_defaults(func=cmd_file_issue)
    s = sub.add_parser("close-issue"); s.add_argument("id"); s.set_defaults(func=cmd_close_issue)
    s = sub.add_parser("recount"); s.add_argument("skill"); s.set_defaults(func=cmd_recount)
    s = sub.add_parser("hold"); s.add_argument("skill")
    s.add_argument("--title", required=True); s.add_argument("--what", required=True)
    s.add_argument("--evidence", required=True); s.add_argument("--session", required=True)
    s.set_defaults(func=cmd_hold)
    s = sub.add_parser("held"); s.add_argument("--json", action="store_true")
    s.add_argument("--dropped", action="store_true", help="what the person declined, per session (JSON)")
    s.set_defaults(func=cmd_held)
    s = sub.add_parser("file-held"); s.add_argument("ids", nargs="+"); s.set_defaults(func=cmd_file_held)
    s = sub.add_parser("drop-held"); s.add_argument("ids", nargs="+"); s.set_defaults(func=cmd_drop_held)
    s = sub.add_parser("record-run"); s.add_argument("skill")
    s.add_argument("--session", required=True); s.add_argument("--started", required=True, type=utc_arg)
    for flag, dest in (("--trigger", "trigger"), ("--steps", "steps"), ("--refs", "refs"),
                       ("--exec", "exec_"), ("--output", "output")):
        s.add_argument(flag, dest=dest, required=True, type=score_arg)
    s.add_argument("--notes", default=""); s.set_defaults(func=cmd_record_run)
    s = sub.add_parser("runs"); s.add_argument("skill"); s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_runs)
    s = sub.add_parser("trend"); s.add_argument("skill"); s.set_defaults(func=cmd_trend)
    a = ap.parse_args()
    try:
        a.func(a)
    except sqlite3.Error as e:  # the SQLite store raises; SqlServerStore reports its own errors
        detail = f"query failed: {e}"
        if a.cmd == "file-issue" and "FOREIGN KEY" in str(e):
            detail += f" (is there a skill named {a.skill}?)"
        fail(detail, 3)


if __name__ == "__main__":
    main()
