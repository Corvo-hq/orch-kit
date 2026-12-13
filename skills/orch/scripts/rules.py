#!/usr/bin/env python3
"""Merge the three rule layers and print the result. Read-only: nothing is written anywhere.

rules.py resolve                 every merged rule with the layer it came from, the notes, and the reconciliation
rules.py resolve --check         the same; exit 1 when anything fails (a floor missing or changed, an override of a
                                 floor, a duplicate or unknown id, a refused standing_auth, a missing enforced test)
rules.py resolve --board-rules   the merged rules in the live board's `bp rule ls` format, one line per old number

Layers, low to high: <kit>/skills/orch/policy/defaults.toml, ${ORCH_TEAM:-<kit>/team}/rules.toml,
${ORCH_HOME:-~/.orch}/rules.toml. A missing team or personal file is an empty layer. Format: docs/rules.md.
"""
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent
SKILL = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SKILL))

import orch_home  # noqa: E402
from core.policy import loader  # noqa: E402

POLICY = SKILL / "policy"


def layer_paths():
    return [("default", POLICY / "defaults.toml"), ("team", orch_home.team_dir() / "rules.toml"),
            ("personal", orch_home.home() / "rules.toml")]


def shown(path):
    try:
        return str(Path(path).resolve().relative_to(orch_home.KIT))
    except ValueError:
        return str(path)


def main(argv):
    args = argv[1:]
    if not args or args[0] != "resolve" or set(args[1:]) - {"--check", "--board-rules"}:
        print(__doc__, file=sys.stderr)
        return 2
    check, board = "--check" in args, "--board-rules" in args
    layers = []
    for layer, path in layer_paths():
        loaded = loader.load_layer(path, layer)
        if layer == "default" and loaded["missing"]:
            loaded["problems"].append(f"預設層不見了：{shown(path)}")
        layers.append(loaded)
    try:
        prints = json.loads((POLICY / "floor.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        prints = {}
        layers[0]["problems"].append(f"底線指紋讀不了：{e}")
    result = loader.resolve(layers, prints, orch_home.KIT)
    if board:
        lines, problems = loader.board_lines(result)
        sys.stdout.write("".join(line + "\n" for line in lines))
        problems = result["problems"] + problems
        for p in problems:
            print(f"✗ {p}", file=sys.stderr)
        return 1 if check and problems else 0
    where = "；".join(f"{loader.LABEL[l['layer']]} {shown(l['source'])}" + ("（沒有這個檔）" if l["missing"] else "")
                     for l in layers)
    print(f"層：{where}")
    print("\n".join(loader.report(result)))
    return 1 if check and result["problems"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
