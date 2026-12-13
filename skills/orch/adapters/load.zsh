# Sourced by launch.sh and launch-deliver.zsh: the zsh side of adapters/__init__.py's FIXED table (nothing is scanned).
#   adapter_load terminal          sources adapters/terminal/<herdr|fake>.zsh
#   adapter_load agent <kind>      sources adapters/agent/<kind>.zsh (claude-codex-cursor-agy) or agent/fake.zsh (fake)
# The name comes from settings.json "adapters": {"terminal": …, "agent": …} (orch_home.py get), else the default.
# An unknown name prints why and returns 1; the caller stops.
adapters_dir=${${(%):-%x}:A:h}

adapter_load() {
  local kind=$1 name file
  name=$(PYTHONDONTWRITEBYTECODE=1 python3 "${adapters_dir:h}/scripts/orch_home.py" get "adapters.$kind")
  case $kind in
    terminal)
      name=${name:-herdr}
      [[ $name == (herdr|fake) ]] || { print -r -- "adapters.terminal = $name 不在固定清單裡（herdr、fake）"; return 1; }
      file=terminal/$name.zsh ;;
    agent)
      name=${name:-claude-codex-cursor-agy}
      case $name in
        claude-codex-cursor-agy) [[ $2 == (claude|codex|cursor|agy) ]] || { print -r -- "沒有 $2 的 agent adapter"; return 1; }
          file=agent/$2.zsh ;;
        fake) file=agent/fake.zsh ;;
        *) print -r -- "adapters.agent = $name 不在固定清單裡（claude-codex-cursor-agy、fake）"; return 1 ;;
      esac ;;
    *) print -r -- "沒有這種 adapter：$kind"; return 1 ;;
  esac
  source "$adapters_dir/$file"
}
