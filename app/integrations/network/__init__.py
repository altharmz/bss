"""The network (T-Mobile) provisioning adapter: the interface, its stub and a TMF641 client.

`BSS_NETWORK_ADAPTER` selects the implementation at startup (`stub`, the default, or
`tmf641`, tmf641.py); an unknown value fails startup (app/config.py) and `adapter()`.
"""

from app.config import settings
from app.integrations.network.interface import (
    COMMANDS,
    COMPLETED,
    FINAL_STATES,
    OPEN_STATES,
    SERVICE_ORDER_STATES,
    CommandStatus,
    DeviceCheck,
    EsimProfile,
    NetworkAdapter,
    NetworkRefused,
    NetworkTemporary,
    NumberPoolExhausted,
    PortOutRequest,
    PortStatus,
    UsageRecord,
)

__all__ = [
    "COMMANDS",
    "COMPLETED",
    "FINAL_STATES",
    "OPEN_STATES",
    "SERVICE_ORDER_STATES",
    "CommandStatus",
    "DeviceCheck",
    "EsimProfile",
    "NetworkAdapter",
    "NetworkRefused",
    "NetworkTemporary",
    "NumberPoolExhausted",
    "PortOutRequest",
    "PortStatus",
    "UsageRecord",
    "adapter",
]

_ADAPTERS: dict[str, NetworkAdapter] = {}


def _usage_load():  # noqa: ANN202 - imported lazily, like the stub
    """The load-test usage generator when BSS_STUB_USAGE_RATE is set (refused unless
    APP_ENV=test), else None."""
    if not settings.stub_usage_rate:
        return None
    from datetime import timedelta
    from functools import partial
    from zoneinfo import ZoneInfo

    from app.integrations.network.usage_load import UsageLoad, assigned_numbers
    from app.worker.runtime import clock_from_environment

    return UsageLoad(
        settings.stub_usage_rate,
        app_env=settings.app_env,
        # the worker's clock: a load test's business date (WORKER_FAKE_CLOCK=running) dates
        # the records too
        clock=clock_from_environment(),
        tz=ZoneInfo(settings.billing_tz),
        numbers=partial(assigned_numbers, settings.database_url),
        hour=None if settings.stub_usage_hour < 0 else settings.stub_usage_hour,
        backlog=timedelta(seconds=settings.stub_usage_backlog),
    )


def adapter() -> NetworkAdapter:
    name = settings.network_adapter
    if name not in _ADAPTERS:
        if name == "stub":
            from app.integrations.network.stub import StubNetwork

            _ADAPTERS[name] = StubNetwork(_usage_load())
        elif name == "tmf641":
            from zoneinfo import ZoneInfo

            from app.integrations.network.tmf641 import Tmf641Network

            _ADAPTERS[name] = Tmf641Network(
                settings.tmf641_url,
                token=settings.tmf641_token,
                timeout=settings.tmf641_timeout,
                tz=ZoneInfo(settings.billing_tz),
            )
        else:
            raise ValueError(f"unknown BSS_NETWORK_ADAPTER {name!r}")
    return _ADAPTERS[name]
