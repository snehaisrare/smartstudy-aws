# SmartStudy AI — AWS Serverless

A Flask + `boto3` + AWS SAM study assistant with modular CS explanations (`ELI5`, `Trace`, `Quiz`), mastery tracking (`practice_count`, review increments), search/filtering, request traceability (`X-Request-Id`), and zero-cost local DynamoDB emulation via `moto`.

# AI Tools & Disclosure
- AI coding tools were used to help draft, refactor, and harden parts of the API, tests, and CI workflow; all changes were reviewed and verified locally.

## Deployment & Credits
- Live AWS deployment was blocked by account/payment verification during the hackathon window; serverless intent is shown via `template.yaml`, GitHub Actions CI, and local `moto` emulation.
- Built with open-source Python packages (Flask, `boto3`, `moto`); see `requirements.txt` for dependencies.
- 
## Endpoints
- `GET /health` — Liveness probe and storage status
- `GET /api/status` — Backend label, table metadata, and item count
- `GET /api/topics` — Supported knowledge-base topics and modes
- `GET /api/stats` — Aggregations by `mode`, `engine`, and top topics
- `POST /api/explain` — Generate explanation, compute `practice_count`, and persist item
- `GET /api/history` — Query via `?mode=`, `?engine=`, `?q=`, and `?limit=`
- `GET /api/history/<item_id>` — Single-item lookup (`400`/`404` hardened)
- `POST /api/history/<item_id>/review` — Increment `practice_count` and update `last_reviewed_at`
- `DELETE /api/history/<item_id>` — Delete item with `ALL_OLD` existence check

## Storage Modes
- `STORAGE_MODE=moto` (default): Local `mock_aws()` DynamoDB emulation with zero AWS spend.
- `STORAGE_MODE=aws`: Uses live DynamoDB via `boto3` credentials/IAM role (falls back to JSON only if configured to degrade).
- `STORAGE_MODE=json`: Local file fallback (`local_study_history.json`, gitignored).

## Architecture & Trade-Offs
- **SAM Parity:** `app.py` exposes both the Flask app and `lambda_handler` so local runs and `template.yaml` stay aligned.
- **Scan vs. GSI:** `db_list_items()` uses bounded `scan` pages (`Limit=50`, `max_pages=3`) for v1 simplicity in `/api/stats` and `?q=` filtering. In production at scale, replace cross-item filtering with a GSI on `mode`/`timestamp` and query-based pagination.


## Local Verification
```bash
python -m unittest discover -v
sam validate --lint


