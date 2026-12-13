"""launch-deliver.zsh (launch.sh's prompt delivery) against a fake `herdr` on PATH. No real herdr, pane or agent."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPTS = Path(os.environ.get("GUARD_SCRIPTS", Path(__file__).resolve().parents[1] / "scripts"))

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
path = os.environ["FAKE_HERDR_STATE"]
with open(path) as f:
    st = json.load(f)
args = sys.argv[1:]
with open(os.environ["FAKE_HERDR_LOG"], "a") as f:
    f.write(json.dumps(args) + "\n")
def save():
    with open(path, "w") as f:
        json.dump(st, f)
if args[:2] == ["agent", "prompt"]:
    r = st["prompts"].pop(0)
    st.update(r.get("then", {}))
    save()
    if r["code"] == "ok":
        print('{"result":{"type":"agent_info"}}')
        sys.exit(0)
    print(json.dumps({"id": "", "error": {"code": r["code"], "message": "fake"}}), file=sys.stderr)
    sys.exit(1)
if args[:2] == ["pane", "read"]:
    print(st["screen"])
elif args[:2] == ["agent", "list"]:
    print(json.dumps({"result": {"agents": [{"pane_id": "w9:p1", "agent_status": st["status"]}]}}))
elif args[1:2] == ["send-keys"]:
    if "enter" in args:
        st.update(st.get("after_enter", {}))
        save()
sys.exit(0)
'''

IDLE = "\n> \n? for shortcuts  auto mode on"
WORKING = "\n✻ Thinking… (esc to interrupt)\n"
COMPOSER = "\n> 先讀任務書 /x/.orch/briefs/K99-brief.json；do it\n auto mode on"


class DeliverTests(unittest.TestCase):
    def run_case(self, state):
        with tempfile.TemporaryDirectory(prefix="orch-deliver-") as tmp:
            tmp = Path(tmp)
            (tmp / "bin").mkdir()
            herdr = tmp / "bin" / "herdr"
            herdr.write_text(FAKE)
            herdr.chmod(0o755)
            (tmp / "state.json").write_text(json.dumps({"screen": IDLE, "status": "idle", **state}))
            log = tmp / "log.jsonl"
            log.touch()
            script = f"""
typeset -F SECONDS
source {str(SCRIPTS / 'launch-deliver.zsh')!r}
pane=w9:p1 kind=claude name=dev-9 acwd=/wt poll=0.05 land_wait=1
busy_re='[·✢✳✶✻✽] [A-Z][a-z]+…|esc to interrupt' busy_zh='spinner'
line='先讀任務書 /x/.orch/briefs/K99-brief.json；do it' needle=K99-brief.json
send_prompt
"""
            env = {**os.environ, "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}",
                   "FAKE_HERDR_STATE": str(tmp / "state.json"), "FAKE_HERDR_LOG": str(log)}
            r = subprocess.run(["zsh", "-f", "-c", script], capture_output=True, text=True, env=env, timeout=60)
            calls = [json.loads(x) for x in log.read_text().splitlines()]
        prompts = [c for c in calls if c[:2] == ["agent", "prompt"]]
        enters = [c for c in calls if c[1:2] == ["send-keys"] and "enter" in c]
        return r, prompts, enters

    def test_prompt_seen_working_is_delivered_once(self):
        r, prompts, enters = self.run_case({"prompts": [{"code": "ok", "then": {"screen": WORKING, "status": "working"}}]})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("dev-9 prompted (pane w9:p1", r.stdout)
        self.assertEqual(len(prompts), 1)
        self.assertEqual(prompts[0][4:], ["--wait", "--until", "working", "--until", "blocked", "--timeout", "1000"])
        self.assertEqual(enters, [])

    def test_agent_blocked_types_nothing_and_fails(self):
        r, prompts, enters = self.run_case({"prompts": [{"code": "agent_blocked"}], "status": "blocked",
                                            "screen": "Do you want to proceed?\n❯ 1. Yes"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("沒送：pane 停在確認畫面（herdr agent_blocked）", r.stdout)
        self.assertIn("放行要問 user", r.stdout)
        self.assertEqual((len(prompts), enters), (1, []))

    def test_stalled_but_working_on_screen_is_not_resent(self):
        r, prompts, enters = self.run_case({"prompts": [{"code": "agent_prompt_stalled", "then": {"screen": WORKING}}]})
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("herdr 回 agent_prompt_stalled，但畫面已在工作", r.stdout)
        self.assertEqual((len(prompts), enters), (1, []))

    def test_prompt_left_in_composer_gets_enter_not_a_second_copy(self):
        r, prompts, enters = self.run_case({"prompts": [{"code": "agent_prompt_stalled", "then": {"screen": COMPOSER}}],
                                            "after_enter": {"screen": WORKING, "status": "working"}})
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("提示還在輸入框：補按 Enter，不重送", r.stdout)
        self.assertIn("prompted after Enter", r.stdout)
        self.assertEqual((len(prompts), len(enters)), (1, 1))

    def test_composer_enter_without_effect_fails_without_resending(self):
        r, prompts, enters = self.run_case({"prompts": [{"code": "timeout", "then": {"screen": COMPOSER}}]})
        self.assertEqual(r.returncode, 1)
        self.assertIn("沒送到（herdr timeout", r.stdout)
        self.assertEqual((len(prompts), len(enters)), (1, 1))

    def test_nothing_on_screen_resends_once(self):
        r, prompts, enters = self.run_case({"prompts": [{"code": "agent_prompt_stalled"},
                                                        {"code": "ok", "then": {"screen": WORKING, "status": "working"}}]})
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("重送一次", r.stdout)
        self.assertIn("prompted on the second try", r.stdout)
        self.assertEqual((len(prompts), enters), (2, []))

    def test_two_failures_report_not_delivered(self):
        r, prompts, enters = self.run_case({"prompts": [{"code": "agent_prompt_stalled"}, {"code": "agent_prompt_stalled"}]})
        self.assertEqual(r.returncode, 1)
        self.assertIn("dev-9 沒送到（herdr agent_prompt_stalled", r.stdout)
        self.assertEqual((len(prompts), enters), (2, []))

    def test_launch_dry_run_names_the_new_delivery(self):
        text = (SCRIPTS / "launch.sh").read_text()
        self.assertIn('source "$skill/scripts/launch-deliver.zsh"', text)
        self.assertIn("elif ! send_prompt; then", text)
        self.assertNotIn("deliver() {", text)


if __name__ == "__main__":
    unittest.main()
