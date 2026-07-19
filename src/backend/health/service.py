"""Concurrent timeout-bounded dependency health checks with safe diagnostics."""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from time import perf_counter
from typing import Literal

Probe = Callable[[], Awaitable[None]]


class HealthProbeError(RuntimeError):
    def __init__(self, code: str, message: str = "Dependency check failed.") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class DependencyProbe:
    name: str
    required: bool
    check: Probe
    timeout_seconds: float = 1.0


@dataclass(frozen=True)
class DependencyHealth:
    status: Literal["ok", "unavailable"]
    required: bool
    latency_ms: int
    error_code: str | None = None
    message: str | None = None
    last_success: str | None = None


@dataclass(frozen=True)
class HealthReport:
    status: Literal["healthy", "degraded", "unready"]
    ready: bool
    checked_at: str
    failures: tuple[str, ...]
    checks: dict[str, DependencyHealth]


class HealthService:
    def __init__(self, probes: Sequence[DependencyProbe]) -> None:
        names = [probe.name for probe in probes]
        if len(names) != len(set(names)):
            raise ValueError("Health probe names must be unique.")
        self._probes = tuple(probes)
        self._last_success: dict[str, str] = {}

    async def check(self, *, detailed: bool = False) -> HealthReport:
        async def run(probe: DependencyProbe) -> tuple[str, DependencyHealth]:
            started = perf_counter()
            try:
                await asyncio.wait_for(probe.check(), timeout=probe.timeout_seconds)
                checked_at = datetime.now(timezone.utc).isoformat()
                self._last_success[probe.name] = checked_at
                return probe.name, DependencyHealth(
                    status="ok",
                    required=probe.required,
                    latency_ms=round((perf_counter() - started) * 1000),
                    last_success=checked_at if detailed else None,
                )
            except TimeoutError:
                code, message = "timeout", "Dependency check timed out."
            except HealthProbeError as error:
                code, message = error.code, str(error)
            except Exception:
                code, message = "dependency_unavailable", "Dependency check failed."
            return probe.name, DependencyHealth(
                status="unavailable",
                required=probe.required,
                latency_ms=round((perf_counter() - started) * 1000),
                error_code=code,
                message=message if detailed else None,
                last_success=self._last_success.get(probe.name) if detailed else None,
            )

        checks = dict(await asyncio.gather(*(run(probe) for probe in self._probes)))
        required_failed = any(
            check.required and check.status != "ok" for check in checks.values()
        )
        optional_failed = any(
            not check.required and check.status != "ok" for check in checks.values()
        )
        status: Literal["healthy", "degraded", "unready"]
        if required_failed:
            status = "unready"
        elif optional_failed:
            status = "degraded"
        else:
            status = "healthy"
        return HealthReport(
            status=status,
            ready=not required_failed,
            checked_at=datetime.now(timezone.utc).isoformat(),
            failures=tuple(
                f"{name}:{check.error_code}"
                for name, check in checks.items()
                if check.status != "ok"
            ),
            checks=checks,
        )

