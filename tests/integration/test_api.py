"""API tests: health, knowledge status, and upload validation. The compliance
agent (LLM) is never invoked - no provider key is set so /generate returns 503
without calling any model."""

from fastapi.testclient import TestClient

from app.main import app


def test_root_service_info():
    with TestClient(app) as client:
        r = client.get("/")
    assert r.status_code == 200
    assert r.json()["name"] == "symbiot-compliance-agent"


def test_health_endpoint_shape(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("GROQ_API_KEY", "")
    with TestClient(app) as client:
        r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    for key in (
        "service_status",
        "knowledge_ready",
        "template_ready",
        "model_configured",
        "libreoffice_ready",
        "database_ready",
        "indexed_document_count",
        "indexed_page_count",
        "prompt_version",
        "font_status",
        "missing_files",
    ):
        assert key in body


def test_knowledge_status_endpoint():
    with TestClient(app) as client:
        r = client.get("/api/v1/knowledge/status")
    assert r.status_code == 200
    body = r.json()
    assert "manuals" in body
    assert len(body["manuals"]) == 10


def test_reindex_requires_admin_token():
    with TestClient(app) as client:
        r = client.post("/api/v1/knowledge/reindex")
    assert r.status_code == 403


def test_reindex_rejects_wrong_admin_token(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "correct-token")
    with TestClient(app) as client:
        r = client.post("/api/v1/knowledge/reindex", headers={"X-Admin-Token": "wrong-token"})
    assert r.status_code == 403


def test_generate_rejects_unsupported_file_type(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("GROQ_API_KEY", "")
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/compliance/generate",
            data={"customer_name": "Acme", "project_name": "Test"},
            files={"file": ("notes.txt", b"hello", "text/plain")},
        )
    assert r.status_code == 415


def test_generate_returns_503_when_agent_not_configured(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("GROQ_API_KEY", "")
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/compliance/generate",
            data={"customer_name": "Acme", "project_name": "Test"},
            files={"file": ("req.pdf", b"%PDF-1.4 fake", "application/pdf")},
        )
    assert r.status_code == 503


def test_job_not_found_returns_404():
    with TestClient(app) as client:
        r = client.get("/api/v1/compliance/00000000-0000-0000-0000-000000000000")
    assert r.status_code == 404


def test_summary_job_not_found_returns_404():
    with TestClient(app) as client:
        r = client.post("/api/v1/compliance/00000000-0000-0000-0000-000000000000/summary")
    assert r.status_code == 404


def test_summary_rejects_unsupported_language():
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/compliance/00000000-0000-0000-0000-000000000000/summary?language=fr"
        )
    assert r.status_code == 400


def test_invalid_job_id_format_returns_404():
    with TestClient(app) as client:
        r = client.get("/api/v1/compliance/not-a-valid-uuid/pdf")
    assert r.status_code == 404
