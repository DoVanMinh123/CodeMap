"""codemap-cli.exe (macOS: CodeMap.app/Contents/MacOS/codemap-cli): the packaged app's command line.

  codemap-cli.exe <command> …            same as `python codemap.py <command> …` (doctor, build, changes, impact…)
  codemap-cli.exe --run <step> …         internal: one step of the skill as its own process (unity_wiring while
                                         building, mcp_map for the AI chat, server, query)
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

if not getattr(sys, "frozen", False):  # dev run
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "iw-code-map" / "scripts"))

STEPS = {"codemap", "unity_wiring", "mcp_map", "query", "server", "map_db"}


def main() -> int:
    args = sys.argv[1:]
    module = "codemap"
    if args[:1] == ["--run"]:
        if len(args) < 2 or args[1] not in STEPS:
            print("--run cần một trong: " + ", ".join(sorted(STEPS)), file=sys.stderr)
            return 2
        module, args = args[1], args[2:]
    sys.argv = [f"{module}.py", *args]
    import runtime
    runtime.mac_environment()
    return importlib.import_module(module).main() or 0


if __name__ == "__main__":
    sys.exit(main())
