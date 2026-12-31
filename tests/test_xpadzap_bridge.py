"""Integration tests for XPadZapBridge using a mock xpadzap CLI binary."""

from __future__ import annotations

import asyncio
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "py_modules"))

from xbox_fw.xpadzap_bridge import XPadZapBridge

FAKE_XPADZAP_SCRIPT = """\
#!/usr/bin/env python3
import json
import os
import sys

cmd = sys.argv[1] if len(sys.argv) > 1 else ""
mode = os.environ.get("MOCK_MODE", "ok")

if cmd == "status":
    print(json.dumps({
        "version": "0.1.1",
        "flash_enabled": True,
        "usb_error": "",
        "interrupted": None,
        "devices": [{
            "bus": 1, "address": 4, "vid": "045e", "pid": "0b12",
            "firmware": "5.13", "name": "Xbox Series X|S controller (model 1914)",
            "code": "MERL", "level": "limited", "downgrade": False,
            "readable": True, "driver_missing": False, "offers": []
        }]
    }))
elif cmd == "download":
    fname = sys.argv[2]
    data_dir = os.path.join(os.environ["XDG_DATA_HOME"], "xpadzap", "firmware")
    os.makedirs(data_dir, exist_ok=True)
    with open(os.path.join(data_dir, fname), "wb") as fh:
        fh.write(b"fake-fw")
    print(json.dumps({"done": 65536, "total": 131072}), flush=True)
    print(json.dumps({"done": 131072, "total": 131072}), flush=True)
    print(json.dumps({"ok": True}), flush=True)
elif cmd == "probe":
    print(json.dumps({"event": "start", "code": "MERL"}), flush=True)
    print(json.dumps({
        "ok": True, "verdict": "same_different",
        "text": "Controller answered every question as expected.",
        "stages": [{"stage": 2, "controller": "5.13.3146", "file": "5.23.6", "same": False, "understood": True, "raw": "00"}],
        "answered": 1, "total": 1, "same": 0
    }), flush=True)
elif cmd == "flash":
    if mode == "fail":
        print(json.dumps({"event": "trace", "path": "/tmp/xpadzap-trace-1.txt"}), flush=True)
        print(json.dumps({
            "error": "controller disconnected during write",
            "fault": {"code": "usb-disconnected", "stage": 2},
            "advice": "Reconnect over USB and retry."
        }), flush=True)
        sys.exit(1)
    if "--dry-run" in sys.argv:
        print(json.dumps({"event": "plan", "from": "5.13.3146", "to": "5.23.6", "direction": "upgrade"}), flush=True)
        print(json.dumps({"ok": True, "dry_run": True, "from": "5.13.3146", "to": "5.23.6"}), flush=True)
        sys.exit(0)
    print(json.dumps({"event": "plan", "from": "5.13.3146", "to": "5.23.6", "direction": "upgrade"}), flush=True)
    print(json.dumps({"event": "block", "stage": 2, "stage_no": 1, "stage_count": 2, "done": 10, "total": 20}), flush=True)
    print(json.dumps({"event": "waiting", "text": "Waiting for the controller to restart"}), flush=True)
    print(json.dumps({"event": "verify", "stages": 2, "usb_version": "5.23", "expected": "5.23", "ok": True}), flush=True)
    print(json.dumps({"ok": True, "sessions": 2, "verified": True}), flush=True)
elif cmd == "version":
    if mode == "unfinished_after":
        print(json.dumps({
            "ok": True, "version": "5.23.6", "unfinished": True, "code": "MERL", "restored": True,
            "parts": [{"stage": 2, "version": "5.23.6"}, {"stage": 3, "version": "5.13.3146"}]
        }))
    else:
        print(json.dumps({
            "ok": True, "version": "5.23.6", "unfinished": False, "code": "MERL", "restored": True,
            "parts": [{"stage": 2, "version": "5.23.6"}, {"stage": 3, "version": "5.23.6"}]
        }))
elif cmd == "pad":
    print(json.dumps({"event": "ready", "name": "Xbox Series Controller", "path": "/dev/input/event9", "rumble": True, "missing": []}), flush=True)
    line = sys.stdin.readline()
    if "rumble" in line:
        print(json.dumps({"event": "rumbled"}), flush=True)
"""


class TestXPadZapBridge(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.fake_bin = self.tmp_path / "xpadzap"
        self.fake_bin.write_text(FAKE_XPADZAP_SCRIPT, encoding="utf-8")
        self.fake_bin.chmod(self.fake_bin.stat().st_mode | stat.S_IEXEC)
        self.bridge = XPadZapBridge(
            plugin_dir=self.tmp_path,
            runtime_dir=self.tmp_path / "runtime",
            binary_override=self.fake_bin,
        )

    async def asyncTearDown(self) -> None:
        os.environ.pop("MOCK_MODE", None)
        self._tmp.cleanup()

    async def test_flash_and_verify_happy_path(self) -> None:
        os.environ["MOCK_MODE"] = "ok"
        progress_events: list[dict] = []

        async def _cb(ev: dict) -> None:
            progress_events.append(ev)

        res = await self.bridge.flash_and_verify(
            "MERL_045E_0B12_v_5_23_6_0_h_abc=.bin",
            "5.23.6",
            allow_unverified=True,
            on_event=_cb,
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertTrue(res["usb_verified"])
        self.assertTrue(res["exact_verified"])
        self.assertEqual(res["reported_version"], "5.23.6")
        self.assertFalse(res["unfinished"])
        phases = {e.get("phase") for e in progress_events}
        self.assertIn("downloading", phases)
        self.assertIn("flashing", phases)
        self.assertIn("verifying", phases)

    async def test_flash_detects_unfinished_stages_after_reboot(self) -> None:
        os.environ["MOCK_MODE"] = "unfinished_after"
        res = await self.bridge.flash_and_verify(
            "MERL_045E_0B12_v_5_23_6_0_h_abc=.bin",
            "5.23.6",
            allow_unverified=True,
        )
        self.assertTrue(res["ok"])
        self.assertFalse(res["verified"])
        self.assertTrue(res["unfinished"])

    async def test_flash_failure_surfaces_fault_and_trace(self) -> None:
        os.environ["MOCK_MODE"] = "fail"
        res = await self.bridge.flash_and_verify(
            "MERL_045E_0B12_v_5_23_6_0_h_abc=.bin",
            "5.23.6",
            allow_unverified=True,
        )
        self.assertFalse(res["ok"])
        self.assertFalse(res["verified"])
        self.assertEqual(res["fault"]["code"], "usb-disconnected")
        self.assertEqual(res["trace_path"], "/tmp/xpadzap-trace-1.txt")
        self.assertIn("Reconnect", res["advice"])

    async def test_dry_run_and_probe_and_rumble(self) -> None:
        os.environ["MOCK_MODE"] = "ok"
        probe_res = await self.bridge.safe_probe()
        self.assertTrue(probe_res["ok"])
        self.assertEqual(probe_res["verdict"], "same_different")

        dry_res = await self.bridge.flash_and_verify(
            "MERL_045E_0B12_v_5_23_6_0_h_abc=.bin",
            "5.23.6",
            allow_unverified=True,
            dry_run=True,
        )
        self.assertTrue(dry_res["ok"])
        self.assertTrue(dry_res["dry_run"])
        self.assertTrue(dry_res["verified"])

        rumble_res = await self.bridge.test_controller_rumble("0b12")
        self.assertTrue(rumble_res["ok"])
        self.assertEqual(rumble_res["rumble_status"], "rumbled")


if __name__ == "__main__":
    unittest.main()
