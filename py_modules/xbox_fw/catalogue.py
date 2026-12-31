"""Microsoft Xbox Accessories firmware catalogue fetcher, validator, and cache.

Mirrors XPadZap's strict domain and filename validation rules so both Bluetooth
and USB detection can check against Microsoft's official `pc_ga` firmware list
(`https://aka.ms/xboxaccessoriesfwcdnpcga`) without trusting any third-party host.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from .models import (
    ControllerModel,
    DEFAULT_FW_BASE,
    FirmwareVersion,
    MICROSOFT_USB_VID,
    model_for_usb_pid,
)

ENTRY_URL = "https://aka.ms/xboxaccessoriesfwcdnpcga"
ALLOWED_BASE_SUFFIXES = (".azurefd.net", ".xboxlive.com")
ALLOWED_FINAL_HOSTS = ("azurefd.net", "microsoft.com", "xboxlive.com", "aka.ms")
MAX_CATALOGUE_BYTES = 1_000_000


@dataclass(frozen=True)
class CatalogueNameInfo:
    code: str
    vid: int
    pid: int
    major: int
    minor: int
    build: int

    @property
    def version(self) -> FirmwareVersion:
        return FirmwareVersion(self.major, self.minor, self.build)


@dataclass(frozen=True)
class FirmwareOffer:
    file: str
    major: int
    minor: int
    build: int
    from_catalogue: bool
    downloaded: bool = False
    corrupt: bool = False

    @property
    def version(self) -> FirmwareVersion:
        return FirmwareVersion(self.major, self.minor, self.build)

    def to_dict(self, current: Optional[FirmwareVersion] = None) -> dict[str, Any]:
        direction = "unknown"
        if current is not None:
            cmp_res = current.compare_to_target(self.version)
            if cmp_res == "outdated":
                direction = "upgrade"
            elif cmp_res == "newer":
                direction = "downgrade"
            elif cmp_res in ("up_to_date", "same_major_minor"):
                direction = "same"
        return {
            "file": self.file,
            "version": self.version.format_short(),
            "direction": direction,
            "from_catalogue": self.from_catalogue,
            "downloaded": self.downloaded,
            "corrupt": self.corrupt,
        }


def base_url_ok(url: str) -> bool:
    if not url.startswith("https://") or not url.endswith("/"):
        return False
    rest = url[len("https://") :]
    if any(ch in rest for ch in ("?", "#", "\\", " ")):
        return False
    host = rest.split("/", 1)[0]
    if not host or host.startswith(".") or ".." in host:
        return False
    if not all(c.isascii() and (c.islower() or c.isdigit() or c in ".-") for c in host):
        return False
    return any(host.endswith(suf) for suf in ALLOWED_BASE_SUFFIXES)


def final_host_ok(url: str) -> bool:
    if not url.startswith("https://"):
        return False
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port:
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    return any(host == d or host.endswith(f".{d}") for d in ALLOWED_FINAL_HOSTS)


def parse_firmware_filename(name: str) -> Optional[CatalogueNameInfo]:
    """Parse Microsoft firmware names like `MERL_045E_0B12_v_5_23_6_0_h_<b64url>.bin`."""
    if len(name) >= 200 or not name.endswith(".bin") or ".." in name:
        return None
    if not all(c.isascii() and (c.isalnum() or c in "_-.=") for c in name):
        return None
    stem = name[: -len(".bin")]
    if "_h_" not in stem:
        return None
    left, _hash = stem.rsplit("_h_", 1)
    if not _hash or "_v_" not in left:
        return None
    head, ver = left.split("_v_", 1)
    head_parts = head.split("_")
    if len(head_parts) != 3:
        return None
    code, vid_hex, pid_part = head_parts
    if not code or len(pid_part) < 4:
        return None
    try:
        vid = int(vid_hex, 16)
        pid = int(pid_part[:4], 16)
    except ValueError:
        return None
    ver_parts = ver.split("_")
    if len(ver_parts) != 4:
        return None
    try:
        major, minor, build, _rev = (int(p) for p in ver_parts)
    except ValueError:
        return None
    if major < 0 or minor < 0 or build < 0:
        return None
    return CatalogueNameInfo(
        code=code, vid=vid, pid=pid, major=major, minor=minor, build=build
    )


def parse_catalogue_json(text: str) -> dict[str, Any]:
    cleaned = text.lstrip("\ufeff")
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("Catalogue payload is not a JSON object")
    base = data.get("p")
    if not isinstance(base, str) or not base_url_ok(base):
        raise ValueError("Catalogue points to an untrusted download base URL")
    devices = data.get("d")
    if not isinstance(devices, list) or not devices:
        raise ValueError("Microsoft firmware catalogue came back empty")
    return data


def extract_catalogue_files(catalogue: dict[str, Any]) -> list[tuple[str, CatalogueNameInfo]]:
    seen: set[str] = set()
    out: list[tuple[str, CatalogueNameInfo]] = []
    for entry in catalogue.get("d", []):
        if not isinstance(entry, dict):
            continue
        for file_obj in entry.get("f", []):
            if not isinstance(file_obj, dict):
                continue
            fname = file_obj.get("p")
            if not isinstance(fname, str) or fname in seen:
                continue
            info = parse_firmware_filename(fname)
            if info is None:
                continue
            seen.add(fname)
            out.append((fname, info))
    return out


class CatalogueStore:
    """Reads/writes XPadZap-compatible `catalogue-cache.json` under `data_dir`."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.cache_path = data_dir / "catalogue-cache.json"

    def load_cached(self) -> Optional[tuple[int, dict[str, Any]]]:
        if not self.cache_path.is_file():
            return None
        try:
            raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
            fetched = int(raw["fetched"])
            cat = raw["catalogue"]
            if not isinstance(cat, dict) or not base_url_ok(str(cat.get("p", ""))):
                return None
            return fetched, cat
        except Exception:
            return None

    def save_cache(self, catalogue: dict[str, Any]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = {"fetched": int(time.time()), "catalogue": catalogue}
        tmp = self.cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, self.cache_path)

    def fetch_live(self, timeout: float = 12.0) -> dict[str, Any]:
        req = urllib.request.Request(
            ENTRY_URL,
            headers={
                "Accept": "application/json",
                "Cache-Control": "no-cache",
                "User-Agent": "XboxFirmwareManager-Decky/0.1",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            final_url = resp.geturl()
            if not final_host_ok(final_url):
                raise ValueError(
                    f"Redirected to untrusted host while fetching catalogue: {final_url}"
                )
            raw = resp.read(MAX_CATALOGUE_BYTES + 1)
            if len(raw) > MAX_CATALOGUE_BYTES:
                raise ValueError("Microsoft firmware catalogue exceeded size limit")
            text = raw.decode("utf-8", errors="strict")
        cat = parse_catalogue_json(text)
        self.save_cache(cat)
        return cat

    def info(self) -> dict[str, Any]:
        cached = self.load_cached()
        if cached is None:
            return {"source": "built-in", "version": None, "age_seconds": None, "files": 0}
        fetched, cat = cached
        return {
            "source": "microsoft",
            "version": str(cat.get("v", "")),
            "age_seconds": max(0, int(time.time()) - fetched),
            "files": len(extract_catalogue_files(cat)),
            "base_url": str(cat.get("p", DEFAULT_FW_BASE)),
        }

    def offers_for_model(self, model: ControllerModel) -> list[FirmwareOffer]:
        if model.safety_level == "unsupported":
            return []
        cached = self.load_cached()
        cat = cached[1] if cached else None
        listed = extract_catalogue_files(cat) if cat else []
        listed_names = {name for name, _ in listed}

        offers: list[FirmwareOffer] = [
            FirmwareOffer(
                file=fw.file,
                major=fw.major,
                minor=fw.minor,
                build=fw.build,
                from_catalogue=(fw.file in listed_names),
            )
            for fw in model.builtin_fws
        ]
        existing = {o.file for o in offers}
        for name, info in listed:
            if (
                info.vid == MICROSOFT_USB_VID
                and info.pid == model.usb_pid
                and name not in existing
            ):
                offers.append(
                    FirmwareOffer(
                        file=name,
                        major=info.major,
                        minor=info.minor,
                        build=info.build,
                        from_catalogue=True,
                    )
                )
                existing.add(name)
        offers.sort(key=lambda o: (o.major, o.minor, o.build), reverse=True)
        return offers

    def latest_for_usb_pid(self, usb_pid: int) -> Optional[FirmwareOffer]:
        model = model_for_usb_pid(usb_pid)
        if model is None:
            return None
        offers = self.offers_for_model(model)
        return offers[0] if offers else None
