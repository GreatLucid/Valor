# app_update_engine.py
"""
VALOR APP UPDATE ENGINE

Phase 2 updater support for the desktop app:
- Reads the release object returned by Wix bootstrap.
- Compares remote app version against the installed APP_VERSION.
- Downloads the installer package into Valor's AppData cache.
- Verifies SHA-256 before any install button is shown.
- Supports direct .exe installers and Wix-friendly .zip packages containing the installer.
- Launches the verified installer directly, with a delayed command-file fallback.

This module is intentionally isolated from telemetry, coaching, baselines,
overlays, Film Room, PTT, and race/session logic.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
import zipfile
from typing import Any, Dict, Optional, Tuple


class AppUpdateEngine:
    PATCH_BUILD = "U5_STARTFILE_LAUNCH_2026_05_13"

    def __init__(self, config):
        self.config = config

    # ------------------------------------------------------------------
    # Paths / versions
    # ------------------------------------------------------------------
    def local_version(self) -> str:
        return str(getattr(self.config, "APP_VERSION", "0.1.0-alpha") or "0.1.0-alpha").strip()

    def cache_dir(self) -> str:
        folder = str(getattr(self.config, "APP_UPDATE_CACHE_FOLDER", "app_updates") or "app_updates").strip()
        try:
            path = self.config.cache_path(folder)
        except Exception:
            path = os.path.join(os.getcwd(), folder)
        os.makedirs(path, exist_ok=True)
        return path

    def manifest_path(self) -> str:
        return os.path.join(self.cache_dir(), "valor_app_update_manifest.json")

    def version_key(self, value: Any) -> Tuple[int, ...]:
        try:
            parts = re.findall(r"\d+", str(value or ""))
            return tuple(int(p) for p in parts) if parts else tuple()
        except Exception:
            return tuple()

    def is_remote_newer(self, remote_version: Any, local_version: Optional[str] = None) -> bool:
        remote = str(remote_version or "").strip()
        local = str(local_version if local_version is not None else self.local_version()).strip()
        if not remote:
            return False
        if not local:
            return True
        if remote == local:
            return False
        remote_key = self.version_key(remote)
        local_key = self.version_key(local)
        if remote_key and local_key and remote_key != local_key:
            # Normalize tuple length so 1.0 compares equal to 1.0.0, but 1.0.1 is newer.
            max_len = max(len(remote_key), len(local_key))
            r = remote_key + (0,) * (max_len - len(remote_key))
            l = local_key + (0,) * (max_len - len(local_key))
            return r > l
        return remote != local

    def safe_version_name(self, value: Any) -> str:
        text = str(value or "update").strip() or "update"
        return re.sub(r"[^A-Za-z0-9_.-]+", "_", text)

    def installer_path_for_version(self, version: Any) -> str:
        basename = str(getattr(self.config, "APP_UPDATE_INSTALLER_BASENAME", "Valor_Setup") or "Valor_Setup").strip()
        safe_version = self.safe_version_name(version)
        return os.path.join(self.cache_dir(), f"{basename}_{safe_version}.exe")

    def _url_path_lower(self, url: str) -> str:
        try:
            parsed = urllib.parse.urlparse(str(url or ""))
            return str(parsed.path or "").lower()
        except Exception:
            return str(url or "").lower()

    def _download_extension_for_url(self, url: str) -> str:
        path = self._url_path_lower(url)
        if path.endswith(".zip"):
            return ".zip"
        # Wix/file CDN URLs may not expose the extension. We still allow signature detection after download.
        return ".bin"

    def package_path_for_version(self, version: Any, url: str = "") -> str:
        basename = str(getattr(self.config, "APP_UPDATE_INSTALLER_BASENAME", "Valor_Setup") or "Valor_Setup").strip()
        safe_version = self.safe_version_name(version)
        ext = self._download_extension_for_url(url)
        return os.path.join(self.cache_dir(), f"{basename}_{safe_version}{ext}")

    # ------------------------------------------------------------------
    # Release parsing
    # ------------------------------------------------------------------
    def _to_bool(self, value: Any, default: bool = False) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value != 0
        text = str(value or "").strip().lower()
        if text in {"true", "1", "yes", "y", "on"}:
            return True
        if text in {"false", "0", "no", "n", "off", ""}:
            return False
        return default

    def normalize_release(self, release: Any) -> Dict[str, Any]:
        src = dict(release or {}) if isinstance(release, dict) else {}
        version = str(src.get("version") or src.get("latestVersion") or "").strip()
        installer_url = str(src.get("installerUrl") or src.get("downloadUrl") or "").strip()
        try:
            size_bytes = int(float(src.get("sizeBytes") or 0))
        except Exception:
            size_bytes = 0
        return {
            "active": self._to_bool(src.get("active", bool(version)), bool(version)),
            "channel": str(src.get("channel") or getattr(self.config, "APP_CHANNEL", "alpha") or "alpha"),
            "version": version,
            "latestVersion": version,
            "required": self._to_bool(src.get("required", False), False),
            "minSupportedVersion": str(src.get("minSupportedVersion") or "").strip(),
            "installerUrl": installer_url,
            "downloadUrl": installer_url,
            "sha256": str(src.get("sha256") or "").strip().lower(),
            "sizeBytes": size_bytes,
            "notes": str(src.get("notes") or "").strip(),
        }

    def build_status(self, release: Any) -> Dict[str, Any]:
        rel = self.normalize_release(release)
        local = self.local_version()
        remote = rel.get("version") or ""
        available = bool(rel.get("active") and remote and self.is_remote_newer(remote, local))
        status = {
            "state": "hidden",
            "available": available,
            "downloaded": False,
            "ready": False,
            "required": bool(rel.get("required", False)),
            "local_version": local,
            "remote_version": remote,
            "version": remote,
            "notes": rel.get("notes", ""),
            "installer_url": rel.get("installerUrl", ""),
            "download_url": rel.get("downloadUrl", ""),
            "sha256": rel.get("sha256", ""),
            "size_bytes": int(rel.get("sizeBytes") or 0),
            "error": "",
            "installer_path": "",
            "release": rel,
            "patch_build": self.PATCH_BUILD,
        }
        if available:
            status["state"] = "available"
            cached = self.get_verified_cached_update(rel)
            if cached:
                status.update({"state": "ready", "downloaded": True, "ready": True, "installer_path": cached})
        return status

    # ------------------------------------------------------------------
    # Manifest / verification
    # ------------------------------------------------------------------
    def read_manifest(self) -> Dict[str, Any]:
        try:
            path = self.manifest_path()
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                return raw if isinstance(raw, dict) else {}
        except Exception:
            pass
        return {}

    def write_manifest(self, payload: Dict[str, Any]) -> bool:
        try:
            data = dict(payload or {})
            data.setdefault("writtenAt", time.strftime("%Y-%m-%dT%H:%M:%S"))
            with open(self.manifest_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            return True
        except Exception:
            return False

    def file_sha256(self, file_path: str) -> str:
        h = hashlib.sha256()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest().lower()

    def verify_sha256(self, file_path: str, expected_sha: str) -> Tuple[bool, str]:
        expected = str(expected_sha or "").strip().lower()
        require_sha = bool(getattr(self.config, "APP_UPDATE_REQUIRE_SHA256", True))
        if require_sha and not expected:
            return False, "release missing SHA-256"
        if not os.path.exists(file_path):
            return False, "update package file missing"
        if not expected:
            return True, "sha not required"
        actual = self.file_sha256(file_path)
        if actual != expected:
            return False, f"SHA256 mismatch. expected={expected} actual={actual}"
        return True, actual

    def _manifest_installer_still_verified(self, manifest: Dict[str, Any], expected_version: str, expected_package_sha: str) -> Optional[str]:
        try:
            if not isinstance(manifest, dict) or not manifest.get("verified"):
                return None
            if str(manifest.get("version") or "") != str(expected_version or ""):
                return None
            installer_path = str(manifest.get("installerPath") or "").strip()
            if not installer_path or not os.path.exists(installer_path):
                return None

            package_path = str(manifest.get("packagePath") or "").strip()
            if package_path and os.path.exists(package_path) and expected_package_sha:
                ok, _msg = self.verify_sha256(package_path, expected_package_sha)
                if not ok:
                    return None

            installer_sha = str(manifest.get("installerSha256") or "").strip().lower()
            if installer_sha:
                actual_installer_sha = self.file_sha256(installer_path)
                if actual_installer_sha != installer_sha:
                    return None

            return installer_path
        except Exception:
            return None

    def get_verified_cached_update(self, release: Any) -> Optional[str]:
        rel = self.normalize_release(release)
        version = rel.get("version") or ""
        expected_sha = rel.get("sha256") or ""
        if not version:
            return None

        manifest = self.read_manifest()
        cached = self._manifest_installer_still_verified(manifest, version, expected_sha)
        if cached:
            return cached

        url = rel.get("installerUrl") or rel.get("downloadUrl") or ""
        if self._download_extension_for_url(url) not in {".zip", ".bin"}:
            exe_path = self.installer_path_for_version(version)
            try:
                if os.path.exists(exe_path):
                    ok, _msg = self.verify_sha256(exe_path, expected_sha)
                    if ok:
                        return exe_path
            except Exception:
                pass
        return None

    # ------------------------------------------------------------------
    # ZIP package handling
    # ------------------------------------------------------------------
    def _pick_installer_member(self, zf: zipfile.ZipFile) -> str:
        members = [m for m in zf.infolist() if not m.is_dir()]
        exe_members = [m.filename for m in members if str(m.filename or "").lower().endswith(".exe")]
        if not exe_members:
            raise RuntimeError("update ZIP does not contain an installer EXE")

        preferred = []
        for name in exe_members:
            base = os.path.basename(str(name or ""))
            if re.search(r"valor.*setup|setup.*valor", base, re.IGNORECASE):
                preferred.append(name)
        return preferred[0] if preferred else exe_members[0]

    def _extract_installer_from_zip(self, zip_path: str, version: str) -> str:
        if not zipfile.is_zipfile(zip_path):
            raise RuntimeError("downloaded update package is not a valid ZIP")

        max_bytes = int(getattr(self.config, "APP_UPDATE_MAX_BYTES", 350 * 1024 * 1024) or 350 * 1024 * 1024)
        installer_path = self.installer_path_for_version(version)
        tmp_installer_path = installer_path + ".partial"

        try:
            if os.path.exists(tmp_installer_path):
                os.remove(tmp_installer_path)
        except Exception:
            pass

        with zipfile.ZipFile(zip_path, "r") as zf:
            member_name = self._pick_installer_member(zf)
            info = zf.getinfo(member_name)
            if int(info.file_size or 0) <= 0:
                raise RuntimeError("installer inside update ZIP is empty")
            if int(info.file_size or 0) > max_bytes:
                raise RuntimeError("installer inside update ZIP exceeds configured size limit")

            total = 0
            with zf.open(info, "r") as src, open(tmp_installer_path, "wb") as dst:
                while True:
                    chunk = src.read(1024 * 256)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise RuntimeError("installer extraction exceeded configured size limit")
                    dst.write(chunk)

        if total <= 0:
            raise RuntimeError("installer extraction produced empty file")

        try:
            if os.path.exists(installer_path):
                os.remove(installer_path)
        except Exception:
            pass
        os.replace(tmp_installer_path, installer_path)
        return installer_path

    # ------------------------------------------------------------------
    # Download / launch
    # ------------------------------------------------------------------
    def download_installer(self, release: Any) -> Dict[str, Any]:
        rel = self.normalize_release(release)
        version = rel.get("version") or ""
        url = rel.get("installerUrl") or rel.get("downloadUrl") or ""
        expected_sha = rel.get("sha256") or ""
        if not version:
            raise RuntimeError("release missing version")
        if not url:
            raise RuntimeError("release missing installer URL")
        if bool(getattr(self.config, "APP_UPDATE_REQUIRE_SHA256", True)) and not expected_sha:
            raise RuntimeError("release missing SHA-256")

        max_bytes = int(getattr(self.config, "APP_UPDATE_MAX_BYTES", 350 * 1024 * 1024) or 350 * 1024 * 1024)
        declared_size = int(rel.get("sizeBytes") or 0)
        if declared_size > max_bytes:
            raise RuntimeError("update package exceeds configured size limit")

        cached = self.get_verified_cached_update(rel)
        if cached:
            return {
                "ok": True,
                "version": version,
                "installerPath": cached,
                "sha256": expected_sha,
                "cached": True,
                "message": "installer already downloaded and verified",
            }

        package_path = self.package_path_for_version(version, url)
        tmp_path = package_path + ".partial"
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass

        timeout = float(getattr(self.config, "APP_UPDATE_TIMEOUT_SEC", 60.0) or 60.0)
        app_version = self.local_version()
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": f"ValorDesktop/{app_version}",
                "Accept": "application/zip,application/octet-stream,*/*",
            },
            method="GET",
        )
        total = 0
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            with open(tmp_path, "wb") as f:
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise RuntimeError("update package download exceeded size limit")
                    f.write(chunk)
        if total <= 0:
            raise RuntimeError("update package download produced empty file")

        try:
            if os.path.exists(package_path):
                os.remove(package_path)
        except Exception:
            pass
        os.replace(tmp_path, package_path)

        ok, actual_package_sha = self.verify_sha256(package_path, expected_sha)
        if not ok:
            try:
                os.remove(package_path)
            except Exception:
                pass
            raise RuntimeError(actual_package_sha)

        if package_path.lower().endswith(".zip") or zipfile.is_zipfile(package_path):
            installer_path = self._extract_installer_from_zip(package_path, version)
        else:
            installer_path = self.installer_path_for_version(version)
            try:
                if os.path.abspath(package_path) != os.path.abspath(installer_path):
                    if os.path.exists(installer_path):
                        os.remove(installer_path)
                    os.replace(package_path, installer_path)
                    package_path = installer_path
            except Exception:
                installer_path = package_path

        installer_sha = self.file_sha256(installer_path)
        installer_size = os.path.getsize(installer_path) if os.path.exists(installer_path) else 0
        if installer_size <= 0:
            raise RuntimeError("verified update installer is empty")

        manifest = {
            "version": version,
            "installerPath": installer_path,
            "packagePath": package_path,
            "installerUrl": url,
            "sha256": expected_sha,
            "packageSha256": actual_package_sha,
            "installerSha256": installer_sha,
            "sizeBytes": int(total),
            "installerSizeBytes": int(installer_size),
            "notes": rel.get("notes") or "",
            "downloadedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "verified": True,
            "patchBuild": self.PATCH_BUILD,
        }
        self.write_manifest(manifest)
        return {
            "ok": True,
            "version": version,
            "installerPath": installer_path,
            "sha256": expected_sha,
            "cached": False,
            "message": "installer downloaded and verified",
        }

    def launch_installer_after_delay(self, installer_path: str, delay_sec: int = 2) -> Tuple[bool, str]:
        """Launch the verified installer through the Windows shell.

        Inno Setup sometimes launches an elevated child process through a small
        unelevated parent. If Valor closes immediately after directly spawning
        that parent, the elevated wizard may never surface on some machines.

        The most reliable handoff is to ask Explorer/the Windows shell to open
        the installer, matching a manual double-click. Valor can then close a
        few seconds later without owning the setup process tree.
        """
        installer = os.path.abspath(str(installer_path or "").strip())
        if not installer or not os.path.exists(installer):
            return False, "verified installer is missing"
        if not installer.lower().endswith(".exe"):
            return False, "verified installer is not an EXE"

        cwd = os.path.dirname(installer) or self.cache_dir()

        def _write_launch_diag(method: str, ok: bool, message: str):
            try:
                diag_path = os.path.join(self.cache_dir(), "valor_update_launch_diag.json")
                with open(diag_path, "w", encoding="utf-8") as f:
                    json.dump({
                        "method": method,
                        "ok": bool(ok),
                        "message": str(message),
                        "installer": installer,
                        "cwd": cwd,
                        "writtenAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    }, f, indent=2)
            except Exception:
                pass

        # 1) Best match for a manual double-click: hand the EXE to Explorer.
        # This makes Explorer/the shell own the Inno elevation sequence instead
        # of the running Valor Python/Tk process.
        if os.name == "nt":
            try:
                proc = subprocess.Popen(
                    ["explorer.exe", installer],
                    cwd=cwd,
                    close_fds=True,
                    creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                )
                _write_launch_diag("explorer.exe", True, f"pid={getattr(proc, 'pid', None)}")
                return True, f"explorer handoff pid={getattr(proc, 'pid', None)}"
            except Exception as e:
                _write_launch_diag("explorer.exe", False, f"{type(e).__name__}: {e}")

        # 2) ShellExecute fallback.
        try:
            if os.name == "nt":
                import ctypes
                rc = ctypes.windll.shell32.ShellExecuteW(None, "open", installer, None, cwd, 1)
                rc_int = int(rc)
                if rc_int > 32:
                    _write_launch_diag("ShellExecuteW", True, f"return={rc_int}")
                    return True, f"ShellExecuteW return={rc_int}"
                _write_launch_diag("ShellExecuteW", False, f"return={rc_int}")
        except Exception as e:
            _write_launch_diag("ShellExecuteW", False, f"{type(e).__name__}: {e}")

        # 3) os.startfile fallback.
        try:
            os.startfile(installer)  # type: ignore[attr-defined]
            _write_launch_diag("os.startfile", True, "accepted")
            return True, "os.startfile accepted"
        except Exception as e:
            _write_launch_diag("os.startfile", False, f"{type(e).__name__}: {e}")

        # 4) Visible command shell fallback using Explorer handoff.
        try:
            script_path = os.path.join(self.cache_dir(), "launch_valor_update.cmd")
            with open(script_path, "w", encoding="utf-8") as f:
                f.write("@echo off\n")
                f.write("echo Launching Valor update installer through Windows Explorer...\n")
                f.write(f'cd /d "{cwd}"\n')
                f.write(f'explorer.exe "{installer}"\n')
                f.write("exit /b 0\n")
            subprocess.Popen(["cmd", "/c", script_path], cwd=cwd, close_fds=True)
            _write_launch_diag("visible_cmd_explorer", True, script_path)
            return True, "visible cmd explorer handoff started"
        except Exception as e:
            _write_launch_diag("visible_cmd_explorer", False, f"{type(e).__name__}: {e}")
            return False, f"could not launch installer: {type(e).__name__} {e}"
