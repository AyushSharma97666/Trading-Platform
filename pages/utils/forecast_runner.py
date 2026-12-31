"""Start the forecasting project's commands in the background and follow their log (page 18).

The command runs as its own process, so it keeps going while other pages are used.
"""

import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

import pandas as pd
import psutil

import config

Command = Literal["predict", "check"]
Outcome = Literal["running", "finished", "failed", "stopped"]

_LOG_PREFIX = re.compile(r"^\S+ \S+ (?:INFO|WARNING|ERROR) [\w.]+: ")
_GROUP = re.compile(r"Stocks (\d+)-\d+ of (\d+)")
_STEP = re.compile(r"\[(\d+)/(\d+)\]")
LOG_TAIL_CHARACTERS = 4000


@dataclass(frozen=True)
class Run:
    command: Command
    pid: int
    process_started: float  # tells our process apart from a later one that reuses the pid
    started_at: str


@dataclass(frozen=True)
class RunState:
    run: Run
    outcome: Outcome
    message: str
    progress: float


def start(command: Command, symbols_file: Path | None = None) -> None:
    python = config.FORECASTING_PYTHON if config.FORECASTING_PYTHON.exists() else Path(sys.executable)
    arguments = [str(python), "-u", "-m", "forecasting.cli.all_stocks", command]
    if symbols_file is not None:
        arguments += ["--symbols", str(symbols_file)]
    config.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    with config.FORECAST_RUN_LOG.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            arguments,
            cwd=config.FORECASTING_DIR,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=flags,
        )
    run = Run(command, process.pid, _process_started(process.pid), pd.Timestamp.now().isoformat(timespec="seconds"))
    config.FORECAST_STATUS_JSON.write_text(json.dumps(asdict(run)), encoding="utf-8")


def read_state() -> RunState | None:
    """The last run started from this app, or None."""
    try:
        run = Run(**json.loads(config.FORECAST_STATUS_JSON.read_text(encoding="utf-8")))
        lines = config.FORECAST_RUN_LOG.read_text(encoding="utf-8", errors="replace").splitlines()
    except (OSError, ValueError, TypeError):
        return None
    alive = run.process_started > 0 and _process_started(run.pid) == run.process_started
    last_line = next((line for line in reversed(lines) if line.strip()), "")
    outcome: Outcome = "running" if alive else _outcome(last_line)
    return RunState(run, outcome, _LOG_PREFIX.sub("", last_line), _progress(run.command, lines))


def log_tail() -> str:
    return config.FORECAST_RUN_LOG.read_text(encoding="utf-8", errors="replace")[-LOG_TAIL_CHARACTERS:]


def _outcome(last_line: str) -> Outcome:
    """The commands always end with a line from the command line module; anything else was cut short."""
    if " ERROR forecasting.cli: " in last_line:
        return "failed"
    return "finished" if " INFO forecasting.cli: " in last_line else "stopped"


def _progress(command: Command, lines: list[str]) -> float:
    pattern = _GROUP if command == "predict" else _STEP
    for line in reversed(lines):
        match = pattern.search(line)
        if match:
            done, total = int(match.group(1)) - 1, int(match.group(2))
            return min(done / total, 1.0) if total else 0.0
    return 0.0


def _process_started(pid: int) -> float:
    try:
        return psutil.Process(pid).create_time()
    except psutil.Error:
        return 0.0
