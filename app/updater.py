"""Update check for the packaged app: GitHub Releases of the repo written into update.json at build time.

  GET  /api/app-update            {enabled, current, available, latest, notes, published, page, kind, mb, state,
                                   progress, msg, checkError?}
                                  ?force=1 asks GitHub now (else at most once an hour); ?peek=1 never asks
  POST /api/app-update-install    {force?}: download CodeMap-Setup-<latest>.exe, check size + SHA-256 (GitHub's digest,
                                  else the release's .sha256 file), run it silently, quit the app; the installer puts
                                  the new version in place of the old one and opens it again. While a map builds or
                                  an AI answers, it refuses (409, busy) unless force is set.
                                  macOS: the same with CodeMap-<latest>-mac-<arm64|x64>.dmg and mac_update.py.

Only the public "latest release" API and the release's own files are used; no login, nothing sent besides a plain
User-Agent. The file names must stay as in ASSETS: installed versions find the new one by that name.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

API = "https://api.github.com/repos/{repo}/releases/latest"
ASSETS = {"win": "CodeMap-Setup-{v}.exe", "mac-arm64": "CodeMap-{v}-mac-arm64.dmg", "mac-x64": "CodeMap-{v}-mac-x64.dmg"}
KIND = "win" if sys.platform != "darwin" else "mac-arm64" if platform.machine() == "arm64" else "mac-x64"
MAC_CA = "/etc/ssl/cert.pem"   # the packaged Python looks for certificates where Python was on the build machine
CHECK_EVERY = 3600          # seconds between automatic checks (60 unauthenticated API calls per hour per IP)
FORCE_GAP = 10              # a forced check (button) again within this many seconds reuses the last answer
MAX_BYTES = 1024 ** 3


def _ver(s: str | None) -> tuple[int, ...] | None:
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)$", (s or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def _trusted(url: str) -> bool:
    """Where a release file may be served from after GitHub's redirect."""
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


def summarize(data: dict, repo: str) -> dict:
    """The latest-release JSON → what the app needs. Raises ValueError when it is not a usable release.
    url = None (kind "page") when the release has no proper installer: the page then offers the GitHub page."""
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease") or not _ver(data.get("tag_name")):
        raise ValueError("GitHub không trả về bản phát hành hợp lệ.")
    latest = ".".join(map(str, _ver(data["tag_name"])))
    prefix = f"https://github.com/{repo}/releases/download/"
    assets = [a for a in data.get("assets") or [] if isinstance(a, dict)]
    by_name = {a.get("name"): a for a in assets if str(a.get("browser_download_url") or "").startswith(prefix)}
    asset = by_name.get(ASSETS[KIND].format(v=latest))
    size = int((asset or {}).get("size") or 0)
    if asset is not None and not 0 < size <= MAX_BYTES:
        asset = None
    page = str(data.get("html_url") or "")
    out = {"latest": latest, "notes": str(data.get("body") or "")[:6000], "published": data.get("published_at"),
           "page": page if page.startswith(f"https://github.com/{repo}/") else f"https://github.com/{repo}/releases",
           "url": None, "size": 0, "sha256": None, "sha256_url": None}
    if asset is not None:
        digest = re.match(r"^sha256:([0-9a-fA-F]{64})$", str(asset.get("digest") or ""))
        side = by_name.get(f"{asset['name']}.sha256")
        out.update(url=asset["browser_download_url"], size=size, sha256=digest.group(1).lower() if digest else None,
                   sha256_url=side["browser_download_url"] if side and not digest else None)
    return out


def _open(req, timeout=None):
    ctx = ssl.create_default_context(cafile=MAC_CA) if sys.platform == "darwin" and os.path.isfile(MAC_CA) else None
    return urllib.request.urlopen(req, timeout=timeout, context=ctx)


def friendly(ex: Exception) -> str:
    """Error of a check, in words for the page."""
    if isinstance(ex, urllib.error.HTTPError):
        if ex.code == 404:
            return "Chưa có bản phát hành nào trên GitHub."
        if ex.code in (403, 429):
            return "GitHub tạm giới hạn số lần kiểm tra. Thử lại sau ít phút."
        return f"Không kiểm tra được cập nhật (GitHub trả về {ex.code})."
    if isinstance(ex, (urllib.error.URLError, TimeoutError, ConnectionError)):
        return "Không nối được GitHub (mạng hoặc proxy)."
    if isinstance(ex, ValueError):
        return str(ex) or "GitHub trả về dữ liệu lạ."
    return f"{type(ex).__name__}: {ex}"


class Updater:
    def __init__(self, repo: str | None, current: str | None, quit_app, busy=lambda: "", urlopen=None, run=None,
                 installer=None):
        """busy() → "" or why updating now would cut work short (a map building, an AI answering).
        installer: mac_update.MacInstaller on macOS; None = run the downloaded Windows installer.
        urlopen / run (subprocess.Popen) are swapped in by the tests."""
        self.repo, self.current, self.quit_app, self.busy = repo, current, quit_app, busy
        self.urlopen = urlopen or _open
        self.run = run or (lambda args: subprocess.Popen(args, close_fds=True, start_new_session=os.name != "nt"))
        self.installer = installer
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

    def _get(self, url: str, timeout: float, api: bool = False):
        headers = {"User-Agent": f"CodeMap/{self.current}"}
        if api:
            headers.update({"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
        return self.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout)

    # ---- check ---------------------------------------------------------------------------------------------------
    def info(self, force: bool = False, peek: bool = False) -> dict:
        out = {"enabled": self.enabled, "current": self.current, "state": self.state, "progress": self.progress,
               "msg": self.msg, "available": False}
        if not self.enabled:
            return out
        with self.lock:
            age = time.time() - self.checked_at
            if not peek and (age > CHECK_EVERY or (force and age > FORCE_GAP)):
                try:
                    with self._get(API.format(repo=self.repo), 15, api=True) as r:
                        self.release, self.check_error = summarize(json.loads(r.read()), self.repo), ""
                except Exception as ex:  # noqa: BLE001 — offline, rate limit, no release yet: no update shown
                    self.check_error = friendly(ex)
                self.checked_at = time.time()
            rel, err, at = self.release, self.check_error, self.checked_at
        if at:
            out["checkedAt"] = at
        if rel and _ver(rel["latest"]) > _ver(self.current):
            out.update(available=True, latest=rel["latest"], notes=rel["notes"], published=rel["published"],
                       page=rel["page"], kind="installer" if rel["url"] else "page",
                       mb=max(1, round(rel["size"] / 1048576)) if rel["url"] else 0)
        elif rel:
            out["latest"] = rel["latest"]
        if err:
            out["checkError"] = err
        return out

    # ---- install -------------------------------------------------------------------------------------------------
    def install(self, force: bool = False) -> tuple[int, dict]:
        """→ (HTTP status, body). 409 {busy} = work would be cut short: the page asks, then sends force."""
        info = self.info(peek=True)
        if not info.get("available"):
            return 409, {"error": "Không có bản mới."}
        if info.get("kind") != "installer":
            return 409, {"error": "Bản này không có bộ cài cho máy này. Tải từ trang GitHub."}
        cannot = self.installer.blocked() if self.installer else ""
        if cannot:
            return 409, {"error": cannot}
        why = "" if force else self.busy()
        if why:
            return 409, {"error": why, "busy": why}
        with self.lock:
            if self.state in ("downloading", "starting"):
                return 409, {"error": "Đang cập nhật rồi."}
            self.state, self.progress, self.msg = "downloading", 0, ""
        threading.Thread(target=self._run, args=(dict(self.release),), daemon=True).start()
        return 200, {"ok": True}

    def _expected_sha(self, rel: dict) -> str:
        if rel["sha256"]:
            return rel["sha256"]
        if rel["sha256_url"]:
            with self._get(rel["sha256_url"], 15) as r:
                if not _trusted(r.geturl()):
                    raise RuntimeError("link mã kiểm tra không phải của GitHub")
                m = re.match(r"^([0-9a-fA-F]{64})\b", r.read(4096).decode("ascii", "replace").strip())
            if m:
                return m.group(1).lower()
        raise RuntimeError("bản phát hành không có mã SHA-256 để kiểm tra file. Tải bộ cài từ trang GitHub")

    def _run(self, rel: dict):
        part = None
        try:
            expected = self._expected_sha(rel)
            folder = self.folder()
            folder.mkdir(parents=True, exist_ok=True)
            final = folder / ASSETS[KIND].format(v=rel["latest"])
            part = final.with_suffix(".part")
            h, done = hashlib.sha256(), 0
            with self._get(rel["url"], 30) as r, open(part, "wb") as f:
                if not _trusted(r.geturl()):
                    raise RuntimeError("link tải không phải của GitHub")
                while True:
                    chunk = r.read(1 << 16)
                    if not chunk:
                        break
                    done += len(chunk)
                    if done > rel["size"]:
                        raise RuntimeError("file tải về lớn hơn GitHub báo")
                    f.write(chunk)
                    h.update(chunk)
                    self.progress = min(99, done * 100 // rel["size"])
            if done != rel["size"]:
                raise RuntimeError(f"tải thiếu ({done:,}/{rel['size']:,} byte). Thử lại")
            if h.hexdigest() != expected:
                raise RuntimeError("mã SHA-256 của file tải về không khớp, đã hủy cài đặt")
            os.replace(part, final)
            part = None
            self.state, self.progress = "starting", 100
            self.msg = self.installer.message if self.installer else "Đang mở bộ cài…"
            # silent install over the old version; the installer closes what is left of this app and opens the new
            # one (installer.iss [Run] … Check: WizardSilent). Changing these switches only affects the NEXT update:
            # the running (old) app is the one that starts the installer.
            self.run(self.installer.prepare(final, rel["latest"]) if self.installer else
                     [str(final), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"])
            time.sleep(1.5)
            self.quit_app()
        except Exception as ex:  # noqa: BLE001
            self.state, self.msg = "error", str(ex) if isinstance(ex, RuntimeError) else friendly(ex)
            if part is not None:
                try:
                    part.unlink()
                except OSError:
                    pass
