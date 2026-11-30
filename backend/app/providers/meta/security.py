"""Meta Cloud API webhook security: hub verification and HMAC signatures."""

import hashlib
import hmac


def verify_webhook_signature(body: bytes, signature: str | None, app_secret: str) -> bool:
    """Verify the `X-Hub-Signature-256` header using the app secret.

    Returns False when the secret is unset or the signature is missing,mismatched.
    """
    if not app_secret or not signature:
        return False
    expected = "sha256=" + hmac.new(app_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def verify_hub_request(mode: str | None, verify_token: str | None, challenge: str | None, configured_token: str) -> bool:
    """Return True when the hub verification request is valid."""
    if not configured_token or not challenge:
        return False
    if mode != "subscribe":
        return False
    return hmac.compare_digest(verify_token or "", configured_token)