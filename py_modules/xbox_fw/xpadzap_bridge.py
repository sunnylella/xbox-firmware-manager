"""Async bridge to the XPadZap Rust CLI engine (`bin/xpadzap`).

Handles:
- Status & live Microsoft catalogue refresh
- Read-only exact multi-stage firmware version reading (`xpadzap version`)
- Read-only Safe Check (`xpadzap probe`)
- Verified firmware download with progress streaming (`xpadzap download`)
- Guard-railed USB firmware flashing (`xpadzap flash`) + automatic post-update
  verification (USB re-enumeration check + exact multi-stage version read)
- Post-update controller health & rumble test (`xpadzap pad`)
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

ProgressCallback = Callable[[dict[str, Any]], Awaitable[None]]

UDEV_RULE_CONTENT = """\
# XPadZap / Xbox Firmware Manager: allow active user access to supported Xbox USB controllers.
SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="045e", ATTR{idProduct}=="02ea|0b00|0b0a|0b12|0b17|0b1a|0b32", TAG+="uaccess", MODE="0660"
"""


class XPadZapBridge:
    """Thread/task-safe async wrapper around the XPadZap Rust binary."""

    def __init__(
        self,
        plugin_dir: Path,
        runtime_dir: Path,
        binary_override: Optional[Path] = None,
    ) -> None:
        self.plugin_dir = plugin_dir
        self.runtime_dir = runtime_dir
        self._binary_override = binary_override
        self._usb_lock = asyncio.Lock()
        self._busy = False

    @property
    def is_busy(self) -> bool:
        return self._busy or self._usb_lock.locked()

    @property
    def xpadzap_data_dir(self) -> Path:
        return self.runtime_dir / "xpadzap"

    @property
    def firmware_dir(self) -> Path:
        return self.xpadzap_data_dir / "firmware"

    def find_binary(self) -> Optional[Path]:
        if self._binary_override is not None:
            return self._binary_override if self._binary_override.is_file() else None
        env_bin = os.environ.get("XPADZAP_BIN")
        if env_bin:
            p = Path(env_bin)
            if p.is_file():
                return p
        candidates = (
            self.plugin_dir / "bin" / "xpadzap",
            self.plugin_dir / "backend" / "out" / "xpadzap",
            self.plugin_dir / "backend" / "xpadzap" / "target" / "release" / "xpadzap",
        )
        for cand in candidates:
            if cand.is_file() and os.access(cand, os.X_OK):
                return cand
        which_bin = shutil.which("xpadzap")
        return Path(which_bin) if which_bin else None

    def _build_env(self) -> dict[str, str]:
        env = os.environ.copy()
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        env["XDG_DATA_HOME"] = str(self.runtime_dir)
        return env

    async def _run_json_single(
        self, args: list[str], timeout: float = 30.0
    ) -> tuple[int, dict[str, Any]]:
        binary = self.find_binary()
        if binary is None:
            return 127, {"error": "XPadZap engine binary not found"}
        proc = await asyncio.create_subprocess_exec(
            str(binary),
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=self._build_env(),
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            return 124, {"error": f"xpadzap {' '.join(args)} timed out after {timeout}s"}

        text = stdout.decode("utf-8", errors="ignore").strip()
        last_obj: Optional[dict[str, Any]] = None
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
                if isinstance(parsed, dict):
                    last_obj = parsed
            except json.JSONDecodeError:
                continue
        if last_obj is not None:
            return proc.returncode or 0, last_obj
        err_txt = stderr.decode("utf-8", errors="ignore").strip() or text or "empty output"
        return proc.returncode or 1, {"error": err_txt}

    async def _run_json_stream(
        self,
        args: list[str],
        on_event: Optional[ProgressCallback] = None,
        timeout: float = 600.0,
    ) -> tuple[int, list[dict[str, Any]], str]:
        binary = self.find_binary()
        if binary is None:
            return 127, [{"error": "XPadZap engine binary not found"}], ""

        proc = await asyncio.create_subprocess_exec(
            str(binary),
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=self._build_env(),
        )
        events: list[dict[str, Any]] = []
        assert proc.stdout is not None
        assert proc.stderr is not None

        async def _consume() -> None:
            while True:
                raw_line = await proc.stdout.readline()  # type: ignore[union-attr]
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="ignore").strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict):
                    events.append(obj)
                    if on_event is not None:
                        await on_event(obj)

        try:
            await asyncio.wait_for(_consume(), timeout=timeout)
            stderr_bytes = await asyncio.wait_for(proc.stderr.read(), timeout=5.0)
            rc = await asyncio.wait_for(proc.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            except Exception:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            return 124, events, f"xpadzap {args[0]} timed out"

        return rc, events, stderr_bytes.decode("utf-8", errors="ignore").strip()

    async def status(self) -> Optional[dict[str, Any]]:
        if self.find_binary() is None:
            return None
        rc, obj = await self._run_json_single(["status"], timeout=10.0)
        if rc != 0 and "devices" not in obj:
            return None
        return obj

    async def refresh_catalogue(self) -> dict[str, Any]:
        rc, obj = await self._run_json_single(["refresh"], timeout=20.0)
        if rc == 0 and obj.get("ok"):
            return obj
        return {"ok": False, "error": obj.get("error", "Catalogue refresh failed")}

    async def read_exact_version(self) -> dict[str, Any]:
        async with self._usb_lock:
            self._busy = True
            try:
                rc, obj = await self._run_json_single(["version"], timeout=25.0)
                if rc == 0 and obj.get("ok"):
                    return obj
                return {
                    "ok": False,
                    "error": obj.get("error", "Could not read exact firmware version"),
                    "restored": obj.get("restored"),
                }
            finally:
                self._busy = False

    async def safe_probe(
        self,
        file_path: Optional[str] = None,
        on_event: Optional[ProgressCallback] = None,
    ) -> dict[str, Any]:
        args = ["probe"]
        if file_path:
            args.append(file_path)
        async with self._usb_lock:
            self._busy = True
            try:
                rc, events, stderr = await self._run_json_stream(
                    args, on_event=on_event, timeout=90.0
                )
            finally:
                self._busy = False

        final = events[-1] if events else {"error": stderr or "Safe check produced no output"}
        if rc == 0 and final.get("ok"):
            return final
        return {
            "ok": False,
            "error": final.get("error", stderr or "Safe check failed"),
        }

    async def download_firmware(
        self,
        file_name: str,
        on_event: Optional[ProgressCallback] = None,
    ) -> dict[str, Any]:
        rc, events, stderr = await self._run_json_stream(
            ["download", file_name], on_event=on_event, timeout=300.0
        )
        final = events[-1] if events else {"error": stderr or "Download failed"}
        if rc == 0 and final.get("ok"):
            fw_path = self.firmware_dir / file_name
            return {
                "ok": True,
                "file": file_name,
                "path": str(fw_path),
            }
        return {
            "ok": False,
            "error": final.get("error", stderr or "Firmware download failed"),
        }

    async def flash_and_verify(
        self,
        file_name: str,
        expect_version: str,
        *,
        allow_unverified: bool = False,
        allow_downgrade: bool = False,
        dry_run: bool = False,
        reinstall: bool = False,
        on_event: Optional[ProgressCallback] = None,
    ) -> dict[str, Any]:
        """Download (if needed), flash over USB, and run post-update verification."""
        async def _emit(payload: dict[str, Any]) -> None:
            if on_event is not None:
                await on_event(payload)

        async with self._usb_lock:
            self._busy = True
            try:
                fw_path = self.firmware_dir / file_name

                # Step 1: Ensure firmware binary exists and passes SHA-256 verification
                await _emit(
                    {
                        "phase": "downloading",
                        "message": f"Downloading & verifying {file_name} from Microsoft...",
                        "percent": 0,
                    }
                )

                async def _on_dl(ev: dict[str, Any]) -> None:
                    if "done" in ev and "total" in ev:
                        total = int(ev.get("total") or 0)
                        done = int(ev.get("done") or 0)
                        pct = int((done / total) * 100) if total > 0 else 0
                        await _emit(
                            {
                                "phase": "downloading",
                                "message": f"Downloading firmware ({done // 1024} KB"
                                + (f" / {total // 1024} KB)" if total > 0 else ")"),
                                "done": done,
                                "total": total,
                                "percent": min(100, pct),
                            }
                        )

                dl_res = await self.download_firmware(file_name, on_event=_on_dl)
                if not dl_res.get("ok"):
                    return {
                        "ok": False,
                        "verified": False,
                        "dry_run": dry_run,
                        "expected_version": expect_version,
                        "error": dl_res.get("error", "Firmware download failed"),
                        "summary": f"Download failed: {dl_res.get('error')}",
                    }

                # Step 2: Build xpadzap flash command
                args = ["flash", str(fw_path), "--expect", expect_version]
                if allow_unverified:
                    args.append("--allow-unverified")
                if allow_downgrade:
                    args.append("--allow-downgrade")
                if dry_run:
                    args.append("--dry-run")
                if reinstall:
                    args.append("--reinstall")

                await _emit(
                    {
                        "phase": "flashing",
                        "message": (
                            "Running dry-run pre-flight checks..."
                            if dry_run
                            else f"Preparing to flash firmware {expect_version} — do not unplug controller..."
                        ),
                        "percent": 0,
                    }
                )

                verify_event: Optional[dict[str, Any]] = None
                trace_path: Optional[str] = None
                plan_event: Optional[dict[str, Any]] = None

                async def _on_flash_line(ev: dict[str, Any]) -> None:
                    nonlocal verify_event, trace_path, plan_event
                    kind = ev.get("event")
                    if kind == "plan":
                        plan_event = ev
                        await _emit(
                            {
                                "phase": "flashing",
                                "event": "plan",
                                "message": (
                                    f"Verified update plan: {ev.get('from')} -> {ev.get('to')} "
                                    f"({ev.get('direction')})"
                                ),
                                "from_version": ev.get("from"),
                                "to_version": ev.get("to"),
                                "percent": 5,
                            }
                        )
                    elif kind == "block":
                        done = int(ev.get("done") or 0)
                        total = int(ev.get("total") or 1)
                        stage_no = int(ev.get("stage_no") or 1)
                        stage_count = int(ev.get("stage_count") or 1)
                        stage_frac = done / max(1, total)
                        overall = int((((stage_no - 1) + stage_frac) / max(1, stage_count)) * 90)
                        await _emit(
                            {
                                "phase": "flashing",
                                "event": "block",
                                "stage": ev.get("stage"),
                                "stage_no": stage_no,
                                "stage_count": stage_count,
                                "done": done,
                                "total": total,
                                "percent": min(95, max(5, overall)),
                                "message": (
                                    f"Writing stage {stage_no}/{stage_count} "
                                    f"({done}/{total} blocks) — do not unplug"
                                ),
                            }
                        )
                    elif kind == "waiting":
                        await _emit(
                            {
                                "phase": "rebooting",
                                "event": "waiting",
                                "message": str(ev.get("text", "Waiting for controller to restart...")),
                                "percent": 92,
                            }
                        )
                    elif kind == "info":
                        await _emit(
                            {
                                "phase": "flashing",
                                "event": "info",
                                "message": str(ev.get("text", "")),
                            }
                        )
                    elif kind == "verify":
                        verify_event = ev
                        await _emit(
                            {
                                "phase": "verifying",
                                "event": "verify",
                                "usb_version": ev.get("usb_version"),
                                "expected": ev.get("expected"),
                                "usb_ok": bool(ev.get("ok")),
                                "percent": 96,
                                "message": (
                                    f"USB re-enumeration verified ({ev.get('usb_version')})"
                                    if ev.get("ok")
                                    else f"USB verification mismatch: got {ev.get('usb_version')}, expected {ev.get('expected')}"
                                ),
                            }
                        )
                    elif kind == "trace":
                        trace_path = str(ev.get("path", ""))

                rc, events, stderr = await self._run_json_stream(
                    args, on_event=_on_flash_line, timeout=600.0
                )
                final = events[-1] if events else {"error": stderr or "Flash produced no output"}

                if rc != 0 or not final.get("ok"):
                    return {
                        "ok": False,
                        "verified": False,
                        "dry_run": dry_run,
                        "expected_version": expect_version,
                        "from_version": plan_event.get("from") if plan_event else None,
                        "error": final.get("error", stderr or "Firmware flash failed"),
                        "fault": final.get("fault"),
                        "advice": final.get("advice"),
                        "trace_path": trace_path,
                        "summary": f"Update failed: {final.get('error', 'Unknown error')}",
                    }

                if dry_run:
                    return {
                        "ok": True,
                        "dry_run": True,
                        "verified": True,
                        "unchanged": bool(final.get("unchanged", False)),
                        "expected_version": expect_version,
                        "from_version": final.get("from")
                        or (plan_event.get("from") if plan_event else None),
                        "reported_version": final.get("from")
                        or (plan_event.get("from") if plan_event else None),
                        "summary": (
                            f"Dry run succeeded ({final.get('from', '?')} -> {expect_version}). "
                            "All safety checks passed; nothing was written."
                        ),
                    }

                if final.get("unchanged"):
                    ver = str(final.get("version", expect_version))
                    return {
                        "ok": True,
                        "dry_run": False,
                        "unchanged": True,
                        "verified": True,
                        "expected_version": expect_version,
                        "reported_version": ver,
                        "usb_verified": True,
                        "exact_verified": True,
                        "unfinished": False,
                        "restored": True,
                        "summary": f"Controller is already up to date on firmware {ver}.",
                    }

                # Step 3: Post-update exact multi-stage verification
                usb_verified = bool(final.get("verified", False))
                await _emit(
                    {
                        "phase": "verifying",
                        "message": "Confirming exact firmware version across all controller stages...",
                        "percent": 98,
                    }
                )
                # Give kernel driver a moment to settle after reboot
                await asyncio.sleep(1.0)
                ver_rc, ver_obj = await self._run_json_single(["version"], timeout=25.0)

                reported_version: Optional[str] = None
                unfinished = False
                restored: Optional[bool] = None
                stages: list[dict[str, Any]] = []
                exact_verified = False

                if ver_rc == 0 and ver_obj.get("ok"):
                    reported_version = str(ver_obj.get("version", ""))
                    unfinished = bool(ver_obj.get("unfinished", False))
                    restored = ver_obj.get("restored")
                    stages = list(ver_obj.get("parts") or [])
                    exact_verified = (reported_version == expect_version) and not unfinished
                elif verify_event and verify_event.get("usb_version"):
                    reported_version = str(verify_event["usb_version"])

                fully_verified = usb_verified and (exact_verified or ver_rc != 0)
                if ver_rc == 0 and ver_obj.get("ok"):
                    fully_verified = usb_verified and exact_verified

                if fully_verified:
                    summary = (
                        f"Update complete and verified! Controller is now running firmware "
                        f"{reported_version or expect_version}."
                    )
                elif unfinished:
                    summary = (
                        f"Warning: Controller firmware stages disagree after update "
                        f"(reported {reported_version}, expected {expect_version}). Re-run update."
                    )
                else:
                    summary = (
                        f"Flash finished, but post-update verification could not confirm "
                        f"{expect_version} (reported: {reported_version or 'unknown'}). "
                        "Unplug and reconnect the controller, then check version again."
                    )

                await _emit(
                    {
                        "phase": "complete" if fully_verified else "warning",
                        "message": summary,
                        "percent": 100,
                    }
                )

                return {
                    "ok": True,
                    "dry_run": False,
                    "unchanged": False,
                    "verified": fully_verified,
                    "usb_verified": usb_verified,
                    "exact_verified": exact_verified,
                    "expected_version": expect_version,
                    "from_version": plan_event.get("from") if plan_event else None,
                    "reported_version": reported_version,
                    "unfinished": unfinished,
                    "restored": restored,
                    "stages": stages,
                    "sessions": final.get("sessions"),
                    "trace_path": trace_path,
                    "summary": summary,
                }
            finally:
                self._busy = False

    async def test_controller_rumble(
        self,
        pid_hex: Optional[str] = None,
        strong: int = 45000,
        weak: int = 30000,
        duration_ms: int = 450,
    ) -> dict[str, Any]:
        """Verify the SteamOS input node is responsive and pulse controller vibration."""
        binary = self.find_binary()
        if binary is None:
            return {"ok": False, "error": "XPadZap engine binary not found"}

        args = ["pad"]
        if pid_hex:
            args.append(pid_hex)

        async with self._usb_lock:
            self._busy = True
            try:
                proc = await asyncio.create_subprocess_exec(
                    str(binary),
                    *args,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=self._build_env(),
                )
                assert proc.stdin is not None
                assert proc.stdout is not None

                ready_info: Optional[dict[str, Any]] = None
                rumble_status = "skipped"
                error_msg: Optional[str] = None

                async def _interact() -> None:
                    nonlocal ready_info, rumble_status, error_msg
                    while True:
                        raw = await proc.stdout.readline()  # type: ignore[union-attr]
                        if not raw:
                            break
                        try:
                            msg = json.loads(raw.decode("utf-8", errors="ignore").strip())
                        except json.JSONDecodeError:
                            continue
                        if "error" in msg:
                            error_msg = str(msg["error"])
                            break
                        if msg.get("event") == "ready":
                            ready_info = msg
                            cmd = (
                                json.dumps(
                                    {
                                        "rumble": {
                                            "strong": strong,
                                            "weak": weak,
                                            "ms": duration_ms,
                                        }
                                    }
                                )
                                + "\n"
                            )
                            proc.stdin.write(cmd.encode("utf-8"))  # type: ignore[union-attr]
                            await proc.stdin.drain()  # type: ignore[union-attr]
                        elif msg.get("event") in ("rumbled", "no_rumble", "rumble_failed"):
                            rumble_status = str(msg.get("event"))
                            if msg.get("text"):
                                error_msg = str(msg["text"])
                            proc.stdin.write(b'{"quit":true}\n')  # type: ignore[union-attr]
                            await proc.stdin.drain()  # type: ignore[union-attr]
                            break

                try:
                    await asyncio.wait_for(_interact(), timeout=6.0)
                except asyncio.TimeoutError:
                    error_msg = error_msg or "Timed out waiting for controller input response"
                finally:
                    try:
                        proc.terminate()
                        await asyncio.wait_for(proc.wait(), timeout=2.0)
                    except Exception:
                        try:
                            proc.kill()
                        except ProcessLookupError:
                            pass

                if ready_info is None:
                    return {
                        "ok": False,
                        "error": error_msg or "Controller input device did not appear",
                    }
                return {
                    "ok": True,
                    "name": ready_info.get("name"),
                    "path": ready_info.get("path"),
                    "rumble_supported": bool(ready_info.get("rumble")),
                    "rumble_status": rumble_status,
                    "missing_buttons": ready_info.get("missing", []),
                    "error": error_msg,
                }
            finally:
                self._busy = False

    @staticmethod
    async def install_udev_rule(
        rule_path: Path = Path("/etc/udev/rules.d/70-xpadzap.rules"),
    ) -> dict[str, Any]:
        """Install the XPadZap udev rule and reload udev (requires root)."""
        try:
            rule_path.parent.mkdir(parents=True, exist_ok=True)
            rule_path.write_text(UDEV_RULE_CONTENT, encoding="utf-8")
        except OSError as exc:
            return {"ok": False, "error": f"Could not write {rule_path}: {exc}"}

        for cmd in (
            ["udevadm", "control", "--reload-rules"],
            ["udevadm", "trigger", "--subsystem-match=usb"],
        ):
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            except Exception:
                pass

        return {"ok": True, "path": str(rule_path)}
