"""Tests for Xbox controller model registry, version comparison, and Microsoft catalogue."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "py_modules"))

from xbox_fw.catalogue import (
    CatalogueStore,
    base_url_ok,
    extract_catalogue_files,
    final_host_ok,
    parse_catalogue_json,
    parse_firmware_filename,
)
from xbox_fw.models import (
    FirmwareVersion,
    bcd_hex_to_version,
    model_for_bt_pid,
    model_for_usb_pid,
    parse_version,
)


class TestModelsAndVersions(unittest.TestCase):
    def test_parse_version_variants(self) -> None:
        self.assertEqual(parse_version("5.23"), FirmwareVersion(5, 23, None, 0))
        self.assertEqual(parse_version("5.23.6"), FirmwareVersion(5, 23, 6, 0))
        self.assertEqual(parse_version("5.23.6.0\x00"), FirmwareVersion(5, 23, 6, 0))
        self.assertIsNone(parse_version("not-a-version"))
        self.assertIsNone(parse_version(""))

    def test_bcd_hex_decoding(self) -> None:
        # 0x0517 -> major=5, minor=23 (0x17)
        self.assertEqual(bcd_hex_to_version("0517"), FirmwareVersion(5, 23, None))
        # 0x050d -> major=5, minor=13 (0x0d)
        self.assertEqual(bcd_hex_to_version("050d"), FirmwareVersion(5, 13, None))

    def test_version_comparison_exact_vs_usb_rounded(self) -> None:
        target = FirmwareVersion(5, 23, 6)
        self.assertEqual(FirmwareVersion(5, 13, 3146).compare_to_target(target), "outdated")
        self.assertEqual(FirmwareVersion(5, 23, 5).compare_to_target(target), "outdated")
        self.assertEqual(FirmwareVersion(5, 23, 6).compare_to_target(target), "up_to_date")
        self.assertEqual(FirmwareVersion(5, 24, 0).compare_to_target(target), "newer")
        # Rounded USB bcdDevice 5.23 vs exact 5.23.6
        self.assertEqual(FirmwareVersion(5, 23, None).compare_to_target(target), "same_major_minor")
        self.assertEqual(FirmwareVersion(5, 13, None).compare_to_target(target), "outdated")

    def test_usb_and_bt_pid_mappings(self) -> None:
        series_usb = model_for_usb_pid(0x0B12)
        series_bt = model_for_bt_pid(0x0B13)
        self.assertIsNotNone(series_usb)
        self.assertEqual(series_usb, series_bt)
        self.assertEqual(series_usb.code, "MERL")  # type: ignore[union-attr]

        one_s_bt = model_for_bt_pid(0x02FD)
        self.assertIsNotNone(one_s_bt)
        self.assertEqual(one_s_bt.code, "CRET")  # type: ignore[union-attr]

        elite2_bt = model_for_bt_pid(0x0B22)
        self.assertIsNotNone(elite2_bt)
        self.assertEqual(elite2_bt.code, "DELP")  # type: ignore[union-attr]

        adaptive_bt = model_for_bt_pid(0x0B0C)
        self.assertIsNotNone(adaptive_bt)
        self.assertEqual(adaptive_bt.code, "ZEPH")  # type: ignore[union-attr]


class TestCatalogueSecurityAndParsing(unittest.TestCase):
    def test_url_and_host_validation(self) -> None:
        self.assertTrue(base_url_ok("https://xbaccessories-bhf7bsbfgxdpbrg4.b02.azurefd.net/accessories/FW/"))
        self.assertFalse(base_url_ok("http://xbaccessories-bhf7bsbfgxdpbrg4.b02.azurefd.net/accessories/FW/"))
        self.assertFalse(base_url_ok("https://evil.example.com/accessories/FW/"))
        self.assertFalse(base_url_ok("https://x.azurefd.net@evil.example.com/FW/"))

        self.assertTrue(final_host_ok("https://aka.ms/xboxaccessoriesfwcdnpcga"))
        self.assertTrue(final_host_ok("https://xbaccessories.b02.azurefd.net/a.json"))
        self.assertFalse(final_host_ok("https://aka.ms.evil.example.com/a.json"))
        self.assertFalse(final_host_ok("http://aka.ms/a.json"))

    def test_filename_parsing_rejects_traversal(self) -> None:
        info = parse_firmware_filename(
            "MERL_045E_0B12_v_5_23_6_0_h_jC-y7nRWRtQCHQCyi2rv6xtQpgikM6JG0r6lYE3A5pM=.bin"
        )
        self.assertIsNotNone(info)
        assert info is not None
        self.assertEqual((info.code, info.vid, info.pid, info.major, info.minor, info.build), ("MERL", 0x045E, 0x0B12, 5, 23, 6))
        self.assertIsNone(parse_firmware_filename("../../etc/passwd"))
        self.assertIsNone(parse_firmware_filename("MERL_045E_0B12_v_5_23_6_0_h_AAA.sh"))

    def test_golden_catalogue_and_cache_offers(self) -> None:
        golden = ROOT / "backend" / "xpadzap" / "tests" / "golden" / "catalogue.json"
        raw_text = golden.read_text(encoding="utf-8")
        cat = parse_catalogue_json(raw_text)
        files = extract_catalogue_files(cat)
        self.assertGreaterEqual(len(files), 5)

        with tempfile.TemporaryDirectory() as tmp:
            store = CatalogueStore(Path(tmp))
            store.save_cache(cat)
            info = store.info()
            self.assertEqual(info["source"], "microsoft")
            latest_merl = store.latest_for_usb_pid(0x0B12)
            self.assertIsNotNone(latest_merl)
            assert latest_merl is not None
            self.assertGreaterEqual((latest_merl.major, latest_merl.minor, latest_merl.build), (5, 23, 6))

            # Verify malicious entries injected into cached JSON are ignored
            bad_cat = json.loads(raw_text)
            bad_cat["d"].append({"__n": "merl", "id": "045E_0B12", "f": [{"p": "../../evil.bin"}]})
            store.save_cache(bad_cat)
            model = model_for_usb_pid(0x0B12)
            assert model is not None
            offers = store.offers_for_model(model)
            self.assertTrue(all(".." not in o.file for o in offers))


if __name__ == "__main__":
    unittest.main()
