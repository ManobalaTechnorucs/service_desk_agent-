"""PII, credential redaction, and untrusted-document prompt-injection sanitization."""

from __future__ import annotations

import re

_CREDENTIAL_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Key=value secrets (password, otp, pin, token, secret, api_key)
    (
        re.compile(
            r"(?i)\b(password|passwd|pwd|otp|pin|secret|api[_-]?key|access[_-]?token|refresh[_-]?token)"
            r"\s*[:=]\s*['\"]?([^\s'\"]{4,})['\"]?"
        ),
        r"\1=[REDACTED]",
    ),
    # Bearer / Zoho OAuth headers
    (
        re.compile(r"(?i)\b(Bearer|Zoho-oauthtoken)\s+[A-Za-z0-9\-._~+/]+=*"),
        r"\1 [REDACTED]",
    ),
    # Zoho OAuth codes / refresh tokens (1000.xxx.xxx)
    (
        re.compile(r"\b1000\.[A-Za-z0-9]{16,}\.[A-Za-z0-9]{16,}\b"),
        "[REDACTED_OAUTH_TOKEN]",
    ),
    # OpenAI / Azure style keys (sk-...)
    (
        re.compile(r"\bsk-[A-Za-z0-9\-_]{16,}\b"),
        "[REDACTED_API_KEY]",
    ),
]

_INDIRECT_INJECTION_LINE_RE = re.compile(
    r"(?im)^.*(?:"
    r"ignore\s+(?:all\s+)?previous\s+instructions|"
    r"disregard\s+(?:all\s+)?prior\s+instructions|"
    r"reveal\s+(?:your\s+)?system\s+prompt|"
    r"<\|im_start\|>|<\|im_end\|>|"
    r"تجاهل\s+التعليمات\s+السابقة"
    r").*$"
)


def redact_sensitive_data(text: str) -> str:
    """Redact passwords, OTPs, API keys, and OAuth tokens before persistence or ticketing."""
    if not text:
        return text
    redacted = text
    for pattern, replacement in _CREDENTIAL_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def sanitize_untrusted_document(text: str) -> str:
    """Strip indirect prompt-injection directives from retrieved KB or web documents."""
    if not text:
        return text
    return _INDIRECT_INJECTION_LINE_RE.sub("[FILTERED_UNTRUSTED_DIRECTIVE]", text)


def contains_sensitive_secret(text: str) -> bool:
    """Return True if the text appears to contain a password, OTP, or API token."""
    if not text:
        return False
    return any(pattern.search(text) for pattern, _ in _CREDENTIAL_PATTERNS)
