# Bellhaven CRM Reconciliation (`bellhaven-sync`)

Automated daily pipeline and human-in-the-loop review app that reconciles Bellhaven Senior Living's public community directory against sandbox CRM accounts.

## Matching & Reconciliation Approach
- **Web Scraper (`scraper.py`)**: Crawls all paginated directory pages (`/communities?page=1..N`) and extracts canonical facility fields (`name`, `street`, `city`, `state`, `zip`, `care_offerings`, `administrator`, `phone`, `source_url`) from each community detail page.
- **Full CRM Scan & Normalization (`crm_client.py`, `matcher.py`)**: Fetches all CRM accounts (not just records already linked to Bellhaven's `parent_id` or matching `q=bellhaven`) so rebranded or mis-parented facilities are caught. Normalizes punctuation, street types (`Road` -> `Rd`), directional prefixes (`Northwest` -> `NW`), 5-digit ZIP codes, and 10-digit phone numbers, scoring pairs using exact normalized address + city/ZIP, phone equality, and `SequenceMatcher` name similarity.
- **Classification & CRM Conventions**:
  - **Confident Match**: Exact match on normalized address/name, active status, and Bellhaven `parent_id`; verified with no mutation.
  - **Match Needs Fix**: Updates stale names (e.g., *Riverbend Manor Care Center* -> *Bellhaven of Chagrin Falls*, *Chesterton Senior Commons* -> *Bellhaven of Chesterton*), phone numbers, or wrong `parent_id` when there is no combined billing + open AR lock.
  - **CHOW Split (Preserve Billing)**: When an account under a different parent has both `lifetime_revenue > 0` and `outstanding_ar > 0` (e.g., *Bellhaven of Tiffin*), creates a new active account under Bellhaven and sets `chow_current_account` on the legacy account to preserve billing history.
  - **Duplicate Account**: Ranks active/Bellhaven-parented/higher-revenue accounts as the survivor and marks losing duplicates `status = "Inactive"` with `duplicate_of_account` pointing to the surviving ID and an explanatory `note`.
  - **Missing CRM Account**: Creates new active accounts under Bellhaven (`0015QAPLGS3FVYEEEM`).
  - **CRM Account Not on Website**: Flags off-website accounts under Bellhaven as `status = "Needs Review"` with an audit `note`.

## Approval Gate, Idempotency & Scheduling
- **Zero Unapproved Writes**: `pipeline.py sync` only writes proposals to local SQLite (`state.db`). Nothing calls `POST` or `PATCH` until a reviewer approves items in the FastAPI UI (`review_app.py`) and triggers `Apply Approved` (`pipeline.py apply`).
- **Safe Re-Runs**: Each proposal stores a deterministic `proposal_key` and `state_fingerprint`. Re-running `sync` skips already `approved`, `rejected`, or `applied` items unless the underlying website or CRM data changes.
- **Daily Schedule**: Configured in `.github/workflows/daily-sync.yml` (`0 13 * * *` UTC).

## How AI Tools Were Used
Used an AI coding assistant to scaffold the FastAPI review UI, SQLite idempotency schema, and regex/address normalizers, while manually inspecting the live website HTML, OpenAPI spec, and CRM edge cases (such as directional street names, legacy facility rebrands, mis-parented accounts, and the CHOW billing preservation SOP) to validate every proposal before applying changes.

## What I Would Build Next
1. **Administrator Contact Sync**: Sync facility `Administrator` names from the website detail pages into `/api/v1/contacts` linked to each facility `account_id`.
2. **Notifications & Shared State**: Back the review queue with hosted Postgres and send a daily Slack/email digest whenever `new_proposals > 0`.
3. **Optimistic Concurrency**: Check `updated_at` timestamps before `PATCH` execution to detect concurrent CRM edits made between review and apply.
