"""Background Xbox controller monitor with debounced SteamOS toast alerts."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable, Optional

EmitFn = Callable[[str, Any], Awaitable[None]]
ScanFn = Callable[[bool], Awaitable[dict[str, Any]]]
IsBusyFn = Callable[[], bool]


class ControllerMonitor:
    """Watches for newly connected USB/Bluetooth Xbox controllers and emits alerts."""

    def __init__(
        self,
        scan_fn: ScanFn,
        emit_fn: EmitFn,
        is_busy_fn: IsBusyFn,
        get_settings_fn: Callable[[], dict[str, Any]],
        logger: logging.Logger,
        poll_interval_seconds: float = 4.0,
        catalogue_refresh_interval_seconds: float = 86_400.0,
    ) -> None:
        self._scan_fn = scan_fn
        self._emit_fn = emit_fn
        self._is_busy_fn = is_busy_fn
        self._get_settings_fn = get_settings_fn
        self._logger = logger
        self._poll_interval = poll_interval_seconds
        self._catalogue_refresh_interval = catalogue_refresh_interval_seconds
        self._task: Optional[asyncio.Task[None]] = None
        self._stop_event = asyncio.Event()

        # Track seen controllers -> last fingerprint notified so we never spam toasts
        self._seen_ids: set[str] = set()
        self._notified_fingerprints: dict[str, str] = {}
        self._last_snapshot_sig: Optional[str] = None
        self._last_catalogue_check: float = 0.0

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = loop.create_task(self._run_loop())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def reset_notifications(self) -> None:
        self._notified_fingerprints.clear()

    async def _run_loop(self) -> None:
        self._logger.info("Xbox controller background monitor started.")
        while not self._stop_event.is_set():
            try:
                settings = self._get_settings_fn()
                if settings.get("auto_check_on_connect", True) and not self._is_busy_fn():
                    await self.poll_once(settings)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._logger.warning(f"Controller monitor poll error: {exc}")

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._poll_interval)
            except asyncio.TimeoutError:
                pass

    async def poll_once(self, settings: dict[str, Any]) -> None:
        now = time.monotonic()
        should_refresh = (
            now - self._last_catalogue_check >= self._catalogue_refresh_interval
        )
        snapshot = await self._scan_fn(should_refresh)
        if should_refresh:
            self._last_catalogue_check = now

        controllers: list[dict[str, Any]] = snapshot.get("controllers", [])
        current_ids = {c["id"] for c in controllers}

        # Forget controllers that were disconnected so reconnecting re-checks cleanly
        for gone_id in list(self._seen_ids - current_ids):
            self._seen_ids.discard(gone_id)
            self._notified_fingerprints.pop(gone_id, None)

        # Notify frontend whenever the controller list or statuses change
        sig = str(
            [
                (
                    c["id"],
                    c.get("firmware"),
                    c.get("assessment", {}).get("status"),
                    len(c.get("assessment", {}).get("issues", [])),
                )
                for c in controllers
            ]
        )
        if sig != self._last_snapshot_sig:
            self._last_snapshot_sig = sig
            await self._emit_fn("controllers_updated", snapshot)

        # Emit toast alerts for newly connected controllers that need attention
        toasts_enabled = bool(settings.get("toast_notifications", True))
        for ctrl in controllers:
            cid = ctrl["id"]
            self._seen_ids.add(cid)
            if not toasts_enabled:
                continue

            assessment = ctrl.get("assessment") or {}
            status = assessment.get("status", "unknown")
            needs_update = bool(assessment.get("needs_update", False))
            if status not in ("update_available", "issue_detected") and not needs_update:
                continue

            latest_ver = (assessment.get("latest_offer") or {}).get("version", "")
            issue_codes = ",".join(
                sorted(i.get("code", "") for i in assessment.get("issues", []))
            )
            fp = f"{ctrl.get('firmware')}|{latest_ver}|{status}|{issue_codes}"
            if self._notified_fingerprints.get(cid) == fp:
                continue

            self._notified_fingerprints[cid] = fp
            alert = self._build_alert(ctrl)
            await self._emit_fn("firmware_alert", alert)

    @staticmethod
    def _build_alert(ctrl: dict[str, Any]) -> dict[str, Any]:
        assessment = ctrl.get("assessment") or {}
        name = ctrl.get("model_name") or ctrl.get("name") or "Xbox Controller"
        fw = ctrl.get("firmware") or "unknown"
        latest = (assessment.get("latest_offer") or {}).get("version")
        transport = ctrl.get("transport", "usb")
        issues = assessment.get("issues") or []
        top_error = next((i for i in issues if i.get("severity") == "error"), None)

        if top_error is not None:
            title = "Xbox Controller Firmware Issue"
            body = f"{name}: {top_error['title']}."
            if transport == "bluetooth":
                body += " Connect via USB cable to update in Xbox Firmware Manager."
            else:
                body += " Open Xbox Firmware Manager to repair/update."
            severity = "error"
        else:
            title = "Xbox Controller Update Available"
            ver_part = f"{fw} → {latest}" if latest else fw
            if transport == "bluetooth":
                body = (
                    f"{name} ({ver_part}) needs a firmware update. "
                    "Plug in via USB data cable to update."
                )
            else:
                body = (
                    f"{name} ({ver_part}) is ready to update. "
                    "Open Xbox Firmware Manager to install."
                )
            severity = "warning"

        return {
            "controller_id": ctrl["id"],
            "title": title,
            "body": body,
            "severity": severity,
            "transport": transport,
        }
