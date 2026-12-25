import json
import os
import sqlite3
from datetime import datetime, timezone

DEFAULT_DB_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "prep_deploy.db"
)


def get_db_path(db_path: str | None = None) -> str:
    """Resolve the SQLite database path from argument, env var, or default."""
    return db_path or os.environ.get("DATABASE_PATH", DEFAULT_DB_PATH)


def get_db_connection(db_path: str | None = None) -> sqlite3.Connection:
    """Create a SQLite connection with row factory and foreign keys enabled."""
    resolved_path = get_db_path(db_path)
    parent_dir = os.path.dirname(resolved_path)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)

    conn = sqlite3.connect(resolved_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str | None = None, seed: bool = True) -> None:
    """Initialize database tables and optionally seed sample data."""
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                required_technologies TEXT NOT NULL,
                pass_mark REAL NOT NULL DEFAULT 70.0,
                created_at TEXT NOT NULL
            );
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS associates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                skills TEXT NOT NULL,
                account_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (account_id) REFERENCES accounts (id)
            );
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS assessments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                associate_id INTEGER NOT NULL,
                total_questions INTEGER NOT NULL,
                correct_answers INTEGER NOT NULL,
                score REAL NOT NULL,
                submitted_answers TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (associate_id) REFERENCES associates (id)
            );
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS interviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                associate_id INTEGER NOT NULL,
                responses TEXT NOT NULL,
                score REAL NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (associate_id) REFERENCES associates (id)
            );
            """
        )

        conn.commit()

        if seed:
            seed_sample_data(conn)
    finally:
        conn.close()


def seed_sample_data(conn: sqlite3.Connection) -> None:
    """Insert beginner-friendly sample account and associate if tables are empty."""
    now = datetime.now(timezone.utc).isoformat()
    cursor = conn.cursor()

    account_count = cursor.execute("SELECT COUNT(*) FROM accounts;").fetchone()[0]
    if account_count == 0:
        sample_accounts = [
            (
                "FinTech Java Core",
                json.dumps(["Java", "Spring Boot", "REST API", "SQL", "Microservices"]),
                70.0,
                now,
            ),
            (
                "Cloud Commerce API",
                json.dumps(["Java", "Spring Boot", "REST API", "Microservices"]),
                75.0,
                now,
            ),
        ]
        cursor.executemany(
            """
            INSERT INTO accounts (name, required_technologies, pass_mark, created_at)
            VALUES (?, ?, ?, ?);
            """,
            sample_accounts,
        )
        conn.commit()

    associate_count = cursor.execute("SELECT COUNT(*) FROM associates;").fetchone()[0]
    if associate_count == 0:
        first_account = cursor.execute(
            "SELECT id FROM accounts ORDER BY id ASC LIMIT 1;"
        ).fetchone()
        if first_account:
            cursor.execute(
                """
                INSERT INTO associates (name, skills, account_id, created_at)
                VALUES (?, ?, ?, ?);
                """,
                (
                    "Aarav Sharma",
                    json.dumps(["Java", "SQL"]),
                    first_account["id"],
                    now,
                ),
            )
            conn.commit()
