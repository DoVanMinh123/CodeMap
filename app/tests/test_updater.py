"""Tests for app/updater.py with a fake network (no GitHub, no installer run).

    python -m unittest discover -s app/tests -v
"""
from __future__ import annotations

import hashlib
import io
import json
import sys
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import updater  # noqa: E402

updater.KIND = "win"        # the tests below are about the Windows file, also when they run on a Mac
REPO = "owner/CodeMap"
DL = f"https://github.com/{REPO}/releases/download/v1.0.1/"
BLOB = b"installer bytes " * 1000
SHA = hashlib.sha256(BLOB).hexdigest()


def release(tag="v1.0.1", assets=None, **kw):
    if assets is None:
        assets = [{"name": "CodeMap-Setup-1.0.1.exe", "browser_download_url": DL + "CodeMap-Setup-1.0.1.exe",
                   "size": len(BLOB), "digest": f"sha256:{SHA}"}]
    return {"tag_name": tag, "assets": assets, "body": "notes", "published_at": "2026-12-17T03:00:00Z",
            "html_url": f"https://github.com/{REPO}/releases/tag/{tag}", **kw}


class Resp(io.BytesIO):
    def __init__(self, data: bytes, url: str):
        super().__init__(data)
        self.url = url

    def geturl(self):
        return self.url


class FakeNet:
    """urlopen stand-in: url → bytes | Exception; the 'final' url after redirects can be changed per url."""

    def __init__(self, routes: dict, final: dict | None = None):
        self.routes, self.final, self.calls = routes, final or {}, []

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.calls.append(url)
        r = self.routes.get(url)
        if isinstance(r, Exception):
            raise r
        if r is None:
            raise urllib.error.HTTPError(url, 404, "nf", {}, None)
        return Resp(r, self.final.get(url, url.replace("https://github.com/", "https://release-assets.githubusercontent.com/")))


class SyncThread:
    """threading.Thread stand-in: start() runs the target at once."""

    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


def api_url():
    return updater.API.format(repo=REPO)


def make(routes, current="1.0.0", busy=lambda: "", final=None, installer=None):
    net = FakeNet(routes, final)
    started, quits = [], []
    with mock.patch.object(updater.shutil, "rmtree"):
        u = updater.Updater(REPO, current, lambda: quits.append(1), busy=busy, urlopen=net,
                            run=lambda args: started.append(args), installer=installer)
    return u, net, started, quits


class Versions(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(updater._ver("v1.2.3"), (1, 2, 3))
        self.assertEqual(updater._ver("1.2.3"), (1, 2, 3))
        self.assertIsNone(updater._ver("1.2.3-beta"))
        self.assertIsNone(updater._ver("1.2"))
        self.assertGreater(updater._ver("1.0.10"), updater._ver("1.0.9"))


class Summarize(unittest.TestCase):
    def test_good(self):
        s = updater.summarize(release(), REPO)
        self.assertEqual((s["latest"], s["size"], s["sha256"]), ("1.0.1", len(BLOB), SHA))
        self.assertTrue(s["url"].startswith(DL))

    def test_draft_prerelease_bad_tag(self):
        for bad in (release(draft=True), release(prerelease=True), release(tag="nightly"), [], None):
            with self.assertRaises(ValueError):
                updater.summarize(bad, REPO)

    def test_rejected_assets_mean_page_only(self):
        good = release()["assets"][0]
        cases = {
            "other repo": [{**good, "browser_download_url": "https://github.com/evil/x/releases/download/v1.0.1/CodeMap-Setup-1.0.1.exe"}],
            "other host": [{**good, "browser_download_url": "https://evil.com/CodeMap-Setup-1.0.1.exe"}],
            "version differs": [{**good, "name": "CodeMap-Setup-1.0.0.exe"}],
            "path in name": [{**good, "name": "../CodeMap-Setup-1.0.1.exe"}],
            "empty": [{**good, "size": 0}],
            "too big": [{**good, "size": updater.MAX_BYTES + 1}],
            "none": [],
        }
        for why, assets in cases.items():
            with self.subTest(why):
                s = updater.summarize(release(assets=assets), REPO)
                self.assertIsNone(s["url"])
                self.assertTrue(s["page"].startswith(f"https://github.com/{REPO}/"))

    def test_sidecar_when_no_digest(self):
        a = {**release()["assets"][0], "digest": None}
        side = {"name": "CodeMap-Setup-1.0.1.exe.sha256", "browser_download_url": DL + "CodeMap-Setup-1.0.1.exe.sha256", "size": 90}
        s = updater.summarize(release(assets=[a, side]), REPO)
        self.assertIsNone(s["sha256"])
        self.assertEqual(s["sha256_url"], side["browser_download_url"])

    def test_foreign_page_link(self):
        s = updater.summarize(release(html_url="https://evil.com/x"), REPO)
        self.assertEqual(s["page"], f"https://github.com/{REPO}/releases")


class Check(unittest.TestCase):
    def test_available(self):
        u, *_ = make({api_url(): json.dumps(release()).encode()})
        i = u.info()
        self.assertTrue(i["available"])
        self.assertEqual((i["latest"], i["kind"], i["published"]), ("1.0.1", "installer", "2026-12-17T03:00:00Z"))

    def test_same_version_not_available(self):
        u, *_ = make({api_url(): json.dumps(release()).encode()}, current="1.0.1")
        i = u.info()
        self.assertFalse(i["available"])
        self.assertEqual(i["latest"], "1.0.1")

    def test_page_only(self):
        u, *_ = make({api_url(): json.dumps(release(assets=[])).encode()})
        i = u.info()
        self.assertTrue(i["available"])
        self.assertEqual(i["kind"], "page")
        self.assertEqual(u.install()[0], 409)

    def test_errors_in_words(self):
        cases = {
            404: "Chưa có bản phát hành",
            403: "giới hạn",
            429: "giới hạn",
            500: "500",
        }
        for code, words in cases.items():
            with self.subTest(code):
                u, *_ = make({api_url(): urllib.error.HTTPError(api_url(), code, "x", {}, None)})
                self.assertIn(words, u.info()["checkError"])
        u, *_ = make({api_url(): urllib.error.URLError("offline")})
        self.assertIn("Không nối được GitHub", u.info()["checkError"])

    def test_cache_peek_force(self):
        u, net, *_ = make({api_url(): json.dumps(release()).encode()})
        u.info(peek=True)
        self.assertEqual(net.calls, [])           # peek never asks
        u.info()
        u.info()
        self.assertEqual(len(net.calls), 1)       # once an hour
        u.info(force=True)
        self.assertEqual(len(net.calls), 1)       # a second forced check within FORCE_GAP reuses it
        u.checked_at -= updater.FORCE_GAP + 1
        u.info(force=True)
        self.assertEqual(len(net.calls), 2)

    def test_disabled_without_repo_or_version(self):
        for repo, cur in ((None, "1.0.0"), (REPO, None)):
            with mock.patch.object(updater.shutil, "rmtree"):
                u = updater.Updater(repo, cur, lambda: None, urlopen=FakeNet({}))
            self.assertFalse(u.info()["enabled"])


class Install(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        p = mock.patch.object(updater.Updater, "folder", staticmethod(lambda: Path(self.tmp.name)))
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        for target, value in ((updater.time, "sleep"), (updater.threading, "Thread")):
            p = mock.patch.object(target, value, SyncThread if value == "Thread" else lambda _s: None)
            p.start()
            self.addCleanup(p.stop)

    def run_install(self, rel, blob=BLOB, busy=lambda: "", force=False, extra=None, final=None, installer=None):
        routes = {api_url(): json.dumps(rel).encode(), DL + "CodeMap-Setup-1.0.1.exe": blob, **(extra or {})}
        u, net, started, quits = make(routes, busy=busy, final=final, installer=installer)
        u.info()
        code, body = u.install(force=force)   # the download runs inline (SyncThread)
        return u, code, body, started, quits

    def test_ok(self):
        u, code, _, started, quits = self.run_install(release())
        self.assertEqual((code, u.state, u.msg), (200, "starting", "Đang mở bộ cài…"))
        exe = Path(self.tmp.name) / "CodeMap-Setup-1.0.1.exe"
        self.assertEqual(exe.read_bytes(), BLOB)
        self.assertEqual(started[0][0], str(exe))
        self.assertIn("/SILENT", started[0])
        self.assertEqual(quits, [1])

    def test_bad_sha(self):
        u, code, _, started, _ = self.run_install(release(), blob=BLOB[:-1] + b"X")
        self.assertEqual((code, u.state), (200, "error"))
        self.assertIn("SHA-256", u.msg)
        self.assertEqual(started, [])
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])   # .part removed

    def test_short_and_long(self):
        for blob, words in ((BLOB[:-10], "tải thiếu"), (BLOB + b"x", "lớn hơn")):
            with self.subTest(words):
                u, _, _, started, _ = self.run_install(release(), blob=blob)
                self.assertEqual(u.state, "error")
                self.assertIn(words, u.msg)
                self.assertEqual(started, [])

    def test_sidecar(self):
        a = {**release()["assets"][0], "digest": None}
        side_url = DL + "CodeMap-Setup-1.0.1.exe.sha256"
        side = {"name": "CodeMap-Setup-1.0.1.exe.sha256", "browser_download_url": side_url, "size": 90}
        u, _, _, started, _ = self.run_install(release(assets=[a, side]),
                                               extra={side_url: f"{SHA}  CodeMap-Setup-1.0.1.exe\n".encode()})
        self.assertEqual(u.state, "starting")
        self.assertTrue(started)

    def test_no_checksum_refused(self):
        a = {**release()["assets"][0], "digest": None}
        u, _, _, started, _ = self.run_install(release(assets=[a]))
        self.assertEqual(u.state, "error")
        self.assertIn("SHA-256", u.msg)
        self.assertEqual(started, [])

    def test_redirect_off_github(self):
        url = DL + "CodeMap-Setup-1.0.1.exe"
        u, _, _, started, _ = self.run_install(release(), final={url: "https://evil.com/x.exe"})
        self.assertEqual(u.state, "error")
        self.assertIn("không phải của GitHub", u.msg)
        self.assertEqual(started, [])

    def test_busy_asks_then_force(self):
        u, code, body, started, _ = self.run_install(release(), busy=lambda: "Đang dựng bản đồ.")
        self.assertEqual((code, body.get("busy")), (409, "Đang dựng bản đồ."))
        self.assertEqual((u.state, started), ("idle", []))
        u, code, _, started, _ = self.run_install(release(), busy=lambda: "Đang dựng bản đồ.", force=True)
        self.assertEqual((code, u.state), (200, "starting"))

    def test_nothing_to_install(self):
        routes = {api_url(): json.dumps(release()).encode()}
        u, *_ = make(routes, current="1.0.1")
        u.info()
        self.assertEqual(u.install()[0], 409)

    # ---- macOS: another file, and mac_update.py instead of the installer
    MAC_NAME = "CodeMap-1.0.1-mac-arm64.dmg"

    def mac_install(self, installer):
        win = release()["assets"][0]
        rel = release(assets=[win, {**win, "name": self.MAC_NAME, "browser_download_url": DL + self.MAC_NAME}])
        with mock.patch.object(updater, "KIND", "mac-arm64"):
            return self.run_install(rel, extra={DL + self.MAC_NAME: BLOB, DL + win["name"]: b"wrong file"}, installer=installer)

    def test_mac(self):
        class Mac:
            message = "swap"
            blocked = staticmethod(lambda: "")
            prepare = staticmethod(lambda dmg, version: ["swap", dmg.name, version])
        u, code, _, started, quits = self.mac_install(Mac)
        self.assertEqual((code, u.state, u.msg), (200, "starting", "swap"))
        self.assertEqual((started, quits), ([["swap", self.MAC_NAME, "1.0.1"]], [1]))

    def test_mac_not_in_applications(self):
        class Mac:
            message = ""
            blocked = staticmethod(lambda: "Kéo vào Applications")
        _, code, body, started, quits = self.mac_install(Mac)
        self.assertEqual((code, body["error"], started, quits), (409, "Kéo vào Applications", [], []))

    def test_mac_bad_dmg_keeps_the_app(self):
        def broken(dmg, version):
            raise RuntimeError("codesign báo lỗi")

        class Mac:
            message = ""
            blocked = staticmethod(lambda: "")
            prepare = staticmethod(broken)
        u, _, _, started, quits = self.mac_install(Mac)
        self.assertEqual((u.state, u.msg, started, quits), ("error", "codesign báo lỗi", [], []))

    def test_mac_without_a_mac_file(self):
        with mock.patch.object(updater, "KIND", "mac-x64"):
            s = updater.summarize(release(), REPO)
        self.assertIsNone(s["url"])       # the page then offers GitHub


if __name__ == "__main__":
    unittest.main()
