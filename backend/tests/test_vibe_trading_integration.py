from __future__ import annotations

import pytest

from app.integrations.vibe_trading import (
    VibeTradingCommandError,
    VibeTradingUnavailable,
    _runtime_environment,
    build_alpha_bench_command,
    build_research_command,
    run_research_command,
)


@pytest.mark.parametrize(
    "arguments",
    [
        ["alpha", "list"],
        ["alpha", "list", "--json", "--limit", "100"],
        ["alpha", "show", "alpha101_001", "--brief"],
        ["alpha", "show", "momentum_12_1"],
        ["project", "list"],
        ["project", "search", "gold"],
        ["project", "list", "--status", "active"],
        ["portfolio", "show"],
        ["portfolio", "history"],
        ["portfolio", "history", "--limit", "200"],
        ["portfolio", "sources"],
    ],
)
def test_read_only_research_commands_are_available(arguments: list[str]) -> None:
    assert build_research_command(
        arguments, executable="/usr/bin/vibe-trading"
    ) == ["/usr/bin/vibe-trading", *arguments]


@pytest.mark.parametrize(
    "arguments",
    [
        ["run", "-p", "write a strategy"],
        ["paper", "order", "account-id"],
        ["paper", "create", "--label", "test"],
        ["portfolio", "refresh"],
        ["portfolio", "rebalance"],
        ["project", "create", "new-project"],
        ["project", "idea", "project-id", "new idea"],
        ["alpha", "bench", "momentum_12_1"],
        ["alpha", "export-manifest", "--out", "/tmp/manifest.json"],
        ["options", "chain"],
        ["live", "start"],
        ["serve"],
        ["mcp"],
        ["shell"],
        ["python", "-c", "print(1)"],
    ],
)
def test_mutating_execution_and_unreviewed_commands_are_blocked(
    arguments: list[str],
) -> None:
    with pytest.raises(VibeTradingCommandError):
        build_research_command(arguments, executable="/usr/bin/vibe-trading")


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

@pytest.mark.parametrize(
    "arguments",
    [
        ["alpha", "list", "--out", "/tmp/manifest.json"],
        ["alpha", "list", "--limit", "999999"],
        ["alpha", "bench", "--zoo", "alpha101"],
        ["project", "list", "--status", "all", "--delete"],
        ["portfolio", "refresh"],
        ["portfolio", "show", "--snapshot-id", "../../secret"],
    ],
)
def test_unsafe_flags_and_paths_are_rejected(arguments: list[str]) -> None:
    with pytest.raises(VibeTradingCommandError):
        build_research_command(arguments, executable="/usr/bin/vibe-trading")

def test_alpha_bench_command_is_bounded_and_strict_by_default() -> None:
    command = build_alpha_bench_command(
        zoo="alpha101", universe="csi300", period="2020-2025",
        top=20, horizon=1, strict=True, random_seeds=5,
        executable="/usr/bin/vibe-trading",
    )
    assert command == [
        "/usr/bin/vibe-trading", "alpha", "bench", "--zoo", "alpha101",
        "--universe", "csi300", "--period", "2020-2025", "--top", "20",
        "--horizon", "1", "--strict", "--random-seeds", "5",
    ]


@pytest.mark.parametrize(
    "overrides",
    [
        {"zoo": "unknown"},
        {"universe": "btc-usdt"},
        {"period": "2025-2020"},
        {"period": "2000-2025"},
        {"period": "2000-01-01/2025-01-01"},
        {"period": "2025-02-30/2025-03-01"},
        {"top": 500},
        {"horizon": 999},
        {"random_seeds": 50},
    ],
)
def test_alpha_bench_rejects_unbounded_or_invalid_inputs(overrides: dict) -> None:
    values = {
        "zoo": "alpha101", "universe": "csi300", "period": "2020-2025",
        "top": 20, "horizon": 1, "strict": True, "random_seeds": 5,
        "executable": "/usr/bin/vibe-trading",
    }
    values.update(overrides)
    with pytest.raises(VibeTradingCommandError):
        build_alpha_bench_command(**values)
