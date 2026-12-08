"""Honeytokens: decoy identifiers and secrets that no legitimate traffic ever uses.

Plant decoy card tokens, fingerprints or customer ids in places an attacker would steal from
(database copies, backups, logs). A payment that carries one proves that store leaked, so it is
blocked outright. A webhook signed with a decoy secret proves a leaked config copy.

Configuration (never commit real values; decoys are random strings, never real card or provider ids):
  NETVRIO_HONEYTOKEN_HASHES   comma-separated SHA-256 hex digests of decoy identifiers
  NETVRIO_HONEY_WEBHOOK_SECRETS  comma-separated decoy webhook secrets (fake, so plaintext is fine)
Identifiers are stored hashed so the list itself is worthless to whoever reads it.
"""
import hashlib
import hmac
import os
from typing import Iterable, Optional


def _csv(name: str) -> list:
    return [v.strip() for v in os.getenv(name, "").split(",") if v.strip()]


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def matched_honeytoken(values: Iterable[Optional[str]]) -> Optional[str]:
    """Return the digest of the first value that is a planted decoy, else None."""
    planted = {h.lower() for h in _csv("NETVRIO_HONEYTOKEN_HASHES")}
    if not planted:
        return None
    for value in values:
        if isinstance(value, str) and value and digest(value) in planted:
            return digest(value)
    return None


def signed_with_honey_secret(raw_body: bytes, signature: Optional[str]) -> bool:
    """True when a request's signature was made with a decoy webhook secret."""
    if not signature:
        return False
    for secret in _csv("NETVRIO_HONEY_WEBHOOK_SECRETS"):
        expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected, signature):
            return True
    return False
