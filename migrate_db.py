"""Safe, idempotent SQLite migration script for PrepDeployPortal."""

import os
import shutil
import sqlite3
from datetime import datetime, timezone

from config import Config


def _get_sqlite_path(db_uri: str | None = None) -> str:
    uri = db_uri or Config.SQLALCHEMY_DATABASE_URI
    if uri.startswith("sqlite:///"):
        return uri.replace("sqlite:///", "", 1)
    raise ValueError(f"Unsupported database URI for SQLite migration: {uri}")


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table});").fetchall()
    return {row[1] for row in rows}


def _add_column_if_missing(
    conn: sqlite3.Connection, table: str, column: str, ddl_type: str
) -> None:
    cols = _table_columns(conn, table)
    if cols and column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type};")


def run_migration(db_uri: str | None = None, create_backup: bool = True) -> None:
    """Safely migrate existing SQLite database tables and backfill assignments."""
    db_path = _get_sqlite_path(db_uri)
    if db_path == ":memory:":
        return

    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    if create_backup and os.path.exists(db_path):
        shutil.copy2(db_path, f"{db_path}.bak")

    conn = sqlite3.connect(db_path)
    try:
        # 1. Extend existing tables safely
        _add_column_if_missing(conn, "client_accounts", "industry_domain", "VARCHAR(120) NOT NULL DEFAULT 'Enterprise Technology'")
        _add_column_if_missing(conn, "client_accounts", "target_role", "VARCHAR(120) NOT NULL DEFAULT 'Backend Developer'")
        _add_column_if_missing(conn, "client_accounts", "critical_skills", "TEXT NOT NULL DEFAULT '[]'")
        _add_column_if_missing(conn, "client_accounts", "learning_prerequisites", "TEXT NOT NULL DEFAULT ''")
        _add_column_if_missing(conn, "client_accounts", "workflow_description", "TEXT NOT NULL DEFAULT ''")
        _add_column_if_missing(conn, "client_accounts", "capacity", "INTEGER NOT NULL DEFAULT 10")
        _add_column_if_missing(conn, "client_accounts", "priority", "INTEGER NOT NULL DEFAULT 1")
        _add_column_if_missing(conn, "client_accounts", "is_active", "BOOLEAN NOT NULL DEFAULT 1")

        _add_column_if_missing(conn, "client_assignments", "assignment_source", "VARCHAR(30) NOT NULL DEFAULT 'ADMIN_OVERRIDE'")
        _add_column_if_missing(conn, "client_assignments", "matching_score", "FLOAT")
        _add_column_if_missing(conn, "client_assignments", "assignment_reason", "TEXT NOT NULL DEFAULT ''")

        _add_column_if_missing(conn, "learning_plans", "client_account_id", "INTEGER")
        _add_column_if_missing(conn, "learning_plans", "assignment_id", "INTEGER")
        _add_column_if_missing(conn, "learning_plans", "progress", "INTEGER NOT NULL DEFAULT 0")

        _add_column_if_missing(conn, "assessment_attempts", "client_account_id", "INTEGER")
        _add_column_if_missing(conn, "assessment_attempts", "assignment_id", "INTEGER")
        _add_column_if_missing(conn, "assessment_attempts", "status", "VARCHAR(20) NOT NULL DEFAULT 'COMPLETED'")
        _add_column_if_missing(conn, "assessment_attempts", "completed_at", "DATETIME")

        _add_column_if_missing(conn, "mock_interviews", "client_account_id", "INTEGER")
        _add_column_if_missing(conn, "mock_interviews", "assignment_id", "INTEGER")
        _add_column_if_missing(conn, "mock_interviews", "ai_suggested_score", "FLOAT")
        _add_column_if_missing(conn, "mock_interviews", "trainer_feedback", "TEXT NOT NULL DEFAULT ''")
        _add_column_if_missing(conn, "mock_interviews", "status", "VARCHAR(20) NOT NULL DEFAULT 'COMPLETED'")
        _add_column_if_missing(conn, "mock_interviews", "updated_at", "DATETIME")
        _add_column_if_missing(conn, "mock_interviews", "scheduled_at", "DATETIME")
        _add_column_if_missing(conn, "mock_interviews", "completed_at", "DATETIME")
        _add_column_if_missing(conn, "mock_interviews", "evaluation_published_at", "DATETIME")

        _add_column_if_missing(conn, "associate_profiles", "assignment_status", "VARCHAR(30) NOT NULL DEFAULT 'UNASSIGNED'")
        _add_column_if_missing(conn, "associate_profiles", "experience_years", "FLOAT NOT NULL DEFAULT 1.0")

        _add_column_if_missing(conn, "notification_records", "text_body", "TEXT NOT NULL DEFAULT ''")
        _add_column_if_missing(conn, "notification_records", "attachment_path", "VARCHAR(255)")
        _add_column_if_missing(conn, "notification_records", "associate_id", "INTEGER")
        _add_column_if_missing(conn, "notification_records", "assignment_id", "INTEGER")
        _add_column_if_missing(conn, "notification_records", "assessment_id", "INTEGER")
        _add_column_if_missing(conn, "notification_records", "max_retries", "INTEGER NOT NULL DEFAULT 3")
        _add_column_if_missing(conn, "notification_records", "next_retry_at", "DATETIME")

        _add_column_if_missing(conn, "automation_events", "associate_name", "VARCHAR(120) NOT NULL DEFAULT ''")
        _add_column_if_missing(conn, "automation_events", "client_name", "VARCHAR(120) NOT NULL DEFAULT ''")
        _add_column_if_missing(conn, "automation_events", "trainer_name", "VARCHAR(120) NOT NULL DEFAULT ''")
        _add_column_if_missing(conn, "automation_events", "compatibility_score", "FLOAT")

        _add_column_if_missing(conn, "readiness_reports", "overall_score", "FLOAT NOT NULL DEFAULT 0.0")
        _add_column_if_missing(conn, "readiness_reports", "dimension_scores_json", "TEXT NOT NULL DEFAULT '{}'")
        _add_column_if_missing(conn, "readiness_reports", "missing_evidence_json", "TEXT NOT NULL DEFAULT '[]'")
        _add_column_if_missing(conn, "readiness_reports", "critical_risks_json", "TEXT NOT NULL DEFAULT '[]'")
        _add_column_if_missing(conn, "readiness_reports", "confidence_level", "VARCHAR(30) NOT NULL DEFAULT 'INSUFFICIENT_EVIDENCE'")
        _add_column_if_missing(conn, "readiness_reports", "calculation_reason", "TEXT NOT NULL DEFAULT ''")
        _add_column_if_missing(conn, "readiness_reports", "explanation", "TEXT NOT NULL DEFAULT ''")
        _add_column_if_missing(conn, "readiness_reports", "config_version", "INTEGER NOT NULL DEFAULT 1")

        # 2. Rebuild mock_interviews if legacy score has NOT NULL constraint
        mi_info = conn.execute("PRAGMA table_info(mock_interviews);").fetchall()
        score_col = next((c for c in mi_info if c[1] == "score"), None)
        if score_col and score_col[3] == 1:
            conn.execute("PRAGMA foreign_keys=OFF;")
            conn.execute(
                """
                CREATE TABLE mock_interviews_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    associate_id INTEGER NOT NULL,
                    trainer_id INTEGER NOT NULL,
                    client_account_id INTEGER,
                    assignment_id INTEGER,
                    questions_json TEXT NOT NULL,
                    responses_json TEXT NOT NULL DEFAULT '[]',
                    score FLOAT,
                    ai_suggested_score FLOAT,
                    trainer_notes TEXT NOT NULL DEFAULT '',
                    trainer_feedback TEXT NOT NULL DEFAULT '',
                    ai_feedback TEXT NOT NULL DEFAULT '',
                    ai_provider VARCHAR(50) NOT NULL DEFAULT 'demo-fallback',
                    status VARCHAR(20) NOT NULL DEFAULT 'DRAFT',
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL,
                    scheduled_at DATETIME,
                    completed_at DATETIME,
                    evaluation_published_at DATETIME
                );
                """
            )
            conn.execute(
                """
                INSERT INTO mock_interviews_new (
                    id, associate_id, trainer_id, client_account_id, assignment_id,
                    questions_json, responses_json, score, ai_suggested_score,
                    trainer_notes, trainer_feedback, ai_feedback, ai_provider,
                    status, created_at, updated_at, scheduled_at, completed_at, evaluation_published_at
                )
                SELECT
                    id, associate_id, trainer_id, client_account_id, assignment_id,
                    questions_json, responses_json, score, ai_suggested_score,
                    trainer_notes, trainer_feedback, ai_feedback, ai_provider,
                    status, created_at, COALESCE(updated_at, created_at), scheduled_at, completed_at, evaluation_published_at
                FROM mock_interviews;
                """
            )
            conn.execute("DROP TABLE mock_interviews;")
            conn.execute("ALTER TABLE mock_interviews_new RENAME TO mock_interviews;")
            conn.execute("PRAGMA foreign_keys=ON;")

        # 3. Backfill active client_assignments for existing profiles if missing
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table';"
            ).fetchall()
        }
        if "client_assignments" not in tables and "associate_profiles" in tables:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS client_assignments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    associate_id INTEGER NOT NULL,
                    client_account_id INTEGER NOT NULL,
                    assigned_by INTEGER NOT NULL,
                    status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE',
                    assignment_source VARCHAR(30) NOT NULL DEFAULT 'ADMIN_OVERRIDE',
                    matching_score FLOAT,
                    assignment_reason TEXT NOT NULL DEFAULT '',
                    assigned_at DATETIME NOT NULL,
                    ended_at DATETIME
                );
                """
            )
            tables.add("client_assignments")
        if "associate_profiles" in tables and "users" in tables and "client_assignments" in tables:
            admin_row = conn.execute(
                "SELECT id FROM users WHERE role = 'ADMIN' ORDER BY id ASC LIMIT 1;"
            ).fetchone()
            if admin_row:
                admin_id = admin_row[0]
                now_iso = datetime.now(timezone.utc).isoformat()
                profiles = conn.execute(
                    "SELECT id, account_id FROM associate_profiles WHERE account_id IS NOT NULL;"
                ).fetchall()
                for prof_id, acc_id in profiles:
                    existing = conn.execute(
                        "SELECT id FROM client_assignments WHERE associate_id = ? AND status = 'ACTIVE';",
                        (prof_id,),
                    ).fetchone()
                    if not existing:
                        conn.execute(
                            """
                            INSERT INTO client_assignments (associate_id, client_account_id, assigned_by, status, assigned_at)
                            VALUES (?, ?, ?, 'ACTIVE', ?);
                            """,
                            (prof_id, acc_id, admin_id, now_iso),
                        )

        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    run_migration()
    print("Migration completed successfully.")
