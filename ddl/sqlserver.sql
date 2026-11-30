-- Skill Tracker — schema skilltracker on SQL Server / Azure SQL
-- =================================================================
-- For a tracker on SQL Server instead of the default local SQLite file. Run it
-- once against your database, for example:
--   sqlcmd -S <server> -d <database> -U <login> -i ddl/sqlserver.sql
-- then point <config>/skill-tracker/config.json at it ("backend": "sqlserver");
-- the README says how. tracker.py reads and writes these tables. The schema is
-- skilltracker, the tracker's default; to use another name, change it here and
-- set "schema" in config.json.
--
-- Idempotent: safe to re-run. Creates the schema and tables if missing, and
-- adds the source column to a skills table created before it existed.
--
-- skills.source says where a skill comes from, which decides whether its
-- SKILL.md can be rewritten durably:
--   user            ~/.claude/skills/<name>   (ours; edits stick)
--   workflow        a saved workflow          (ours; edits stick)
--   org             synced from claude.ai     (re-synced; edits are overwritten)
--   plugin:<name>   an installed plugin       (edits are overwritten on update)
--   built-in        ships inside Claude Code  (no SKILL.md on disk)
--
-- issues.origin says how an issue was found:
--   correction      the person corrected the agent
--   friction        an agent ran into trouble running the skill (skillhub-log)
-- Rows filed before it existed read 'correction'.
--
-- issues.closed_at (UTC) is stamped by tracker.py close-issue. The runs table holds
-- skillhub-log's score of each skill run: one row per skill per session, 5 dimensions
-- 1-10 (NULL where one does not apply). tracker.py trend compares a skill's runs
-- before and after its latest closed fix.
--
-- GETDATE() is UTC on Azure SQL, so tracker.py always passes the caller's
-- local date explicitly; the date_filed default only covers manual inserts.
-- =================================================================

IF SCHEMA_ID(N'skilltracker') IS NULL
    EXEC (N'CREATE SCHEMA skilltracker AUTHORIZATION dbo');

IF OBJECT_ID(N'skilltracker.skills', N'U') IS NULL
CREATE TABLE skilltracker.skills (
    skill_name    NVARCHAR(255) NOT NULL,
    what_it_does  NVARCHAR(MAX) NULL,
    stage         NVARCHAR(16)  NULL,
    open_issues   INT           NOT NULL CONSTRAINT df_skills_open_issues DEFAULT 0,
    last_updated  DATE          NULL,
    source        NVARCHAR(64)  NULL,
    CONSTRAINT pk_skills PRIMARY KEY (skill_name),
    CONSTRAINT ck_skills_stage CHECK (stage IN ('planned', 'live'))
);

IF COL_LENGTH(N'skilltracker.skills', N'source') IS NULL
    ALTER TABLE skilltracker.skills ADD source NVARCHAR(64) NULL;

IF OBJECT_ID(N'skilltracker.issues', N'U') IS NULL
CREATE TABLE skilltracker.issues (
    id             BIGINT        IDENTITY(1,1) NOT NULL,
    skill_name     NVARCHAR(255) NOT NULL,
    title          NVARCHAR(MAX) NOT NULL,
    what_to_change NVARCHAR(MAX) NULL,
    status         NVARCHAR(16)  NOT NULL CONSTRAINT df_issues_status DEFAULT 'open',
    date_filed     DATE          NOT NULL CONSTRAINT df_issues_date_filed DEFAULT CAST(GETDATE() AS DATE),
    origin         NVARCHAR(16)  NOT NULL CONSTRAINT df_issues_origin DEFAULT 'correction',
    CONSTRAINT pk_issues PRIMARY KEY (id),
    CONSTRAINT ck_issues_status CHECK (status IN ('open', 'closed')),
    CONSTRAINT ck_issues_origin CHECK (origin IN ('correction', 'friction')),
    CONSTRAINT fk_issues_skill FOREIGN KEY (skill_name) REFERENCES skilltracker.skills (skill_name)
);

-- Adds origin to an issues table created before it existed. The CHECK goes through EXEC:
-- a batch cannot compile a reference to a column it adds.
IF COL_LENGTH(N'skilltracker.issues', N'origin') IS NULL
    ALTER TABLE skilltracker.issues ADD origin NVARCHAR(16) NOT NULL
        CONSTRAINT df_issues_origin DEFAULT 'correction' WITH VALUES;

IF NOT EXISTS (SELECT 1 FROM sys.check_constraints
               WHERE name = N'ck_issues_origin'
                 AND parent_object_id = OBJECT_ID(N'skilltracker.issues'))
    EXEC (N'ALTER TABLE skilltracker.issues ADD CONSTRAINT ck_issues_origin
           CHECK (origin IN (''correction'', ''friction''))');

IF COL_LENGTH(N'skilltracker.issues', N'closed_at') IS NULL
    ALTER TABLE skilltracker.issues ADD closed_at DATETIME2(0) NULL;

IF OBJECT_ID(N'skilltracker.runs', N'U') IS NULL
CREATE TABLE skilltracker.runs (
    id                 BIGINT        IDENTITY(1,1) NOT NULL,
    skill_name         NVARCHAR(255) NOT NULL,
    session_id         NVARCHAR(64)  NOT NULL,
    run_started        DATETIME2(0)  NOT NULL,
    trigger_score      TINYINT       NULL,
    step_coverage      TINYINT       NULL,
    reference_accuracy TINYINT       NULL,
    execution_quality  TINYINT       NULL,
    output_match       TINYINT       NULL,
    notes              NVARCHAR(MAX) NULL,
    scored_on          DATE          NOT NULL,
    CONSTRAINT pk_runs PRIMARY KEY (id),
    CONSTRAINT uq_runs_session_skill UNIQUE (session_id, skill_name),
    CONSTRAINT fk_runs_skill FOREIGN KEY (skill_name) REFERENCES skilltracker.skills (skill_name),
    CONSTRAINT ck_runs_scores CHECK (
        (trigger_score      IS NULL OR trigger_score      BETWEEN 1 AND 10) AND
        (step_coverage      IS NULL OR step_coverage      BETWEEN 1 AND 10) AND
        (reference_accuracy IS NULL OR reference_accuracy BETWEEN 1 AND 10) AND
        (execution_quality  IS NULL OR execution_quality  BETWEEN 1 AND 10) AND
        (output_match       IS NULL OR output_match       BETWEEN 1 AND 10)),
    CONSTRAINT ck_runs_some_score CHECK (COALESCE(trigger_score, step_coverage, reference_accuracy,
                                                  execution_quality, output_match) IS NOT NULL)
);

-- trend reads a skill's runs in time order.
IF NOT EXISTS (SELECT 1 FROM sys.indexes
               WHERE name = N'idx_runs_skill_started'
                 AND object_id = OBJECT_ID(N'skilltracker.runs'))
CREATE INDEX idx_runs_skill_started
    ON skilltracker.runs (skill_name, run_started);

-- Speeds up the tracker's hottest read: a skill's open issues.
IF NOT EXISTS (SELECT 1 FROM sys.indexes
               WHERE name = N'idx_issues_skill_status'
                 AND object_id = OBJECT_ID(N'skilltracker.issues'))
CREATE INDEX idx_issues_skill_status
    ON skilltracker.issues (skill_name, status);
