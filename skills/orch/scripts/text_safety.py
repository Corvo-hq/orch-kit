"""Pure text validation/redaction shared by board, event CLI and turn hooks; never opens inputs."""

import re

LOCAL_PATH = re.compile(
    r"(^|[\s（(「:：])(?:\.orch/|~/|/(?:Users|home|tmp|var|private|opt|etc)/)|(^|[\s（(「])(?!https?:)[\w.-]+/[\w./-]+\.(md|json|txt|html)\b"
)
SECRET_TEXT = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{12,}|github_pat_[A-Za-z0-9_]{12,}|sk-[A-Za-z0-9_-]{12,}|e2b_[A-Za-z0-9_-]{12,}|xkeysib-[A-Za-z0-9_-]{12,}|GOCSPX-[A-Za-z0-9_-]{12,})\b"
    r"|\bBearer[ \t]+[A-Za-z0-9._~+/-]{8,}={0,2}"
    r"|\beyJ[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]{8,}){2}"
    r"|\b\d{6,14}:[A-Za-z0-9_-]{20,}\b"
    r"|-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----[\s\S]*?(?:-----END (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----|$)"
    r"|https?://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/api(?:/v\d+)?/webhooks/\d+/[A-Za-z0-9._-]+",
    re.I,
)


def check_text(*texts):
    for value in texts:
        if not value:
            continue
        if SECRET_TEXT.search(str(value)):
            raise ValueError("文字含疑似機密token，未寫入；請移除後重試")
        if LOCAL_PATH.search(str(value)):
            raise ValueError("文字含筆電路徑，未寫入；結果檔請用獨立result欄位")


REPORT_LOCAL_PATH = re.compile(
    r"(^|[\s（(「\"'`=:：])(?:/(?!/)[^\s）)；，<>\"']+|~[/\\][^\s）)；，<>\"']+|[A-Za-z]:[/\\][^\s）)；，<>\"']+|file:(?://)?[^\s）)；，<>\"']+)|\.orch[/\\]"
)


def redact_secrets(value):
    return SECRET_TEXT.sub("〔機密字串〕", str(value))


def check_report_text(*texts):
    """Report summaries may name repo-relative files; only secrets and laptop/private paths are refused."""
    for value in texts:
        if not value:
            continue
        if SECRET_TEXT.search(str(value)):
            raise ValueError("回報含疑似機密token，未寫入；請移除後重試")
        if REPORT_LOCAL_PATH.search(str(value)):
            raise ValueError("回報含絕對路徑或 .orch/，未寫入；結果檔請用 --result")


def redact_report_paths(value):
    return REPORT_LOCAL_PATH.sub(
        lambda match: (match.group(1) or "") + "〔筆電檔案〕", str(value)
    )


def phone_text(value):
    safe = redact_secrets(value)
    return re.sub(
        r"(?:file:(?://)?|~/|/(?:Users|home|tmp|var|private|opt|etc)/|\.orch/)[^\s）)；，<>\"']+",
        "〔筆電檔案〕",
        safe,
    )
