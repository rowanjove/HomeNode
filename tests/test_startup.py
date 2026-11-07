"""Verify standalone CLI startup with isolated state and no active discovery."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.request import build_opener, ProxyHandler
ROOT = Path(__file__).resolve().parents[1]

class Startup(unittest.TestCase):
    def test_cli_starts_and_stops_with_external_state(self):
        with tempfile.TemporaryDirectory() as folder:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            env = {**os.environ, "HOMENODE_AUTO_SCAN": "0", "HOMENODE_SERVICES": "0",
                   "HOMENODE_INTERNET": "0", "HOMENODE_IP_GEO": "0", "HOMENODE_WIFI_SCAN": "0",
                   "HOMENODE_DIR": folder, "HOMENODE_INTERFACE": "lo"}
            process = subprocess.Popen([sys.executable, str(ROOT / "backend/homeradar.py"),
                "--port", str(port)],
                cwd=folder, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            client = build_opener(ProxyHandler({}))
            try:
                deadline = time.monotonic() + 8
                while True:
                    try:
                        with client.open("http://127.0.0.1:" + str(port) + "/api/health", timeout=1) as response:
                            health = json.load(response)["data"]
                        break
                    except OSError:
                        if process.poll() is not None or time.monotonic() > deadline:
                            self.fail("Isolated CLI did not start")
                        time.sleep(.05)
                self.assertEqual(health["mode"], "node")
                with client.open("http://127.0.0.1:" + str(port) + "/", timeout=2) as response:
                    self.assertIn(b"HomeNode", response.read())
            finally:
                process.terminate()
                try: stdout, stderr = process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    stdout, stderr = process.communicate()
            self.assertEqual(process.returncode, 0, stderr.decode(errors="replace"))
            self.assertTrue((Path(folder) / "homenode-events.jsonl").exists())

if __name__ == "__main__": unittest.main()
