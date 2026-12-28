"""The phones that may open CraftBot, and what connecting one needs.

A phone is connected with a code that the computer shows for ten minutes. It
then has a key of its own (keys.py), of which only the public half is kept
here, so the file does not let anyone in. With the key it signs in for an hour
at a time; its requests carry that session.

One phone can have several keys: an iPhone keeps the data of a page and of the
same page on the home screen apart. The icon brings a ticket, which connects
the page behind it once.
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
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.phone import push

CODE_LIFETIME_S = 10 * 60
CODE_LENGTH = 8
#: Wrong codes after which a code no longer works.
CODE_ATTEMPTS = 10
# No 0/O, 1/I/L, U/V: a code can be read aloud and typed.
_CODE_LETTERS = "23456789ABCDEFGHJKMNPQRSTWXYZ"
#: The newest keys of a phone that stay valid.
KEYS_PER_DEVICE = 6
SESSION_LIFETIME_S = 3600
#: An icon is put on the home screen now, and may be opened days later.
TICKET_LIFETIME_S = 7 * 24 * 3600
#: The page asks for a ticket whenever an icon could be made from it.
_TICKETS_PER_DEVICE = 5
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
    public_keys: List[str] = field(default_factory=list)
    #: Tickets of icons not opened yet: a hash and the time it ends.
    tickets: List[Tuple[str, float]] = field(default_factory=list)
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
        # Hash of a session -> its phone, and when it ends.
        self._sessions: Dict[str, Tuple[str, float]] = {}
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
            if device.public_keys:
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

    def pair(self, code: str, name: str, public_key: str) -> Optional[Device]:
        """Connect a phone. None when the code is wrong."""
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
            self._add_key(device, public_key)
            return device

    def _add_key(self, device: Device, public_key: str) -> None:
        device.public_keys = [*device.public_keys, public_key][-KEYS_PER_DEVICE:]
        self._save()

    def new_ticket(self, device_id: str) -> str:
        """What a home screen icon of this phone brings along."""
        ticket = secrets.token_urlsafe(32)
        with self._lock:
            device = self._devices.get(device_id)
            if device is not None:
                until = self._clock() + TICKET_LIFETIME_S
                tickets = [*device.tickets, (_digest(ticket), until)]
                device.tickets = tickets[-_TICKETS_PER_DEVICE:]
                self._save()
        return ticket

    def join(self, ticket: str, public_key: str) -> Optional[Device]:
        """Connect the page behind an icon. Its ticket is used up."""
        digest = _digest(ticket)
        with self._lock:
            for device in self._devices.values():
                for known in device.tickets:
                    if known[0] == digest:
                        device.tickets = [t for t in device.tickets if t != known]
                        if known[1] < self._clock():
                            self._save()
                            return None
                        self._add_key(device, public_key)
                        return device
        return None

    # ── Phones ──────────────────────────────────────────────────────────

    def get(self, device_id: str) -> Optional[Device]:
        with self._lock:
            return self._devices.get(device_id)

    def new_session(self, device_id: str) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            now = self._clock()
            self._sessions = {k: s for k, s in self._sessions.items() if s[1] > now}
            self._sessions[_digest(token)] = (device_id, now + SESSION_LIFETIME_S)
        return token

    def authenticate(self, session: str) -> Optional[Device]:
        """The phone that is signed in with ``session``."""
        if not session:
            return None
        with self._lock:
            device_id, until = self._sessions.get(_digest(session), ("", 0.0))
            device = self._devices.get(device_id)
            now = self._clock()
            if device is None or until < now:
                return None
            if now - device.seen_at > _SEEN_INTERVAL_S:
                device.seen_at = now
                self._save()
            return device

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
