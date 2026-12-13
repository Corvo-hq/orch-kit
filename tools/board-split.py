#!/usr/bin/env python3
"""board.py is a thin shell that runs skills/orch/core/board/*.py in its own namespace (see the PARTS list in it).

tools/board-split.py join            print the old single-file board.py rebuilt from the shell and its parts
tools/board-split.py check <git-rev>  exit 0 when that rebuild equals board.py at <git-rev> byte for byte
The split moved code without changing a byte: `check <rev before the split>` proves it.
"""
import ast
from pathlib import Path
import subprocess
import sys

KIT = Path(__file__).resolve().parents[1]
SHELL = KIT / "skills/orch/scripts/board.py"
PARTS = KIT / "skills/orch/core/board"


def join():
    text = SHELL.read_text(encoding="utf-8")
    tree = ast.parse(text)
    names = next(ast.literal_eval(n.value) for n in tree.body
                 if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "PARTS")
    head = text[: text.index('"""', text.index('"""') + 3) + 3] + "\n"
    guard = text[text.index('if __name__ == "__main__":'):]
    return head + "".join((PARTS / f"{n}.py").read_text(encoding="utf-8") for n in names) + guard


def main(argv):
    if argv[:1] == ["join"]:
        sys.stdout.write(join())
        return 0
    if len(argv) == 2 and argv[0] == "check":
        old = subprocess.run(["git", "-C", str(KIT), "show", f"{argv[1]}:skills/orch/scripts/board.py"],
                             capture_output=True, text=True, check=True).stdout
        same = old == join()
        print("同一份：拆檔沒有改到任何一個字" if same else "不一樣：拆檔改到了內容")
        return 0 if same else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
