import hashlib
import json
import re
from difflib import SequenceMatcher
from config import BELLHAVEN_PARENT_ID

STREET_ABBREVS = {
    "road": "rd", "street": "st", "avenue": "ave", "boulevard": "blvd",
    "drive": "dr", "lane": "ln", "court": "ct", "parkway": "pkwy",
    "highway": "hwy", "north": "n", "south": "s", "east": "e", "west": "w",
    "northwest": "nw", "northeast": "ne", "southwest": "sw", "southeast": "se",
}

CARE_MAP = {
    "Short-Term Rehabilitation & Nursing": "Skilled Nursing",
    "Assisted Living": "Assisted Living",
    "Memory Support": "Memory Care",
}

def norm_text(val: str) -> str:
    s = (val or "").lower().strip()
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()

def norm_street(street: str) -> str:
    tokens = norm_text(street).split()
    return " ".join(STREET_ABBREVS.get(t, t) for t in tokens)

def norm_zip(z: str) -> str:
    return (z or "").strip()[:5]

def norm_phone(p: str) -> str:
    return re.sub(r"\D", "", p or "")[-10:]

def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, norm_text(a), norm_text(b)).ratio()

def make_hash(obj) -> str:
    raw = json.dumps(obj, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

def map_care_type(offerings: list[str]) -> str:
    if not offerings:
        return ""
    return CARE_MAP.get(offerings[0], offerings[0])

def primary_rank(acct: dict) -> tuple:
    return (
        1 if acct.get("status") == "Active" else 0,
        1 if acct.get("parent_id") == BELLHAVEN_PARENT_ID else 0,
        float(acct.get("lifetime_revenue") or 0),
        float(acct.get("outstanding_ar") or 0),
        -len(acct.get("account_id") or ""),
    )

def score_pair(web: dict, crm: dict) -> tuple[float, list[str]]:
    reasons: list[str] = []
    score = 0.0
    same_street = norm_street(web["street"]) == norm_street(crm.get("billing_street", "")) and bool(web["street"])
    same_city = norm_text(web["city"]) == norm_text(crm.get("billing_city", "")) and bool(web["city"])
    same_state = norm_text(web["state"]) == norm_text(crm.get("billing_state", "")) and bool(web["state"])
    same_zip = norm_zip(web["zip"]) == norm_zip(crm.get("billing_zip", "")) and bool(web["zip"])
    same_phone = norm_phone(web["phone"]) == norm_phone(crm.get("phone", "")) and len(norm_phone(web["phone"])) == 10
    name_sim = similarity(web["name"], crm.get("name", ""))

    if same_street and (same_city or same_zip):
        score += 0.60
        reasons.append("Exact normalized street + city/ZIP match")
    elif same_city and same_state and name_sim >= 0.78:
        score += 0.45
        reasons.append(f"Same city/state + strong name similarity ({name_sim:.2f})")

    if name_sim >= 0.85:
        score += 0.25
        reasons.append(f"Name similarity {name_sim:.2f}")
    elif name_sim >= 0.65:
        score += 0.12
        reasons.append(f"Partial name similarity {name_sim:.2f}")

    if same_phone:
        score += 0.15
        reasons.append("Exact phone match")

    return round(min(score, 1.0), 3), reasons

def reconcile(web_locations: list[dict], crm_accounts: list[dict]) -> dict:
    facilities = [a for a in crm_accounts if a["account_id"] != BELLHAVEN_PARENT_ID]
    matched_crm_ids: set[str] = set()
    confident_matches: list[dict] = []
    proposals: list[dict] = []

    for web in web_locations:
        candidates = []
        for acct in facilities:
            sc, reasons = score_pair(web, acct)
            if sc >= 0.55:
                candidates.append((sc, reasons, acct))
        candidates.sort(key=lambda x: (x[0], primary_rank(x[2])), reverse=True)

        if not candidates:
            proposed_payload = {
                "name": web["name"],
                "parent_id": BELLHAVEN_PARENT_ID,
                "billing_street": web["street"],
                "billing_city": web["city"],
                "billing_state": web["state"],
                "billing_zip": web["zip"],
                "care_type": map_care_type(web["care_offerings"]),
                "phone": web["phone"],
                "status": "Active",
                "note": f"Created from Bellhaven website directory ({web['source_url']}).",
            }
            proposals.append({
                "proposal_key": make_hash({"action": "CREATE", "slug": web["slug"], "patch": proposed_payload}),
                "state_fingerprint": make_hash({"web": web, "crm": None}),
                "category": "Missing CRM Account",
                "action_type": "POST",
                "target_account_id": None,
                "title": f"Create CRM Account: {web['name']}",
                "current": {},
                "proposed": proposed_payload,
                "evidence": {"reason": "Listed on Bellhaven website with no CRM match.", "web_location": web},
            })
            continue

        top_score, top_reasons, primary = candidates[0]
        matched_crm_ids.add(primary["account_id"])

        for dup_score, dup_reasons, dup_acct in candidates[1:]:
            if dup_acct["account_id"] in matched_crm_ids:
                continue
            if dup_acct.get("status") == "Inactive" and dup_acct.get("duplicate_of_account") == primary["account_id"]:
                matched_crm_ids.add(dup_acct["account_id"])
                continue
            matched_crm_ids.add(dup_acct["account_id"])
            existing_note = (dup_acct.get("note") or "").strip()
            dup_note = f"Duplicate of {primary['name']} ({primary['account_id']}) verified via {web['source_url']}."
            patch = {
                "status": "Inactive",
                "duplicate_of_account": primary["account_id"],
                "note": f"{existing_note} | {dup_note}".strip(" |"),
            }
            proposals.append({
                "proposal_key": make_hash({"action": "DUP", "id": dup_acct["account_id"], "patch": patch}),
                "state_fingerprint": make_hash({"web": web, "crm": dup_acct, "retained": primary["account_id"]}),
                "category": "Duplicate Account",
                "action_type": "PATCH",
                "target_account_id": dup_acct["account_id"],
                "title": f"Mark Duplicate Inactive: {dup_acct['name']} ({dup_acct['account_id']})",
                "current": {k: dup_acct.get(k) for k in ("name", "status", "duplicate_of_account", "lifetime_revenue", "note")},
                "proposed": patch,
                "evidence": {"score": dup_score, "signals": dup_reasons, "retained_account_id": primary["account_id"], "web_location": web},
            })

        wrong_parent = primary.get("parent_id") != BELLHAVEN_PARENT_ID
        rev = float(primary.get("lifetime_revenue") or 0)
        ar = float(primary.get("outstanding_ar") or 0)

        if wrong_parent and rev > 0 and ar > 0:
            if primary.get("chow_current_account"):
                confident_matches.append({"web": web, "crm": primary, "score": top_score, "signals": top_reasons + ["CHOW already linked"]})
                continue

            new_account_payload = {
                "name": web["name"],
                "parent_id": BELLHAVEN_PARENT_ID,
                "billing_street": web["street"],
                "billing_city": web["city"],
                "billing_state": web["state"],
                "billing_zip": web["zip"],
                "care_type": map_care_type(web["care_offerings"]),
                "phone": web["phone"],
                "status": "Active",
                "note": f"CHOW successor account for {primary['name']} ({primary['account_id']}) from {web['source_url']}.",
            }
            existing_note = (primary.get("note") or "").strip()
            chow_note = "CHOW: preserved legacy account with revenue & AR; linked chow_current_account to new Bellhaven account."
            chow_proposed = {
                "step_1_create_new_account": new_account_payload,
                "step_2_patch_old_account": {
                    "chow_current_account": "<NEW_ACCOUNT_ID>",
                    "note": f"{existing_note} | {chow_note}".strip(" |"),
                },
            }
            proposals.append({
                "proposal_key": make_hash({"action": "CHOW", "id": primary["account_id"], "web": web["slug"]}),
                "state_fingerprint": make_hash({"web": web, "crm": primary}),
                "category": "CHOW Split (Preserve Billing)",
                "action_type": "CHOW",
                "target_account_id": primary["account_id"],
                "title": f"CHOW Split: {primary['name']} ({primary['account_id']}) -> {web['name']}",
                "current": {k: primary.get(k) for k in ("account_id", "name", "parent_id", "lifetime_revenue", "outstanding_ar", "chow_current_account")},
                "proposed": chow_proposed,
                "evidence": {"score": top_score, "signals": top_reasons, "sop_rule": f"parent_id != Bellhaven AND rev ({rev}) > 0 AND ar ({ar}) > 0", "web_location": web},
            })
            continue

        patch: dict = {}
        diffs: list[str] = []
        if wrong_parent:
            patch["parent_id"] = BELLHAVEN_PARENT_ID
            diffs.append(f"parent_id: '{primary.get('parent_id')}' -> '{BELLHAVEN_PARENT_ID}' (rev={rev}, ar={ar})")
        if norm_text(primary.get("name", "")) != norm_text(web["name"]):
            patch["name"] = web["name"]
            diffs.append(f"name: '{primary.get('name')}' -> '{web['name']}'")
        if norm_street(primary.get("billing_street", "")) != norm_street(web["street"]) and web["street"]:
            patch["billing_street"] = web["street"]
            diffs.append(f"billing_street: '{primary.get('billing_street')}' -> '{web['street']}'")
        if norm_zip(primary.get("billing_zip", "")) != norm_zip(web["zip"]) and web["zip"]:
            patch["billing_zip"] = web["zip"]
            diffs.append(f"billing_zip: '{primary.get('billing_zip')}' -> '{web['zip']}'")
        if norm_phone(primary.get("phone", "")) != norm_phone(web["phone"]) and web["phone"]:
            patch["phone"] = web["phone"]
            diffs.append(f"phone: '{primary.get('phone')}' -> '{web['phone']}'")
        if primary.get("status") != "Active":
            patch["status"] = "Active"
            diffs.append(f"status: '{primary.get('status')}' -> 'Active'")

        if patch:
            proposals.append({
                "proposal_key": make_hash({"action": "FIX", "id": primary["account_id"], "patch": patch}),
                "state_fingerprint": make_hash({"web": web, "crm": primary}),
                "category": "Match Needs Fix",
                "action_type": "PATCH",
                "target_account_id": primary["account_id"],
                "title": f"Fix Account: {primary['name']} ({primary['account_id']})",
                "current": {k: primary.get(k) for k in patch.keys()},
                "proposed": patch,
                "evidence": {"score": top_score, "signals": top_reasons, "diffs": diffs, "web_location": web},
            })
        else:
            confident_matches.append({"web": web, "crm": primary, "score": top_score, "signals": top_reasons})

    for acct in facilities:
        if acct["account_id"] in matched_crm_ids or acct.get("parent_id") != BELLHAVEN_PARENT_ID:
            continue
        if acct.get("status") in ("Inactive", "Needs Review") and "not found on bellhaven website" in (acct.get("note") or "").lower():
            continue
        existing_note = (acct.get("note") or "").strip()
        flag_note = "Not found on Bellhaven website directory during automated reconciliation; flagged for review."
        patch = {"status": "Needs Review", "note": f"{existing_note} | {flag_note}".strip(" |")}
        proposals.append({
            "proposal_key": make_hash({"action": "ORPHAN", "id": acct["account_id"], "patch": patch}),
            "state_fingerprint": make_hash({"web": None, "crm": acct}),
            "category": "CRM Account Not on Website",
            "action_type": "PATCH",
            "target_account_id": acct["account_id"],
            "title": f"Review Off-Website Account: {acct['name']} ({acct['account_id']})",
            "current": {k: acct.get(k) for k in ("name", "parent_id", "billing_street", "billing_city", "billing_state", "status", "lifetime_revenue", "outstanding_ar", "chow_current_account", "note")},
            "proposed": patch,
            "evidence": {"reason": "Linked to Bellhaven parent_id in CRM but absent from website directory."},
        })

    return {"confident_matches": confident_matches, "proposals": proposals}
