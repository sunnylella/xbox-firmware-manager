"""Firmware & connection issue diagnostics for connected Xbox controllers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from .catalogue import FirmwareOffer
from .detectors import DetectedController


@dataclass
class FirmwareIssue:
    code: str
    severity: str  # "info" | "warning" | "error"
    title: str
    description: str
    recommendation: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "title": self.title,
            "description": self.description,
            "recommendation": self.recommendation,
        }


def diagnose_controller(
    controller: DetectedController,
    offers: list[FirmwareOffer],
    total_usb_xbox_count: int = 1,
    interrupted_journal: Optional[dict[str, Any]] = None,
    engine_available: bool = True,
    flash_enabled: bool = True,
) -> dict[str, Any]:
    """Analyze a detected Xbox controller for firmware updates and known issues.

    Returns a structured assessment dict ready for frontend rendering and toast logic:
      - status: 'up_to_date' | 'update_available' | 'issue_detected' | 'unsupported' | 'unknown'
      - needs_update: bool
      - can_flash_now: bool
      - latest_offer: dict | None
      - offers: list[dict]
      - issues: list[dict]
    """
    issues: list[FirmwareIssue] = []
    model = controller.model
    latest = offers[0] if offers else None

    if model is None or model.safety_level == "unsupported":
        issues.append(
            FirmwareIssue(
                code="unsupported_model",
                severity="warning",
                title="Unsupported controller model",
                description=(
                    f"{controller.name} (PID 0x{controller.pid:04x}) is not supported for "
                    "in-plugin firmware flashing."
                ),
                recommendation=(
                    "Only Xbox One S (1708), Series X|S (1914), Elite Series 2 (1797), and "
                    "Xbox Adaptive controllers are supported."
                ),
            )
        )
        return {
            "status": "unsupported",
            "needs_update": False,
            "can_flash_now": False,
            "latest_offer": None,
            "offers": [],
            "issues": [i.to_dict() for i in issues],
        }

    # 1. Interrupted previous flash journal check (highest priority)
    if interrupted_journal:
        state = str(interrupted_journal.get("state", "failed"))
        err_msg = str(interrupted_journal.get("error", ""))
        fault = interrupted_journal.get("fault") or {}
        fault_code = fault.get("code", state)
        target_to = interrupted_journal.get("to", "unknown")
        trace_path = interrupted_journal.get("trace", "")
        desc = f"A previous update to {target_to} did not finish cleanly ({fault_code})."
        if err_msg:
            desc += f" Details: {err_msg}"
        if trace_path:
            desc += f" Trace saved at {trace_path}."
        issues.append(
            FirmwareIssue(
                code="interrupted_update",
                severity="error",
                title="Previous firmware update was interrupted",
                description=desc,
                recommendation=(
                    "Connect only this controller via USB data cable and re-run the update "
                    "to complete recovery. If the controller does not power on, unplug it, "
                    "remove batteries, wait 10 seconds, and plug it back in over USB."
                ),
            )
        )

    # 2. Split-stage / unfinished update reported by controller itself
    if controller.unfinished_update:
        issues.append(
            FirmwareIssue(
                code="unfinished_firmware",
                severity="error",
                title="Incomplete / mismatched firmware stages detected",
                description=(
                    "The controller's internal firmware partitions report mismatched versions "
                    "(an earlier firmware update stopped partway through)."
                ),
                recommendation=(
                    "Keep the controller connected over USB and install the latest firmware "
                    "to bring all stages into sync."
                ),
            )
        )

    # 3. Version comparison against Microsoft's latest firmware
    needs_update = False
    version_state = "unknown"
    if controller.firmware is not None and latest is not None:
        version_state = controller.firmware.compare_to_target(latest.version)
        if version_state == "outdated":
            needs_update = True
            issues.append(
                FirmwareIssue(
                    code="firmware_outdated",
                    severity="warning",
                    title=f"Firmware update available ({latest.version.format_short()})",
                    description=(
                        f"Controller is running firmware {controller.firmware.format_short()}, "
                        f"while Microsoft's latest version is {latest.version.format_short()}."
                    ),
                    recommendation=(
                        "Plug in via a USB data cable and update in this plugin."
                        if controller.transport == "bluetooth"
                        else "Click 'Update Firmware' below to download and install directly from Microsoft."
                    ),
                )
            )
        elif version_state == "same_major_minor":
            issues.append(
                FirmwareIssue(
                    code="usb_rounded_version",
                    severity="info",
                    title="Exact build number not yet read",
                    description=(
                        f"USB descriptors only report major.minor ({controller.firmware.format_short()}). "
                        f"Latest release is {latest.version.format_short()}."
                    ),
                    recommendation=(
                        "Run 'Check Exact Version' (read-only) to read the controller's full "
                        "A.B.C firmware version and verify all internal stages."
                    ),
                )
            )
    elif controller.firmware is None:
        issues.append(
            FirmwareIssue(
                code="version_unreadable",
                severity="warning",
                title="Could not read controller firmware version",
                description=(
                    "The controller did not expose its firmware version over Bluetooth GATT "
                    "(0x2A26) or USB descriptors."
                ),
                recommendation=(
                    "Connect via a USB data cable to query the exact firmware version directly."
                ),
            )
        )

    # 4. Known SteamOS / Linux firmware advisories
    if controller.firmware is not None:
        ver_tuple = controller.firmware.as_tuple()
        for adv in model.advisories:
            # If USB only gave major.minor, compare major.minor conservatively
            affected = (
                controller.firmware.major_minor() <= adv.max_affected_version[:2]
                if not controller.firmware.is_exact
                else ver_tuple <= adv.max_affected_version
            )
            if affected:
                issues.append(
                    FirmwareIssue(
                        code=adv.code,
                        severity=adv.severity,
                        title=adv.title,
                        description=adv.description,
                        recommendation=adv.recommendation,
                    )
                )

    # 5. Transport & USB readiness checks
    can_flash_now = True

    if controller.transport == "bluetooth":
        can_flash_now = False
        if needs_update or any(i.severity == "error" for i in issues):
            issues.append(
                FirmwareIssue(
                    code="usb_required_for_update",
                    severity="info",
                    title="USB data cable required to update",
                    description=(
                        "Microsoft Xbox controllers cannot be flashed over Bluetooth or the "
                        "wireless adapter."
                    ),
                    recommendation=(
                        "Connect the controller to your Steam Deck (or dock) using a USB data "
                        "cable—not a charge-only cable—then return here to flash."
                    ),
                )
            )
    else:
        if not controller.readable:
            can_flash_now = False
            issues.append(
                FirmwareIssue(
                    code="usb_permission_denied",
                    severity="error",
                    title="USB access permission denied",
                    description=(
                        "The plugin does not have permission to open the Xbox controller USB device."
                    ),
                    recommendation=(
                        "Use 'Install USB Permission Rule' in Settings, or ensure Decky Loader "
                        "runs this plugin with root privileges."
                    ),
                )
            )
        if controller.driver_missing:
            issues.append(
                FirmwareIssue(
                    code="xbox_driver_missing",
                    severity="warning",
                    title="No Xbox kernel driver detected (xpad / xone)",
                    description=(
                        "Neither xpad nor xone kernel drivers appear to be loaded; after updating, "
                        "SteamOS may not expose the controller as a gamepad until drivers load."
                    ),
                    recommendation="Reboot SteamOS or ensure the xpad/xone kernel module is loaded.",
                )
            )
        if total_usb_xbox_count > 1:
            can_flash_now = False
            issues.append(
                FirmwareIssue(
                    code="multiple_usb_controllers",
                    severity="warning",
                    title="Multiple Xbox controllers connected over USB",
                    description=(
                        f"{total_usb_xbox_count} Xbox controllers are plugged in via USB. "
                        "For safety, XPadZap only flashes when exactly one Xbox controller is plugged in."
                    ),
                    recommendation="Unplug extra Xbox controllers over USB before starting an update.",
                )
            )

    # 6. Engine readiness checks
    if not engine_available:
        can_flash_now = False
        issues.append(
            FirmwareIssue(
                code="engine_missing",
                severity="error",
                title="XPadZap native engine binary not found",
                description=(
                    "The compiled `bin/xpadzap` Rust engine is not installed in the plugin directory."
                ),
                recommendation=(
                    "Build the backend with `scripts/build-backend.sh` (or install the packaged "
                    "release zip) to enable exact version reads and USB flashing."
                ),
            )
        )
    elif not flash_enabled:
        can_flash_now = False
        issues.append(
            FirmwareIssue(
                code="flash_disabled",
                severity="warning",
                title="XPadZap engine built in read-only mode",
                description=(
                    "The bundled `xpadzap` binary was compiled without `--features flash`, so "
                    "firmware writing is disabled."
                ),
                recommendation="Rebuild the backend using `scripts/build-backend.sh`.",
            )
        )

    # 7. Corrupt cached firmware check
    if any(o.corrupt for o in offers):
        issues.append(
            FirmwareIssue(
                code="corrupt_cached_firmware",
                severity="warning",
                title="Cached firmware file failed SHA-256 check",
                description="A previously downloaded firmware file on disk did not match its SHA-256 hash.",
                recommendation="Start the update again to re-download a clean copy directly from Microsoft.",
            )
        )

    # 8. Model safety level notice for experimental models
    if model.safety_level == "unverified":
        issues.append(
            FirmwareIssue(
                code="experimental_model",
                severity="info",
                title="Experimental model support",
                description=(
                    f"{model.name} shares the same firmware container/layout as verified models, "
                    "but has not been widely field-tested in XPadZap yet."
                ),
                recommendation="Run the read-only Safe Check first before confirming a firmware flash.",
            )
        )

    # Determine overall summary status
    has_blocking_error = any(
        i.code in ("interrupted_update", "unfinished_firmware", "steamos_ble_instability")
        or (i.severity == "error" and i.code not in ("engine_missing",))
        for i in issues
    )
    if has_blocking_error:
        overall = "issue_detected"
    elif needs_update:
        overall = "update_available"
    elif version_state == "up_to_date":
        overall = "up_to_date"
    elif version_state == "same_major_minor":
        overall = "up_to_date"
    else:
        overall = "unknown"

    return {
        "status": overall,
        "needs_update": needs_update or controller.unfinished_update or bool(interrupted_journal),
        "can_flash_now": can_flash_now and latest is not None,
        "latest_offer": latest.to_dict(controller.firmware) if latest else None,
        "offers": [o.to_dict(controller.firmware) for o in offers],
        "issues": [i.to_dict() for i in issues],
    }
