"""Web push: a notification from this computer to one browser on a phone.

The phone's browser gives an address at its push service (Apple, Google,
Mozilla) and a key. The text is encrypted with that key here (RFC 8291), so
the push service carries it without being able to read it. The service knows
the sender by a signature (VAPID, RFC 8292) made with a key that CraftBot
creates for itself: no account and no server of ours is involved.
"""

from __future__ import annotations

import base64
import json
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# Who a push service may contact about the sender. Apple refuses a push
# without a real address here.
_CONTACT = "https://craftbot.live"
_TOKEN_LIFETIME_S = 12 * 3600
_TIMEOUT_S = 15
_RECORD_SIZE = 4096
#: Push services accept 4096 bytes including the encryption's overhead.
MAX_PAYLOAD = 3000


class SubscriptionGone(Exception):
    """The phone no longer takes notifications at this address."""


class PushError(Exception):
    """The push service did not take the notification."""


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _raw_public(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


# ── The sender's key ────────────────────────────────────────────────────


def new_private_key() -> str:
    """A new sender key, as text to keep."""
    number = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
    return b64(number.to_bytes(32, "big"))


def _load_private_key(text: str) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(unb64(text), "big"), ec.SECP256R1())


def public_key(private_key: str) -> str:
    """What the phone's browser needs to accept this sender."""
    return b64(_raw_public(_load_private_key(private_key).public_key()))


def _authorization(endpoint: str, private_key: str) -> str:
    key = _load_private_key(private_key)
    parts = urlsplit(endpoint)
    header = {"typ": "JWT", "alg": "ES256"}
    claims = {
        "aud": f"{parts.scheme}://{parts.netloc}",
        "exp": int(time.time()) + _TOKEN_LIFETIME_S,
        "sub": _CONTACT,
    }
    signed = ".".join(
        b64(json.dumps(part, separators=(",", ":")).encode())
        for part in (header, claims)
    )
    r, s = decode_dss_signature(key.sign(signed.encode(), ec.ECDSA(hashes.SHA256())))
    signature = b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={signed}.{signature}, k={b64(_raw_public(key.public_key()))}"


# ── The phone's subscription ────────────────────────────────────────────


@dataclass(frozen=True)
class Subscription:
    endpoint: str
    p256dh: str
    auth: str

    @classmethod
    def from_dict(cls, data: Any) -> Optional["Subscription"]:
        """A usable subscription as ``PushSubscription.toJSON()`` gives it."""
        keys = data.get("keys") if isinstance(data, dict) else None
        if not isinstance(keys, dict):
            return None
        values = (data.get("endpoint"), keys.get("p256dh"), keys.get("auth"))
        if not all(isinstance(v, str) and v and len(v) < 2048 for v in values):
            return None
        subscription = cls(*values)
        try:
            parts = urlsplit(subscription.endpoint)
            ec.EllipticCurvePublicKey.from_encoded_point(
                ec.SECP256R1(), unb64(subscription.p256dh)
            )
            usable = (
                parts.scheme == "https"
                and bool(parts.hostname)
                and len(unb64(subscription.auth)) == 16
            )
        except ValueError:
            return None
        return subscription if usable else None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "endpoint": self.endpoint,
            "keys": {"p256dh": self.p256dh, "auth": self.auth},
        }


def _hkdf(salt: bytes, secret: bytes, info: bytes, length: int) -> bytes:
    return HKDF(hashes.SHA256(), length, salt, info).derive(secret)


def encrypt(
    subscription: Subscription,
    payload: bytes,
    *,
    _sender: Optional[ec.EllipticCurvePrivateKey] = None,
    _salt: Optional[bytes] = None,
) -> bytes:
    """``payload`` for this phone only (RFC 8291, one aes128gcm record)."""
    sender = _sender or ec.generate_private_key(ec.SECP256R1())
    salt = _salt or os.urandom(16)
    phone_key = unb64(subscription.p256dh)
    sender_key = _raw_public(sender.public_key())
    shared = sender.exchange(
        ec.ECDH(),
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), phone_key),
    )
    secret = _hkdf(
        unb64(subscription.auth),
        shared,
        b"WebPush: info\0" + phone_key + sender_key,
        32,
    )
    key = _hkdf(salt, secret, b"Content-Encoding: aes128gcm\0", 16)
    nonce = _hkdf(salt, secret, b"Content-Encoding: nonce\0", 12)
    header = (
        salt + _RECORD_SIZE.to_bytes(4, "big") + bytes([len(sender_key)]) + sender_key
    )
    return header + AESGCM(key).encrypt(nonce, payload + b"\x02", None)


async def send(
    subscription: Subscription,
    message: Dict[str, Any],
    private_key: str,
    *,
    ttl_s: int,
    _transport: Any = None,
) -> None:
    """Hand ``message`` to the phone's push service, which keeps it for
    ``ttl_s`` seconds while the phone is offline."""
    import httpx

    payload = json.dumps(message, ensure_ascii=False).encode("utf-8")
    if len(payload) > MAX_PAYLOAD:
        raise PushError(f"The notification is too long ({len(payload)} bytes).")
    try:
        async with httpx.AsyncClient(
            timeout=_TIMEOUT_S, follow_redirects=False, transport=_transport
        ) as client:
            response = await client.post(
                subscription.endpoint,
                content=encrypt(subscription, payload),
                headers={
                    "Authorization": _authorization(subscription.endpoint, private_key),
                    "Content-Encoding": "aes128gcm",
                    "Content-Type": "application/octet-stream",
                    "TTL": str(max(0, int(ttl_s))),
                    "Urgency": "high",
                },
            )
    except httpx.HTTPError as exc:
        raise PushError(f"{type(exc).__name__}") from exc
    if response.status_code in (404, 410):
        raise SubscriptionGone()
    if response.status_code >= 300:
        raise PushError(f"HTTP {response.status_code}: {response.text[:200]}")
