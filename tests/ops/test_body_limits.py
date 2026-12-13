import asyncio
import base64
import json

import pytest

from app import metrics
from app.api import catalog_jobs
from app.api.errors import TmfError
from app.body_limits import BodyLimitMiddleware
from app.config import settings
from app.internal import wholesale

pytestmark = pytest.mark.smoke
PATH = "/tmf-api/partyManagement/v5/individual"
JSON = {"Content-Type": "application/json"}


@pytest.mark.parametrize("chunked", [False, True])
def test_body_limit(api, caplog, chunked):
    caplog.set_level("INFO", logger="app.request")
    counter = metrics.REQUESTS.labels("POST", PATH, "413")
    before = counter._value.get()
    chunk = b" " * 1048576
    content = iter([chunk, chunk]) if chunked else chunk * 2
    response = api.client.post(PATH, content=content, headers=JSON)
    assert ("content-length" not in response.request.headers) == chunked
    assert response.status_code == 413
    assert response.json()["code"] == "bodyTooLarge"
    assert counter._value.get() == before + 1
    assert any(getattr(r, "route", None) == PATH and r.status == 413 for r in caplog.records)


def test_stream_stops_at_first_excess_byte(monkeypatch):
    monkeypatch.setattr(settings, "bss_max_body_bytes", 4)
    chunks = iter([b"ab", b"cd", b"e"])

    async def receive():
        return {"type": "http.request", "body": next(chunks), "more_body": True}

    async def reader(scope, receive, send):
        assert (await receive())["body"] == b"ab"
        assert (await receive())["body"] == b"cd"
        with pytest.raises(TmfError) as error:
            await receive()
        assert error.value.code == "bodyTooLarge"

    scope = {"type": "http", "method": "POST", "path": PATH, "headers": []}
    asyncio.run(BodyLimitMiddleware(reader)(scope, receive, None))


def test_declared_size_rejected_before_read(api, monkeypatch):
    monkeypatch.setattr(settings, "bss_max_body_bytes", 10)
    response = api.client.post(PATH, content=b"{}", headers={**JSON, "Content-Length": "11"})
    assert response.status_code == 413


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_depth(api, encoding, caplog):
    caplog.set_level("INFO", logger="app.request")
    counter = metrics.REQUESTS.labels("POST", PATH, "400")
    before = counter._value.get()
    value = json.dumps('"[{' * 100 + "\\")
    body = "[" * 63 + '{"value":' + value + "}" + "]" * 63
    parsed = api.client.post(PATH, content=body.encode(encoding), headers=JSON)
    assert parsed.json()["message"] == "the request body must be a JSON object"
    response = api.client.post(PATH, content=f"[{body}]".encode(encoding), headers=JSON)
    assert response.status_code == 400
    assert response.json()["code"] == "bodyTooDeep"
    assert counter._value.get() == before + 2
    assert sum(getattr(r, "route", None) == PATH and r.status == 400 for r in caplog.records) == 2


def test_invoice_maximum_reaches_validation(api):
    response = api.client.post(
        wholesale.BASE + "/invoice",
        headers={"Content-Type": "text/csv"},
        content=b" " * wholesale.MAX_BYTES,
    )
    assert "invoiceNumber is required" in response.json()["message"]


def test_catalog_document_limit(api):
    raw = b'{"@type":"BssCatalogDocument","version":1}'.ljust(catalog_jobs.MAX_DOCUMENT_BYTES)
    url = catalog_jobs.DATA_PREFIX + base64.b64encode(raw).decode()
    response = api.post(catalog_jobs.BASE + "/importJob", {"@type": "ImportJob", "url": url})
    assert response.status_code == 201
    assert response.json()["status"] == "Succeeded"


def test_catalog_depth(api):
    raw = b"[" * 65 + b"]" * 65
    url = catalog_jobs.DATA_PREFIX + base64.b64encode(raw).decode()
    response = api.post(catalog_jobs.BASE + "/importJob", {"@type": "ImportJob", "url": url})
    assert response.status_code == 400
    assert response.json()["code"] == "bodyTooDeep"
