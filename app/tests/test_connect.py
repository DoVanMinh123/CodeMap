"""Tests for iw-code-map/scripts/connect.py in a temporary home folder; `claude` / `codex` are never run.

    python -m unittest discover -s app/tests -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "iw-code-map" / "scripts"))
import connect  # noqa: E402

OTHER = {"command": "npx", "args": ["-y", "thứ khác"], "env": {"KEY": "bí mật"}}


@unittest.skipUnless(os.name == "nt" or sys.platform == "darwin", "the Claude desktop app exists on Windows and macOS")
class Connect(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = {"HOME": tmp.name, "USERPROFILE": tmp.name, "LOCALAPPDATA": str(self.home / "Local")}
        base = self.home / "Local" if os.name == "nt" else self.home / "Library" / "Application Support"
        self.desktop = base / "Claude-3p" / "claude_desktop_config.json"
        self.cli_calls: list[tuple] = []
        self.cli_works = True
        for p in (mock.patch.dict(os.environ, env), mock.patch.object(connect, "_run", self.fake_cli),
                  mock.patch.object(connect, "_exe", lambda e: "claude" if self.has_cli else None)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        self.has_cli = True

    def fake_cli(self, engine, *args, tail=400):
        """`claude mcp add / remove` as far as the settings file goes."""
        self.cli_calls.append(args)
        if not self.cli_works:
            return False, "lỗi thử"
        f = self.home / ".claude.json"
        d = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
        servers = d.setdefault("mcpServers", {})
        if args[0] == "add":
            cmd = list(args[args.index("--") + 1:])
            servers["codemap"] = {"type": "stdio", "command": cmd[0], "args": cmd[1:]}
        else:
            servers.pop("codemap", None)
        f.write_text(json.dumps(d), encoding="utf-8")
        return True, ""

    def make_desktop(self, servers=None, **more):
        self.desktop.parent.mkdir(parents=True, exist_ok=True)
        self.desktop.write_text(json.dumps({"mcpServers": servers or {}, **more}, ensure_ascii=False), encoding="utf-8")

    def read_desktop(self):
        return json.loads(self.desktop.read_text(encoding="utf-8"))

    # ---- without the gateway app: as before
    def test_cli_only(self):
        self.assertEqual(connect.state("claude"), "off")
        ok, text = connect.switch("claude", True)
        self.assertTrue(ok)
        self.assertIn("Mở phiên Claude Code mới", text)
        self.assertEqual(connect.state("claude"), "on")
        self.assertFalse(self.desktop.exists())       # never made for people who do not use that app
        self.assertTrue(connect.switch("claude", False)[0])
        self.assertEqual(connect.state("claude"), "off")

    def test_nothing_on_this_machine(self):
        self.has_cli = False
        self.assertEqual(connect.state("claude"), "none")
        self.assertFalse(connect.switch("claude", True)[0])

    # ---- with it
    def test_both_places(self):
        self.make_desktop({"khac": OTHER}, preferences={"chữ": "giữ nguyên"}, deploymentMode="3p")
        before = self.read_desktop()
        ok, text = connect.switch("claude", True)
        self.assertTrue(ok, text)
        self.assertIn("Thoát hẳn app Claude", text)
        self.assertEqual(connect.state("claude"), "on")
        d = self.read_desktop()
        cmd = connect.command()
        self.assertEqual(d["mcpServers"].pop("codemap"), {"command": cmd[0], "args": cmd[1:]})
        self.assertEqual(d, before)                   # everything else as it was
        self.assertTrue(connect.switch("claude", False)[0])
        self.assertEqual(self.read_desktop(), before)
        self.assertEqual(sorted(x.name for x in self.desktop.parent.iterdir()),
                         ["claude_desktop_config.json", "claude_desktop_config.json.codemap-bak"])

    def test_connected_by_an_older_codemap(self):
        connect.switch("claude", True)
        self.make_desktop({"khac": OTHER})
        self.assertEqual(connect.state("claude"), "half")
        self.cli_calls.clear()
        self.assertTrue(connect.switch("claude", True)[0])
        self.assertEqual(self.cli_calls, [])          # that half was fine
        self.assertEqual(connect.state("claude"), "on")

    def test_desktop_app_without_the_command(self):
        self.has_cli = False
        self.make_desktop()
        self.assertEqual(connect.state("claude"), "off")
        self.assertTrue(connect.switch("claude", True)[0])
        self.assertEqual((connect.state("claude"), self.cli_calls), ("on", []))

    def test_other_install_is_replaced(self):
        self.make_desktop({"codemap": {"command": "/cu/codemap-cli", "args": ["mcp"]}})
        self.assertEqual(connect.state("claude"), "moved")
        self.assertTrue(connect.switch("claude", True)[0])
        self.assertEqual(connect.state("claude"), "on")

    def test_name_taken_is_never_touched(self):
        mine = {"codemap": {"command": "node", "args": ["x.js"]}}
        self.make_desktop(mine)
        self.assertEqual(connect.state("claude"), "taken")
        for on in (True, False):
            ok, text = connect.switch("claude", on)
            self.assertFalse(ok)
            self.assertIn("không đụng vào", text)
        self.assertEqual((self.read_desktop()["mcpServers"], self.cli_calls), (mine, []))

    def test_broken_file_is_left_alone(self):
        for bad in ('{"mcpServers": {', '[]', '{"mcpServers": []}'):
            with self.subTest(bad):
                self.make_desktop()
                self.desktop.write_text(bad, encoding="utf-8")
                ok, text = connect.switch("claude", True)
                self.assertFalse(ok)
                self.assertIn("claude_desktop_config.json", text)
                self.assertEqual(self.desktop.read_text(encoding="utf-8"), bad)
                connect.switch("claude", False)

    def test_failing_command_says_so_and_still_does_the_other_place(self):
        self.make_desktop()
        self.cli_works = False
        ok, text = connect.switch("claude", True)
        self.assertFalse(ok)
        self.assertIn("lỗi thử", text)
        self.assertEqual(connect.state("claude"), "half")

    def test_uninstaller_takes_out_only_this_install(self):
        old = {"command": "/ban-khac/codemap-cli", "args": ["mcp"]}
        self.make_desktop({"codemap": old, "khac": OTHER})
        self.fake_cli("claude", "add", "codemap", "--", *connect.command())
        with mock.patch("builtins.print"):
            connect.main("all", True)
        self.assertEqual(self.read_desktop()["mcpServers"], {"codemap": old, "khac": OTHER})
        self.assertIsNone(connect._entry("claude"))

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_folder_inside_the_app_package(self):
        f = self.home / "Local/Packages/Claude_abc/LocalCache/Local/Claude-3p/claude_desktop_config.json"
        f.parent.mkdir(parents=True)
        f.write_text("{}", encoding="utf-8")
        self.assertTrue(connect.switch("claude", True)[0])
        self.assertIn("codemap", json.loads(f.read_text(encoding="utf-8"))["mcpServers"])


if __name__ == "__main__":
    unittest.main()
