"""Exercise a persistent goal without a gateway, model, network or a real user."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import importlib.util
import socket
import subprocess

PLUGIN = Path(__file__).resolve().parents[1] / "hermes/plugins/jarvis-work"


def load():
    spec = importlib.util.spec_from_file_location("demo_worker", PLUGIN / "work.py")
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    return worker


def demo():
    with TemporaryDirectory() as temp, patch.object(Path, "home", return_value=Path(temp)), \
            patch.object(socket.socket, "connect", side_effect=AssertionError), \
            patch.object(subprocess, "Popen", side_effect=AssertionError):
        home = Path(temp) / ".hermes"
        profile = home / "profiles/q"
        profile.mkdir(parents=True)
        (profile / "config.yaml").touch()
        (home / ".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
        worker = load()
        request = dict(source_id="suppliers", title="Compare two suppliers",
                       instructions="Compare delivery times for two suppliers.")
        task = worker.create("q", request, "777", "1")
        print("Created:", task["title"], "-", task["status"])
        worker.close_db()
        worker = load()
        again = worker.create("q", request, "777", "1")
        assert again["duplicate"] and again["id"] == task["id"]
        print("After reload: same goal, no duplicate")
        stopped = worker.manage("q", "777", "2", dict(action="stop", id=task["id"], revision=task["revision"]))
        assert stopped["status"] == "cancelled"
        worker.close_db()
        print("Stopped. No messages sent.")


if __name__ == "__main__":
    demo()
