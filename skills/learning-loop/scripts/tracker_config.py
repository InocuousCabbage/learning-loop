#!/usr/bin/env python3
"""Where the Skill Tracker keeps its settings, and which store (database) they choose.

Settings live in <config>/skill-tracker/config.json (<config> = CLAUDE_CONFIG_DIR or
~/.claude). Every key is optional; no file at all means the SQLite default.

  { "backend": "sqlserver",
    "server": "<host>", "database": "<db>", "login": "<sql login>", "schema": "skilltracker",
    "keyvault": { "vault": "<vault name>", "secret": "<secret name>" },
    "own_plugins": { "learning-loop": "C:/path/to/clone" } }

SKILL_TRACKER_CONN (a full ODBC connection string) chooses SQL Server whatever the
file says. A store's module is imported only once it is chosen, so the SQLite path
never loads pyodbc or looks for az.

A broken config (not JSON, an unknown backend, SQL Server without its names) is one
ERROR: line on stderr and exit 2.
"""
import json
import os
import sys

BACKENDS = ("sqlite", "sqlserver")
# The five score columns of the runs table, in the order upsert_run takes and runs returns them.
DIMENSIONS = ("trigger_score", "step_coverage", "reference_accuracy", "execution_quality", "output_match")


def fail(msg, code):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def config_dir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def tracker_dir():
    return os.path.join(config_dir(), "skill-tracker")


def config_path():
    return os.path.join(tracker_dir(), "config.json")


def load_config():
    """config.json as a dict; {} when there is no file."""
    path = config_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8-sig") as fh:  # -sig: a byte-order mark from a Windows editor is fine
            cfg = json.load(fh)
    except OSError as e:
        fail(f"cannot read {path}: {e}", 2)
    except ValueError as e:  # a JSONDecodeError is a ValueError
        fail(f"{path} is not valid JSON: {e}", 2)
    if not isinstance(cfg, dict):
        fail(f"{path} must hold one JSON object, {{...}}", 2)
    return cfg


def backend_name(cfg):
    """'sqlserver' when SKILL_TRACKER_CONN is set or the config says so; else 'sqlite'."""
    backend = cfg.get("backend", "sqlite")
    if backend not in BACKENDS:
        fail(f"{config_path()}: unknown backend {backend!r} (use {' or '.join(BACKENDS)})", 2)
    return "sqlserver" if os.environ.get("SKILL_TRACKER_CONN") else backend


def own_plugin_path(cfg, plugin):
    """The working copy config.json names for a plugin the person owns, or None."""
    own = cfg.get("own_plugins")
    return own.get(plugin) if isinstance(own, dict) else None


def store():
    """The Store that config.json (or SKILL_TRACKER_CONN) chooses. Each call makes a new one, so a
    command calls this once and keeps it: a SQL Server store holds one connection."""
    cfg = load_config()
    if backend_name(cfg) == "sqlserver":
        from store_sqlserver import SqlServerStore
        return SqlServerStore(cfg)
    from store_sqlite import SqliteStore
    return SqliteStore()
