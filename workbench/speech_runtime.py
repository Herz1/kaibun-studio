"""Resolve the worker without importing speech models."""
import os
from pathlib import Path
import sys


def worker_python(root):
    override = os.environ.get("KAIBUN_WORKER_PYTHON")
    if override:
        executable = Path(override).expanduser().resolve()
        if not executable.is_file():
            raise ValueError("KAIBUN_WORKER_PYTHON must point to a Python executable")
        return executable
    venv = Path(root) / "tools/irodori-server/.venv"
    worker = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return worker if worker.is_file() else Path(sys.executable)


def select_interpreter(command, executable, worker, worker_exists, fields=()):
    required = command in {"redo", "choose", "caption", "recaption", "score"} or (
        command == "set" and any(str(field).startswith("translation=") for field in fields))
    return str(worker if required and worker_exists else executable)


def interpreter(root, command="caption", fields=()):
    return select_interpreter(command, sys.executable, worker_python(root), True, fields)


if __name__ == "__main__":
    print(worker_python(Path(__file__).resolve().parent))
