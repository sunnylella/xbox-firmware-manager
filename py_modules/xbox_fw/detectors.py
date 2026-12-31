"""USB (sysfs) and Bluetooth LE (BlueZ D-Bus GATT) Xbox controller detectors.

Designed to work with zero non-stdlib Python packages on SteamOS:
- USB inspection reads `/sys/bus/usb/devices` passively (never claims USB handles
  during background checks, so active gameplay is never interrupted).
- Bluetooth inspection talks to `org.bluez` over systemd's `busctl --json=short`
  and reads the standard BLE Device Information Service (0x180A) Firmware Revision
  characteristic (0x2A26) to obtain the exact wireless firmware version.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .models import (
    ControllerModel,
    FirmwareVersion,
    MICROSOFT_BT_VID,
    MICROSOFT_USB_VID,
    bcd_hex_to_version,
    model_for_any_pid,
    model_for_bt_pid,
    model_for_usb_pid,
    parse_version,
)

GATT_FIRMWARE_REV_UUID = "00002a26-0000-1000-8000-00805f9b34fb"
GATT_HARDWARE_REV_UUID = "00002a27-0000-1000-8000-00805f9b34fb"
GATT_MODEL_NUMBER_UUID = "00002a24-0000-1000-8000-00805f9b34fb"
GATT_SOFTWARE_REV_UUID = "00002a28-0000-1000-8000-00805f9b34fb"

_MODALIAS_RE = re.compile(
    r"^(?:usb|bluetooth):v([0-9A-Fa-f]{4})p([0-9A-Fa-f]{4})(?:d([0-9A-Fa-f]{4}))?",
    re.IGNORECASE,
)


@dataclass
class DetectedController:
    id: str
    transport: str  # "usb" | "bluetooth"
    vid: int
    pid: int
    name: str
    model: Optional[ControllerModel]
    firmware: Optional[FirmwareVersion] = None
    firmware_source: str = "none"  # "exact_gip" | "ble_gatt" | "usb_bcd" | "none"
    bus: Optional[int] = None
    address: Optional[int] = None
    bt_address: Optional[str] = None
    serial: Optional[str] = None
    battery_percent: Optional[int] = None
    readable: bool = True
    driver: Optional[str] = None
    driver_missing: bool = False
    has_gip_interface: bool = False
    stage_versions: list[dict[str, Any]] = field(default_factory=list)
    unfinished_update: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "transport": self.transport,
            "vid": f"{self.vid:04x}",
            "pid": f"{self.pid:04x}",
            "name": self.name,
            "model_code": self.model.code if self.model else "",
            "model_name": self.model.name if self.model else self.name,
            "safety_level": self.model.safety_level if self.model else "unsupported",
            "allow_downgrade": self.model.allow_downgrade if self.model else False,
            "usb_pid": f"{self.model.usb_pid:04x}" if self.model else f"{self.pid:04x}",
            "firmware": self.firmware.format_short() if self.firmware else None,
            "firmware_exact": bool(self.firmware and self.firmware.is_exact),
            "firmware_source": self.firmware_source,
            "bus": self.bus,
            "address": self.address,
            "bt_address": self.bt_address,
            "serial": self.serial,
            "battery_percent": self.battery_percent,
            "readable": self.readable,
            "driver": self.driver,
            "driver_missing": self.driver_missing,
            "stage_versions": self.stage_versions,
            "unfinished_update": self.unfinished_update,
        }


def _read_text(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return None


def xbox_kernel_driver_available(modules_root: Path = Path("/sys/module")) -> bool:
    for mod in ("xpad", "xone_wired", "xone_gip", "xone_dongle"):
        if (modules_root / mod).exists():
            return True
    return False


def scan_usb_controllers(
    sysfs_usb_root: Path = Path("/sys/bus/usb/devices"),
    dev_usb_root: Path = Path("/dev/bus/usb"),
    modules_root: Path = Path("/sys/module"),
) -> list[DetectedController]:
    """Passively enumerate connected Microsoft Xbox controllers over USB via sysfs."""
    found: list[DetectedController] = []
    if not sysfs_usb_root.is_dir():
        return found

    driver_present = xbox_kernel_driver_available(modules_root)

    for dev_dir in sorted(sysfs_usb_root.iterdir()):
        # Skip interface directories like "1-2:1.0"
        if ":" in dev_dir.name or not dev_dir.is_dir():
            continue
        vid_txt = _read_text(dev_dir / "idVendor")
        pid_txt = _read_text(dev_dir / "idProduct")
        if not vid_txt or not pid_txt:
            continue
        try:
            vid = int(vid_txt, 16)
            pid = int(pid_txt, 16)
        except ValueError:
            continue
        if vid != MICROSOFT_USB_VID:
            continue

        # Check interfaces for GIP (ff/47/d0) and currently bound kernel driver
        has_gip = False
        bound_driver: Optional[str] = None
        for iface in sorted(sysfs_usb_root.glob(f"{dev_dir.name}:*")):
            cls = (_read_text(iface / "bInterfaceClass") or "").lower()
            sub = (_read_text(iface / "bInterfaceSubClass") or "").lower()
            proto = (_read_text(iface / "bInterfaceProtocol") or "").lower()
            if cls == "ff" and sub == "47" and proto == "d0":
                has_gip = True
                drv_link = iface / "driver"
                if drv_link.is_symlink():
                    bound_driver = drv_link.resolve().name

        model = model_for_usb_pid(pid)
        if not has_gip and model is None:
            continue

        bcd_txt = _read_text(dev_dir / "bcdDevice") or ""
        fw_ver = bcd_hex_to_version(bcd_txt)
        product = _read_text(dev_dir / "product") or (
            model.name if model else f"Microsoft Xbox Device ({pid:04x})"
        )
        serial = _read_text(dev_dir / "serial")

        bus_txt = _read_text(dev_dir / "busnum")
        addr_txt = _read_text(dev_dir / "devnum")
        bus = int(bus_txt) if bus_txt and bus_txt.isdigit() else None
        addr = int(addr_txt) if addr_txt and addr_txt.isdigit() else None

        readable = True
        if bus is not None and addr is not None:
            dev_node = dev_usb_root / f"{bus:03d}" / f"{addr:03d}"
            if dev_node.exists():
                readable = os.access(dev_node, os.R_OK | os.W_OK)

        ctrl_id = f"usb:{bus or 0}:{addr or 0}:{vid:04x}:{pid:04x}"
        found.append(
            DetectedController(
                id=ctrl_id,
                transport="usb",
                vid=vid,
                pid=pid,
                name=product,
                model=model,
                firmware=fw_ver,
                firmware_source="usb_bcd" if fw_ver else "none",
                bus=bus,
                address=addr,
                serial=serial,
                readable=readable,
                driver=bound_driver,
                driver_missing=(not driver_present and bound_driver is None),
                has_gip_interface=has_gip,
            )
        )
    return found


def parse_modalias(modalias: Optional[str]) -> Optional[tuple[int, int, Optional[int]]]:
    """Parse BlueZ Modalias string (e.g., `usb:v045Ep0B13d0517`)."""
    if not modalias:
        return None
    m = _MODALIAS_RE.match(modalias.strip())
    if not m:
        return None
    vid = int(m.group(1), 16)
    pid = int(m.group(2), 16)
    bcd = int(m.group(3), 16) if m.group(3) else None
    return vid, pid, bcd


def _unwrap_dbus_variant(val: Any) -> Any:
    """Unwrap systemd `busctl --json=short` variant envelopes `{"type": "...", "data": ...}`."""
    if isinstance(val, dict) and set(val.keys()) == {"type", "data"}:
        return _unwrap_dbus_variant(val["data"])
    return val


def parse_bluez_managed_objects(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract connected Xbox Bluetooth controllers + GATT characteristic paths from BlueZ JSON."""
    data = payload.get("data")
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return []
    objects: dict[str, Any] = data[0]

    # Collect GATT characteristics keyed by parent device path prefix
    gatt_by_prefix: dict[str, dict[str, str]] = {}
    for obj_path, ifaces in objects.items():
        if not isinstance(ifaces, dict):
            continue
        chr_props = ifaces.get("org.bluez.GattCharacteristic1")
        if not isinstance(chr_props, dict):
            continue
        uuid = str(_unwrap_dbus_variant(chr_props.get("UUID", ""))).lower()
        # Parent device path is `/org/bluez/hciX/dev_AA_BB_CC_DD_EE_FF`
        parts = obj_path.split("/")
        if len(parts) >= 5:
            dev_prefix = "/".join(parts[:5])
            gatt_by_prefix.setdefault(dev_prefix, {})[uuid] = obj_path

    controllers: list[dict[str, Any]] = []
    for obj_path, ifaces in objects.items():
        if not isinstance(ifaces, dict):
            continue
        dev_props = ifaces.get("org.bluez.Device1")
        if not isinstance(dev_props, dict):
            continue
        connected = bool(_unwrap_dbus_variant(dev_props.get("Connected", False)))
        if not connected:
            continue

        modalias = _unwrap_dbus_variant(dev_props.get("Modalias"))
        name = str(
            _unwrap_dbus_variant(dev_props.get("Name"))
            or _unwrap_dbus_variant(dev_props.get("Alias"))
            or ""
        )
        bt_addr = str(_unwrap_dbus_variant(dev_props.get("Address")) or "")
        services_resolved = bool(
            _unwrap_dbus_variant(dev_props.get("ServicesResolved", False))
        )

        parsed_mod = parse_modalias(str(modalias) if modalias else None)
        vid: Optional[int] = None
        pid: Optional[int] = None
        bcd: Optional[int] = None
        if parsed_mod:
            vid, pid, bcd = parsed_mod

        # Match Microsoft USB/BT VID or known Xbox BT PID
        is_ms_vid = vid in (MICROSOFT_USB_VID, MICROSOFT_BT_VID)
        model = model_for_bt_pid(pid) if pid is not None else None
        if model is None and pid is not None and is_ms_vid:
            model = model_for_any_pid(pid)

        if not is_ms_vid and model is None:
            # Fallback heuristic only if name clearly says Xbox Wireless Controller
            if "xbox" not in name.lower() or "controller" not in name.lower():
                continue

        battery: Optional[int] = None
        bat_props = ifaces.get("org.bluez.Battery1")
        if isinstance(bat_props, dict) and "Percentage" in bat_props:
            try:
                battery = int(_unwrap_dbus_variant(bat_props["Percentage"]))
            except (TypeError, ValueError):
                battery = None

        gatt_chars = gatt_by_prefix.get(obj_path, {})
        controllers.append(
            {
                "object_path": obj_path,
                "address": bt_addr,
                "name": name or (model.name if model else "Xbox Bluetooth Controller"),
                "vid": vid if vid is not None else MICROSOFT_USB_VID,
                "pid": pid if pid is not None else 0,
                "bcd": bcd,
                "model": model,
                "services_resolved": services_resolved,
                "battery_percent": battery,
                "fw_char_path": gatt_chars.get(GATT_FIRMWARE_REV_UUID),
            }
        )
    return controllers


async def _run_busctl_json(args: list[str], timeout: float = 4.0) -> Optional[dict[str, Any]]:
    try:
        proc = await asyncio.create_subprocess_exec(
            "busctl",
            "--system",
            "--json=short",
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        return None
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        return None
    if proc.returncode != 0 or not stdout:
        return None
    try:
        return json.loads(stdout.decode("utf-8", errors="ignore"))
    except json.JSONDecodeError:
        return None


def decode_gatt_read_value(payload: dict[str, Any]) -> Optional[str]:
    """Decode `busctl --json=short call ... ReadValue` byte array to UTF-8 string."""
    data = payload.get("data")
    if not isinstance(data, list) or not data:
        return None
    raw_bytes = data[0]
    if not isinstance(raw_bytes, list):
        return None
    try:
        text = bytes(int(b) & 0xFF for b in raw_bytes).decode("utf-8", errors="ignore")
    except (TypeError, ValueError):
        return None
    return text.strip("\x00 \r\n\t") or None


async def scan_bluetooth_controllers() -> list[DetectedController]:
    """Detect connected Xbox controllers over Bluetooth via BlueZ D-Bus + GATT 0x2A26."""
    managed = await _run_busctl_json(
        ["call", "org.bluez", "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"]
    )
    if not managed:
        return []

    raw_ctrls = parse_bluez_managed_objects(managed)
    results: list[DetectedController] = []

    for item in raw_ctrls:
        fw_ver: Optional[FirmwareVersion] = None
        fw_source = "none"

        fw_char = item.get("fw_char_path")
        if fw_char and item.get("services_resolved"):
            read_resp = await _run_busctl_json(
                [
                    "call",
                    "org.bluez",
                    fw_char,
                    "org.bluez.GattCharacteristic1",
                    "ReadValue",
                    "a{sv}",
                    "0",
                ],
                timeout=3.0,
            )
            if read_resp:
                fw_str = decode_gatt_read_value(read_resp)
                parsed = parse_version(fw_str)
                if parsed is not None:
                    fw_ver = parsed
                    fw_source = "ble_gatt"

        # Fallback to Modalias dXXXX if GATT characteristic was unavailable
        if fw_ver is None and isinstance(item.get("bcd"), int) and item["bcd"] > 0:
            bcd_val = item["bcd"]
            fw_ver = FirmwareVersion(
                major=(bcd_val >> 8) & 0xFF, minor=bcd_val & 0xFF, build=None
            )
            fw_source = "usb_bcd"

        bt_addr = item["address"] or item["object_path"]
        ctrl_id = f"bt:{bt_addr}"
        results.append(
            DetectedController(
                id=ctrl_id,
                transport="bluetooth",
                vid=item["vid"],
                pid=item["pid"],
                name=item["name"],
                model=item["model"],
                firmware=fw_ver,
                firmware_source=fw_source,
                bt_address=item["address"] or None,
                battery_percent=item["battery_percent"],
                readable=True,
            )
        )
    return results
