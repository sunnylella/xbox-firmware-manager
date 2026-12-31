"""Xbox controller model definitions, version utilities, and known firmware issues."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

MICROSOFT_USB_VID = 0x045E
MICROSOFT_BT_VID = 0x0006

DEFAULT_FW_BASE = "https://xbaccessories-bhf7bsbfgxdpbrg4.b02.azurefd.net/accessories/FW/"


@dataclass(frozen=True)
class FirmwareVersion:
    major: int
    minor: int
    build: Optional[int] = None
    revision: int = 0

    @property
    def is_exact(self) -> bool:
        return self.build is not None

    def as_tuple(self) -> tuple[int, int, int]:
        return (self.major, self.minor, self.build if self.build is not None else 0)

    def major_minor(self) -> tuple[int, int]:
        return (self.major, self.minor)

    def format_short(self) -> str:
        if self.build is None:
            return f"{self.major}.{self.minor}"
        return f"{self.major}.{self.minor}.{self.build}"

    def compare_to_target(self, target: "FirmwareVersion") -> str:
        """Compare this installed version against a known exact target version.

        Returns one of: 'outdated', 'up_to_date', 'newer', 'same_major_minor'.
        When `self.build` is None (USB bcdDevice only reports major.minor),
        matching major.minor returns 'same_major_minor' so the UI knows an exact
        on-device query can confirm the build number.
        """
        if self.major_minor() < target.major_minor():
            return "outdated"
        if self.major_minor() > target.major_minor():
            return "newer"
        if self.build is None or target.build is None:
            return "same_major_minor"
        if self.build < target.build:
            return "outdated"
        if self.build > target.build:
            return "newer"
        return "up_to_date"


def parse_version(raw: Optional[str]) -> Optional[FirmwareVersion]:
    """Parse version strings like '5.23', '5.23.6', or '5.23.6.0'."""
    if not raw:
        return None
    cleaned = raw.strip().lstrip("vV")
    # Strip any trailing null bytes or whitespace from BLE GATT strings
    cleaned = cleaned.split("\x00", 1)[0].strip()
    if not cleaned:
        return None
    parts = cleaned.split(".")
    if len(parts) < 2 or len(parts) > 4:
        return None
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if any(n < 0 for n in nums):
        return None
    major, minor = nums[0], nums[1]
    build = nums[2] if len(nums) >= 3 else None
    revision = nums[3] if len(nums) >= 4 else 0
    return FirmwareVersion(major=major, minor=minor, build=build, revision=revision)


def bcd_hex_to_version(bcd_hex: str) -> Optional[FirmwareVersion]:
    """Parse Linux sysfs bcdDevice hex string (e.g., '0517' -> 5.23).

    Microsoft encodes major in the high byte and minor in the low byte as plain
    binary integers (not BCD digits): e.g., 0x0517 -> major=5, minor=23.
    """
    try:
        val = int(bcd_hex.strip(), 16)
    except ValueError:
        return None
    return FirmwareVersion(major=(val >> 8) & 0xFF, minor=val & 0xFF, build=None)


@dataclass(frozen=True)
class BuiltinFirmware:
    file: str
    major: int
    minor: int
    build: int

    @property
    def version(self) -> FirmwareVersion:
        return FirmwareVersion(self.major, self.minor, self.build)


@dataclass(frozen=True)
class KnownFirmwareAdvisory:
    code: str
    max_affected_version: tuple[int, int, int]
    severity: str  # "warning" | "error"
    title: str
    description: str
    recommendation: str


@dataclass(frozen=True)
class ControllerModel:
    code: str
    name: str
    usb_pid: int
    bt_pids: tuple[int, ...]
    safety_level: str  # "verified" | "limited" | "unverified" | "unsupported"
    allow_downgrade: bool
    version_stages: tuple[int, ...] = (2,)
    builtin_fws: tuple[BuiltinFirmware, ...] = field(default_factory=tuple)
    advisories: tuple[KnownFirmwareAdvisory, ...] = field(default_factory=tuple)

    def newest_builtin(self) -> Optional[BuiltinFirmware]:
        if not self.builtin_fws:
            return None
        return max(self.builtin_fws, key=lambda f: (f.major, f.minor, f.build))

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "usb_pid": f"{self.usb_pid:04x}",
            "bt_pids": [f"{p:04x}" for p in self.bt_pids],
            "safety_level": self.safety_level,
            "allow_downgrade": self.allow_downgrade,
        }


MODELS: tuple[ControllerModel, ...] = (
    ControllerModel(
        code="CRET",
        name="Xbox One S Controller (Model 1708)",
        usb_pid=0x02EA,
        bt_pids=(0x02E0, 0x02FD, 0x0B20),
        safety_level="verified",
        allow_downgrade=True,
        version_stages=(2,),
        builtin_fws=(
            BuiltinFirmware(
                file="CRET_045E_02EA_v_5_23_6_0_h_AZDo_HtQUW8EyQpUwUP66UomNyKFDktVpGrJvaXjcR0=.bin",
                major=5,
                minor=23,
                build=6,
            ),
            BuiltinFirmware(
                file="CRET_045E_02EA_v_3_1_1221_0_h_jTiIiA-dTfNAZIUbSuoMSX27Ig0xbGGxBRXtY1vHBbg=.bin",
                major=3,
                minor=1,
                build=1221,
            ),
        ),
        advisories=(
            KnownFirmwareAdvisory(
                code="legacy_bt_classic",
                max_affected_version=(5, 10, 99999),
                severity="warning",
                title="Legacy Bluetooth firmware detected",
                description=(
                    "Firmware below 5.11 uses legacy Bluetooth Classic instead of Bluetooth LE, "
                    "which often causes pairing loops, ERTM disconnects, or input lag on SteamOS."
                ),
                recommendation=(
                    "Connect this controller via a USB data cable and update to the latest 5.x "
                    "Bluetooth LE firmware."
                ),
            ),
        ),
    ),
    ControllerModel(
        code="MERL",
        name="Xbox Series X|S Controller (Model 1914)",
        usb_pid=0x0B12,
        bt_pids=(0x0B13,),
        safety_level="limited",
        allow_downgrade=False,
        version_stages=(2, 3),
        builtin_fws=(
            BuiltinFirmware(
                file="MERL_045E_0B12_v_5_23_6_0_h_jC-y7nRWRtQCHQCyi2rv6xtQpgikM6JG0r6lYE3A5pM=.bin",
                major=5,
                minor=23,
                build=6,
            ),
            BuiltinFirmware(
                file="MERL_045E_0B12_v_5_13_3146_0_h_z1QZXheDmsxIIL4hbB2gd_X1H0lN-pbESC4FEGvv0gg=.bin",
                major=5,
                minor=13,
                build=3146,
            ),
        ),
        advisories=(
            KnownFirmwareAdvisory(
                code="steamos_ble_instability",
                max_affected_version=(5, 12, 99999),
                severity="error",
                title="Known SteamOS Bluetooth pairing & disconnect issue",
                description=(
                    "Xbox Series X|S firmware older than 5.13 has well-known Bluetooth LE handshake "
                    "bugs on Linux/SteamOS causing infinite pairing loops, random disconnects, and "
                    "failure to reconnect after Steam Deck sleep."
                ),
                recommendation=(
                    "Plug in the controller with a USB-C data cable, run Safe Check, and update "
                    "to the latest Microsoft firmware."
                ),
            ),
        ),
    ),
    ControllerModel(
        code="DELP",
        name="Xbox Elite Series 2 Controller (Model 1797)",
        usb_pid=0x0B00,
        bt_pids=(0x0B05, 0x0B22),
        safety_level="unverified",
        allow_downgrade=False,
        version_stages=(2,),
        builtin_fws=(
            BuiltinFirmware(
                file="DELP_045E_0B00_v_5_23_6_0_h_JxWi1z5Qk2QjWtZUAC3puP7TebjR789X3GyCFqNKjtg=.bin",
                major=5,
                minor=23,
                build=6,
            ),
        ),
        advisories=(
            KnownFirmwareAdvisory(
                code="elite2_ble_instability",
                max_affected_version=(5, 12, 99999),
                severity="warning",
                title="Outdated Elite Series 2 Bluetooth firmware",
                description=(
                    "Firmware older than 5.13 on Elite Series 2 can cause Bluetooth pairing drops "
                    "and inconsistent back-paddle reporting on SteamOS."
                ),
                recommendation=(
                    "Connect via USB-C and run Safe Check first. Note: Elite Series 2 flashing in "
                    "XPadZap is marked experimental (unverified)."
                ),
            ),
        ),
    ),
    ControllerModel(
        code="ZEPH",
        name="Xbox Adaptive Controller",
        usb_pid=0x0B0A,
        bt_pids=(0x0B0C, 0x0B21),
        safety_level="unverified",
        allow_downgrade=False,
        version_stages=(2,),
        builtin_fws=(
            BuiltinFirmware(
                file="ZEPH_045E_0B0A_v_5_23_6_0_h_ZnK0Nu-AtZj861ppDU3Y-PQliz8HAAyzx9hGlTiiiP4=.bin",
                major=5,
                minor=23,
                build=6,
            ),
        ),
        advisories=(
            KnownFirmwareAdvisory(
                code="adaptive_legacy_bt",
                max_affected_version=(5, 10, 99999),
                severity="warning",
                title="Older Bluetooth firmware detected",
                description=(
                    "Older Xbox Adaptive Controller firmware lacks Bluetooth LE improvements "
                    "for SteamOS stability."
                ),
                recommendation=(
                    "Connect via USB-C and run Safe Check first. Note: Adaptive Controller flashing "
                    "in XPadZap is marked experimental (unverified)."
                ),
            ),
        ),
    ),
    # Recognized but unsupported models
    ControllerModel(
        code="LEGACY_1537",
        name="Xbox One Controller (Original Model 1537/1697)",
        usb_pid=0x02D1,
        bt_pids=(),
        safety_level="unsupported",
        allow_downgrade=False,
    ),
    ControllerModel(
        code="LEGACY_1697",
        name="Xbox One Controller (Model 1697)",
        usb_pid=0x02DD,
        bt_pids=(),
        safety_level="unsupported",
        allow_downgrade=False,
    ),
    ControllerModel(
        code="ELITE1",
        name="Xbox Elite Wireless Controller (Series 1)",
        usb_pid=0x02E3,
        bt_pids=(),
        safety_level="unsupported",
        allow_downgrade=False,
    ),
    ControllerModel(
        code="DURA",
        name="Xbox Accessory (DURA)",
        usb_pid=0x0B1A,
        bt_pids=(),
        safety_level="unsupported",
        allow_downgrade=False,
    ),
    ControllerModel(
        code="NORL",
        name="Xbox Accessory (NORL / ORRE)",
        usb_pid=0x0B17,
        bt_pids=(),
        safety_level="unsupported",
        allow_downgrade=False,
    ),
    ControllerModel(
        code="PARK",
        name="Xbox Accessory (PARK / NICO)",
        usb_pid=0x0B32,
        bt_pids=(),
        safety_level="unsupported",
        allow_downgrade=False,
    ),
)

_USB_PID_MAP: dict[int, ControllerModel] = {m.usb_pid: m for m in MODELS}
_BT_PID_MAP: dict[int, ControllerModel] = {
    bt_pid: m for m in MODELS for bt_pid in m.bt_pids
}


def model_for_usb_pid(pid: int) -> Optional[ControllerModel]:
    return _USB_PID_MAP.get(pid)


def model_for_bt_pid(pid: int) -> Optional[ControllerModel]:
    return _BT_PID_MAP.get(pid)


def model_for_any_pid(pid: int) -> Optional[ControllerModel]:
    return _USB_PID_MAP.get(pid) or _BT_PID_MAP.get(pid)


def supported_models() -> list[ControllerModel]:
    return [m for m in MODELS if m.safety_level != "unsupported"]
