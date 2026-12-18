"""Shared secrets shorter than 32 characters are refused outside dev and test (#703)."""

import pytest
from pydantic import ValidationError

from app.config import Settings
from bss_mcp.config import Settings as McpSettings

SHORT = "s3cr3t-value-in-error?" + "y" * 9  # 31 characters, easy to spot in a message
LONG = "z" * 32

APP_SECRETS = ["bss_service_secret", "bss_smoke_secret", "bss_selfcare_secret", "bss_metrics_token"]
MCP_SECRETS = ["bss_service_secret", "bss_metrics_token"]


def test_short_is_31():
    assert len(SHORT) == 31


@pytest.mark.parametrize("env", ["prod", "staging"])
@pytest.mark.parametrize("field", APP_SECRETS)
def test_app_refuses_short_secret_in_production(env, field):
    with pytest.raises(ValidationError, match=field.upper()) as exc:
        Settings(app_env=env, **{field: SHORT})
    assert "32 characters" in str(exc.value)
    assert SHORT not in str(exc.value)


@pytest.mark.parametrize("env", ["prod", "staging"])
@pytest.mark.parametrize("field", MCP_SECRETS)
def test_mcp_refuses_short_secret_in_production(env, field):
    with pytest.raises(ValidationError, match=field.upper()) as exc:
        McpSettings(app_env=env, **{field: SHORT})
    assert SHORT not in str(exc.value)


@pytest.mark.parametrize("env", ["dev", "test"])
def test_short_secrets_accepted_locally(env):
    values = {field: f"{i}{SHORT}"[:31] for i, field in enumerate(APP_SECRETS)}
    assert Settings(app_env=env, **values).bss_service_secret == values["bss_service_secret"]
    assert McpSettings(app_env=env, bss_service_secret=SHORT, bss_metrics_token=SHORT)


def test_empty_secrets_accepted_in_production():
    assert Settings(app_env="prod", **dict.fromkeys(APP_SECRETS, "")).bss_service_secret == ""
    assert McpSettings(app_env="prod", **dict.fromkeys(MCP_SECRETS, "")).bss_service_secret == ""


def test_long_secrets_accepted_in_production():
    values = {field: LONG + str(i) for i, field in enumerate(APP_SECRETS)}
    assert Settings(app_env="prod", **values).bss_smoke_secret == values["bss_smoke_secret"]
    assert McpSettings(app_env="prod", bss_service_secret=LONG, bss_metrics_token=LONG)
