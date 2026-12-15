"""Exercise the JSON-lines bridge in a child process without external services."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading

import pytest


ROOT = Path(__file__).resolve().parents[1]

# Skip the side-effectful service constructor; retain its real file-picker method.
# Block socket creation before importing application code, and never load .env.
BOOTSTRAP = r'''
import socket
import sys

class BlockedSocket(socket.socket):
    def __init__(self, *args, **kwargs):
        raise RuntimeError("network disabled in bridge process test")
socket.socket = BlockedSocket
import app.gui.secretary_bridge as bridge
real_service = bridge.SecretaryService
class IsolatedService:
    ASSISTANT_FILE_PICKER_IGNORES = real_service.ASSISTANT_FILE_PICKER_IGNORES
    list_project_entries = real_service.list_project_entries
    def __init__(self, event_emitter):
        self.emit = event_emitter
    def get_state(self):
        self.emit("test_event", {"source": "fake service"})
        return {"ready": True}
    def shutdown(self):
        return {"stopped": True}
bridge.SecretaryService = IsolatedService
sys.exit(bridge.main())
'''


@pytest.fixture
def bridge_process(tmp_path):
    env = {
        "HOME": str(tmp_path),
        "PATH": os.defpath,
        "PYTHON_DOTENV_DISABLED": "1",
        "PYTHONNOUSERSITE": "1",
        "PYTHONUNBUFFERED": "1",
    }
    process = subprocess.Popen(
        [sys.executable, "-c", BOOTSTRAP], cwd=ROOT, env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, bufsize=1,
    )
    lines = queue.Queue()
    def read_lines():
        for line in process.stdout:
            lines.put(line)
        lines.put(None)
    reader = threading.Thread(target=read_lines, daemon=True)
    reader.start()

    def receive():
        try:
            line = lines.get(timeout=20)
            if line is None:
                raise AssertionError(f"bridge exited early: {process.stderr.read()}")
            return json.loads(line)
        except queue.Empty:
            raise AssertionError("bridge did not respond within 20 seconds") from None

    def request(payload):
        process.stdin.write(json.dumps(payload) + "\n")
        process.stdin.flush()

    yield tmp_path, process, request, receive
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    process.stdin.close()
    process.stdout.close()
    process.stderr.close()


def test_bridge_process_real_file_picker_and_lifecycle(bridge_process):
    home, process, request, receive = bridge_process
    (home / "folder").mkdir()
    (home / "notes.txt").write_text("synthetic", encoding="utf-8")
    (home / ".hidden").write_text("synthetic", encoding="utf-8")
    request({"id": "state", "method": "get_state"})
    assert receive() == {"type": "event", "event": "test_event", "data": {"source": "fake service"}}
    assert receive() == {"type": "response", "id": "state", "ok": True, "result": {"ready": True}}
    request({"id": "files", "method": "assistant_list_project_entries", "params": {"kind": "file"}})
    result = receive()
    assert result["id"] == "files" and result["ok"] is True
    assert [entry["name"] for entry in result["result"]["entries"]] == ["notes.txt"]
    assert result["result"]["path"] == str(home)
    request({"id": "missing", "method": "assistant_list_project_entries", "params": {"path": "missing"}})
    assert receive() == {"type": "response", "id": "missing", "ok": False, "error": "path must be a directory"}
    process.stdin.write("not-json\n")
    process.stdin.flush()
    invalid_json = receive()
    assert invalid_json["id"] == "" and invalid_json["ok"] is False
    assert invalid_json["error"].startswith("Invalid JSON request:")
    request({"id": "bad", "method": "not_a_method", "params": {}})
    assert receive() == {"type": "response", "id": "bad", "ok": False, "error": "Unknown method: not_a_method"}
    request({"id": "end", "method": "shutdown"})
    assert receive() == {"type": "response", "id": "end", "ok": True, "result": {"stopped": True}}
    assert process.wait(timeout=5) == 0


def test_invalid_shutdown_does_not_stop_bridge(bridge_process):
    _, process, request, receive = bridge_process
    request({"id": "bad-end", "method": "shutdown", "params": []})
    assert receive()["ok"] is False
    request({"id": "still-running", "method": "get_state"})
    assert receive()["type"] == "event"
    assert receive()["id"] == "still-running"
    assert process.poll() is None


@pytest.mark.parametrize("invalid", [[], "", False, 0])
def test_bridge_process_rejects_falsey_non_object_params(bridge_process, invalid):
    _, _, request, receive = bridge_process
    request({"id": "invalid", "method": "get_state", "params": invalid})
    assert receive() == {"type": "response", "id": "invalid", "ok": False, "error": "params must be a JSON object"}
