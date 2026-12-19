from __future__ import annotations

import pytest

from app.integrations.vibe_trading import (
    VibeTradingCommandError,
    VibeTradingUnavailable,
    _runtime_environment,
    build_research_command,
    run_research_command,
)


def test_research_command_uses_explicit_executable() -> None:
    assert build_research_command(
        ["alpha", "list"], executable="/usr/bin/vibe-trading"
    ) == ["/usr/bin/vibe-trading", "alpha", "list"]


@pytest.mark.parametrize(
    "command", ["run", "trade", "live", "serve", "mcp", "shell", "python"]
)
def test_agent_broker_and_server_surfaces_are_not_exposed(command: str) -> None:
    with pytest.raises(VibeTradingCommandError):
        build_research_command([command], executable="/usr/bin/vibe-trading")


def test_empty_command_is_rejected() -> None:
    with pytest.raises(VibeTradingCommandError):
        build_research_command([], executable="/usr/bin/vibe-trading")


def test_disabled_runtime_cannot_execute() -> None:
    with pytest.raises(VibeTradingUnavailable, match="disabled"):
        run_research_command(["alpha", "list"], enabled=False)


def test_timeout_is_bounded() -> None:
    with pytest.raises(ValueError, match="timeout"):
        run_research_command(["alpha", "list"], enabled=True, timeout=601)



def test_runtime_environment_does_not_inherit_application_secrets() -> None:
    environment = _runtime_environment(
        {
            "PATH": "/usr/bin",
            "HOME": "/tmp/research",
            "GROQ_API_KEY": "must-not-leak",
            "MT5_PASSWORD": "must-not-leak",
            "AWS_SECRET_ACCESS_KEY": "must-not-leak",
        },
        home="/tmp/oracle-user",
    )
    assert environment == {
        "PATH": "/usr/bin",
        "HOME": "/tmp/research",
        "VIBE_TRADING_HOME": "/tmp/oracle-user",
    }
