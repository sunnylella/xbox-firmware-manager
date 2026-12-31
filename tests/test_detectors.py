"""Tests for USB sysfs and BlueZ D-Bus GATT controller detection."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "py_modules"))

from xbox_fw.detectors import (
    GATT_FIRMWARE_REV_UUID,
    decode_gatt_read_value,
    parse_bluez_managed_objects,
    parse_modalias,
    scan_usb_controllers,
)


class TestDetectors(unittest.TestCase):
    def test_scan_usb_controllers_from_mock_sysfs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            usb_root = root / "usb"
            mod_root = root / "modules"
            (mod_root / "xpad").mkdir(parents=True)

            # Create a mock Xbox Series X|S controller (045e:0b12, bcdDevice 050d -> 5.13)
            dev = usb_root / "1-2"
            dev.mkdir(parents=True)
            (dev / "idVendor").write_text("045e\n", encoding="utf-8")
            (dev / "idProduct").write_text("0b12\n", encoding="utf-8")
            (dev / "bcdDevice").write_text("050d\n", encoding="utf-8")
            (dev / "product").write_text("Controller\n", encoding="utf-8")
            (dev / "busnum").write_text("1\n", encoding="utf-8")
            (dev / "devnum").write_text("4\n", encoding="utf-8")

            iface = usb_root / "1-2:1.0"
            iface.mkdir()
            (iface / "bInterfaceClass").write_text("ff\n", encoding="utf-8")
            (iface / "bInterfaceSubClass").write_text("47\n", encoding="utf-8")
            (iface / "bInterfaceProtocol").write_text("d0\n", encoding="utf-8")

            # Also add a non-Xbox Microsoft keyboard (must be ignored)
            kbd = usb_root / "1-3"
            kbd.mkdir()
            (kbd / "idVendor").write_text("045e\n", encoding="utf-8")
            (kbd / "idProduct").write_text("0750\n", encoding="utf-8")
            (kbd / "bcdDevice").write_text("0100\n", encoding="utf-8")

            found = scan_usb_controllers(
                sysfs_usb_root=usb_root,
                dev_usb_root=root / "dev_usb_nonexistent",
                modules_root=mod_root,
            )
            self.assertEqual(len(found), 1)
            ctrl = found[0]
            self.assertEqual(ctrl.transport, "usb")
            self.assertEqual(ctrl.pid, 0x0B12)
            self.assertEqual(ctrl.firmware.format_short(), "5.13")  # type: ignore[union-attr]
            self.assertFalse(ctrl.firmware.is_exact)  # type: ignore[union-attr]
            self.assertEqual(ctrl.model.code, "MERL")  # type: ignore[union-attr]
            self.assertTrue(ctrl.has_gip_interface)
            self.assertFalse(ctrl.driver_missing)

    def test_parse_bluez_managed_objects_and_gatt_decode(self) -> None:
        self.assertEqual(parse_modalias("usb:v045Ep0B13d0517"), (0x045E, 0x0B13, 0x0517))
        payload = {
            "type": "a{oa{sa{sv}}}",
            "data": [
                {
                    "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF": {
                        "org.bluez.Device1": {
                            "Address": {"type": "s", "data": "AA:BB:CC:DD:EE:FF"},
                            "Name": {"type": "s", "data": "Xbox Wireless Controller"},
                            "Modalias": {"type": "s", "data": "usb:v045Ep0B13d0509"},
                            "Connected": {"type": "b", "data": True},
                            "ServicesResolved": {"type": "b", "data": True},
                        },
                        "org.bluez.Battery1": {
                            "Percentage": {"type": "y", "data": 85},
                        },
                    },
                    "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/service0010/char0015": {
                        "org.bluez.GattCharacteristic1": {
                            "UUID": {"type": "s", "data": GATT_FIRMWARE_REV_UUID},
                        }
                    },
                }
            ],
        }
        parsed = parse_bluez_managed_objects(payload)
        self.assertEqual(len(parsed), 1)
        item = parsed[0]
        self.assertEqual(item["pid"], 0x0B13)
        self.assertEqual(item["model"].code, "MERL")
        self.assertEqual(item["battery_percent"], 85)
        self.assertEqual(
            item["fw_char_path"],
            "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/service0010/char0015",
        )

        # Verify BLE GATT byte array decoding ("5.9.2709.0\0")
        raw_bytes = list(b"5.9.2709.0\x00")
        decoded = decode_gatt_read_value({"type": "ay", "data": [raw_bytes]})
        self.assertEqual(decoded, "5.9.2709.0")


if __name__ == "__main__":
    unittest.main()
