import json
import sqlite3
from datetime import datetime, timezone
from config import DB_PATH


def get_conn(db_path: str = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: str = DB_PATH) -> None:
    with get_conn(db_path) as conn:
        conn.executescript(
            '''
            CREATE TABLE IF NOT EXISTS proposals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                proposal_key TEXT UNIQUE NOT NULL,
                state_fingerprint TEXT NOT NULL,
                category TEXT NOT NULL,
                action_type TEXT NOT NULL,
                target_account_id TEXT,
                title TEXT NOT NULL,
                current_json TEXT NOT NULL,
                proposed_json TEXT NOT NULL,
                evidence_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                decided_at TEXT,
                applied_at TEXT,
                api_response TEXT
            );

            CREATE TABLE IF NOT EXISTS run_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                web_count INTEGER NOT NULL,
                crm_count INTEGER NOT NULL,
                confident_count INTEGER NOT NULL,
                new_proposals INTEGER NOT NULL,
                skipped_decided INTEGER NOT NULL
            );
            '''
        )


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def upsert_proposal(
    conn: sqlite3.Connection,
    proposal_key: str,
    state_fingerprint: str,
    category: str,
    action_type: str,
    target_account_id: str | None,
    title: str,
    current_obj: dict,
    proposed_obj: dict,
    evidence_obj: dict,
) -> str:
    row = conn.execute(
        "SELECT id, status, state_fingerprint FROM proposals WHERE proposal_key = ?",
        (proposal_key,),
    ).fetchone()

    ts = now_iso()
    if row is None:
        conn.execute(
            '''
            INSERT INTO proposals (
                proposal_key, state_fingerprint, category, action_type,
                target_account_id, title, current_json, proposed_json,
                evidence_json, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
            ''',
            (
                proposal_key,
                state_fingerprint,
                category,
                action_type,
                target_account_id,
                title,
                json.dumps(current_obj, sort_keys=True),
                json.dumps(proposed_obj, sort_keys=True),
                json.dumps(evidence_obj, sort_keys=True),
                ts,
                ts,
            ),
        )
        return "inserted"

    # Idempotency guard: never re-open an approved, rejected, or applied item
    # unless the underlying source/CRM fingerprint actually changed.
    if row["status"] in ("approved", "rejected", "applied") and row["state_fingerprint"] == state_fingerprint:
        return "skipped_decided"

    if row["status"] == "pending":
        conn.execute(
            '''
            UPDATE proposals
            SET state_fingerprint = ?, current_json = ?, proposed_json = ?,
                evidence_json = ?, updated_at = ?
            WHERE id = ?
            ''',
            (
                state_fingerprint,
                json.dumps(current_obj, sort_keys=True),
                json.dumps(proposed_obj, sort_keys=True),
                json.dumps(evidence_obj, sort_keys=True),
                ts,
                row["id"],
            ),
        )
        return "updated_pending"

    # Underlying state changed after a prior decision -> re-queue for review
    conn.execute(
        '''
        UPDATE proposals
        SET state_fingerprint = ?, current_json = ?, proposed_json = ?,
            evidence_json = ?, status = 'pending', decided_at = NULL,
            applied_at = NULL, api_response = NULL, updated_at = ?
        WHERE id = ?
        ''',
        (
            state_fingerprint,
            json.dumps(current_obj, sort_keys=True),
            json.dumps(proposed_obj, sort_keys=True),
            json.dumps(evidence_obj, sort_keys=True),
            ts,
            row["id"],
        ),
    )
    return "reopened_changed"
