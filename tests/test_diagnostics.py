"""Tests for firmware issue diagnostics across Bluetooth, USB, and fault scenarios."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "py_modules"))

from xbox_fw.catalogue import FirmwareOffer
from xbox_fw.detectors import DetectedController
from xbox_fw.diagnostics import diagnose_controller
from xbox_fw.models import FirmwareVersion, model_for_usb_pid


class TestDiagnostics(unittest.TestCase):
    def setUp(self) -> None:
        self.merl = model_for_usb_pid(0x0B12)
        self.cret = model_for_usb_pid(0x02EA)
        assert self.merl is not None and self.cret is not None
        self.merl_offers = [
            FirmwareOffer(
                file="MERL_045E_0B12_v_5_23_6_0_h_abc=.bin",
                major=5,
                minor=23,
                build=6,
                from_catalogue=True,
            )
        ]

    def test_bluetooth_old_series_controller_flags_ble_issue_and_usb_required(self) -> None:
        ctrl = DetectedController(
            id="bt:AA:BB:CC:DD:EE:FF",
            transport="bluetooth",
            vid=0x045E,
            pid=0x0B13,
            name="Xbox Wireless Controller",
            model=self.merl,
            firmware=FirmwareVersion(5, 9, 2709),
            firmware_source="ble_gatt",
        )
        res = diagnose_controller(ctrl, self.merl_offers)
        codes = {i["code"] for i in res["issues"]}
        self.assertEqual(res["status"], "issue_detected")
        self.assertTrue(res["needs_update"])
        self.assertFalse(res["can_flash_now"])
        self.assertIn("firmware_outdated", codes)
        self.assertIn("steamos_ble_instability", codes)
        self.assertIn("usb_required_for_update", codes)

    def test_usb_unfinished_stages_flagged_as_issue(self) -> None:
        ctrl = DetectedController(
            id="usb:1:4:045e:0b12",
            transport="usb",
            vid=0x045E,
            pid=0x0B12,
            name="Xbox Series Controller",
            model=self.merl,
            firmware=FirmwareVersion(5, 23, 6),
            firmware_source="exact_gip",
            unfinished_update=True,
        )
        res = diagnose_controller(ctrl, self.merl_offers, total_usb_xbox_count=1)
        codes = {i["code"] for i in res["issues"]}
        self.assertEqual(res["status"], "issue_detected")
        self.assertTrue(res["needs_update"])
        self.assertTrue(res["can_flash_now"])
        self.assertIn("unfinished_firmware", codes)

    def test_usb_up_to_date_exact_version(self) -> None:
        ctrl = DetectedController(
            id="usb:1:4:045e:0b12",
            transport="usb",
            vid=0x045E,
            pid=0x0B12,
            name="Xbox Series Controller",
            model=self.merl,
            firmware=FirmwareVersion(5, 23, 6),
            firmware_source="exact_gip",
        )
        res = diagnose_controller(ctrl, self.merl_offers, total_usb_xbox_count=1)
        self.assertEqual(res["status"], "up_to_date")
        self.assertFalse(res["needs_update"])
        self.assertTrue(res["can_flash_now"])
        self.assertEqual(res["issues"], [])

    def test_multiple_usb_controllers_blocks_flash(self) -> None:
        ctrl = DetectedController(
            id="usb:1:4:045e:0b12",
            transport="usb",
            vid=0x045E,
            pid=0x0B12,
            name="Xbox Series Controller",
            model=self.merl,
            firmware=FirmwareVersion(5, 13, 3146),
            firmware_source="exact_gip",
        )
        res = diagnose_controller(ctrl, self.merl_offers, total_usb_xbox_count=2)
        codes = {i["code"] for i in res["issues"]}
        self.assertFalse(res["can_flash_now"])
        self.assertIn("multiple_usb_controllers", codes)


if __name__ == "__main__":
    unittest.main()
