"""A process is warm before it takes a request (#825, app/warmup.py): what the first
requests used to build is there once the lifespan has started."""

from unittest.mock import patch

import fastapi.routing
import pytest
from fastapi.testclient import TestClient

from app.api import specschema
from app.main import app

pytestmark = pytest.mark.smoke


@pytest.fixture
def cold():
    """The app as a new process has it: no spec parsed, no route context built."""
    specschema.schemas.cache_clear()
    for route in app.router.routes:
        if hasattr(route, "_effective_candidates_version"):
            route._effective_candidates_version = None


def test_the_lifespan_parses_every_vendored_spec(cold):
    with TestClient(app):
        assert specschema.schemas.cache_info().currsize == len(specschema.SPEC_FILES)
        with patch.object(specschema.yaml, "load") as parse:
            for name in specschema.SPEC_FILES:
                specschema.schemas(name)
        parse.assert_not_called()


def test_no_request_builds_the_routes(cold):
    """FastAPI builds an included router's routes when a request first tries to match
    them; /livez is behind every one of them."""
    context = fastapi.routing._EffectiveRouteContext
    with patch.object(context, "from_api_route", wraps=context.from_api_route) as build:
        with TestClient(app) as client:
            built = build.call_count
            assert client.get("/livez").status_code == 200
            assert client.get("/no-such-path").status_code == 404
        assert built > 100
        assert build.call_count == built
