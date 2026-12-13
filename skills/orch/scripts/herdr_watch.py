#!/usr/bin/env python3
"""Moved to ../adapters/terminal/herdr_watch.py (herdr's event stream belongs to the herdr terminal adapter).

This name stays so `import herdr_watch` and `python3 herdr_watch.py monitor ...` (watch.sh) keep working: imported, it
puts the adapter module in its own place in sys.modules, so every importer and every test patch sees one module;
run as a script, it runs that module as __main__.
"""
import os
import sys

_ORCH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ORCH not in sys.path:
    sys.path.insert(0, _ORCH)

if __name__ == "__main__":
    import runpy

    runpy.run_path(os.path.join(_ORCH, "adapters", "terminal", "herdr_watch.py"), run_name="__main__")
else:
    import adapters.terminal.herdr_watch as _module  # noqa: E402

    sys.modules[__name__] = _module
