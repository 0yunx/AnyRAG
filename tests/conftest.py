"""Keep paid/networked smoke tests behind an explicit double opt-in."""

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--run-live",
        action="store_true",
        default=False,
        help="Enable tests marked live; also requires RUN_LIVE_SMOKE_TESTS=true.",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--run-live"):
        return
    mark_expression = str(config.getoption("markexpr") or "")
    if mark_expression.strip().casefold() == "live":
        raise pytest.UsageError("Live tests require --run-live and RUN_LIVE_SMOKE_TESTS=true.")
    skip = pytest.mark.skip(
        reason="live smoke disabled; pass --run-live and RUN_LIVE_SMOKE_TESTS=true"
    )
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)
