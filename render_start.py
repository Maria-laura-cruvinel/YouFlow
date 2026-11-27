"""supervisiona o backend e o Streamlit no mesmo contêiner."""

import os
import signal
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from threading import Event

ROOT = Path(__file__).resolve().parent


def heartbeat(path):
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            row = db.execute("SELECT heartbeat FROM dashboard WHERE id=1").fetchone()
        return row[0] if row else 0
    except sqlite3.Error:
        return 0


def shutdown(backend, frontend):
    children = [child for child in (frontend, backend) if child is not None]
    for child in children:
        if child.poll() is None:
            if child is backend and os.name == "posix":
                child.send_signal(signal.SIGINT)
            else:
                child.terminate()
    deadline = time.monotonic() + 8
    for child in children:
        try:
            child.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def supervise(stop):
    env = os.environ.copy()
    path = Path(env.get("YOUFLOW_DB", "/runtime/youflow.sqlite3")).resolve()
    env.update(YOUFLOW_DB=str(path), YOUFLOW_REQUIRE_MODELS="true")
    env.setdefault("YOUFLOW_PUBLIC", "true")
    path.parent.mkdir(parents=True, exist_ok=True)
    port = int(env.get("PORT", "8501"))
    if not 1 <= port <= 65535:
        raise ValueError("PORT deve estar entre 1 e 65535.")
    frontend_env = {key: value for key, value in env.items() if not key.startswith("GROQ_")}
    backend = frontend = None
    started = time.time()
    try:
        backend = subprocess.Popen([sys.executable, "-m", "operations_backend"], cwd=ROOT, env=env)
        deadline = time.monotonic() + 90
        while not stop.is_set():
            if backend.poll() is not None:
                print(f"Backend encerrou na inicialização ({backend.returncode}).", file=sys.stderr)
                return 1
            if heartbeat(path) >= started:
                break
            if time.monotonic() >= deadline:
                print("Backend não publicou o primeiro estado.", file=sys.stderr)
                return 1
            stop.wait(.25)
        if stop.is_set():
            return 0
        frontend = subprocess.Popen(
            [sys.executable, "-m", "streamlit", "run", "app.py", "--server.address=0.0.0.0",
             f"--server.port={port}", "--server.headless=true", "--browser.gatherUsageStats=false"],
            cwd=ROOT, env=frontend_env,
        )
        while not stop.wait(1):
            for label, child in (("Backend", backend), ("Streamlit", frontend)):
                if child.poll() is not None:
                    print(f"{label} encerrou ({child.returncode}).", file=sys.stderr)
                    return 1
            if time.time() - heartbeat(path) > 15:
                print("Backend deixou de publicar sinais de atividade.", file=sys.stderr)
                return 1
        return 0
    finally:
        shutdown(backend, frontend)


if __name__ == "__main__":
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    raise SystemExit(supervise(stop))
