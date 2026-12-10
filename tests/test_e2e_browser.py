"""Real-browser run of the rider flow (Playwright via node). Slow (~45 s). Skip with GH_SKIP_E2E=1."""
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def _has_playwright():
    if shutil.which("node") is None:
        return False
    return subprocess.run(["node", "-e", "require('playwright')"], capture_output=True).returncode == 0


@pytest.mark.skipif(os.environ.get("GH_SKIP_E2E") == "1" or not _has_playwright(), reason="node/playwright not available or GH_SKIP_E2E=1")
def test_signup_to_safety_timer_to_control_room(tmp_path):
    port = _free_port()
    env = dict(os.environ, PORT=str(port), GH_DB=str(tmp_path / "e2e.db"), GH_PIN="1234", GH_SECRET="e2e", GH_SAFETY_S="90")
    srv = subprocess.Popen([sys.executable, "app.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(60):
            try:
                urllib.request.urlopen(base + "/api/health", timeout=1); break
            except Exception:
                time.sleep(0.25)
        shots = os.environ.get("GH_E2E_SHOTS", "")
        p = subprocess.run(["node", os.path.join(ROOT, "tests", "e2e", "safety_flow.js"), base] + ([shots] if shots else []),
                           capture_output=True, text=True, timeout=240)
        print(p.stdout)
        assert p.returncode == 0 and "E2E OK" in p.stdout, p.stdout + p.stderr
    finally:
        srv.terminate()
        try:
            srv.wait(5)
        except Exception:
            srv.kill()
