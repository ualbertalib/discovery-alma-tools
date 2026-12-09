"""Run folders: everything one use of a tool reads and writes.

    runs/<YYYYMMDD-HHMMSS>-<tool>-<6 hex>/
        run.json              tool, user, environment, form values, uploaded file names
        inputs/               uploaded files, saved under fixed names
        outputs/              files people can download
        <step>.status.json    running / done / failed, with times    (step = "run" or an action, e.g. "apply")
        <step>.result.json    what the page shows (see registry.Result)
        <step>.log            what the step printed (written by the web page's background wrapper)
        work/                 the tool's own files (not shown or downloadable)
    runs/audit.log            one JSON line per run, action and write to Alma

The web pages only ever pass a run's folder name, and RUN_NAME_RE is checked
before it is used in a path, so a name from the browser can't point elsewhere.
"""

import json
import os
import re
import secrets
import shutil
import time
from datetime import datetime
from pathlib import Path

from .config import Settings

# \Z, not $: "$" would also accept a name ending in a newline.
RUN_NAME_RE = re.compile(r"^\d{8}-\d{6}-[a-z][a-z0-9_]{0,40}-[0-9a-f]{6}\Z")
STEP_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}\Z")


def _write_json(path: Path, data) -> None:
    """Write JSON atomically, so a page reading it never sees half a file."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


class Run:
    def __init__(self, path: Path):
        self.path = path
        self.name = path.name

    @property
    def info(self) -> dict:
        return _read_json(self.path / "run.json", {})

    @property
    def inputs(self) -> Path:
        return self.path / "inputs"

    @property
    def outputs(self) -> Path:
        return self.path / "outputs"

    @property
    def work(self) -> Path:
        d = self.path / "work"
        d.mkdir(exist_ok=True)
        return d

    def status(self, step: str = "run") -> dict:
        return _read_json(self.path / f"{step}.status.json", {})

    def set_status(self, step: str, state: str, user: str, **extra) -> None:
        status = self.status(step)
        now = time.time()
        if state == "running":
            status = {"state": "running", "user": user, "started": now}
        else:
            status.update({"state": state, "finished": now})
        status.update(extra)
        _write_json(self.path / f"{step}.status.json", status)

    def result(self, step: str = "run") -> dict:
        return _read_json(self.path / f"{step}.result.json", {})

    def save_result(self, step: str, result: dict) -> None:
        _write_json(self.path / f"{step}.result.json", result)


def create_run(settings: Settings, tool: str, user: str, environment: str | None,
               params: dict, files: dict[str, Path]) -> Run:
    """Make a new run folder, copy the uploaded files into inputs/, and record the form values."""
    settings.runs_dir.mkdir(parents=True, exist_ok=True)
    name = f"{datetime.now():%Y%m%d-%H%M%S}-{tool}-{secrets.token_hex(3)}"
    path = settings.runs_dir / name
    (path / "inputs").mkdir(parents=True)
    (path / "outputs").mkdir()
    saved = {}
    for field, src in files.items():
        dest = path / "inputs" / f"{field}{src.suffix.lower()}"
        shutil.copyfile(src, dest)
        saved[field] = dest.name
    _write_json(path / "run.json", {
        "tool": tool, "user": user, "environment": environment, "created": time.time(),
        "params": params, "files": saved,
    })
    return Run(path)


def open_run(settings: Settings, name: str) -> Run:
    if not RUN_NAME_RE.match(name or ""):
        raise ValueError(f"'{name}' is not a run name.")
    path = settings.runs_dir / name
    if not (path / "run.json").is_file():
        raise ValueError(f"Run {name} doesn't exist.")
    return Run(path)


def audit(settings: Settings, **entry) -> None:
    """Add one line to runs/audit.log. Never raises: a full disk mustn't hide the real result."""
    entry = {"time": datetime.now().astimezone().isoformat(timespec="seconds"), **entry}
    try:
        settings.runs_dir.mkdir(parents=True, exist_ok=True)
        with open(settings.runs_dir / "audit.log", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass
