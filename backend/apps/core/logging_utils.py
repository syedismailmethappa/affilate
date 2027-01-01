"""Zero-dependency logging filter that redacts potential credentials/tokens from Render logs."""
from __future__ import annotations

import logging
import re

_LOG_SECRET_PATTERN = re.compile(
    r"("
    r"bearer\s+[A-Za-z0-9._\-]+"
    r"|ghp_[A-Za-z0-9_]+"
    r"|github_pat_[A-Za-z0-9_]+"
    r"|access_token=[A-Za-z0-9._\-]+"
    r"|fb_exchange_token=[A-Za-z0-9._\-]+"
    r"|appsecret_proof=[A-Za-z0-9._\-]+"
    r"|x-worker-token[:=]\s*[A-Za-z0-9._\-]+"
    r"|token=[A-Za-z0-9._\-]+"
    r"|api[_-]?key=[A-Za-z0-9._\-]+"
    r"|secret=[A-Za-z0-9._\-]+"
    r"|password=[A-Za-z0-9._\-]+"
    r")",
    re.IGNORECASE,
)


def redact_log_text(text: str) -> str:
    """Redact credential-like substrings while keeping tracebacks and diagnostics readable."""
    if not text:
        return ""
    return _LOG_SECRET_PATTERN.sub("[REDACTED]", str(text))


class SecretSanitizingFilter(logging.Filter):
    """Strip secrets from log messages, format args, and formatted exception text."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            redacted = redact_log_text(rendered)
            if redacted != rendered:
                record.msg = redacted
                record.args = ()
            if record.exc_text:
                record.exc_text = redact_log_text(record.exc_text)
        except Exception:
            pass
        return True
