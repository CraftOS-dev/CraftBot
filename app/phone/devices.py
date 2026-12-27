"""The phones that may open CraftBot, and what connecting one needs.

A phone is connected with a code that the computer shows for ten minutes. It
then holds a key of its own, which every request carries. Only hashes of the
keys are kept here, so the file does not let anyone in.

One phone can hold several keys: a page and the same page on the home screen
keep their data apart on an iPhone, and a new address (the automatic one
changes when CraftBot restarts) is a new site for the phone.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from app.phone import push

CODE_LIFETIME_S = 10 * 60
CODE_LENGTH = 8
#: Wrong codes after which a code no longer works.
CODE_ATTEMPTS = 10
# No 0/O, 1/I/L, U/V: a code can be read aloud and typed.
_CODE_LETTERS = "23456789ABCDEFGHJKMNPQRSTWXYZ"
#: The newest keys of a phone that stay valid.
KEYS_PER_DEVICE = 6
_SEEN_INTERVAL_S = 60


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def normalize_code(text: str) -> str:
    return "".join(c for c in text.upper() if c in _CODE_LETTERS)


@dataclass
class Device:
    id: str
    name: str
    created_at: float
    seen_at: float
    keys: List[str] = field(default_factory=list)
    subscription: Optional[Dict[str, Any]] = None


@dataclass
class PairingCode:
    code: str
    expires_at: float
    attempts: int = 0


class DeviceStore:
    """Settings and phones, in one owner-only file. Used from CraftBot's loop
    and from the relay's thread."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self._path = path
        self._clock = clock
        self._lock = threading.RLock()
        self._code: Optional[PairingCode] = None
        self.enabled = False
        #: The user's own https address; "" for the automatic one.
        self.address = ""
        self.port = 0
        #: The address the phones were told last.
        self.origin = ""
        self._sender_key = ""
        self._devices: Dict[str, Device] = {}
        self._load()

    # ── File ────────────────────────────────────────────────────────────

    def _load(self) -> None:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        self.enabled = data.get("enabled") is True
        self.address = str(data.get("address") or "")
        self.port = data["port"] if isinstance(data.get("port"), int) else 0
        self.origin = str(data.get("origin") or "")
        self._sender_key = str(data.get("sender_key") or "")
        known = {f.name for f in fields(Device)}
        for entry in data.get("devices") or []:
            try:
                device = Device(**{k: v for k, v in entry.items() if k in known})
            except (AttributeError, TypeError):
                continue
            self._devices[device.id] = device

    def _save(self) -> None:
        from app.security.files import ensure_private_dir, write_private_json

        ensure_private_dir(self._path.parent)
        write_private_json(
            self._path,
            {
                "enabled": self.enabled,
                "address": self.address,
                "port": self.port,
                "origin": self.origin,
                "sender_key": self._sender_key,
                "devices": [asdict(d) for d in self._devices.values()],
            },
        )

    def configure(self, **values: Any) -> None:
        """Change ``enabled``, ``address``, ``port`` or ``origin``."""
        with self._lock:
            for name, value in values.items():
                setattr(self, name, value)
            self._save()

    @property
    def sender_key(self) -> str:
        """The key that signs notifications; made when first needed."""
        with self._lock:
            if not self._sender_key:
                self._sender_key = push.new_private_key()
                self._save()
            return self._sender_key

    # ── Connecting a phone ──────────────────────────────────────────────

    def new_code(self) -> PairingCode:
        """A code to connect one phone with. An earlier one stops working."""
        letters = "".join(secrets.choice(_CODE_LETTERS) for _ in range(CODE_LENGTH))
        with self._lock:
            self._code = PairingCode(letters, self._clock() + CODE_LIFETIME_S)
            return self._code

    def drop_code(self) -> None:
        with self._lock:
            self._code = None

    def pair(self, code: str, name: str) -> Optional[str]:
        """Connect a phone. Returns its key, None when the code is wrong."""
        with self._lock:
            current = self._code
            if current is None or self._clock() > current.expires_at:
                return None
            if not secrets.compare_digest(normalize_code(code), current.code):
                current.attempts += 1
                if current.attempts >= CODE_ATTEMPTS:
                    self._code = None
                return None
            self._code = None
            now = self._clock()
            device = Device(uuid.uuid4().hex, name, created_at=now, seen_at=now)
            self._devices[device.id] = device
            return self._add_key(device)

    def _add_key(self, device: Device) -> str:
        key = secrets.token_urlsafe(32)
        device.keys = [*device.keys, _digest(key)][-KEYS_PER_DEVICE:]
        self._save()
        return key

    def new_key(self, device_id: str) -> Optional[str]:
        """One more key for a connected phone."""
        with self._lock:
            device = self._devices.get(device_id)
            return self._add_key(device) if device else None

    # ── Phones ──────────────────────────────────────────────────────────

    def authenticate(self, key: str) -> Optional[Device]:
        """The phone that holds ``key``."""
        if not key:
            return None
        digest = _digest(key)
        with self._lock:
            for device in self._devices.values():
                if digest in device.keys:
                    now = self._clock()
                    if now - device.seen_at > _SEEN_INTERVAL_S:
                        device.seen_at = now
                        self._save()
                    return device
        return None

    def devices(self) -> List[Device]:
        with self._lock:
            return list(self._devices.values())

    def remove(self, device_id: str) -> Optional[Device]:
        with self._lock:
            device = self._devices.pop(device_id, None)
            if device is not None:
                self._save()
            return device

    def set_subscription(
        self, device_id: str, subscription: Optional[push.Subscription]
    ) -> bool:
        with self._lock:
            device = self._devices.get(device_id)
            if device is None:
                return False
            device.subscription = subscription.to_dict() if subscription else None
            self._save()
            return True

    def subscriptions(self) -> Dict[str, push.Subscription]:
        """Where each phone takes notifications, by phone id."""
        with self._lock:
            found = {
                d.id: push.Subscription.from_dict(d.subscription)
                for d in self._devices.values()
                if d.subscription
            }
        return {k: v for k, v in found.items() if v is not None}
