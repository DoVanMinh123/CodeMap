"""Tests for iw-code-map/scripts/app_link.py: a command for the open window must arrive once, whatever the page does.

    python -m unittest discover -s app/tests -v
"""
from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "iw-code-map" / "scripts"))
import app_link  # noqa: E402


class Commands(unittest.TestCase):
    def setUp(self):
        self.hub, self.result = app_link.Hub(), {}

    def ask(self, seconds=3.0):
        t = threading.Thread(target=lambda: self.result.update(self.hub.ask("show", {}, seconds)), daemon=True)
        t.start()
        return t

    def open_page(self):
        """The page is there: it has asked once, nothing to do yet."""
        self.assertEqual(self.hub.next("p", 1, seconds=0.01), [])

    def test_answered(self):
        self.open_page()
        t = self.ask()
        (c,) = self.hub.next("p", 1)
        self.hub.answer(c["id"], {"ok": True})
        t.join(2)
        self.assertEqual(self.result, {"ok": True})

    def test_lost_with_a_dropped_request_is_sent_again(self):
        self.open_page()
        t = self.ask()
        (lost,) = self.hub.next("p", 1)          # answered to a request the page had already dropped
        (c,) = self.hub.next("p", 2, got=[])
        self.assertEqual(c["id"], lost["id"])
        self.hub.answer(c["id"], {"ok": True})
        t.join(2)
        self.assertEqual(self.result, {"ok": True})

    def test_received_is_not_sent_again(self):
        self.open_page()
        t = self.ask()
        (c,) = self.hub.next("p", 1)
        self.assertEqual(self.hub.next("p", 1, seconds=0.05, got=[c["id"]]), [])
        self.hub.answer(c["id"], {"ok": True})
        t.join(2)
        self.assertTrue(self.result["ok"])

    def test_given_up_is_not_sent_later(self):
        self.open_page()
        t = self.ask(seconds=0.2)
        self.assertEqual(len(self.hub.next("p", 1)), 1)
        t.join(2)
        self.assertFalse(self.result["ok"])
        self.assertEqual(self.hub.next("p", 1, seconds=0.05), [])      # nobody waits for it any more

    def test_reload_is_sent_again_until_received(self):
        self.open_page()
        self.hub.tell_all("reload", {"name": "B"})
        (c,) = self.hub.next("p", 1)
        (again,) = self.hub.next("p", 1, seconds=0.05)
        self.assertEqual(again["id"], c["id"])
        self.assertEqual(self.hub.next("p", 1, seconds=0.05, got=[c["id"]]), [])

    def test_many_focus_changes(self):
        """The page swaps its waiting request all the time and loses every second answer."""
        got, stop = [], time.time() + 8

        def page():
            n = 0
            while time.time() < stop and len(got) < 20:
                n += 1
                for c in self.hub.next("p", n, seconds=0.02, got=got):
                    if n % 2:
                        got.append(c["id"])
                        self.hub.answer(c["id"], {"ok": True})
        self.open_page()
        threading.Thread(target=page, daemon=True).start()
        self.assertEqual([self.hub.ask("show", {}, 2)["ok"] for _ in range(20)], [True] * 20)
        self.assertEqual(len(set(got)), 20)


if __name__ == "__main__":
    unittest.main()
