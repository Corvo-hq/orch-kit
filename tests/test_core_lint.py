"""core runs no terminal, forge or agent CLI itself: it goes through the ports (skills/orch/ports) and adapters.load.

core here: skills/orch/core/**, skills/orch/scripts/*.py (not the herdr_watch shim), launch.sh, launch-deliver.zsh,
cleanup-merged.sh, report.sh and bp. In them no line may run herdr, gh, cursor-agent, codex or agy: no sh("herdr", …),
no ["gh", …] argv, no zsh line with one of them in command position. A message or comment that only names herdr is fine.
And core reaches adapters only as `import adapters` + adapters.load(...), all in one place per file.

Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
from pathlib import Path
import re
import unittest

KIT = Path(__file__).resolve().parents[1]
ORCH = KIT / "skills/orch"
TOOLS = r"(?:herdr|gh|cursor-agent|codex|agy)"
PY_CALLS = (
    re.compile(r"\b\w+\(\s*[\"']" + TOOLS + r"[\"']\s*[,)]"),  # sh("herdr", …), self.run("gh", …)
    re.compile(r"\[\s*[\"'](?:herdr|gh)[\"']\s*[,\]]"),  # ["herdr", "agent", "list"]
    re.compile(r"\b(?:run|Popen|call|check_call|check_output)\(\s*\[\s*[\"']" + TOOLS + r"[\"']"),  # run(["codex", …])
    re.compile(r"\b(?:run|Popen|system|check_output|sh)\(\s*[\"'](?:herdr|gh) "),  # run("herdr agent list", shell=True)
)
# zsh: the tool as the first word of a command (line start, after ; && || | $( ` { ! if then do else …, as launch.sh's run
# argument, or as the first element of an array that is run later).
ZSH_CALL = re.compile(r"(?:^|;|&&|\|\||\||\$\(|`|\{\s|^\s*\(|=\(|!\s|\b(?:if|elif|while|until|then|do|else|run|exec|command|env|nohup|time)\s)\s*"
                      + TOOLS + r"(?=\s|$|;)")
ADAPTER_USE = re.compile(r"\badapters\.(\w+)")
ADAPTER_IMPORT = re.compile(r"^\s*(?:import adapters\b|from adapters\b)")


def core_files():
    py = sorted((ORCH / "core").rglob("*.py"))
    py += [p for p in sorted((ORCH / "scripts").glob("*.py")) if p.name != "herdr_watch.py"]
    shell = [ORCH / "scripts" / n for n in ("launch.sh", "launch-deliver.zsh", "cleanup-merged.sh", "report.sh", "bp")]
    return py, shell


def code_lines(text):
    for n, line in enumerate(text.splitlines(), 1):
        if not line.lstrip().startswith("#"):
            yield n, line


def call_findings(name, text, shell):
    """(file, line, text) for every place that runs one of the tools directly. The Python patterns see the whole text, so
    a call split over lines (sh(\n    "gh", …)) is caught too; comment lines are blanked first."""
    lines = text.splitlines()
    code = "\n".join("" if line.lstrip().startswith("#") else line for line in lines)
    hits = {code.count("\n", 0, m.start()) + 1 for p in PY_CALLS for m in p.finditer(code)}
    if shell:
        hits |= {n for n, line in code_lines(text) if ZSH_CALL.search(line)}
    return [(name, n, lines[n - 1].strip()) for n in sorted(hits)]


def import_findings(name, text):
    """core may only `import adapters` and call adapters.load(...), all within a few lines of each other."""
    out, loads = [], []
    for n, line in code_lines(text):
        if ADAPTER_IMPORT.match(line) and line.strip() not in ("import adapters", "import adapters  # noqa: E402"):
            out.append((name, n, "adapters imported other than as `import adapters`: " + line.strip()))
        for m in ADAPTER_USE.finditer(line):
            if m.group(1) != "load":
                out.append((name, n, "adapters used other than through adapters.load: " + line.strip()))
            else:
                loads.append(n)
    if loads and max(loads) - min(loads) > 3:
        out.append((name, min(loads), f"adapters.load in more than one place (lines {loads})"))
    return out


class CoreLint(unittest.TestCase):
    def test_core_runs_no_tool_directly(self):
        py, shell = core_files()
        self.assertTrue(py and all(p.exists() for p in shell))
        found = []
        for p in py + shell:
            found += call_findings(str(p.relative_to(KIT)), p.read_text(encoding="utf-8"), p in shell)
        self.assertEqual(found, [], "direct terminal/forge/agent CLI calls in core: go through skills/orch/adapters")

    def test_core_reaches_adapters_only_through_load(self):
        py, shell = core_files()
        found = []
        for p in py + shell:
            found += import_findings(str(p.relative_to(KIT)), p.read_text(encoding="utf-8"))
        self.assertEqual(found, [])

    def test_the_lint_catches_a_direct_call_put_back(self):
        must_fail_py = [
            'r = sh("herdr", "agent", "list", timeout=20)',
            '        r = sh(\n            "gh",\n            "pr",',  # one call split over lines
            'p = subprocess.run(["gh", *args], capture_output=True)',
            'self.run("herdr", "workspace", "close", ws, check=True)',
            'subprocess.run(["codex", "exec", "x"])',
            'subprocess.run("herdr agent list", shell=True)',
        ]
        must_fail_zsh = [
            'if herdr agent list 2>/dev/null | jq -e .',
            'ws=$(herdr workspace list)',
            "wt_cmd=(herdr worktree create --cwd \"$repo\")",
            'run herdr pane run $pane "$exports; $cli"',
            '  title=$(gh pr view $arg --json title -q .title)',
            'x; gh pr merge 12',
            'cursor-agent --trust --yolo',
            '  agy --dangerously-skip-permissions',
            '{ echo failed; herdr pane read $pane --lines 15; }',
        ]
        for line in must_fail_py:
            with self.subTest(line):
                self.assertTrue(call_findings("x.py", line, False))
        for line in must_fail_zsh:
            with self.subTest(line):
                self.assertTrue(call_findings("x.zsh", line, True))
        must_pass = [
            'echo "$name: an agent with this name already exists in herdr agent list; pick another name"; exit 1',
            '# herdr agent list is the source of truth',
            'WHO = tuple(dict.fromkeys((*SHOWN_ACCOUNTS, "codex", "cursor", "agy")))',
            'TOOLS = ("codex", *SHOWN_ACCOUNTS, "cursor", "agy")',
            '[[ $kind == (claude|codex|cursor|agy) ]] || exit 2',
            '    "cursor-agent": "cursor",',
            'r = TERMINAL.list_agents(timeout=20)',
            "wtp='<herdr checkout_path>'",
            '  echo "[dry-run] 確認送達：herdr 看到 working 或 blocked 才算送到"',
            "PANE_COMM = re.compile(r\"^-?(zsh|bash|claude|codex|agy|cursor-agent|pi)$\")",
        ]
        for line in must_pass:
            with self.subTest(line):
                self.assertEqual(call_findings("x.zsh", line, True), [])

    def test_the_lint_catches_an_adapter_imported_around_load(self):
        self.assertTrue(import_findings("x.py", "from adapters.terminal import herdr\n"))
        self.assertTrue(import_findings("x.py", "import adapters.terminal.herdr\n"))
        self.assertTrue(import_findings("x.py", "import adapters\nT = adapters.REGISTRY['terminal']\n"))
        self.assertTrue(import_findings("x.py", "import adapters\nA = adapters.load('terminal')\n\n\n\n\nB = adapters.load('forge')\n"))
        self.assertEqual(import_findings("x.py", "import adapters\nA = adapters.load('terminal')\nB = adapters.load('forge')\n"), [])


if __name__ == "__main__":
    unittest.main()
