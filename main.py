"""Decky Loader backend entrypoint for Xbox Firmware Manager."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Optional

import decky

# Ensure py_modules is importable even when running outside Decky's loader
_PY_MODULES = Path(__file__).resolve().parent / "py_modules"
if str(_PY_MODULES) not in sys.path:
    sys.path.insert(0, str(_PY_MODULES))

from xbox_fw.catalogue import CatalogueStore, FirmwareOffer
from xbox_fw.detectors import (
    DetectedController,
    scan_bluetooth_controllers,
    scan_usb_controllers,
)
from xbox_fw.diagnostics import diagnose_controller
from xbox_fw.models import parse_version
from xbox_fw.monitor import ControllerMonitor
from xbox_fw.xpadzap_bridge import XPadZapBridge

DEFAULT_SETTINGS: dict[str, Any] = {
    "auto_check_on_connect": True,
    "toast_notifications": True,
    "dry_run_mode": False,
}


class Plugin:
    """Decky Loader plugin class for Xbox Firmware Manager."""

    def __init__(self) -> None:
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.plugin_dir = Path(getattr(decky, "DECKY_PLUGIN_DIR", Path(__file__).resolve().parent))
        self.runtime_dir = Path(
            getattr(decky, "DECKY_PLUGIN_RUNTIME_DIR", self.plugin_dir / ".runtime")
        )
        self.settings_dir = Path(
            getattr(decky, "DECKY_PLUGIN_SETTINGS_DIR", self.plugin_dir / ".settings")
        )
        self.settings_path = self.settings_dir / "settings.json"

        self.bridge = XPadZapBridge(self.plugin_dir, self.runtime_dir)
        self.catalogue = CatalogueStore(self.bridge.xpadzap_data_dir)
        self.settings: dict[str, Any] = dict(DEFAULT_SETTINGS)

        # Cache exact USB version reads & safe-check verdicts keyed by controller ID
        self._exact_cache: dict[str, dict[str, Any]] = {}
        self._probe_cache: dict[str, dict[str, Any]] = {}

        # Active & completed update state for UI recovery across QAM close/reopen
        self._update_task: Optional[asyncio.Task[None]] = None
        self._update_state: dict[str, Any] = {
            "active": False,
            "phase": "idle",
            "percent": 0,
            "message": "",
            "target_version": None,
            "target_file": None,
            "dry_run": False,
            "logs": [],
            "last_result": None,
        }
        self._last_snapshot: dict[str, Any] = {}
        self._monitor: Optional[ControllerMonitor] = None

    # ------------------------------------------------------------------
    # Lifecycle hooks
    # ------------------------------------------------------------------

    async def _main(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._load_settings()
        decky.logger.info("Xbox Firmware Manager starting up...")

        self._monitor = ControllerMonitor(
            scan_fn=self._perform_scan,
            emit_fn=self._emit_event,
            is_busy_fn=lambda: self.bridge.is_busy or bool(self._update_state.get("active")),
            get_settings_fn=lambda: self.settings,
            logger=decky.logger,
        )
        self._monitor.start(self.loop)

    async def _unload(self) -> None:
        decky.logger.info("Xbox Firmware Manager unloading...")
        if self._monitor is not None:
            await self._monitor.stop()
        # Note: Do NOT hard-kill an active firmware flash on unload so we never
        # interrupt a controller mid-write; wait gracefully if one is running.
        if self._update_task is not None and not self._update_task.done():
            decky.logger.warning("Waiting for active firmware update to reach a safe stop...")
            try:
                await asyncio.wait_for(self._update_task, timeout=15.0)
            except asyncio.TimeoutError:
                decky.logger.warning("Firmware update still running during unload.")

    async def _uninstall(self) -> None:
        decky.logger.info("Xbox Firmware Manager uninstalling.")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _emit_event(self, event: str, payload: Any) -> None:
        try:
            await decky.emit(event, payload)
        except Exception as exc:
            decky.logger.debug(f"Failed to emit {event}: {exc}")

    def _load_settings(self) -> None:
        self.settings = dict(DEFAULT_SETTINGS)
        if not self.settings_path.is_file():
            return
        try:
            loaded = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                for key in DEFAULT_SETTINGS:
                    if key in loaded:
                        self.settings[key] = loaded[key]
        except Exception as exc:
            decky.logger.warning(f"Could not read settings: {exc}")

    def _save_settings(self) -> None:
        try:
            self.settings_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.settings_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.settings, indent=2), encoding="utf-8")
            os.replace(tmp, self.settings_path)
        except Exception as exc:
            decky.logger.warning(f"Could not save settings: {exc}")

    def _engine_info(self, xpad_status: Optional[dict[str, Any]]) -> dict[str, Any]:
        binary = self.bridge.find_binary()
        return {
            "available": binary is not None,
            "binary_path": str(binary) if binary else None,
            "version": xpad_status.get("version") if xpad_status else None,
            "flash_enabled": bool(xpad_status.get("flash_enabled", False)) if xpad_status else False,
            "usb_error": (xpad_status.get("usb_error") or "") if xpad_status else "",
            "interrupted": xpad_status.get("interrupted") if xpad_status else None,
            "fw_dir": (
                xpad_status.get("fw_dir")
                if xpad_status
                else str(self.bridge.firmware_dir)
            ),
        }

    async def _perform_scan(self, refresh_catalogue: bool = False) -> dict[str, Any]:
        if refresh_catalogue:
            await self._refresh_catalogue_internal()

        # Run USB passive scan, Bluetooth BlueZ GATT scan, and xpadzap status concurrently
        usb_ctrls = scan_usb_controllers()
        bt_task = asyncio.create_task(scan_bluetooth_controllers())
        xpad_task = asyncio.create_task(
            self.bridge.status() if not self.bridge.is_busy else asyncio.sleep(0, result=None)
        )
        bt_ctrls, xpad_status = await asyncio.gather(bt_task, xpad_task)

        engine = self._engine_info(xpad_status)
        interrupted = engine.get("interrupted")

        # Index xpadzap per-device info (download state, corrupt state, readable flag)
        xpad_by_bus_addr: dict[tuple[int, int], dict[str, Any]] = {}
        if xpad_status and isinstance(xpad_status.get("devices"), list):
            for dev in xpad_status["devices"]:
                key = (int(dev.get("bus", -1)), int(dev.get("address", -1)))
                xpad_by_bus_addr[key] = dev

        all_ctrls: list[DetectedController] = [*usb_ctrls, *bt_ctrls]
        total_usb = len(usb_ctrls)

        # Clean stale exact-version cache for unplugged controllers
        active_ids = {c.id for c in all_ctrls}
        for stale_id in list(self._exact_cache.keys()):
            if stale_id not in active_ids:
                self._exact_cache.pop(stale_id, None)
                self._probe_cache.pop(stale_id, None)

        enriched: list[dict[str, Any]] = []
        for ctrl in all_ctrls:
            xpad_dev = (
                xpad_by_bus_addr.get((ctrl.bus, ctrl.address))
                if ctrl.transport == "usb" and ctrl.bus is not None and ctrl.address is not None
                else None
            )
            if xpad_dev is not None:
                ctrl.readable = bool(xpad_dev.get("readable", ctrl.readable))
                ctrl.driver_missing = bool(xpad_dev.get("driver_missing", ctrl.driver_missing))

            # Merge cached exact on-device version if we already queried it
            exact = self._exact_cache.get(ctrl.id)
            if exact and exact.get("ok"):
                parsed = parse_version(exact.get("version"))
                if parsed is not None:
                    ctrl.firmware = parsed
                    ctrl.firmware_source = "exact_gip"
                ctrl.unfinished_update = bool(exact.get("unfinished", False))
                ctrl.stage_versions = list(exact.get("parts") or [])

            # Build offers list (combining live catalogue + xpadzap disk download state)
            offers: list[FirmwareOffer] = []
            if ctrl.model is not None:
                raw_offers = self.catalogue.offers_for_model(ctrl.model)
                disk_state: dict[str, tuple[bool, bool]] = {}
                if xpad_dev and isinstance(xpad_dev.get("offers"), list):
                    for xo in xpad_dev["offers"]:
                        disk_state[str(xo.get("file", ""))] = (
                            bool(xo.get("downloaded", False)),
                            bool(xo.get("corrupt", False)),
                        )
                for offer in raw_offers:
                    dl, corrupt = disk_state.get(offer.file, (False, False))
                    offers.append(
                        FirmwareOffer(
                            file=offer.file,
                            major=offer.major,
                            minor=offer.minor,
                            build=offer.build,
                            from_catalogue=offer.from_catalogue,
                            downloaded=dl,
                            corrupt=corrupt,
                        )
                    )

            assessment = diagnose_controller(
                ctrl,
                offers,
                total_usb_xbox_count=total_usb,
                interrupted_journal=interrupted if ctrl.transport == "usb" else None,
                engine_available=engine["available"],
                flash_enabled=engine["flash_enabled"],
            )
            entry = ctrl.to_dict()
            entry["assessment"] = assessment
            entry["safe_check"] = self._probe_cache.get(ctrl.id)
            enriched.append(entry)

        snapshot = {
            "timestamp": int(time.time()),
            "controllers": enriched,
            "catalogue": self.catalogue.info(),
            "engine": engine,
            "update_state": self._update_state,
            "settings": self.settings,
        }
        self._last_snapshot = snapshot
        return snapshot

    async def _refresh_catalogue_internal(self) -> dict[str, Any]:
        # Prefer xpadzap refresh when available so both share identical behaviour;
        # fall back to stdlib Python fetcher when running without the binary.
        if self.bridge.find_binary() is not None:
            res = await self.bridge.refresh_catalogue()
            if res.get("ok"):
                return res
        try:
            cat = await asyncio.to_thread(self.catalogue.fetch_live)
            return {
                "ok": True,
                "source": "live",
                "version": str(cat.get("v", "")),
            }
        except Exception as exc:
            decky.logger.warning(f"Live Microsoft catalogue refresh failed: {exc}")
            return {"ok": False, "error": str(exc)}

    # ------------------------------------------------------------------
    # Frontend-callable RPC methods (@decky/api `callable(...)`)
    # ------------------------------------------------------------------

    async def get_state(self) -> dict[str, Any]:
        if not self._last_snapshot:
            return await self._perform_scan(refresh_catalogue=False)
        self._last_snapshot["update_state"] = self._update_state
        self._last_snapshot["settings"] = self.settings
        return self._last_snapshot

    async def scan_now(self, refresh_catalogue: bool = False) -> dict[str, Any]:
        snapshot = await self._perform_scan(refresh_catalogue=refresh_catalogue)
        await self._emit_event("controllers_updated", snapshot)
        return snapshot

    async def refresh_catalogue(self) -> dict[str, Any]:
        res = await self._refresh_catalogue_internal()
        snapshot = await self._perform_scan(refresh_catalogue=False)
        await self._emit_event("controllers_updated", snapshot)
        return {"result": res, "snapshot": snapshot}

    async def check_exact_version(self, controller_id: Optional[str] = None) -> dict[str, Any]:
        if self._update_state.get("active"):
            return {"ok": False, "error": "An update is already in progress"}
        res = await self.bridge.read_exact_version()
        if res.get("ok"):
            # Associate exact read with the connected USB controller
            usb_ctrls = scan_usb_controllers()
            target_id = controller_id or (usb_ctrls[0].id if len(usb_ctrls) == 1 else None)
            if target_id:
                self._exact_cache[target_id] = res
        snapshot = await self._perform_scan(refresh_catalogue=False)
        await self._emit_event("controllers_updated", snapshot)
        return {"result": res, "snapshot": snapshot}

    async def run_safe_check(self, controller_id: Optional[str] = None) -> dict[str, Any]:
        if self._update_state.get("active"):
            return {"ok": False, "error": "An update is already in progress"}
        res = await self.bridge.safe_probe()
        usb_ctrls = scan_usb_controllers()
        target_id = controller_id or (usb_ctrls[0].id if len(usb_ctrls) == 1 else None)
        if target_id and res.get("ok"):
            self._probe_cache[target_id] = res
        snapshot = await self._perform_scan(refresh_catalogue=False)
        await self._emit_event("controllers_updated", snapshot)
        return {"result": res, "snapshot": snapshot}

    async def start_update(
        self,
        file_name: str,
        expect_version: str,
        allow_unverified: bool = False,
        allow_downgrade: bool = False,
        dry_run: Optional[bool] = None,
        reinstall: bool = False,
    ) -> dict[str, Any]:
        if self._update_state.get("active"):
            return {"ok": False, "error": "A firmware update is already running"}
        if self.bridge.find_binary() is None:
            return {
                "ok": False,
                "error": "XPadZap native engine (`bin/xpadzap`) is not installed yet.",
            }

        effective_dry_run = (
            bool(dry_run) if dry_run is not None else bool(self.settings.get("dry_run_mode", False))
        )
        self._update_state = {
            "active": True,
            "phase": "starting",
            "percent": 0,
            "message": f"Starting firmware update to {expect_version}...",
            "target_version": expect_version,
            "target_file": file_name,
            "dry_run": effective_dry_run,
            "logs": [f"Target firmware: {expect_version} ({file_name})"],
            "last_result": None,
        }
        await self._emit_event("update_progress", self._update_state)

        loop = self.loop or asyncio.get_running_loop()
        self._update_task = loop.create_task(
            self._run_update_job(
                file_name=file_name,
                expect_version=expect_version,
                allow_unverified=allow_unverified,
                allow_downgrade=allow_downgrade,
                dry_run=effective_dry_run,
                reinstall=reinstall,
            )
        )
        return {"ok": True, "started": True, "dry_run": effective_dry_run}

    async def _run_update_job(
        self,
        file_name: str,
        expect_version: str,
        allow_unverified: bool,
        allow_downgrade: bool,
        dry_run: bool,
        reinstall: bool,
    ) -> None:
        async def _on_progress(ev: dict[str, Any]) -> None:
            if "phase" in ev:
                self._update_state["phase"] = ev["phase"]
            if "percent" in ev:
                self._update_state["percent"] = ev["percent"]
            msg = ev.get("message")
            if msg:
                self._update_state["message"] = msg
                logs: list[str] = self._update_state["logs"]
                if not logs or logs[-1] != msg:
                    logs.append(msg)
                    if len(logs) > 40:
                        del logs[:-40]
            await self._emit_event("update_progress", self._update_state)

        try:
            result = await self.bridge.flash_and_verify(
                file_name,
                expect_version,
                allow_unverified=allow_unverified,
                allow_downgrade=allow_downgrade,
                dry_run=dry_run,
                reinstall=reinstall,
                on_event=_on_progress,
            )
        except Exception as exc:
            decky.logger.exception("Unhandled error during firmware update")
            result = {
                "ok": False,
                "verified": False,
                "dry_run": dry_run,
                "expected_version": expect_version,
                "error": str(exc),
                "summary": f"Unexpected error during update: {exc}",
            }

        self._update_state["active"] = False
        self._update_state["phase"] = (
            "complete" if result.get("ok") and result.get("verified") else "failed"
        )
        self._update_state["percent"] = 100 if result.get("ok") else self._update_state["percent"]
        self._update_state["message"] = result.get("summary") or result.get("error") or ""
        self._update_state["last_result"] = result

        # Clear cached exact versions so fresh scan reads the post-update state cleanly
        self._exact_cache.clear()
        if result.get("ok") and not dry_run and result.get("reported_version"):
            usb_ctrls = scan_usb_controllers()
            if len(usb_ctrls) == 1:
                self._exact_cache[usb_ctrls[0].id] = {
                    "ok": True,
                    "version": result["reported_version"],
                    "unfinished": bool(result.get("unfinished", False)),
                    "parts": result.get("stages") or [],
                    "restored": result.get("restored"),
                }

        await self._emit_event("update_finished", result)
        snapshot = await self._perform_scan(refresh_catalogue=False)
        await self._emit_event("controllers_updated", snapshot)

    async def clear_update_result(self) -> dict[str, Any]:
        if not self._update_state.get("active"):
            self._update_state["phase"] = "idle"
            self._update_state["percent"] = 0
            self._update_state["message"] = ""
            self._update_state["logs"] = []
            self._update_state["last_result"] = None
        return self._update_state

    async def test_controller_rumble(self, pid_hex: Optional[str] = None) -> dict[str, Any]:
        if self._update_state.get("active"):
            return {"ok": False, "error": "Cannot test controller while an update is running"}
        return await self.bridge.test_controller_rumble(pid_hex=pid_hex)

    async def get_settings(self) -> dict[str, Any]:
        return dict(self.settings)

    async def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        if isinstance(patch, dict):
            for key in DEFAULT_SETTINGS:
                if key in patch:
                    self.settings[key] = bool(patch[key])
            self._save_settings()
            if self._monitor is not None:
                self._monitor.reset_notifications()
        return dict(self.settings)

    async def install_udev_rule(self) -> dict[str, Any]:
        res = await self.bridge.install_udev_rule()
        snapshot = await self._perform_scan(refresh_catalogue=False)
        await self._emit_event("controllers_updated", snapshot)
        return {"result": res, "snapshot": snapshot}
