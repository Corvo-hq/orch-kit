#!/usr/bin/env python3
"""bp metrics: how often the Stop hook blocked orch, and whether orch then did anything. Reads only entry types and
timestamps of the transcript, never its text."""
import json
import os
from datetime import datetime

CATEGORIES = ("同一張卡還沒好", "等 orch 處理", "Todo 未派", "回覆說在等 user", "監看沒在跑")


def read_blocks(path, since):
    rows = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and isinstance(row.get("ts"), (int, float)) and row["ts"] >= since:
                    rows.append(row)
    except OSError:
        pass
    return rows


def _epoch(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def turn_marks(path, since):
    """[(epoch, 'tool'|'text'|'prompt')] from `since` on. Transcripts run to hundreds of MB, so lines are filtered as bytes."""
    marks = []
    with open(path, "rb") as f:
        for line in f:
            if line.startswith(b'{"type":"api-request') or not (b'"type":"assistant"' in line or b'"type":"user"' in line):
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            when = _epoch(e.get("timestamp"))
            if when is None or when < since:
                continue
            content = (e.get("message") or {}).get("content")
            kinds = [b.get("type") for b in content if isinstance(b, dict)] if isinstance(content, list) else []
            if e.get("type") == "assistant":
                marks.append((when, "tool" if "tool_use" in kinds else "text"))
            elif not e.get("isMeta") and "tool_result" not in kinds:
                marks.append((when, "prompt"))  # the hook's own feedback is isMeta, tool results belong to the turn
    return marks


def acted(marks, at):
    """After a block at `at`: True if orch used a tool before the next real prompt, False if it did not, None if unseen."""
    seen = False
    for when, kind in marks:
        if when < at:
            continue
        if kind == "tool":
            return True
        if kind == "prompt":
            return False if seen else None
        seen = True
    return False if seen else None


def report(path, hours, now):
    blocks = read_blocks(path, now - hours * 3600)
    by_transcript, cats = {}, {c: 0 for c in CATEGORIES}
    for b in blocks:
        by_transcript.setdefault(b.get("transcript") or "", []).append(b["ts"])
        for c in CATEGORIES:
            cats[c] += c in str(b.get("message", ""))
    yes = no = unknown = 0
    for transcript, times in by_transcript.items():
        try:
            marks = turn_marks(transcript, min(times)) if transcript and os.path.exists(transcript) else None
        except OSError:
            marks = None
        for at in times:
            result = None if marks is None else acted(marks, at)
            yes += result is True
            no += result is False
            unknown += result is None
    known = yes + no
    share = f"{yes * 100 // known}%" if known else "無法計算"
    rows = [f"過去 {hours:g} 小時 Stop hook 擋了 {len(blocks)} 次；之後 orch 有動作 {yes} 次、沒動作 {no} 次、看不出來 {unknown} 次，有動作比例 {share}"]
    rows += [f"  {c}：{n} 次" for c, n in cats.items() if n]
    return "\n".join(rows)
