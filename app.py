from datetime import datetime, timezone
import base64
from decimal import Decimal
import json
import logging
import os
import uuid
import boto3
from botocore.exceptions import ClientError
from flask import Flask, g, jsonify, request, send_from_directory
from knowledge_base import KNOWLEDGE_BASE, generate_explanation


class JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for attr in ("request_id", "method", "path", "status_code", "backend"):
            val = getattr(record, attr, None)
            if val is not None:
                payload[attr] = val
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def _configure_logging(flask_app):
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    flask_app.logger.handlers.clear()
    flask_app.logger.addHandler(handler)
    flask_app.logger.setLevel(logging.INFO)
    flask_app.logger.propagate = False


app = Flask(__name__)
_configure_logging(app)

TABLE_NAME = os.environ.get("DYNAMODB_TABLE", "StudyHistory")
AWS_REGION = os.environ.get("AWS_REGION", "eu-north-1")
AWS_ENDPOINT_URL = os.environ.get("AWS_ENDPOINT_URL", "").strip()
STORAGE_MODE = os.environ.get("STORAGE_MODE", "moto").lower()
JSON_DB_FILE = "local_study_history.json"
MAX_TOPIC_LEN = 300

VALID_MODES = {
    "ELI5": "ELI5",
    "TRACE": "Trace",
    "QUIZ": "Quiz",
}

_moto_mock = None
_table = None
_backend_label = "uninitialized"
_storage_meta = {"status": "uninitialized", "last_error": None}


def _normalize_item(item):
    if not isinstance(item, dict):
        return item
    normalized = dict(item)
    if "practice_count" in normalized:
        val = normalized["practice_count"]
        if isinstance(val, Decimal):
            normalized["practice_count"] = int(val)
        else:
            try:
                normalized["practice_count"] = int(val)
            except (TypeError, ValueError):
                normalized["practice_count"] = 1
    return normalized


def reset_storage_state(stop_moto=False):
    global _moto_mock, _table, _backend_label, _storage_meta
    if stop_moto and _moto_mock is not None:
        try:
            _moto_mock.stop()
        except Exception:
            pass
        _moto_mock = None
    _table = None
    _backend_label = "uninitialized"
    _storage_meta = {"status": "uninitialized", "last_error": None}


def init_storage():
    global _moto_mock, _table, _backend_label, _storage_meta

    if STORAGE_MODE == "json":
        _backend_label = "local-json-fallback"
        _storage_meta = {"status": "FALLBACK", "last_error": None}
        return

    client_kwargs = {"region_name": AWS_REGION}
    if AWS_ENDPOINT_URL:
        client_kwargs["endpoint_url"] = AWS_ENDPOINT_URL

    if STORAGE_MODE == "moto":
        try:
            from moto import mock_aws

            if _moto_mock is None:
                _moto_mock = mock_aws()
                _moto_mock.start()
            client_kwargs.setdefault("aws_access_key_id", "testing")
            client_kwargs.setdefault("aws_secret_access_key", "testing")
            _backend_label = "moto-dynamodb-emulator"
        except Exception as exc:
            _backend_label = "local-json-fallback"
            _storage_meta = {"status": "FALLBACK", "last_error": f"moto_init_failed: {exc}"}
            return
    else:
        _backend_label = "aws-dynamodb-live"

    dynamodb = boto3.resource("dynamodb", **client_kwargs)
    table = dynamodb.Table(TABLE_NAME)

    try:
        table.load()
        _table = table
        _storage_meta = {
            "status": "EMULATED" if STORAGE_MODE == "moto" else "ACTIVE",
            "last_error": None,
        }
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code == "ResourceNotFoundException" and STORAGE_MODE == "moto":
            dynamodb.create_table(
                TableName=TABLE_NAME,
                KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
                AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
                BillingMode="PAY_PER_REQUEST",
            )
            table.wait_until_exists()
            _table = table
            _storage_meta = {"status": "EMULATED", "last_error": None}
        elif STORAGE_MODE == "aws":
            _backend_label = "local-json-fallback"
            _storage_meta = {"status": "FALLBACK", "last_error": f"{code}: {exc}"}
        else:
            _storage_meta = {"status": "ERROR", "last_error": f"{code}: {exc}"}
            raise
    except Exception as exc:
        if STORAGE_MODE == "aws":
            _backend_label = "local-json-fallback"
            _storage_meta = {"status": "FALLBACK", "last_error": str(exc)}
        else:
            _storage_meta = {"status": "ERROR", "last_error": str(exc)}
            raise


def _encode_cursor(last_evaluated_key):
    if not last_evaluated_key:
        return None
    raw = json.dumps(last_evaluated_key, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_cursor(cursor):
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict) or "id" not in parsed:
            raise ValueError("Invalid cursor payload")
        return parsed
    except Exception as exc:
        raise ValueError("Invalid pagination cursor") from exc


def load_json_items():
    if not os.path.exists(JSON_DB_FILE):
        return []
    with open(JSON_DB_FILE, "r", encoding="utf-8") as f:
        return [_normalize_item(i) for i in json.load(f)]


def save_json_items(items):
    with open(JSON_DB_FILE, "w", encoding="utf-8") as f:
        json.dump([_normalize_item(i) for i in items], f, indent=2)


def db_list_page(limit=50, exclusive_start_key=None):
    if _table is None:
        items = sorted(load_json_items(), key=lambda x: x.get("id", ""))
        start_idx = 0
        if exclusive_start_key and "id" in exclusive_start_key:
            target_id = str(exclusive_start_key["id"])
            for idx, item in enumerate(items):
                if str(item.get("id", "")) > target_id:
                    start_idx = idx
                    break
            else:
                start_idx = len(items)
        page = items[start_idx : start_idx + limit]
        next_key = {"id": page[-1]["id"]} if (start_idx + limit < len(items) and page) else None
        return page, next_key

    kwargs = {"Limit": limit}
    if exclusive_start_key:
        kwargs["ExclusiveStartKey"] = exclusive_start_key
    resp = _table.scan(**kwargs)
    items = [_normalize_item(i) for i in resp.get("Items", [])]
    return items, resp.get("LastEvaluatedKey")


def db_list_items(max_pages=20):
    items = []
    cursor_key = None
    for _ in range(max_pages):
        page, next_key = db_list_page(limit=50, exclusive_start_key=cursor_key)
        items.extend(page)
        if not next_key:
            break
        cursor_key = next_key
    return items


def db_get_item(item_id):
    if _table is not None:
        resp = _table.get_item(Key={"id": item_id})
        item = resp.get("Item")
        return _normalize_item(item) if item else None
    for item in load_json_items():
        if item.get("id") == item_id:
            return _normalize_item(item)
    return None


def db_put_item(item):
    normalized = _normalize_item(item)
    if _table is not None:
        _table.put_item(Item=normalized)
        return
    items = load_json_items()
    items.append(normalized)
    save_json_items(items)


def db_increment_review(item_id):
    now_iso = datetime.now(timezone.utc).isoformat()
    if _table is not None:
        try:
            resp = _table.update_item(
                Key={"id": item_id},
                UpdateExpression=(
                    "SET practice_count = if_not_exists(practice_count, :one) + :inc, "
                    "last_reviewed_at = :reviewed_at"
                ),
                ConditionExpression="attribute_exists(id)",
                ExpressionAttributeValues={
                    ":one": 1,
                    ":inc": 1,
                    ":reviewed_at": now_iso,
                },
                ReturnValues="ALL_NEW",
            )
            attrs = resp.get("Attributes")
            return _normalize_item(attrs) if attrs else None
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return None
            raise

    items = load_json_items()
    for idx, item in enumerate(items):
        if item.get("id") == item_id:
            updated = dict(item)
            updated["practice_count"] = int(updated.get("practice_count", 1)) + 1
            updated["last_reviewed_at"] = now_iso
            updated = _normalize_item(updated)
            items[idx] = updated
            save_json_items(items)
            return updated
    return None


def db_delete_item(item_id):
    if _table is not None:
        resp = _table.delete_item(Key={"id": item_id}, ReturnValues="ALL_OLD")
        return "Attributes" in resp
    items = load_json_items()
    new_items = [i for i in items if i.get("id") != item_id]
    if len(new_items) == len(items):
        return False
    save_json_items(new_items)
    return True


def compute_stats_read_model(items):
    by_mode = {}
    by_engine = {}
    by_topic = {}
    for item in items:
        m = item.get("mode", "Unknown")
        e = item.get("engine", "unknown")
        t = str(item.get("topic", "Unknown")).strip().lower()
        by_mode[m] = by_mode.get(m, 0) + 1
        by_engine[e] = by_engine.get(e, 0) + 1
        by_topic[t] = by_topic.get(t, 0) + 1
    top_topics = sorted(by_topic.items(), key=lambda x: x[1], reverse=True)[:5]
    return {
        "total_items": len(items),
        "by_mode": by_mode,
        "by_engine": by_engine,
        "top_topics": [{"topic": k, "count": v} for k, v in top_topics],
    }


@app.before_request
def assign_request_context():
    incoming_id = (request.headers.get("X-Request-Id") or "").strip()
    g.request_id = incoming_id[:64] if incoming_id else str(uuid.uuid4())[:8]


@app.after_request
def add_request_id(response):
    req_id = getattr(g, "request_id", None) or response.headers.get("X-Request-Id") or str(uuid.uuid4())[:8]
    response.headers["X-Request-Id"] = req_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    app.logger.info(
        "request_completed",
        extra={
            "request_id": req_id,
            "method": request.method,
            "path": request.path,
            "status_code": response.status_code,
            "backend": _backend_label,
        },
    )
    return response


@app.route("/")
def home():
    return send_from_directory(".", "index.html")


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "storage_status": _storage_meta["status"]})


@app.route("/api/topics", methods=["GET"])
def topics():
    return jsonify({
        "topics": sorted(KNOWLEDGE_BASE.keys()),
        "modes": list(VALID_MODES.values()),
    })


@app.route("/api/status", methods=["GET"])
def status():
    items = db_list_items()
    key_schema = getattr(_table, "key_schema", None) or [] if _table is not None else []
    return jsonify({
        "backend": _backend_label,
        "storage_status": _storage_meta["status"],
        "last_error": _storage_meta["last_error"],
        "table_name": TABLE_NAME,
        "region": AWS_REGION,
        "key_schema": key_schema,
        "endpoint_override": AWS_ENDPOINT_URL or None,
        "item_count": len(items),
    })


@app.route("/api/stats", methods=["GET"])
def stats():
    items = db_list_items()
    return jsonify(compute_stats_read_model(items))


@app.route("/api/history", methods=["GET"])
def history():
    mode_filter = request.args.get("mode", "").strip()
    engine_filter = request.args.get("engine", "").strip()
    q = request.args.get("q", "").strip().lower()
    cursor_param = request.args.get("cursor", "").strip()

    try:
        limit = max(1, min(50, int(request.args.get("limit", "50"))))
    except ValueError:
        return jsonify({"error": "Invalid limit"}), 400

    try:
        start_key = _decode_cursor(cursor_param) if cursor_param else None
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    filtered = []
    next_cursor = None
    scan_key = start_key
    pages_scanned = 0
    max_scan_pages = 10

    while len(filtered) < limit and pages_scanned < max_scan_pages:
        page, last_key = db_list_page(limit=limit, exclusive_start_key=scan_key)
        pages_scanned += 1
        for item in page:
            if mode_filter and item.get("mode", "").lower() != mode_filter.lower():
                continue
            if engine_filter and item.get("engine", "").lower() != engine_filter.lower():
                continue
            if q and not (
                q in str(item.get("topic", "")).lower()
                or q in str(item.get("result", "")).lower()
            ):
                continue
            filtered.append(item)
            if len(filtered) == limit:
                break

        if last_key:
            scan_key = last_key
            next_cursor = _encode_cursor(last_key)
        else:
            next_cursor = None
            break

    filtered = sorted(filtered, key=lambda x: x.get("timestamp", ""), reverse=True)
    return jsonify({
        "items": filtered,
        "next_cursor": next_cursor,
        "count": len(filtered),
    })


@app.route("/api/history/<item_id>", methods=["GET"])
def get_history_item(item_id):
    if not item_id or len(item_id) > 128:
        return jsonify({"error": "Invalid item id"}), 400
    item = db_get_item(item_id)
    if not item:
        return jsonify({"error": "Not found"}), 404
    return jsonify(item)


@app.route("/api/history/<item_id>/review", methods=["POST"])
def review_history_item(item_id):
    if not item_id or len(item_id) > 128:
        return jsonify({"error": "Invalid item id"}), 400
    updated = db_increment_review(item_id)
    if not updated:
        return jsonify({"error": "Not found"}), 404
    return jsonify(updated)


@app.route("/api/explain", methods=["POST"])
def explain():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body"}), 400

    topic = str(data.get("topic", "")).strip()
    if not topic:
        return jsonify({"error": "Topic is required"}), 400
    if len(topic) > MAX_TOPIC_LEN:
        return jsonify({"error": f"Topic exceeds {MAX_TOPIC_LEN} characters"}), 400

    raw_mode = str(data.get("mode", "ELI5")).strip().upper()
    mode = VALID_MODES.get(raw_mode)
    if not mode:
        return jsonify({"error": "Invalid mode. Use ELI5, Trace, or Quiz"}), 400

    result, engine = generate_explanation(topic, mode)
    existing_items = db_list_items()
    prior_count = sum(
        1 for i in existing_items if str(i.get("topic", "")).strip().lower() == topic.lower()
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    item = {
        "id": str(uuid.uuid4()),
        "topic": topic,
        "mode": mode,
        "result": result,
        "engine": engine,
        "practice_count": prior_count + 1,
        "timestamp": now_iso,
        "last_reviewed_at": now_iso,
    }
    db_put_item(item)
    return jsonify(item), 201


@app.route("/api/history/<item_id>", methods=["DELETE"])
def delete_history(item_id):
    if not item_id or len(item_id) > 128:
        return jsonify({"error": "Invalid item id"}), 400
    deleted = db_delete_item(item_id)
    if not deleted:
        return jsonify({"error": "Not found"}), 404
    return jsonify({"deleted": item_id})


def lambda_handler(event, context):
    method = (
        event.get("requestContext", {}).get("http", {}).get("method")
        or event.get("httpMethod")
        or "GET"
    ).upper()
    path = event.get("rawPath") or event.get("path") or "/"
    query_params = event.get("queryStringParameters") or {}
    headers = event.get("headers") or {}
    body = event.get("body") or "{}"

    if isinstance(body, str):
        try:
            payload = json.loads(body) if body else {}
        except json.JSONDecodeError:
            return {"statusCode": 400, "body": json.dumps({"error": "Invalid JSON"})}
    else:
        payload = body

    with app.test_request_context(
        path=path,
        method=method,
        query_string=query_params,
        headers=headers,
        json=payload if method in ("POST", "PUT", "PATCH") else None,
    ):
        try:
            rv = app.preprocess_request()
            raw_resp = rv if rv is not None else app.dispatch_request()
            resp = app.make_response(raw_resp)
            resp = app.process_response(resp)
            return {
                "statusCode": resp.status_code,
                "headers": {
                    "Content-Type": "application/json",
                    "X-Request-Id": resp.headers.get("X-Request-Id", ""),
                    "X-Content-Type-Options": "nosniff",
                },
                "body": resp.get_data(as_text=True),
            }
        except Exception:
            app.logger.exception(
                "unhandled_lambda_error",
                extra={"request_id": getattr(g, "request_id", None), "method": method, "path": path},
            )
            return {"statusCode": 500, "body": json.dumps({"error": "Internal server error"})}


init_storage()

if __name__ == "__main__":
    app.run(debug=False, port=5000)