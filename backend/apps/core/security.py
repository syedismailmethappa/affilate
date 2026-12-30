"""Security utilities: Fernet secret encryption, SSRF validation, CSV formula escaping, log sanitization."""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import re
import socket
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _derive_fernet_key(raw_key: str) -> bytes:
    if not raw_key:
        raise ValueError(
            "FIELD_ENCRYPTION_KEY is not configured. Set a valid Fernet key in environment variables."
        )
    candidate = raw_key.strip().encode("utf-8")
    try:
        Fernet(candidate)
        return candidate
    except Exception:
        digest = hashlib.sha256(candidate).digest()
        return base64.urlsafe_b64encode(digest)


def encrypt_secret(plaintext: str) -> str:
    """Encrypt a sensitive credential or OAuth token using Fernet."""
    if not plaintext:
        return ""
    fernet = Fernet(_derive_fernet_key(settings.FIELD_ENCRYPTION_KEY))
    return fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    """Decrypt a stored Fernet ciphertext back into plaintext on the server only."""
    if not ciphertext:
        return ""
    fernet = Fernet(_derive_fernet_key(settings.FIELD_ENCRYPTION_KEY))
    try:
        return fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Unable to decrypt stored secret: invalid token or rotated key.") from exc


BLOCKED_HOSTNAMES = {"localhost", "metadata.google.internal", "metadata.aws.internal"}


def _is_public_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_safe_external_url(
    url: str,
    allowed_hosts: set[str] | None = None,
    resolve_dns: bool = True,
) -> str:
    """Validate an external URL against SSRF, unsafe schemes, and private/metadata IPs."""
    if not url or not isinstance(url, str):
        raise ValueError("URL must be a non-empty string.")
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Only http and https URL schemes are permitted.")
    if not parsed.hostname:
        raise ValueError("URL must include a valid hostname.")

    hostname = parsed.hostname.lower().strip(".")
    if hostname in BLOCKED_HOSTNAMES or hostname.endswith(".local"):
        raise ValueError("Access to local or metadata hostnames is blocked.")

    if allowed_hosts and hostname not in allowed_hosts:
        if not any(hostname.endswith("." + h) for h in allowed_hosts):
            raise ValueError(f"Hostname '{hostname}' is not in the permitted allowlist.")

    # Direct IP literal check
    try:
        if not _is_public_ip(hostname):
            raise ValueError("Private, loopback, or link-local IP addresses are blocked.")
    except ValueError as err:
        if "blocked" in str(err):
            raise
        if resolve_dns:
            try:
                infos = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
            except socket.gaierror as exc:
                raise ValueError(f"Unable to resolve hostname '{hostname}'.") from exc
            for info in infos:
                addr = info[4][0]
                if not _is_public_ip(addr):
                    raise ValueError(f"Hostname '{hostname}' resolves to a non-public address and is blocked.")

    return url.strip()


def csv_safe_cell(value: object) -> str:
    """Neutralize CSV formula injection characters (=, +, -, @, tab, CR)."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


_SECRET_PATTERN = re.compile(
    r"(bearer\s+[A-Za-z0-9._\-]+|access_token=[A-Za-z0-9._\-]+|fb_exchange_token=[A-Za-z0-9._\-]+|appsecret_proof=[A-Za-z0-9._\-]+|token=[A-Za-z0-9._\-]+|key=[A-Za-z0-9._\-]+|secret=[A-Za-z0-9._\-]+|\bcode=[A-Za-z0-9._\-]+|\bstate=[A-Za-z0-9._\-]+)",
    re.IGNORECASE,
)


def sanitize_error_message(message: str, max_length: int = 400) -> str:
    """Strip potential tokens/credentials and truncate failure reasons for logs and DB storage."""
    if not message:
        return ""
    cleaned = _SECRET_PATTERN.sub("[REDACTED]", str(message))
    return cleaned[:max_length]
