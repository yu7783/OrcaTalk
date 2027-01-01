"""Pairing of the web UI from devices other than the hub PC."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.main import create_app

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
NODE = shutil.which("node")


class WebPairingHubTests(unittest.TestCase):
    """The hub contract the browser code relies on."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict("os.environ", {"ORCATALK_DISABLE_DISCOVERY": "1"})
        env.start()
        self.addCleanup(env.stop)
        app = create_app(db_path=Path(tmp.name) / "test.db")
        self.pc = TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 5000))
        self.phone = TestClient(
            app,
            base_url="http://192.168.1.10:8000",
            client=("192.168.1.50", 5000),
            headers={"Origin": "http://192.168.1.10:8000"},
        )
        self.pc.__enter__()
        self.addCleanup(self.pc.__exit__, None, None, None)

    def _assert_ws_rejected(self, url: str) -> None:
        with self.assertRaises(WebSocketDisconnect):
            with self.phone.websocket_connect(url) as ws:
                ws.receive_json()

    def test_browser_pairs_with_code_only_then_is_revoked(self) -> None:
        self.assertEqual(self.phone.get("/").status_code, 200)
        self.assertEqual(self.phone.get("/api/bootstrap").status_code, 401)
        self._assert_ws_rejected("/ws")
        self._assert_ws_rejected("/ws?token=" + "x" * 43)

        code = self.pc.post("/api/pair/create").json()["code"]
        claimed = self.phone.post(
            "/api/pair/claim", json={"code": code, "device_name": "ブラウザ (iPhone)"}
        ).json()
        token = claimed["device_token"]
        auth = {"Authorization": f"Bearer {token}"}
        self.assertEqual(self.phone.get("/api/bootstrap", headers=auth).status_code, 200)
        with self.phone.websocket_connect(f"/ws?token={token}") as ws:
            self.assertEqual(ws.receive_json()["type"], "init_state")
        devices = self.pc.get("/api/pair/devices").json()["devices"]
        self.assertEqual([d["device_name"] for d in devices], ["ブラウザ (iPhone)"])

        self.pc.delete(f"/api/pair/devices/{claimed['device_id']}")
        self.assertEqual(self.phone.get("/api/bootstrap", headers=auth).status_code, 401)
        self.assertEqual(self.phone.get("/api/schedule/status", headers=auth).status_code, 401)
        self._assert_ws_rejected(f"/ws?token={token}")

    def test_revoking_a_device_closes_only_its_open_sockets(self) -> None:
        def pair(name: str) -> dict:
            code = self.pc.post("/api/pair/create").json()["code"]
            return self.phone.post("/api/pair/claim", json={"code": code, "device_name": name}).json()

        gone, kept = pair("gone"), pair("kept")
        with (
            self.phone.websocket_connect(f"/ws?token={gone['device_token']}") as gone_ws,
            self.phone.websocket_connect(f"/ws?token={kept['device_token']}") as kept_ws,
            self.pc.websocket_connect("/ws") as pc_ws,
        ):
            for ws in (gone_ws, kept_ws, pc_ws):
                self.assertEqual(ws.receive_json()["type"], "init_state")
            self.pc.delete(f"/api/pair/devices/{gone['device_id']}")
            with self.assertRaises(WebSocketDisconnect) as closed:
                gone_ws.receive_json()
            self.assertEqual(closed.exception.code, 4401)
            for ws in (kept_ws, pc_ws):
                ws.send_json({"type": "ping"})
                self.assertEqual(ws.receive_json()["type"], "pong")

    def test_query_token_is_not_accepted_by_the_rest_api(self) -> None:
        code = self.pc.post("/api/pair/create").json()["code"]
        token = self.phone.post("/api/pair/claim", json={"code": code}).json()["device_token"]
        self.assertEqual(self.phone.get(f"/api/bootstrap?token={token}").status_code, 401)

    def test_localhost_needs_no_pairing(self) -> None:
        self.assertEqual(self.pc.get("/api/bootstrap").status_code, 200)
        with self.pc.websocket_connect("/ws") as ws:
            self.assertEqual(ws.receive_json()["type"], "init_state")

    def test_ws_token_is_kept_out_of_the_server_log(self) -> None:
        with self.assertLogs("uvicorn.error", logging.INFO) as logs:
            logging.getLogger("uvicorn.error").info(
                '%s - "WebSocket %s" [accepted]', "192.168.1.50:5000", "/ws?token=s3cret-_x&a=1"
            )
        self.assertIn("/ws?token=***&a=1", logs.output[0])
        self.assertNotIn("s3cret", logs.output[0])


class WebPairingFrontendTests(unittest.TestCase):
    def test_every_api_call_goes_through_the_auth_wrapper(self) -> None:
        for path in (FRONTEND / "js").glob("*.js"):
            if path.name == "auth.js":
                continue
            src = path.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"(?<!OrcaAuth\.)\bfetch\(", src), path.name)

    def test_auth_script_loads_first_and_is_cached_offline(self) -> None:
        html = (FRONTEND / "index.html").read_text(encoding="utf-8")
        scripts = re.findall(r'<script src="([^"]+)"', html)
        self.assertEqual(scripts[0], "/js/auth.js")
        worker = (FRONTEND / "sw.js").read_text(encoding="utf-8")
        for script in scripts:
            self.assertIn(f'"{script}"', worker)
        used = set(re.findall(r'el\("([^"]+)"\)', (FRONTEND / "js" / "auth.js").read_text(encoding="utf-8")))
        self.assertTrue(used)
        for element_id in used:
            self.assertIn(f'id="{element_id}"', html)

    @unittest.skipUnless(NODE, "Node.js is not installed")
    def test_pairing_flow_in_javascript(self) -> None:
        res = subprocess.run(
            [NODE, str(ROOT / "tests" / "web_pairing.test.js")],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
