import logging
import os
import socket
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ox1log import observe
from ox1log.dashboard.router import create_dashboard_router

# The TestClient logs every request at INFO; the dashboard's own root
# handler would capture that harness noise into the test DB and pollute
# unfiltered counts. Silence the client loggers (both package names, since
# Starlette may use either) so tests assert only on fixture data.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpx2").setLevel(logging.WARNING)

TOKEN = "s3cret-token"


@pytest.fixture()
def client_and_collector(tmp_path):
    app = FastAPI()

    @app.get("/ping")
    def ping():
        return {"ok": True}

    collector = observe(
        app, db_path=str(tmp_path / "t.db"), dashboard_token=TOKEN
    )
    now = time.time()
    collector.storage.insert_many(
        [
            {"ts": now - 3, "type": "log", "level": "INFO",
             "message": "hello world", "trace_id": "t1", "data": {}},
            {"ts": now - 2, "type": "request", "level": None,
             "message": "GET /ping", "trace_id": "t1",
             "data": {"method": "GET", "path": "/ping", "status": 200,
                      "duration_ms": 12.0}},
            {"ts": now - 1, "type": "error", "level": "CRITICAL",
             "message": "ValueError: bad\nTraceback...", "trace_id": "t2",
             "data": {"exc_type": "ValueError", "signature": "ValueError@x.py:9"}},
            {"ts": now, "type": "error", "level": "CRITICAL",
             "message": "ValueError: worse", "trace_id": "t3",
             "data": {"exc_type": "ValueError", "signature": "ValueError@x.py:9"}},
        ]
    )
    with TestClient(app) as client:
        yield client, collector


def test_missing_token_serves_setup_page(tmp_path):
    app = FastAPI()
    observe(app, db_path=str(tmp_path / "t.db"))
    with TestClient(app) as client:
        page = client.get("/0x1log/")
        assert page.status_code == 200
        assert "text/html" in page.headers["content-type"]
        assert page.headers["cache-control"] == "no-store"
        assert "dashboard_token" in page.text
        assert "/0x1log" in page.text
        # No data APIs without a token — and the old default prefix is gone.
        assert client.get("/0x1log/api/health").status_code == 404
        bare = client.get("/0x1log", follow_redirects=False)
        assert bare.status_code == 307
        assert bare.headers["location"] == "/0x1log/"
        assert client.get("/admin/logs/").status_code == 404


def test_missing_token_warns_at_startup(tmp_path, caplog):
    app = FastAPI()
    with caplog.at_level(logging.WARNING):
        observe(app, db_path=str(tmp_path / "t.db"))
    assert "dashboard_token" in caplog.text
    assert "/0x1log" in caplog.text


def test_page_without_token_returns_lock(client_and_collector):
    client, _ = client_and_collector
    r = client.get("/0x1log/")
    assert r.status_code == 401
    assert "text/html" in r.headers["content-type"]
    assert "locked" in r.text.lower()


def test_bare_prefix_redirects_to_slash(client_and_collector):
    client, _ = client_and_collector
    bare = client.get("/0x1log", follow_redirects=False)
    assert bare.status_code == 307
    assert bare.headers["location"] == "/0x1log/"
    with_token = client.get("/0x1log", params={"token": TOKEN}, follow_redirects=False)
    assert with_token.status_code == 307
    assert with_token.headers["location"] == f"/0x1log/?token={TOKEN}"
    followed = client.get("/0x1log", params={"token": TOKEN})
    assert followed.status_code == 200
    assert "logs-table" in followed.text


def test_health_reports_whether_replicas_share_storage(client_and_collector):
    # The dashboard warns about switching backends only for per-process
    # storage; with Postgres every replica reads the same events.
    from ox1log.postgres import PostgresStorage

    client, _ = client_and_collector
    health = client.get("/0x1log/api/health", params={"token": TOKEN}).json()
    assert health["shared_storage"] is False
    assert PostgresStorage.shared is True


def test_api_without_token_is_json_401(client_and_collector):
    client, _ = client_and_collector
    r = client.get("/0x1log/api/health")
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/json")


def test_wrong_token_is_403(client_and_collector):
    client, _ = client_and_collector
    assert client.get("/0x1log/api/health?token=nope").status_code == 403
    assert client.get("/0x1log/", params={"token": "nope"}).status_code == 401


def test_login_cookie_persists_without_url_token(client_and_collector):
    client, _ = client_and_collector
    r = client.post("/0x1log/api/login", json={"token": TOKEN})
    assert r.status_code == 200
    assert "ox1log_token" in r.cookies
    # Cookie alone now authenticates page + API (refresh-safe, new-tab-safe).
    assert client.get("/0x1log/api/health").status_code == 200
    page = client.get("/0x1log/")
    assert page.status_code == 200
    assert "logs-table" in page.text


def test_login_wrong_token_403_and_no_access(client_and_collector):
    client, _ = client_and_collector
    assert client.post("/0x1log/api/login", json={"token": "nope"}).status_code == 403
    assert client.post("/0x1log/api/login", json={}).status_code == 403
    assert client.get("/0x1log/api/health").status_code == 401


def test_logout_clears_cookie(client_and_collector):
    client, _ = client_and_collector
    assert client.post("/0x1log/api/login", json={"token": TOKEN}).status_code == 200
    assert client.get("/0x1log/api/health").status_code == 200
    assert client.post("/0x1log/api/logout").status_code == 200
    assert client.get("/0x1log/api/health").status_code == 401
    assert client.get("/0x1log/").status_code == 401


def test_dashboard_pages_are_never_cached(client_and_collector):
    # A cached index served after logout reboots the app into an infinite
    # 401 -> navigate -> cache-hit reload loop. Regression test.
    client, _ = client_and_collector
    authed = client.get("/0x1log/", params={"token": TOKEN})
    assert authed.status_code == 200
    assert authed.headers["cache-control"] == "no-store"
    lock = client.get("/0x1log/")
    assert lock.status_code == 401
    assert lock.headers["cache-control"] == "no-store"
    js = client.get("/0x1log/static/app.js")
    assert js.headers["cache-control"] == "no-store"


def test_bearer_header_accepted(client_and_collector):
    client, _ = client_and_collector
    r = client.get("/0x1log/api/health", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    assert r.json()["version"]


def test_index_and_static_served(client_and_collector):
    client, _ = client_and_collector
    r = client.get("/0x1log/", params={"token": TOKEN})
    assert r.status_code == 200
    assert "0x1LOG" in r.text
    assert 'rel="icon"' in r.text
    assert "static/favicon.svg" in r.text
    assert 'role="tablist"' in r.text
    assert 'role="tabpanel"' in r.text
    # Static assets are public (browsers can't token sub-resources); data is not.
    js = client.get("/0x1log/static/app.js")
    assert js.status_code == 200
    assert "javascript" in js.headers["content-type"]
    assert "displayMessage" in js.text
    assert "trace_id.slice(0, 12)" not in js.text
    assert "activateTab" in js.text
    assert "bindChartHover" in js.text
    assert "methodChip" in js.text
    assert "logMsgHtml" in js.text
    css = client.get("/0x1log/static/styles.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    assert "method-delete" in css.text
    assert "action-delete" in css.text
    assert "sev-mut" in css.text
    ico = client.get("/0x1log/static/favicon.svg")
    assert ico.status_code == 200
    assert "svg" in ico.headers["content-type"]
    assert b"<svg" in ico.content
    lock = client.get("/0x1log/")
    assert "static/favicon.svg" in lock.text
    assert "static/styles.css" in lock.text
    assert "nhl_theme" in lock.text
    assert 'for="token"' in lock.text


def test_static_traversal_blocked(client_and_collector):
    client, _ = client_and_collector
    assert client.get("/0x1log/static/../router.py").status_code in (404, 400)
    assert client.get("/0x1log/static/missing.js").status_code == 404


def test_logs_api_filters_and_pagination(client_and_collector):
    client, _ = client_and_collector
    q = {"token": TOKEN}
    all_rows = client.get("/0x1log/api/logs", params=q).json()
    assert all_rows["total"] == 4
    assert len(all_rows["items"]) == 4
    errors = client.get("/0x1log/api/logs", params={**q, "type": "error"}).json()
    assert errors["total"] == 2
    assert all(e["type"] == "error" for e in errors["items"])
    info = client.get("/0x1log/api/logs", params={**q, "level": "INFO"}).json()
    assert info["total"] == 1
    text = client.get("/0x1log/api/logs", params={**q, "text": "hello"}).json()
    assert text["total"] == 1
    sig = client.get(
        "/0x1log/api/logs", params={**q, "signature": "ValueError@x.py:9"}
    ).json()
    assert sig["total"] == 2
    traced = client.get("/0x1log/api/logs", params={**q, "trace_id": "t1"}).json()
    assert traced["total"] == 2
    page = client.get("/0x1log/api/logs", params={**q, "limit": 2, "offset": 2}).json()
    assert page["total"] == 4 and len(page["items"]) == 2 and page["offset"] == 2


def test_log_detail_and_404(client_and_collector):
    client, _ = client_and_collector
    q = {"token": TOKEN}
    first = client.get("/0x1log/api/logs", params={**q, "limit": 1}).json()["items"][0]
    detail = client.get(f"/0x1log/api/logs/{first['id']}", params=q)
    assert detail.status_code == 200
    assert detail.json()["id"] == first["id"]
    assert client.get("/0x1log/api/logs/999999", params=q).status_code == 404


def test_errors_top_trace_metrics_health(client_and_collector):
    client, _ = client_and_collector
    q = {"token": TOKEN}
    top = client.get("/0x1log/api/errors/top", params=q).json()
    assert top == [
        {
            "signature": "ValueError@x.py:9",
            "count": 2,
            "last_ts": pytest.approx(time.time(), abs=120),
            "last_message": "ValueError: worse",
        }
    ]
    trace = client.get("/0x1log/api/traces/t1", params=q).json()
    assert trace["trace_id"] == "t1"
    assert [e["type"] for e in trace["events"]] == ["log", "request"]
    summary = client.get("/0x1log/api/metrics/summary", params=q).json()
    assert summary["count"] == 1 and summary["errors"] == 0
    series = client.get(
        "/0x1log/api/metrics/series", params={**q, "window": 3600, "buckets": 4}
    ).json()
    assert len(series) == 4
    assert sum(b["count"] for b in series) == 1
    health = client.get("/0x1log/api/health", params=q).json()
    assert {"version", "queued", "dropped", "fts_available", "retention_days"} <= set(health)


def test_custom_prefix(tmp_path):
    from ox1log.collector import Collector

    collector = Collector(str(tmp_path / "t.db")).start()
    try:
        app = FastAPI()
        app.include_router(create_dashboard_router(collector, TOKEN), prefix="/ops")
        with TestClient(app) as client:
            assert client.get("/ops/api/health", params={"token": TOKEN}).status_code == 200
            assert client.get("/0x1log/api/health", params={"token": TOKEN}).status_code == 404
    finally:
        collector.stop()


def test_router_requires_token(tmp_path):
    from ox1log.collector import Collector

    collector = Collector(str(tmp_path / "t.db"))
    try:
        with pytest.raises(ValueError):
            create_dashboard_router(collector, "")
    finally:
        collector.stop()


def test_dashboard_js_has_stale_response_guards(client_and_collector):
    # Rapid clicks overlap requests in flight; a slow older response must
    # never overwrite newer state, and backend flips must surface.
    client, _ = client_and_collector
    js = client.get("/0x1log/static/app.js").text
    assert "reqSeq" in js
    assert "lastInstance" in js
    assert "sticky sessions" in js


def test_dashboard_static_has_enhanced_error_handling(client_and_collector):
    client, _ = client_and_collector
    js = client.get("/0x1log/static/app.js")
    assert "formatTraceback" in js.text
    assert "detail-error-card" in js.text
    assert "copy-section-btn" in js.text
    css = client.get("/0x1log/static/styles.css")
    assert "detail-error-card" in css.text
    assert "traceback-block" in css.text
    assert "tb-frame" in css.text
    assert "tb-exc" in css.text


def test_reads_see_just_emitted_events(client_and_collector):
    # Regression: events sitting in the async queue were invisible to the
    # dashboard (first click [], later clicks show data). Reads now wait
    # for the pending backlog before querying.
    client, collector = client_and_collector
    for i in range(4):
        collector.emit(
            {
                "type": "error",
                "level": "CRITICAL",
                "message": f"ValidationError: boom {i}",
                "trace_id": f"fresh-{i}",
                "data": {
                    "exc_type": "ValidationError",
                    "signature": "ValidationError@http.py:191",
                },
            }
        )
    q = {"token": TOKEN}
    top = client.get("/0x1log/api/errors/top", params=q).json()
    by_sig = {r["signature"]: r["count"] for r in top}
    assert by_sig["ValidationError@http.py:191"] == 4
    logs = client.get(
        "/0x1log/api/logs",
        params={**q, "type": "error", "signature": "ValidationError@http.py:191"},
    ).json()
    assert logs["total"] == 4


def test_api_json_is_never_cached(client_and_collector):
    # Stale cached [] is indistinguishable from "no data" — API responses
    # must never be stored, same as the pages.
    client, _ = client_and_collector
    q = {"token": TOKEN}
    first_id = client.get("/0x1log/api/logs", params={**q, "limit": 1}).json()[
        "items"
    ][0]["id"]
    urls = [
        "/0x1log/api/health",
        "/0x1log/api/logs",
        f"/0x1log/api/logs/{first_id}",
        "/0x1log/api/errors/top",
        "/0x1log/api/traces/t1",
        "/0x1log/api/metrics/summary",
        "/0x1log/api/metrics/series",
    ]
    for url in urls:
        r = client.get(url, params=q)
        assert r.status_code == 200, url
        assert r.headers["cache-control"] == "no-store", url


def test_health_reports_backend_instance(client_and_collector):
    # With multiple replicas each backend has its own database; the footer
    # shows host/pid so round-robin flips are visible instead of mysterious.
    client, _ = client_and_collector
    health = client.get("/0x1log/api/health", params={"token": TOKEN}).json()
    assert health["instance"]["pid"] == os.getpid()
    assert health["instance"]["host"] == socket.gethostname()


def test_trace_endpoint_includes_summary(client_and_collector):
    client, collector = client_and_collector
    tid = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    collector.emit(
        {
            "type": "request",
            "trace_id": tid,
            "message": "POST /api/proxy/v1/responses -> 200 (150.0ms)",
            "data": {
                "method": "POST",
                "path": "/api/proxy/v1/responses",
                "status": 200,
                "duration_ms": 150.0,
            },
        }
    )
    collector.emit(
        {
            "type": "span",
            "trace_id": tid,
            "message": "[llm:gpt-4o] generate (120.0ms) - 80 tokens",
            "data": {
                "name": "generate",
                "span_type": "llm",
                "model": "gpt-4o",
                "prompt_tokens": 50,
                "completion_tokens": 30,
                "total_tokens": 80,
                "duration_ms": 120.0,
            },
        }
    )
    assert collector.flush()

    res = client.get(f"/0x1log/api/traces/{tid}", params={"token": TOKEN})
    assert res.status_code == 200
    body = res.json()
    assert body["trace_id"] == tid
    assert len(body["events"]) == 2
    assert "summary" in body
    summary = body["summary"]
    assert summary["total_duration_ms"] == 150.0
    assert summary["span_count"] == 1
    assert summary["has_ai"] is True
    assert summary["ai_summary"]["total_tokens"] == 80
    assert summary["ai_summary"]["models"] == ["gpt-4o"]




def test_non_ascii_token_is_rejected_not_a_crash(client_and_collector):
    # Regression: hmac.compare_digest raised TypeError on non-ASCII str (500).
    client, _ = client_and_collector
    assert client.get("/0x1log/api/health", params={"token": "é"}).status_code == 403
    assert client.get("/0x1log/", params={"token": "é"}).status_code == 401
    assert client.post("/0x1log/api/login", json={"token": "é"}).status_code == 403


def test_login_cookie_is_scoped_to_the_dashboard(client_and_collector):
    client, _ = client_and_collector
    r = client.post("/0x1log/api/login", json={"token": TOKEN})
    cookie = r.headers["set-cookie"]
    assert "Path=/0x1log" in cookie
    assert "HttpOnly" in cookie
    out = client.post("/0x1log/api/logout")
    cleared = out.headers.get_list("set-cookie")
    assert any("Path=/0x1log" in c for c in cleared)
    assert any("Path=/;" in c or c.endswith("Path=/") for c in cleared)


def test_combined_metrics_endpoint(client_and_collector):
    client, _ = client_and_collector
    r = client.get("/0x1log/api/metrics", params={"token": TOKEN, "window": 3600, "buckets": 30})
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["summary"]["count"] >= 1
    assert len(body["series"]) == 30


def test_dashboard_js_keeps_token_out_of_urls(client_and_collector):
    # Query strings land in server access logs; the token must ride a header.
    client, _ = client_and_collector
    js = client.get("/0x1log/static/app.js").text
    assert "Authorization" in js
    assert "all.token" not in js


def test_logs_histogram_endpoint(client_and_collector):
    client, _ = client_and_collector
    r = client.get(
        "/0x1log/api/logs/histogram",
        params={"token": TOKEN, "buckets": 12, "since": time.time() - 3600},
    )
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["supported"] is True
    assert len(body["buckets"]) == 12
    assert sum(b["total"] for b in body["buckets"]) >= 1
    assert client.get("/0x1log/api/logs/histogram").status_code == 401


def test_fonts_are_served_and_cacheable(client_and_collector):
    client, _ = client_and_collector
    for font in ("host-grotesk.woff2", "atkinson-hyperlegible-mono.woff2"):
        r = client.get(f"/0x1log/static/{font}")
        assert r.status_code == 200
        assert r.headers["content-type"] == "font/woff2"
        assert "max-age" in r.headers["cache-control"]


def test_dashboard_serves_markdown_export_assets_and_actions(client_and_collector):
    client, _ = client_and_collector
    html = client.get("/0x1log/", params={"token": TOKEN}).text
    assert 'id="detail-download-md"' in html
    assert 'id="detail-copy-md"' in html
    assert 'id="insp-status"' in html
    assert html.index("static/export.js") < html.index("static/app.js")

    exp = client.get("/0x1log/static/export.js")
    assert exp.status_code == 200
    assert exp.headers["cache-control"] == "no-store"
    assert "Ox1logExport" in exp.text

    js = client.get("/0x1log/static/app.js").text
    assert "Ox1logExport" in js
    assert "downloadFile" in js
