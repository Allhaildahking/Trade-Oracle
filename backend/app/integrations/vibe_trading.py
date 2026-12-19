# ruff: noqa: E501
"""Safe adapter for the optional Vibe-Trading research runtime.

Trade Oracle remains the system of record for signal validation and execution
permissions. This adapter exposes Vibe-Trading's bounded research CLI without
granting access to its agent orchestration or broker execution surfaces.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from importlib.metadata import PackageNotFoundError, version
import os
from pathlib import Path
import re
import shutil
import subprocess

PACKAGE_NAME = "vibe-trading-ai"
EXECUTABLE_NAME = "vibe-trading"
# Only read-only CLI subcommands are exposed. Top-level names alone are not
# a security boundary: paper orders and project creation mutate local state.
READ_ONLY_SUBCOMMANDS = {
    "alpha": frozenset({"list", "show"}),
    "project": frozenset({"list", "show", "search"}),
    "portfolio": frozenset({"show", "history", "changes", "sources"}),
}
SAFE_OPTIONS = {
    ("alpha", "list"): {"--json": None, "--limit": "int", "--zoo": "text", "--theme": "text", "--universe": "text"},
    ("alpha", "show"): {"--brief": None},
    ("project", "list"): {"--status": "enum"},
    ("project", "search"): {"--target": "enum", "--project": "id", "--limit": "int"},
    ("portfolio", "show"): {"--snapshot-id": "id"},
    ("portfolio", "history"): {"--limit": "int"},
    ("portfolio", "changes"): {"--currency": "text", "--snapshot-id": "id", "--baseline-id": "id"},
}
SAFE_ENUMS = {
    "--status": frozenset({"active", "archived", "all"}),
    "--target": frozenset({"projects", "ideas", "notes"}),
    "--zoo": frozenset({"alpha101", "gtja191", "qlib158", "academic", "fundamental"}),
    "--universe": frozenset({"equity_us", "equity_cn", "equity_hk", "equity_in", "equity_kr", "crypto", "futures"}),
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
    subcommand = parts[1]
    options = SAFE_OPTIONS.get((command, subcommand), {})
    positional = []
    index = 2
    while index < len(parts):
        argument = parts[index]
        if argument.startswith("-"):
            kind = options.get(argument, "blocked")
            if kind == "blocked":
                raise VibeTradingCommandError(f"Option '{argument}' is not permitted.")
            if kind is None:
                index += 1
                continue
            index += 1
            if index >= len(parts) or parts[index].startswith("-"):
                raise VibeTradingCommandError(f"Option '{argument}' requires a value.")
            value = parts[index]
            if kind == "int":
                try:
                    number = int(value)
                except ValueError as exc:
                    raise VibeTradingCommandError(f"Option '{argument}' requires an integer.") from exc
                maximum = 2000 if (command, subcommand) == ("portfolio", "history") else 500
                if number < 0 or number > maximum:
                    raise VibeTradingCommandError(f"Option '{argument}' is outside its permitted range.")
            elif kind == "enum":
                if value not in SAFE_ENUMS.get(argument, frozenset()):
                    raise VibeTradingCommandError(f"Value for '{argument}' is not permitted.")
            elif kind == "id" and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
                raise VibeTradingCommandError(f"Value for '{argument}' is not a valid identifier.")
            elif kind == "text" and (len(value) > 120 or "\\x00" in value):
                raise VibeTradingCommandError(f"Value for '{argument}' is too long or invalid.")
            index += 1
        else:
            positional.append(argument)
            index += 1
    required = {("alpha", "show"): 1, ("project", "show"): 1}
    maximum_positional = {("alpha", "show"): 1, ("project", "show"): 1, ("project", "search"): 1}
    if len(positional) < required.get((command, subcommand), 0) or len(positional) > maximum_positional.get((command, subcommand), 0):
        raise VibeTradingCommandError("Unexpected positional arguments for this read-only command.")
    if positional and not all(re.fullmatch(r"[A-Za-z0-9_. -]{1,200}", value) for value in positional):
        raise VibeTradingCommandError("Positional argument contains unsupported characters.")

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


BENCH_ZOOS = frozenset({"alpha101", "gtja191", "qlib158", "academic", "fundamental"})
BENCH_UNIVERSES = frozenset({"csi300", "sp500", "nifty100"})
MAX_BENCH_TIMEOUT_SECONDS = 1200


def build_alpha_bench_command(
    *,
    zoo: str,
    universe: str,
    period: str,
    top: int = 20,
    horizon: int = 1,
    strict: bool = True,
    random_seeds: int = 5,
    executable: str | None = None,
) -> list[str]:
    """Build a bounded upstream factor benchmark command with no user paths."""
    if zoo not in BENCH_ZOOS:
        raise VibeTradingCommandError("Unsupported Alpha Zoo.")
    if universe not in BENCH_UNIVERSES:
        raise VibeTradingCommandError("Unsupported cross-sectional benchmark universe.")
    year_range = re.fullmatch(r"(\d{4})-(\d{4})", period)
    date_range = re.fullmatch(r"(\d{4}-\d{2}-\d{2})/(\d{4}-\d{2}-\d{2})", period)
    try:
        if year_range:
            start_year, end_year = (int(value) for value in year_range.groups())
            valid_period = 1990 <= start_year <= end_year <= 2099 and end_year - start_year <= 10
        elif date_range:
            start_date, end_date = (
                datetime.strptime(value, "%Y-%m-%d") for value in date_range.groups()
            )
            valid_period = start_date <= end_date and end_date - start_date <= timedelta(days=3653)
        else:
            valid_period = False
    except ValueError:
        valid_period = False
    if not valid_period:
        raise VibeTradingCommandError(
            "Period must be a valid ordered YYYY-YYYY or YYYY-MM-DD/YYYY-MM-DD range."
        )
    if not 1 <= top <= 50 or not 1 <= horizon <= 252 or not 1 <= random_seeds <= 10:
        raise VibeTradingCommandError("Benchmark limits are outside the permitted range.")
    binary = executable or shutil.which(EXECUTABLE_NAME)
    if not binary:
        raise VibeTradingUnavailable("Install the 'vibe-trading' optional dependency.")
    command = [
        binary, "alpha", "bench", "--zoo", zoo, "--universe", universe,
        "--period", period, "--top", str(top), "--horizon", str(horizon),
    ]
    if strict:
        command.extend(["--strict", "--random-seeds", str(random_seeds)])
    return command


def run_alpha_bench(
    *,
    zoo: str,
    universe: str,
    period: str,
    top: int,
    horizon: int,
    strict: bool,
    random_seeds: int,
    enabled: bool,
    home: str | os.PathLike[str] | None = None,
) -> dict[str, str | int]:
    """Run a trusted upstream Alpha Zoo benchmark in a bounded subprocess."""
    if not enabled:
        raise VibeTradingUnavailable("Vibe-Trading integration is disabled.")
    status = inspect_runtime(enabled=enabled, home=home)
    if not status.installed or not status.executable:
        raise VibeTradingUnavailable("Vibe-Trading is not installed in this environment.")
    command = build_alpha_bench_command(
        zoo=zoo, universe=universe, period=period, top=top, horizon=horizon,
        strict=strict, random_seeds=random_seeds, executable=status.executable,
    )
    working_directory = Path(status.home) if status.home else None
    if working_directory is not None and not working_directory.is_dir():
        raise VibeTradingUnavailable("VIBE_TRADING_HOME must point to an existing directory.")
    environment = _runtime_environment(os.environ, home=status.home)
    try:
        completed = subprocess.run(
            command, cwd=working_directory, env=environment,
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=MAX_BENCH_TIMEOUT_SECONDS, check=False, shell=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise VibeTradingUnavailable("Alpha Zoo benchmark exceeded its 20-minute execution limit.") from exc
    except OSError as exc:
        raise VibeTradingUnavailable("Alpha Zoo benchmark could not be started.") from exc
    return {
        "returncode": completed.returncode,
        "stdout": completed.stdout[-MAX_OUTPUT_CHARS:],
        "stderr": completed.stderr[-MAX_OUTPUT_CHARS:],
    }
