"""Readiness distinguishes required failures from optional degradation."""

import asyncio

from backend.health import DependencyProbe, HealthProbeError, HealthService


async def _ok() -> None:
    return None


async def _required_failure() -> None:
    raise HealthProbeError("connection_timeout")


async def _optional_failure() -> None:
    raise HealthProbeError("provider_unavailable")


def test_required_failure_is_unready_and_optional_failure_is_degraded() -> None:
    required = asyncio.run(
        HealthService(
            [
                DependencyProbe("sqlite", True, _ok),
                DependencyProbe("chroma", True, _required_failure),
            ]
        ).check()
    )
    assert not required.ready and required.status == "unready"
    assert required.failures == ("chroma:connection_timeout",)

    optional = asyncio.run(
        HealthService(
            [
                DependencyProbe("sqlite", True, _ok),
                DependencyProbe("reranker", False, _optional_failure),
            ]
        ).check()
    )
    assert optional.ready and optional.status == "degraded"

