"""How a phone proves that it is the phone that was connected.

The phone makes a key pair and gives this computer the public half. Its secret
half stays in the phone's browser, which signs with it but shows it to nobody,
not even to CraftBot's page (identity.js). To sign in, the phone signs a
challenge from here, together with the address it is talking to, so an answer
is of no use at another address or a second time.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from typing import Dict

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from app.phone.push import unb64

CHALLENGE_LIFETIME_S = 60


def _public_key(text: str) -> ec.EllipticCurvePublicKey:
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(text))


def is_public_key(text: object) -> bool:
    try:
        _public_key(str(text))
    except ValueError:
        return False
    return True


def is_signed(public_key: str, signature: str, origin: str, challenge: str) -> bool:
    """Whether the phone of ``public_key`` answered ``challenge`` to ``origin``."""
    message = f"craftbot-phone\n{origin}\n{challenge}".encode()
    try:
        raw = unb64(signature)
        if len(raw) != 64:
            return False
        number = int.from_bytes
        _public_key(public_key).verify(
            encode_dss_signature(number(raw[:32], "big"), number(raw[32:], "big")),
            message,
            ec.ECDSA(hashes.SHA256()),
        )
    except (ValueError, InvalidSignature):
        return False
    return True


class Challenges:
    """Questions that can be answered once, for a minute. Anyone may ask for
    one, so none is kept until it has been answered well."""

    def __init__(self) -> None:
        self._secret = secrets.token_bytes(32)
        self._answered: Dict[str, float] = {}
        self._lock = threading.Lock()

    def _mark(self, text: str) -> str:
        return hmac.new(self._secret, text.encode(), hashlib.sha256).hexdigest()

    def new(self) -> str:
        text = f"{int(time.monotonic() * 1000)}.{secrets.token_urlsafe(12)}"
        return f"{text}.{self._mark(text)}"

    def is_open(self, challenge: str) -> bool:
        text, _, mark = challenge.rpartition(".")
        if not text or not hmac.compare_digest(
            mark.encode(), self._mark(text).encode()
        ):
            return False
        asked = int(text.split(".")[0]) / 1000
        return time.monotonic() - asked <= CHALLENGE_LIFETIME_S

    def answer(self, challenge: str) -> bool:
        """Close a challenge that was answered well. False: it already was."""
        now = time.monotonic()
        with self._lock:
            for old, until in list(self._answered.items()):
                if until < now:
                    del self._answered[old]
            if challenge in self._answered:
                return False
            self._answered[challenge] = now + CHALLENGE_LIFETIME_S
            return True
