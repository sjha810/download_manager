"""Browser detection and Windows Native Messaging host manifest registration."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import platform
import sys
from dataclasses import dataclass
from pathlib import Path

from config.constants import NATIVE_HOST_NAME

logger = logging.getLogger(__name__)

DEFAULT_FIREFOX_EXTENSION_ID = "fluxdm@fluxdm.local"


@dataclass(slots=True)
class DetectedBrowser:
    """Represents a supported browser found on the system."""

    browser_name: str
    display_name: str
    installed: bool
    executable_path: str | None
    manifest_registered: bool
    manifest_path: str | None


_WINDOWS_BROWSER_PATHS: dict[str, tuple[str, list[str]]] = {
    "chrome": (
        "Google Chrome",
        [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
        ],
    ),
    "edge": (
        "Microsoft Edge",
        [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ],
    ),
    "brave": (
        "Brave Browser",
        [
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe",
        ],
    ),
    "firefox": (
        "Mozilla Firefox",
        [
            r"C:\Program Files\Mozilla Firefox\firefox.exe",
            r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
        ],
    ),
}

_WINDOWS_REG_KEYS: dict[str, str] = {
    "chrome": rf"Software\Google\Chrome\NativeMessagingHosts\{NATIVE_HOST_NAME}",
    "edge": rf"Software\Microsoft\Edge\NativeMessagingHosts\{NATIVE_HOST_NAME}",
    "brave": rf"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\{NATIVE_HOST_NAME}",
    "firefox": rf"Software\Mozilla\NativeMessagingHosts\{NATIVE_HOST_NAME}",
}


def detect_supported_browsers(manifests_dir: Path | None = None) -> list[DetectedBrowser]:
    """Detect installed browsers and whether FluxDM native messaging is registered."""
    results: list[DetectedBrowser] = []
    for key, (label, candidates) in _WINDOWS_BROWSER_PATHS.items():
        found_exe: str | None = None
        for raw in candidates:
            expanded = Path(os.path.expandvars(raw))
            if expanded.exists():
                found_exe = str(expanded)
                break

        reg_path = get_registered_manifest_path(key)
        manifest_file = (
            manifests_dir / f"{NATIVE_HOST_NAME}.{key}.json" if manifests_dir else None
        )
        registered = bool(reg_path and Path(reg_path).exists())
        if not registered and manifest_file and manifest_file.exists():
            reg_path = str(manifest_file)

        results.append(
            DetectedBrowser(
                browser_name=key,
                display_name=label,
                installed=found_exe is not None,
                executable_path=found_exe,
                manifest_registered=bool(reg_path and Path(reg_path).exists()),
                manifest_path=reg_path,
            )
        )
    return results


def get_registered_manifest_path(browser_name: str) -> str | None:
    """Query HKCU Windows registry for registered native messaging manifest path."""
    if platform.system() != "Windows":
        return None
    subkey = _WINDOWS_REG_KEYS.get(browser_name.lower())
    if not subkey:
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, "")
            return str(val)
    except OSError:
        return None


def build_host_launcher(
    manifests_dir: Path,
    *,
    host_script_path: Path | None = None,
    host_exe_path: Path | None = None,
) -> Path:
    """Create or locate the native messaging host executable/wrapper script."""
    manifests_dir.mkdir(parents=True, exist_ok=True)
    if host_exe_path is not None and host_exe_path.exists():
        return host_exe_path

    if getattr(sys, "frozen", False):
        bundled = Path(sys.executable).parent / "fluxdm-native-host.exe"
        if bundled.exists():
            return bundled

    script = host_script_path or (Path(__file__).resolve().parents[1] / "host.py")
    bat_path = manifests_dir / "fluxdm-native-host.bat"
    py_exe = Path(sys.executable)
    desktop_root = script.resolve().parents[1]
    content = (
        "@echo off\r\n"
        f'set "PYTHONPATH={desktop_root}"\r\n'
        f'"{py_exe}" -u "{script}" %*\r\n'
    )
    bat_path.write_text(content, encoding="utf-8")
    return bat_path


def build_manifest_payload(
    browser_name: str,
    *,
    host_command_path: Path,
    chromium_extension_ids: list[str] | None = None,
    firefox_extension_id: str = DEFAULT_FIREFOX_EXTENSION_ID,
) -> dict[str, object]:
    """Generate browser-compliant Native Messaging host manifest JSON."""
    base: dict[str, object] = {
        "name": NATIVE_HOST_NAME,
        "description": "FluxDM Desktop Download Manager Native Messaging Host",
        "path": str(host_command_path),
        "type": "stdio",
    }
    if browser_name.lower() == "firefox":
        base["allowed_extensions"] = [firefox_extension_id]
    else:
        origins = [
            f"chrome-extension://{ext_id.strip()}/"
            for ext_id in (chromium_extension_ids or [])
            if ext_id.strip()
        ]
        if not origins:
            # Placeholder origin that user replaces or sets upon pairing/unpacked load
            origins = ["chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/"]
        base["allowed_origins"] = origins
    return base


def register_native_messaging_host(
    browser_name: str,
    manifests_dir: Path,
    *,
    chromium_extension_ids: list[str] | None = None,
    firefox_extension_id: str = DEFAULT_FIREFOX_EXTENSION_ID,
    host_script_path: Path | None = None,
    host_exe_path: Path | None = None,
    write_registry: bool = True,
) -> Path:
    """Write native host manifest and register it in HKCU for the given browser."""
    key = browser_name.lower()
    if key not in _WINDOWS_REG_KEYS:
        raise ValueError(f"Unsupported browser '{browser_name}'.")

    manifests_dir.mkdir(parents=True, exist_ok=True)
    host_cmd = build_host_launcher(
        manifests_dir,
        host_script_path=host_script_path,
        host_exe_path=host_exe_path,
    )
    payload = build_manifest_payload(
        key,
        host_command_path=host_cmd,
        chromium_extension_ids=chromium_extension_ids,
        firefox_extension_id=firefox_extension_id,
    )
    manifest_file = manifests_dir / f"{NATIVE_HOST_NAME}.{key}.json"
    manifest_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if write_registry and platform.system() == "Windows":
        import winreg

        reg_path = _WINDOWS_REG_KEYS[key]
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE
        ) as reg_key:
            winreg.SetValueEx(reg_key, "", 0, winreg.REG_SZ, str(manifest_file))
        logger.info("Registered Native Messaging manifest for %s at HKCU\\%s", key, reg_path)

    return manifest_file


def unregister_native_messaging_host(
    browser_name: str,
    manifests_dir: Path,
    *,
    write_registry: bool = True,
) -> None:
    """Remove Native Messaging host registration and manifest for a browser."""
    key = browser_name.lower()
    manifest_file = manifests_dir / f"{NATIVE_HOST_NAME}.{key}.json"
    manifest_file.unlink(missing_ok=True)

    if write_registry and platform.system() == "Windows" and key in _WINDOWS_REG_KEYS:
        import winreg

        with contextlib.suppress(FileNotFoundError):
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, _WINDOWS_REG_KEYS[key])


def auto_register_installed_browsers(
    manifests_dir: Path,
    *,
    write_registry: bool = True,
) -> list[str]:
    """Refresh installed browsers' Native Messaging manifests while keeping origins."""
    updated: list[str] = []
    expected_cmd = str(build_host_launcher(manifests_dir))

    for browser in detect_supported_browsers(manifests_dir):
        if not browser.installed:
            continue

        manifest_file = manifests_dir / f"{NATIVE_HOST_NAME}.{browser.browser_name}.json"
        existing_ids: list[str] = []
        existing_ff_id = DEFAULT_FIREFOX_EXTENSION_ID
        needs_update = not browser.manifest_registered or not manifest_file.exists()

        if manifest_file.exists():
            try:
                raw = json.loads(manifest_file.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    curr_path = str(raw.get("path") or "")
                    if not curr_path or not Path(curr_path).exists() or curr_path != expected_cmd:
                        needs_update = True
                    origins = raw.get("allowed_origins")
                    if isinstance(origins, list):
                        for origin in origins:
                            s = str(origin).strip()
                            if s.startswith("chrome-extension://"):
                                ext_id = s.removeprefix("chrome-extension://").rstrip("/")
                                if ext_id and ext_id != "a" * 32:
                                    existing_ids.append(ext_id)
                    ff_exts = raw.get("allowed_extensions")
                    if isinstance(ff_exts, list) and ff_exts:
                        existing_ff_id = str(ff_exts[0]).strip() or DEFAULT_FIREFOX_EXTENSION_ID
            except Exception:
                needs_update = True

        if needs_update:
            register_native_messaging_host(
                browser.browser_name,
                manifests_dir,
                chromium_extension_ids=existing_ids or None,
                firefox_extension_id=existing_ff_id,
                write_registry=write_registry,
            )
            updated.append(browser.browser_name)

    return updated
