"""Readiness distinguishes required failures from optional degradation."""

import asyncio

from backend.health import DependencyProbe, HealthProbeError, HealthService
from backend.health.providers import OpenAICompatibleProviderProbe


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


def test_provider_probe_sanitizes_transport_failures_without_network() -> None:
    class Models:
        async def list(self) -> None:
            raise RuntimeError("secret endpoint and token")

    class Client:
        models = Models()

    probe = OpenAICompatibleProviderProbe(
        api_key="test", base_url="https://example.test/v1", error_code="llm_unavailable"
    )
    probe._client = Client()  # type: ignore[assignment]

    report = asyncio.run(
        HealthService([DependencyProbe("llm_provider", True, probe.check)]).check(detailed=True)
    )

    check = report.checks["llm_provider"]
    assert check.error_code == "llm_unavailable"
    assert check.message == "Provider connectivity check failed."
    assert "secret" not in repr(report)
