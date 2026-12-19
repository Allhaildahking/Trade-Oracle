"""Safe adapter for the optional Vibe-Trading research runtime.

Trade Oracle remains the system of record for signal validation and execution
permissions. This adapter exposes Vibe-Trading's bounded research CLI without
granting access to its agent orchestration or broker execution surfaces.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from importlib.metadata import PackageNotFoundError, version
import os
from pathlib import Path
import shutil
import subprocess

PACKAGE_NAME = "vibe-trading-ai"
EXECUTABLE_NAME = "vibe-trading"
# Only read-only CLI subcommands are exposed. Top-level names alone are not
# a security boundary: paper orders and project creation mutate local state.
READ_ONLY_SUBCOMMANDS = {
    "alpha": frozenset({"list", "show"}),
    "project": frozenset({"list", "show", "search", "export"}),
    "portfolio": frozenset({"show", "history", "changes", "sources"}),
}
MAX_TIMEOUT_SECONDS = 600
MAX_OUTPUT_CHARS = 20_000
SAFE_ENVIRONMENT_KEYS = frozenset(
    {"PATH", "SYSTEMROOT", "WINDIR", "HOME", "USERPROFILE", "TMP", "TEMP", "LANG", "LC_ALL"}
)


@dataclass(frozen=True, slots=True)
class VibeTradingStatus:
    enabled: bool
    installed: bool
    version: str | None
    executable: str | None
    home: str | None

    def as_dict(self) -> dict[str, bool | str | None]:
        return asdict(self)


class VibeTradingUnavailable(RuntimeError):
    """Raised when the optional Vibe-Trading runtime cannot be used."""


class VibeTradingCommandError(ValueError):
    """Raised when a command is outside the research-only allowlist."""


def inspect_runtime(
    *,
    enabled: bool,
    home: str | os.PathLike[str] | None = None,
) -> VibeTradingStatus:
    """Return installation status without starting a process or network call."""
    executable = shutil.which(EXECUTABLE_NAME)
    try:
        installed_version = version(PACKAGE_NAME)
    except PackageNotFoundError:
        installed_version = None

    configured_home = home or os.getenv("VIBE_TRADING_HOME")
    resolved_home: str | None = None
    if configured_home:
        resolved_home = str(Path(configured_home).expanduser().resolve())

    return VibeTradingStatus(
        enabled=enabled,
        installed=installed_version is not None and executable is not None,
        version=installed_version,
        executable=executable,
        home=resolved_home,
    )


def build_research_command(
    arguments: Sequence[str],
    *,
    executable: str | None = None,
) -> list[str]:
    """Validate and construct a research-only CLI invocation."""
    if not arguments:
        raise VibeTradingCommandError("A Vibe-Trading command is required.")

    parts = list(arguments)
    if any(not isinstance(part, str) or not part or "\x00" in part for part in parts):
        raise VibeTradingCommandError("Command arguments must be non-empty strings.")

    command = parts[0]
    allowed_subcommands = READ_ONLY_SUBCOMMANDS.get(command)
    if allowed_subcommands is None:
        raise VibeTradingCommandError(
            f"'{command}' is not an enabled read-only research command."
        )
    if len(parts) < 2 or parts[1] not in allowed_subcommands:
        choices = ", ".join(sorted(allowed_subcommands))
        raise VibeTradingCommandError(
            f"'{command}' requires one of these read-only subcommands: {choices}."
        )

    binary = executable or shutil.which(EXECUTABLE_NAME)
    if not binary:
        raise VibeTradingUnavailable("Install the 'vibe-trading' optional dependency.")

    return [binary, *parts]


def _runtime_environment(
    source: Mapping[str, str],
    *,
    home: str | None,
) -> dict[str, str]:
    """Pass only runtime essentials; never inherit broker or provider secrets."""
    environment = {
        key: value
        for key, value in source.items()
        if key in SAFE_ENVIRONMENT_KEYS
    }
    if home:
        environment["VIBE_TRADING_HOME"] = home
    return environment


def run_research_command(
    arguments: Sequence[str],
    *,
    enabled: bool,
    home: str | os.PathLike[str] | None = None,
    timeout: int = 120,
) -> dict[str, str | int]:
    """Run one allowlisted research command without a shell.

    The agent orchestrator, API server, MCP server, and broker execution
    surfaces are deliberately excluded. Any future execution integration must
    pass through Trade Oracle's independent execution guard and demo gate.
    """
    if not enabled:
        raise VibeTradingUnavailable("Vibe-Trading integration is disabled.")

    if not 1 <= timeout <= MAX_TIMEOUT_SECONDS:
        raise ValueError(f"timeout must be between 1 and {MAX_TIMEOUT_SECONDS} seconds.")

    status = inspect_runtime(enabled=enabled, home=home)
    if not status.installed or not status.executable:
        raise VibeTradingUnavailable("Vibe-Trading is not installed in this environment.")

    command = build_research_command(arguments, executable=status.executable)
    working_directory = Path(status.home) if status.home else None
    if working_directory is not None and not working_directory.is_dir():
        raise VibeTradingUnavailable("VIBE_TRADING_HOME must point to an existing directory.")

    environment = _runtime_environment(os.environ, home=status.home)

    try:
        completed = subprocess.run(
            command,
            cwd=working_directory,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            shell=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise VibeTradingUnavailable("Vibe-Trading research command timed out.") from exc
    except OSError as exc:
        raise VibeTradingUnavailable("Vibe-Trading could not be started.") from exc

    return {
        "returncode": completed.returncode,
        "stdout": completed.stdout[-MAX_OUTPUT_CHARS:],
        "stderr": completed.stderr[-MAX_OUTPUT_CHARS:],
    }
