"""macOS half of the update (updater.py downloads and checks the .dmg): put the new CodeMap.app in place of this one.

An app cannot replace itself while it runs, so prepare() copies the new app next to the old one, checks it, and returns
the command of a small shell script that waits for this app to quit, swaps the two folders and opens the new one. The
old app stays until the new one is in place; when the swap is refused, it is put back and the .dmg opens in Finder.
"""
from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path

SWAP = r"""#!/bin/sh
# $1 pid of the running app   $2 installed CodeMap.app   $3 the new one, next to it   $4 the .dmg   $5 "open" command
pid="$1"; app="$2"; new="$3"; dmg="$4"; opener="$5"
old="$(dirname "$app")/.$(basename "$app").old"
i=0
while kill -0 "$pid" 2>/dev/null && [ "$i" -lt 100 ]; do sleep 0.2; i=$((i+1)); done
kill -9 "$pid" 2>/dev/null
# MCP servers Claude Code / Codex keep running from the old version
ps -axo pid=,command= | while read -r p cmd; do
  case "$cmd" in "$app/Contents/MacOS/"*) kill "$p" 2>/dev/null ;; esac
done
rm -rf "$old"
if mv "$app" "$old"; then
  if mv "$new" "$app"; then
    rm -rf "$old"
    "$opener" "$app"
    exit 0
  fi
  mv "$old" "$app"
fi
rm -rf "$new"
"$opener" "$dmg"
exit 1
"""


def _run(*cmd: str, timeout: int = 180) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as ex:
        raise RuntimeError(f"{Path(cmd[0]).name}: {ex}") from ex
    if r.returncode != 0:
        raise RuntimeError(f"{Path(cmd[0]).name} báo lỗi: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


def _plist(app: Path) -> dict:
    try:
        return plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    except (OSError, ValueError, plistlib.InvalidFileException) as ex:
        raise RuntimeError(f"không đọc được {app.name}") from ex


class MacInstaller:
    message = "Đang thay bản mới…"

    def __init__(self, bundle: Path | None, in_place: bool, opener: str = "/usr/bin/open"):
        self.bundle, self.in_place, self.opener = bundle, in_place, opener

    def blocked(self) -> str:
        """Why this copy of the app cannot be replaced ("" = it can); asked before the download."""
        if self.bundle is None or not self.in_place:
            return "Kéo CodeMap vào thư mục Applications, mở lại từ đó rồi cập nhật."
        if not (os.access(self.bundle.parent, os.W_OK) and os.access(self.bundle, os.W_OK)):
            return f"Tài khoản này không được ghi vào {self.bundle.parent}. Tải bản mới từ trang GitHub."
        return ""

    def prepare(self, dmg: Path, version: str) -> list[str]:
        """Copy the new app out of the .dmg and check it → the command that swaps it in once this app has quit."""
        new = self.bundle.parent / f".{self.bundle.name}.new"
        shutil.rmtree(new, ignore_errors=True)
        mount = Path(tempfile.mkdtemp(prefix="codemap-dmg-"))
        try:
            _run("/usr/bin/hdiutil", "attach", str(dmg), "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", str(mount))
            try:
                _run("/usr/bin/ditto", str(mount / "CodeMap.app"), str(new))
            finally:
                try:
                    _run("/usr/bin/hdiutil", "detach", str(mount), "-force", timeout=60)
                except RuntimeError:
                    pass                    # stays mounted until the next restart, harmless
            info = _plist(new)
            if info.get("CFBundleShortVersionString") != version or \
                    info.get("CFBundleIdentifier") != _plist(self.bundle).get("CFBundleIdentifier"):
                raise RuntimeError("file tải về không phải CodeMap " + version)
            _run("/usr/bin/codesign", "--verify", "--deep", "--strict", str(new))
        except RuntimeError:
            shutil.rmtree(new, ignore_errors=True)
            raise
        finally:
            try:
                mount.rmdir()
            except OSError:
                pass
        script = dmg.with_name("swap.sh")
        script.write_text(SWAP, encoding="utf-8", newline="\n")
        return ["/bin/sh", str(script), str(os.getpid()), str(self.bundle), str(new), str(dmg), self.opener]
