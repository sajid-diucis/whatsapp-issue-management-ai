"""WAHA webhook security: HMAC verification.

WAHA signs webhook POST bodies with HMAC-SHA512 when the session webhook (or
the global ``WHATSAPP_HOOK_HMAC_KEY``) configures an ``hmac.key``. It sends:

- ``X-Webhook-Hmac`` - hex-encoded HMAC-SHA512 of the raw request body,
- ``X-Webhook-Hmac-Algorithm`` - ``sha512``.

See WAHA source (src/modules/waha-webhook/WebhookPlugin.sender.ts) for the
exact algorithm: ``crypto.createHmac("sha512", key).update(body).digest("hex")``.
"""

import hashlib
import hmac

HMAC_ALGORITHM = "sha512"


def verify_webhook_hmac(body: bytes, signature: str | None, secret: str) -> bool:
    """Return True when ``signature`` matches an HMAC-SHA512 of ``body``.

    The secret is configured in env as ``WAHA_WEBHOOK_SECRET`` and matches the
    ``hmac.key`` WAHA uses. Unset secrets or missing/mismatched signatures are
    rejected (never accepted).
    """
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, signature)