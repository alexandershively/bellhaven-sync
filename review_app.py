import html
import json
from fastapi import FastAPI, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from config import DB_PATH
from db import get_conn, init_db, now_iso
from pipeline import run_apply, run_sync

app = FastAPI(title="Bellhaven CRM Reconciliation Review")


@app.on_event("startup")
def on_startup():
    init_db(DB_PATH)


@app.get("/", response_class=HTMLResponse)
def index(status: str = "pending"):
    valid_statuses = ("pending", "approved", "rejected", "applied", "failed", "all")
    if status not in valid_statuses:
        status = "pending"

    with get_conn(DB_PATH) as conn:
        counts = {r["status"]: r["cnt"] for r in conn.execute("SELECT status, COUNT(*) AS cnt FROM proposals GROUP BY status").fetchall()}
        rows = conn.execute("SELECT * FROM proposals ORDER BY id ASC").fetchall() if status == "all" else conn.execute("SELECT * FROM proposals WHERE status = ? ORDER BY id ASC", (status,)).fetchall()
        last_run = conn.execute("SELECT * FROM run_audit ORDER BY id DESC LIMIT 1").fetchone()

    tabs_html = []
    for s in valid_statuses:
        cnt = sum(counts.values()) if s == "all" else counts.get(s, 0)
        active = "background:#2E5D50;color:#fff;font-weight:bold;" if s == status else "background:#e5e7eb;color:#111;"
        tabs_html.append(f'<a href="/?status={s}" style="padding:8px 14px;border-radius:6px;text-decoration:none;margin-right:6px;{active}">{s.title()} ({cnt})</a>')

    cards_html = []
    for r in rows:
        cur_pretty = html.escape(json.dumps(json.loads(r["current_json"]), indent=2))
        prop_pretty = html.escape(json.dumps(json.loads(r["proposed_json"]), indent=2))
        ev_pretty = html.escape(json.dumps(json.loads(r["evidence_json"]), indent=2))
        actions = ""
        if r["status"] in ("pending", "rejected", "approved"):
            actions = f"""
            <div style="margin-top:12px;display:flex;gap:8px;">
              <form method="post" action="/decide"><input type="hidden" name="proposal_id" value="{r['id']}"><input type="hidden" name="decision" value="approved"><input type="hidden" name="redirect_status" value="{status}"><button type="submit" style="background:#16a34a;color:#fff;border:none;padding:8px 16px;border-radius:5px;cursor:pointer;">Approve</button></form>
              <form method="post" action="/decide"><input type="hidden" name="proposal_id" value="{r['id']}"><input type="hidden" name="decision" value="rejected"><input type="hidden" name="redirect_status" value="{status}"><button type="submit" style="background:#dc2626;color:#fff;border:none;padding:8px 16px;border-radius:5px;cursor:pointer;">Reject</button></form>
            </div>"""

        cards_html.append(f"""
        <div style="background:#fff;border:1px solid #d1d5db;border-radius:8px;padding:16px;margin-bottom:16px;">
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <div><span style="font-size:12px;background:#fef3c7;color:#92400e;padding:2px 8px;border-radius:4px;margin-right:6px;">{html.escape(r['category'])}</span><span style="font-size:12px;background:#e0e7ff;color:#1e40af;padding:2px 8px;border-radius:4px;margin-right:6px;">{html.escape(r['action_type'])}</span><strong>{html.escape(r['title'])}</strong></div>
            <span style="font-size:12px;color:#4b5563;">Status: <strong>{html.escape(r['status'])}</strong></span>
          </div>
          <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:12px;margin-top:12px;">
            <div><div style="font-size:12px;font-weight:bold;margin-bottom:4px;">Current CRM</div><pre style="background:#f9fafb;padding:8px;border-radius:4px;overflow:auto;font-size:12px;">{cur_pretty}</pre></div>
            <div><div style="font-size:12px;font-weight:bold;margin-bottom:4px;">Proposed Change</div><pre style="background:#f0fdf4;padding:8px;border-radius:4px;overflow:auto;font-size:12px;">{prop_pretty}</pre></div>
            <div><div style="font-size:12px;font-weight:bold;margin-bottom:4px;">Supporting Evidence</div><pre style="background:#f9fafb;padding:8px;border-radius:4px;overflow:auto;font-size:12px;">{ev_pretty}</pre></div>
          </div>{actions}
        </div>""")

    audit_banner = f"<div style='background:#ecfdf5;border:1px solid #a7f3d0;padding:10px 14px;border-radius:6px;margin-bottom:16px;font-size:13px;'>Last sync ({last_run['finished_at']}): Web={last_run['web_count']}, CRM={last_run['crm_count']}, Confident={last_run['confident_count']}, New={last_run['new_proposals']}, Skipped Decided={last_run['skipped_decided']}</div>" if last_run else ""

    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Bellhaven CRM Review</title></head>
    <body style="font-family:system-ui,sans-serif;background:#f3f4f6;margin:0;padding:24px;"><div style="max-width:1200px;margin:0 auto;">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px;">
        <h1 style="margin:0;color:#2E5D50;">Bellhaven CRM Reconciliation</h1>
        <div style="display:flex;gap:10px;">
          <form method="post" action="/sync"><button type="submit" style="padding:10px 16px;border-radius:6px;border:1px solid #2E5D50;background:#fff;color:#2E5D50;cursor:pointer;">Run Sync</button></form>
          <form method="post" action="/apply"><button type="submit" style="padding:10px 16px;border-radius:6px;border:none;background:#2E5D50;color:#fff;cursor:pointer;">Apply Approved ({counts.get('approved', 0)})</button></form>
        </div>
      </div>{audit_banner}<div style="margin-bottom:18px;">{''.join(tabs_html)}</div>{''.join(cards_html) or '<p style="color:#6b7280;">No items in this view.</p>'}
    </div></body></html>"""


@app.post("/decide")
def decide(proposal_id: int = Form(...), decision: str = Form(...), redirect_status: str = Form("pending")):
    if decision in ("approved", "rejected"):
        with get_conn(DB_PATH) as conn:
            conn.execute("UPDATE proposals SET status = ?, decided_at = ?, updated_at = ? WHERE id = ?", (decision, now_iso(), now_iso(), proposal_id))
    return RedirectResponse(url=f"/?status={redirect_status}", status_code=303)


@app.post("/sync")
def trigger_sync():
    run_sync(DB_PATH)
    return RedirectResponse(url="/?status=pending", status_code=303)


@app.post("/apply")
def trigger_apply():
    run_apply(DB_PATH)
    return RedirectResponse(url="/?status=applied", status_code=303)
