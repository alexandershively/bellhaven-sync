import argparse
import json
from config import BELLHAVEN_PARENT_ID, DB_PATH
from crm_client import CRMClient
from db import get_conn, init_db, now_iso, upsert_proposal
from matcher import reconcile
from scraper import scrape_communities

def run_sync(db_path: str = DB_PATH) -> dict:
    init_db(db_path)
    started = now_iso()
    web_locations = scrape_communities()
    client = CRMClient()
    crm_accounts = client.get_all_relevant_accounts(BELLHAVEN_PARENT_ID)
    result = reconcile(web_locations, crm_accounts)
    new_count = 0
    skipped_count = 0

    with get_conn(db_path) as conn:
        for p in result["proposals"]:
            outcome = upsert_proposal(
                conn=conn, proposal_key=p["proposal_key"], state_fingerprint=p["state_fingerprint"],
                category=p["category"], action_type=p["action_type"], target_account_id=p["target_account_id"],
                title=p["title"], current_obj=p["current"], proposed_obj=p["proposed"], evidence_obj=p["evidence"],
            )
            if outcome in ("inserted", "reopened_changed"):
                new_count += 1
            elif outcome == "skipped_decided":
                skipped_count += 1

        finished = now_iso()
        conn.execute(
            "INSERT INTO run_audit (started_at, finished_at, web_count, crm_count, confident_count, new_proposals, skipped_decided) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (started, finished, len(web_locations), len(crm_accounts), len(result["confident_matches"]), new_count, skipped_count),
        )

    summary = {"web_locations": len(web_locations), "crm_accounts": len(crm_accounts), "confident_matches": len(result["confident_matches"]), "new_proposals": new_count, "skipped_decided": skipped_count}
    print(json.dumps(summary, indent=2))
    return summary

def run_apply(db_path: str = DB_PATH) -> dict:
    init_db(db_path)
    client = CRMClient()
    applied = 0
    failed = 0

    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM proposals WHERE status = 'approved' AND applied_at IS NULL ORDER BY id ASC").fetchall()
        for row in rows:
            payload = json.loads(row["proposed_json"])
            try:
                if row["action_type"] == "POST":
                    resp = client.create_account(payload)
                elif row["action_type"] == "PATCH":
                    resp = client.update_account(row["target_account_id"], payload)
                elif row["action_type"] == "CHOW":
                    created = client.create_account(payload["step_1_create_new_account"])
                    new_id = created.get("account_id") or created.get("account", {}).get("account_id")
                    if not new_id:
                        raise ValueError(f"CHOW POST did not return account_id: {created}")
                    old_patch = dict(payload["step_2_patch_old_account"])
                    old_patch["chow_current_account"] = new_id
                    patched = client.update_account(row["target_account_id"], old_patch)
                    resp = {"created_new_account": created, "updated_old_account": patched}
                else:
                    raise ValueError(f"Unsupported action_type: {row['action_type']}")

                ts = now_iso()
                conn.execute("UPDATE proposals SET status = 'applied', applied_at = ?, updated_at = ?, api_response = ? WHERE id = ?", (ts, ts, json.dumps(resp), row["id"]))
                applied += 1
            except Exception as exc:
                ts = now_iso()
                conn.execute("UPDATE proposals SET status = 'failed', updated_at = ?, api_response = ? WHERE id = ?", (ts, str(exc), row["id"]))
                failed += 1

    summary = {"applied": applied, "failed": failed}
    print(json.dumps(summary, indent=2))
    return summary

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Bellhaven CRM Reconciliation Pipeline")
    parser.add_argument("command", choices=["sync", "apply"])
    parser.add_argument("--db", default=DB_PATH)
    args = parser.parse_args()
    run_sync(args.db) if args.command == "sync" else run_apply(args.db)
