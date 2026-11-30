from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

EXPORT_JS = (
    Path(__file__).resolve().parents[1]
    / "ox1log"
    / "dashboard"
    / "static"
    / "export.js"
)


def _run_export(fn: str, event: dict) -> str:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    script = (
        f"const exp = require({json.dumps(str(EXPORT_JS))});\n"
        "const event = JSON.parse(process.argv[1]);\n"
        f"const out = exp[{json.dumps(fn)}](event);\n"
        "process.stdout.write(String(out));\n"
    )
    env = {**os.environ, "TZ": "UTC"}
    res = subprocess.run(
        [node, "-e", script, json.dumps(event)],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return res.stdout


TS_2026_11_30 = datetime(2026, 11, 30, 13, 32, 10, 123000, tzinfo=timezone.utc).timestamp()


def test_request_event_happy_path_markdown_and_filename():
    event = {
        "id": 42,
        "ts": TS_2026_11_30,
        "type": "request",
        "level": None,
        "message": "POST /api/orders -> 500 (184.2ms)",
        "trace_id": "a1b2c3d4e5f60718293a4b5c6d7e8f90",
        "data": {
            "method": "POST",
            "path": "/api/orders",
            "query": "dry_run=1",
            "status": 500,
            "duration_ms": 184.2,
            "client": "10.0.0.5",
            "user_agent": "curl/8.4.0",
            "span_id": "1122334455667788",
            "parent_id": "8877665544332211",
            "request_headers": {
                "content-type": "application/json",
                "x-request-id": "req-99",
            },
            "request_body": {"sku": "SKU-1", "qty": 2},
            "response_headers": {
                "content-type": "application/json",
                "x-trace": "t-1",
            },
            "response_body": {"error": "insufficient stock", "code": "OUT_OF_STOCK"},
        },
    }

    filename = _run_export("eventFilename", event)
    assert filename == "2026-11-30_133210_POST-api-orders_500_42.md"

    md = _run_export("eventToMarkdown", event)
    assert md.startswith("# POST /api/orders -> 500\n")
    assert "- **Type:** request\n" in md
    assert "- **Event ID:** 42\n" in md
    assert "- **Time:** 2026-11-30 13:32:10.123\n" in md
    assert "- **Status:** 500\n" in md
    assert "- **Duration:** 184 ms\n" in md
    assert "- **Query:** ?dry_run=1\n" in md
    assert "- **Client:** 10.0.0.5\n" in md
    assert "- **User agent:** curl/8.4.0\n" in md
    assert "- **Span ID:** 1122334455667788\n" in md
    assert "- **Upstream parent:** 8877665544332211\n" in md
    assert "- **Trace ID:** a1b2c3d4e5f60718293a4b5c6d7e8f90\n" in md
    assert "## Request\n" in md
    assert "### Headers\n\n```http\ncontent-type: application/json\nx-request-id: req-99\n```" in md
    assert '### Body\n\n```json\n{\n  "sku": "SKU-1",\n  "qty": 2\n}\n```' in md
    assert "## Response\n" in md
    assert "### Headers\n\n```http\ncontent-type: application/json\nx-trace: t-1\n```" in md
    assert '### Body\n\n```json\n{\n  "error": "insufficient stock",\n  "code": "OUT_OF_STOCK"\n}\n```' in md
    assert "curl " not in md.lower().split("user agent")[1]


def test_request_without_body_or_capture_body_disabled():
    get_event = {
        "id": 43,
        "ts": TS_2026_11_30,
        "type": "request",
        "data": {
            "method": "GET",
            "path": "/health",
            "status": 200,
            "request_headers": {"accept": "application/json"},
            "response_headers": {"content-type": "application/json"},
            "response_body": '{"ok":true,"items":[1,2]}',
        },
    }
    md_get = _run_export("eventToMarkdown", get_event)
    req_section, resp_section = md_get.split("## Response")
    assert "### Headers" in req_section
    assert "### Body" not in req_section
    assert '```json\n{\n  "ok": true,\n  "items": [\n    1,\n    2\n  ]\n}\n```' in resp_section

    no_capture_event = {
        "id": 44,
        "ts": TS_2026_11_30,
        "type": "request",
        "data": {"method": "POST", "path": "/webhook", "status": 204},
    }
    md_none = _run_export("eventToMarkdown", no_capture_event)
    assert "_No request headers or body captured._" in md_none
    assert "_No response headers or body captured._" in md_none


def test_request_truncated_bodies_and_redacted_values():
    event = {
        "id": 45,
        "ts": TS_2026_11_30,
        "type": "request",
        "data": {
            "method": "POST",
            "path": "/upload",
            "status": 413,
            "request_headers": {"authorization": "[REDACTED]", "content-type": "application/json"},
            "request_body": {"token": "[REDACTED]", "items": [1, 2], "_truncated": True},
            "response_body": "partial text output\n... [truncated]",
        },
    }
    md = _run_export("eventToMarkdown", event)
    assert "authorization: [REDACTED]" in md
    assert '"token": "[REDACTED]"' in md
    assert '"_truncated"' not in md
    assert md.count("> Note: Body was truncated at capture time.") == 2
    assert "... [truncated]" not in md
    assert "```text\npartial text output\n```" in md

    multipart_event = {
        "id": 46,
        "ts": TS_2026_11_30,
        "type": "request",
        "data": {
            "method": "POST",
            "path": "/files",
            "status": 200,
            "request_body": "<multipart/form-data body (65536 bytes+)>",
        },
    }
    md_mp = _run_export("eventToMarkdown", multipart_event)
    assert "> Note: Body was truncated at capture time." in md_mp
    assert "```text\n<multipart/form-data body (65536 bytes+)>\n```" in md_mp


def test_does_not_mutate_input_event():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    script = (
        f"const exp = require({json.dumps(str(EXPORT_JS))});\n"
        "const ev = { id: 1, type: 'request', data: { method: 'POST', path: '/x', status: 200, request_body: { a: 1, _truncated: true } } };\n"
        "exp.eventToMarkdown(ev);\n"
        "process.stdout.write(JSON.stringify(ev.data.request_body));\n"
    )
    res = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    assert json.loads(res.stdout) == {"a": 1, "_truncated": True}


def test_span_llm_and_non_llm_markdown_and_dynamic_fence():
    llm_span = {
        "id": 43,
        "ts": TS_2026_11_30,
        "type": "span",
        "trace_id": "trace-span-1",
        "message": "generate_ai_response",
        "data": {
            "name": "generate_ai_response",
            "span_type": "llm",
            "status": "error",
            "model": "gpt-4o",
            "duration_ms": 1250.0,
            "span_id": "sp-2",
            "parent_span_id": "sp-1",
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "total_tokens": 150,
            "error": {"exc_type": "RateLimitError", "exc_message": "429 too many requests"},
            "system_prompt": "You are helpful.",
            "messages": [{"role": "user", "content": "Write python"}],
            "tool_calls": [{"name": "lookup", "args": {"id": 1}}],
            "completion": "Here is code:\n```python\nprint('hi')\n```",
            "input": "should be hidden when messages exist",
            "output": "should be hidden when completion exists",
        },
    }
    assert _run_export("eventFilename", llm_span) == "2026-11-30_133210_span-generate-ai-response_error_43.md"
    md = _run_export("eventToMarkdown", llm_span)
    assert md.startswith("# generate_ai_response\n")
    assert "- **Type:** span\n" in md
    assert "- **Span type:** llm\n" in md
    assert "- **Status:** Failed\n" in md
    assert "- **Model:** gpt-4o\n" in md
    assert "- **Duration:** 1.25 s\n" in md
    assert "- **Tokens:** 150 (prompt 100, completion 50)\n" in md
    assert "## Error\n" in md
    assert "RateLimitError" in md
    assert "429 too many requests" in md
    assert "## System prompt\n" in md
    assert "## Messages\n" in md
    assert "## Tool calls\n" in md
    assert "## Completion\n\n````text\nHere is code:\n```python\nprint('hi')\n```\n````" in md
    assert "## Input" not in md
    assert "## Output" not in md

    db_span = {
        "id": 44,
        "ts": TS_2026_11_30,
        "type": "span",
        "data": {
            "name": "query_users",
            "span_type": "db",
            "status": "ok",
            "input": {"sql": "SELECT * FROM users"},
            "output": {"rows": 3},
        },
    }
    assert _run_export("eventFilename", db_span) == "2026-11-30_133210_span-query-users_ok_44.md"
    md_db = _run_export("eventToMarkdown", db_span)
    assert "- **Status:** OK\n" in md_db
    assert "## Input\n" in md_db
    assert "## Output\n" in md_db


def test_error_and_log_events_with_attributes():
    err_event = {
        "id": 44,
        "ts": TS_2026_11_30,
        "type": "error",
        "level": "ERROR",
        "trace_id": "t-err",
        "message": 'Traceback (most recent call last):\n  File "app.py", line 10, in run\nValueError: bad input',
        "data": {
            "exc_type": "ValueError",
            "exc_message": "bad input",
            "signature": "ValueError@app.py:10",
            "logger": "uvicorn.error",
            "pathname": "app.py",
            "lineno": 10,
            "func": "run",
            "method": "POST",
            "path": "/orders",
            "origin": "middleware",
        },
    }
    assert _run_export("eventFilename", err_event) == "2026-11-30_133210_error-ValueError_44.md"
    md_err = _run_export("eventToMarkdown", err_event)
    assert md_err.startswith("# ValueError\n")
    assert "- **Level:** ERROR\n" in md_err
    assert "- **Signature:** ValueError@app.py:10\n" in md_err
    assert "- **Location:** app.py:10 in run\n" in md_err
    assert "- **Request:** POST /orders\n" in md_err
    assert "- **Captured by:** middleware\n" in md_err
    assert "## Error\n" in md_err
    assert "bad input" in md_err
    assert "## Traceback\n" in md_err
    assert 'File "app.py", line 10, in run' in md_err

    log_event = {
        "id": 45,
        "ts": TS_2026_11_30,
        "type": "log",
        "level": "INFO",
        "message": "order created\nsecond line detail",
        "data": {
            "logger": "orders",
            "pathname": "orders.py",
            "lineno": 22,
            "func": "create",
            "source": "worker",
            "extra_ctx": {"order_id": 99},
        },
    }
    assert _run_export("eventFilename", log_event) == "2026-11-30_133210_log-INFO_45.md"
    md_log = _run_export("eventToMarkdown", log_event)
    assert md_log.startswith("# order created\n")
    assert "- **Level:** INFO\n" in md_log
    assert "- **source:** worker\n" in md_log
    assert "## Message\n\n```text\norder created\nsecond line detail\n```" in md_log
    assert '## Attributes\n\n```json\n{\n  "extra_ctx": {\n    "order_id": 99\n  }\n}\n```' in md_log


def test_filename_edge_cases():
    root_req = {
        "id": 7,
        "ts": TS_2026_11_30,
        "type": "request",
        "data": {"method": "GET", "path": "/", "status": 200},
    }
    assert _run_export("eventFilename", root_req) == "2026-11-30_133210_GET-root_200_7.md"

    long_unsafe = {
        "id": 8,
        "ts": TS_2026_11_30,
        "type": "request",
        "data": {
            "method": "POST",
            "path": "/api/v1/organizations/acme:corp*test/projects/<id>|members/very-long-endpoint-name",
            "status": 502,
        },
    }
    fn_long = _run_export("eventFilename", long_unsafe)
    assert fn_long.startswith("2026-11-30_133210_")
    assert fn_long.endswith("_8.md")
    slug_part = fn_long[len("2026-11-30_133210_"):-len("_8.md")]
    assert len(slug_part) <= 48
    assert all(c.isalnum() or c in "-_" for c in slug_part)
    assert "_502" in slug_part

    no_ts_no_id = {
        "type": "request",
        "data": {"method": "POST", "path": "/api/orders", "status": 500},
    }
    assert _run_export("eventFilename", no_ts_no_id) == "POST-api-orders_500.md"
