"""Listener fan-out — one supervised listener per (provider, account).

``ListenerManager`` owns every inbound-event instance centrally:
providers only implement
``make_listener(client, cursor, emit)``; the manager decides *which*
instances exist by reconciling desired state (AccountSets × ``listen``
flags) against running ones, tags every event with its account via the
emit closure, staggers same-provider pollers, keeps retrying a failing
one, and persists per-account cursors across restarts.

Host-blind: nothing here imports from a host application. The host wires
``system.listeners = manager`` and the system's mutation paths call
``system.reconcile_listeners()`` so UI changes take effect immediately.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import stat
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config import ConfigStore
from ..logger import get_logger
from .system import IntegrationSystem
from ..contracts import AccountInfo, EventSink, Listener, Provider, SignedOut

logger = get_logger(__name__)


class FileCursorStore:
    """Per-account listener cursors, ``<credentials dir>/_cursors/<pid>.json``.

    Each file is one JSON object ``{identity: cursor_dict}``. Writes are
    atomic (tmp + os.replace) so a crash can never tear a file; there is
    deliberately no cross-process locking — losing a cursor is harmless
    (a poller re-scans and dedups), so locking heroics would buy nothing.
    In-process writers (the manager persists from worker threads) are
    serialized so two accounts of one provider never drop each other's
    read-modify-write.
    """

    def __init__(self, root: Optional[Path] = None) -> None:
        """``root`` is the credentials directory; cursors live in its
        ``_cursors/`` subdirectory. Defaults to the same directory the
        default FileCredentialStore uses (resolved lazily — the host sets
        ``ConfigStore.project_root`` at startup)."""
        self._root = root
        self._write_lock = threading.Lock()

    def _dir(self) -> Path:
        base = self._root or (ConfigStore.project_root / ".credentials")
        path = base / "_cursors"
        path.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path, stat.S_IRWXU)
        except OSError:
            pass
        return path

    def _path(self, provider_id: str) -> Path:
        return self._dir() / f"{provider_id}.json"

    def load_all(self, provider_id: str) -> Dict[str, Dict[str, Any]]:
        path = self._path(provider_id)
        if not path.exists():
            return {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
            # Cursors are disposable dedup state — a bad file is dropped,
            # never quarantined; the affected pollers just re-scan.
            logger.warning(f"[CURSORS] {path.name} unreadable, ignoring: {e}")
            return {}

    def get(self, provider_id: str, identity: str) -> Optional[Dict[str, Any]]:
        cursor = self.load_all(provider_id).get(identity)
        return cursor if isinstance(cursor, dict) else None

    def set(self, provider_id: str, identity: str, cursor: Dict[str, Any]) -> None:
        with self._write_lock:
            data = self.load_all(provider_id)
            data[identity] = cursor
            self._write(provider_id, data)

    def remove(self, provider_id: str, identity: str) -> None:
        with self._write_lock:
            data = self.load_all(provider_id)
            if identity in data:
                del data[identity]
                self._write(provider_id, data)

    def _write(self, provider_id: str, data: Dict[str, Any]) -> None:
        path = self._path(provider_id)
        # Unique tmp per write: concurrent writers sharing one tmp name race
        # on the rename (the loser's os.replace hits ENOENT).
        tmp = path.with_suffix(f"{path.suffix}.{uuid.uuid4().hex}.tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                if hasattr(os, "fchmod"):  # POSIX only; Windows ACLs don't map
                    os.fchmod(f.fileno(), stat.S_IRUSR | stat.S_IWUSR)
                json.dump(data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


@dataclass
class _Instance:
    """One supervised listener for one (provider, identity)."""

    provider_id: str
    identity: str
    listener: Listener
    credential: Dict[str, Any]  # deepcopy of what it was built with
    delay: float = 0.0  # stagger delay before first start
    persisted_cursor: Optional[Dict[str, Any]] = None  # last cursor on disk
    task: Optional[asyncio.Task] = None
    state: str = "starting"  # starting|running|idle|backoff|stopped
    failures: int = 0  # consecutive failures
    detail: str = ""
    signed_out: bool = False  # the account is marked signed out
    stop_requested: bool = False

    @property
    def key(self) -> Tuple[str, str]:
        return (self.provider_id, self.identity)


class ListenerManager:
    """Reconciles, supervises, and isolates per-account listeners.

    A listener that fails is always tried again, at most ``backoff_cap``
    seconds later, so it comes back by itself when the network does. When
    the service refuses the login (``SignedOut``) ``max_refusals`` times in
    a row (about two minutes), the account is marked signed out and the user
    is told once; from then on it is tried ever less often, down to every
    ``signed_out_cap`` seconds, until it works or the user reconnects it.
    The extra keyword knobs exist so tests can run in milliseconds;
    production uses the defaults.
    """

    def __init__(
        self,
        system: IntegrationSystem,
        sink: EventSink,
        cursors: FileCursorStore,
        *,
        max_refusals: int = 8,
        backoff_base: float = 1.0,
        backoff_cap: float = 60.0,
        signed_out_cap: float = 3600.0,
        stagger_default: float = 2.0,
    ) -> None:
        self.system = system
        self.sink = sink
        self.cursors = cursors
        self.max_refusals = max_refusals
        self._backoff_base = backoff_base
        self._backoff_cap = backoff_cap
        self._signed_out_cap = signed_out_cap
        self._stagger_default = stagger_default
        self._instances: Dict[Tuple[str, str], _Instance] = {}
        self._lock = asyncio.Lock()
        self._stopped = asyncio.Event()
        self.loop: Optional[asyncio.AbstractEventLoop] = None

    # ── lifecycle ────────────────────────────────────────────────────────

    async def start(self) -> None:
        """Reconcile to desired state, then hold until ``stop()``."""
        self.loop = asyncio.get_running_loop()
        self._stopped.clear()
        await self.reconcile()
        await self._stopped.wait()

    async def stop(self) -> None:
        """Stop every instance, persisting each cursor, and release start()."""
        async with self._lock:
            for key in list(self._instances):
                await self._stop_instance(self._instances.pop(key))
        self._stopped.set()

    async def reconcile(self) -> None:
        """Diff desired (provider × listen-true account) vs running.

        Starts exactly the new instances, stops exactly the removed ones,
        and restarts any instance whose account credential differs from
        the one it was built with (re-auth / token rotation). A failing
        instance is restarted too: the change may be the user reconnecting
        it, so it is tried now instead of after its pause."""
        self.loop = asyncio.get_running_loop()
        async with self._lock:
            desired: Dict[Tuple[str, str], Tuple[Provider, AccountInfo]] = {}
            for provider in self.system.providers():
                try:
                    accounts = self.system.accounts.list_accounts(provider.id)
                except Exception as e:
                    logger.warning(
                        f"[LISTEN] listing {provider.id} accounts failed: {e}"
                    )
                    continue
                for account in accounts:
                    if account.listen:
                        desired[(provider.id, account.identity)] = (provider, account)

            # Stop instances whose account vanished or stopped listening.
            for key in list(self._instances):
                if key not in desired:
                    await self._stop_instance(self._instances.pop(key))

            # Restart instances whose credential changed underneath them, and
            # failing ones.
            for key, instance in list(self._instances.items()):
                if instance.failures or self._credential_changed(instance):
                    await self._stop_instance(self._instances.pop(key))

            # Build the missing ones, staggered per provider.
            new_by_provider: Dict[str, List[Tuple[str, str]]] = {}
            for key in desired:
                if key not in self._instances:
                    new_by_provider.setdefault(key[0], []).append(key)
            for provider_id, keys in new_by_provider.items():
                started: List[_Instance] = []
                for _, identity in sorted(keys):
                    provider, account = desired[(provider_id, identity)]
                    instance = self._build_instance(provider, identity)
                    if instance is not None:
                        instance.signed_out = account.signed_out
                        started.append(instance)
                count = len(started)
                for k, instance in enumerate(started):
                    instance.delay = self._stagger_delay(instance, k, count)
                    self._instances[instance.key] = instance
                    instance.task = asyncio.create_task(
                        self._supervise(instance),
                        name=f"listener:{provider_id}:{instance.identity}",
                    )

    def status(self) -> Dict[str, Dict[str, Any]]:
        """Per-instance state, keyed ``"<provider_id>:<identity>"``."""
        return {
            f"{i.provider_id}:{i.identity}": {
                "state": i.state,
                "failures": i.failures,
                "detail": i.detail,
                "delay": i.delay,
            }
            for i in self._instances.values()
        }

    # ── instance machinery ───────────────────────────────────────────────

    def _credential_changed(self, instance: _Instance) -> bool:
        try:
            current = self.system.accounts.credential_for(
                instance.provider_id, instance.identity
            )
        except Exception:
            return True  # account gone mid-flight; reconcile drops it next
        return current != instance.credential

    def _build_instance(self, provider: Provider, identity: str) -> Optional[_Instance]:
        provider_id = provider.id
        try:
            credential = copy.deepcopy(
                self.system.accounts.credential_for(provider_id, identity)
            )
            client = self.system.client_for(provider_id, identity)
            # A missing cursor is harmless: the poller re-scans and dedups on
            # its first cycle.
            cursor = self.cursors.get(provider_id, identity)

            async def emit(event: Dict[str, Any]) -> None:
                await self.sink.on_event(provider_id, identity, event)

            listener = provider.make_listener(client, cursor, emit)
            if listener is None:
                return None
            return _Instance(
                provider_id=provider_id,
                identity=identity,
                listener=listener,
                credential=credential,
                persisted_cursor=copy.deepcopy(cursor),
            )
        except Exception as e:
            logger.warning(
                f"[LISTEN] building {provider_id}/{identity} listener failed: {e}"
            )
            return None

    def _stagger_delay(self, instance: _Instance, k: int, count: int) -> float:
        if k == 0:
            return 0.0
        interval = getattr(instance.listener, "poll_interval", None)
        if isinstance(interval, (int, float)) and interval > 0 and count > 0:
            return k * (float(interval) / count)
        return k * self._stagger_default

    async def _supervise(self, instance: _Instance) -> None:
        """Run listener.start() forever, with growing pauses while it fails."""
        name = f"{instance.provider_id}/{instance.identity}"
        refusals = 0
        try:
            if instance.delay > 0:
                await asyncio.sleep(instance.delay)
            backoff = self._backoff_base
            while not instance.stop_requested:
                instance.state = "running"
                try:
                    await instance.listener.start()
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    instance.failures += 1
                    instance.detail = str(e)
                    instance.state = "backoff"
                    if instance.failures == 1:
                        logger.warning(f"[LISTEN] {name} failed, retrying: {e}")
                    refused = isinstance(e, SignedOut)
                    refusals = refusals + 1 if refused else 0
                    if refusals == self.max_refusals:
                        await self._set_signed_out(instance, True)
                    cap = self._signed_out_cap if refused else self._backoff_cap
                    backoff = min(backoff, cap)
                    await asyncio.sleep(backoff)
                    backoff *= 2
                    continue
                # Clean return = one successful cycle.
                if instance.failures:
                    logger.info(f"[LISTEN] {name} is listening again")
                if instance.signed_out:
                    await self._set_signed_out(instance, False)
                await self._persist_cursor(instance)
                refusals = 0
                instance.failures = 0
                instance.detail = ""
                backoff = self._backoff_base
                if instance.stop_requested:
                    return
                instance.state = "idle"
                await asyncio.sleep(self._backoff_base)
        except asyncio.CancelledError:
            pass
        finally:
            if instance.stop_requested:
                instance.state = "stopped"

    async def _set_signed_out(self, instance: _Instance, value: bool) -> None:
        """Mark the account in the store; tell the host when it is news."""
        account = (instance.provider_id, instance.identity)
        try:
            news = await asyncio.to_thread(
                self.system.accounts.set_signed_out, *account, value
            )
            instance.signed_out = value
            if news and value:
                logger.warning(f"[LISTEN] {'/'.join(account)} was signed out")
                await self.sink.on_signed_out(*account)
        except Exception as e:
            logger.warning(f"[LISTEN] marking {'/'.join(account)} failed: {e}")

    async def _stop_instance(self, instance: _Instance) -> None:
        instance.stop_requested = True
        try:
            await instance.listener.stop()
        except Exception as e:
            logger.warning(
                f"[LISTEN] stopping {instance.provider_id}/"
                f"{instance.identity} raised: {e}"
            )
        if instance.task is not None and not instance.task.done():
            instance.task.cancel()
            try:
                await instance.task
            except (asyncio.CancelledError, Exception):
                pass
        await self._persist_cursor(instance)
        instance.state = "stopped"

    async def _persist_cursor(self, instance: _Instance) -> None:
        """Write the listener's cursor when it moved since the last write.

        The file write runs in a worker thread: disk writes can stall for
        seconds, and on the event loop that froze every session and the UI.
        The cursor is snapshotted here, on the loop, so the listener can keep
        mutating its own state while the copy is written."""
        try:
            cursor = instance.listener.cursor()
            if cursor is None or cursor == instance.persisted_cursor:
                return
            snapshot = copy.deepcopy(cursor)
            await asyncio.to_thread(
                self.cursors.set, instance.provider_id, instance.identity, snapshot
            )
            instance.persisted_cursor = snapshot
        except Exception as e:
            logger.warning(
                f"[LISTEN] persisting {instance.provider_id}/"
                f"{instance.identity} cursor failed: {e}"
            )
