"""Update check for the packaged app: GitHub Releases of the repo written into update.json at build time.

  GET  /api/app-update            {enabled, current, available, latest, notes, page, state, progress, msg}
                                  (asks GitHub at most once an hour; ?force=1 asks now)
  POST /api/app-update-install    download CodeMap-Setup-<latest>.exe, check its size (and sha256 when GitHub gives
                                  it), run it silently, quit the app; the installer puts the new version in place of
                                  the old one and opens it again

Only the public "latest release" API and the release's own download link are used; no login, no data sent besides
a plain User-Agent.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

API = "https://api.github.com/repos/{repo}/releases/latest"
UA = "CodeMap-app"
ASSET_RE = re.compile(r"^CodeMap-Setup-(\d+)\.(\d+)\.(\d+)\.exe$")
CHECK_EVERY = 3600


def _ver(s: str | None) -> tuple[int, ...] | None:
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)$", (s or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def _trusted(url: str) -> bool:
    u = urlparse(url)
    return u.scheme == "https" and (u.hostname == "github.com" or (u.hostname or "").endswith(".githubusercontent.com"))


def read_repo() -> str | None:
    """owner/name from update.json next to the app's files (written by build.ps1 -UpdateRepo)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    try:
        repo = json.loads((base / "update.json").read_text(encoding="utf-8")).get("repo")
    except (OSError, ValueError, AttributeError):
        return None
    return repo if isinstance(repo, str) and re.match(r"^[\w.-]+/[\w.-]+$", repo) else None


class Updater:
    def __init__(self, repo: str | None, current: str | None, quit_app):
        self.repo, self.current, self.quit_app = repo, current, quit_app
        self.lock = threading.Lock()
        self.checked_at, self.release, self.check_error = 0.0, None, ""
        self.state, self.progress, self.msg = "idle", 0, ""   # idle | downloading | starting | error
        # installers downloaded by earlier updates (the one that installed this version has finished by now)
        shutil.rmtree(self.folder(), ignore_errors=True)

    @staticmethod
    def folder() -> Path:
        return Path(tempfile.gettempdir()) / "CodeMap-update"

    @property
    def enabled(self) -> bool:
        return bool(self.repo and _ver(self.current))

    # ---- check ---------------------------------------------------------------------------------------------------
    def _fetch(self) -> dict | None:
        req = urllib.request.Request(API.format(repo=self.repo),
                                     headers={"Accept": "application/vnd.github+json", "User-Agent": UA})
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.loads(r.read())
        latest = _ver(data.get("tag_name"))
        asset = next((a for a in data.get("assets", []) if ASSET_RE.match(a.get("name", ""))), None)
        if latest is None or asset is None or not _trusted(asset.get("browser_download_url", "")):
            return None
        digest = asset.get("digest") or ""
        return {"latest": ".".join(map(str, latest)), "notes": (data.get("body") or "")[:6000],
                "page": data.get("html_url") or f"https://github.com/{self.repo}/releases",
                "url": asset["browser_download_url"], "size": int(asset.get("size") or 0),
                "sha256": digest[7:].lower() if digest.startswith("sha256:") else None}

    def info(self, force: bool = False) -> dict:
        out = {"enabled": self.enabled, "current": self.current, "state": self.state, "progress": self.progress,
               "msg": self.msg, "available": False}
        if not self.enabled:
            return out
        with self.lock:
            if force or time.time() - self.checked_at > CHECK_EVERY:
                try:
                    self.release, self.check_error = self._fetch(), ""
                except Exception as ex:  # noqa: BLE001 — offline, rate limit, no release yet: just no update shown
                    self.check_error = f"{type(ex).__name__}: {ex}"
                self.checked_at = time.time()
            rel = self.release
        if rel and _ver(rel["latest"]) > _ver(self.current):
            out.update(available=True, latest=rel["latest"], notes=rel["notes"], page=rel["page"],
                       mb=round(rel["size"] / 1048576))
        if self.check_error:
            out["checkError"] = self.check_error
        return out

    # ---- install -------------------------------------------------------------------------------------------------
    def install(self) -> tuple[bool, str]:
        info = self.info()
        if not info.get("available"):
            return False, "Không có bản mới."
        with self.lock:
            if self.state in ("downloading", "starting"):
                return False, "Đang cập nhật rồi."
            self.state, self.progress, self.msg = "downloading", 0, ""
        threading.Thread(target=self._run, args=(dict(self.release),), daemon=True).start()
        return True, ""

    def _run(self, rel: dict):
        try:
            folder = self.folder()
            folder.mkdir(parents=True, exist_ok=True)
            final = folder / f"CodeMap-Setup-{rel['latest']}.exe"
            part = final.with_suffix(".part")
            h = hashlib.sha256()
            req = urllib.request.Request(rel["url"], headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30) as r, open(part, "wb") as f:
                if not _trusted(r.geturl()):
                    raise RuntimeError("link tải không phải của GitHub")
                total, done = rel["size"] or int(r.headers.get("Content-Length") or 0), 0
                while True:
                    chunk = r.read(1 << 16)
                    if not chunk:
                        break
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    if total:
                        self.progress = min(99, done * 100 // total)
            if rel["size"] and done != rel["size"]:
                raise RuntimeError(f"tải thiếu ({done:,}/{rel['size']:,} byte)")
            if rel["sha256"] and h.hexdigest() != rel["sha256"]:
                raise RuntimeError("file tải về không khớp mã kiểm tra của GitHub")
            os.replace(part, final)
            self.state, self.progress, self.msg = "starting", 100, "Đang mở bộ cài…"
            # silent install over the old version; the installer closes what is left of this app and opens the new one
            subprocess.Popen([str(final), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
                             close_fds=True)
            time.sleep(1.5)
            self.quit_app()
        except Exception as ex:  # noqa: BLE001
            self.state, self.msg = "error", f"{type(ex).__name__}: {ex}"
