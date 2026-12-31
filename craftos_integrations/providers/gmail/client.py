# -*- coding: utf-8 -*-
"""Gmail - granular Google integration.

A user can connect just Gmail (without granting Calendar/Drive/YouTube
scopes) by clicking Connect on the Gmail card. The credential is saved
to ``gmail.json``. The "Google Workspace" meta-integration also writes
to this file when it cascades, so they stay interchangeable.

Structure mirrors any single-purpose integration in this package — see
``github/`` for the canonical shape. The Google-specific pieces
(``GoogleCredential``, ``OAuthFlow`` factory, token refresh) live in
``../_google_common.py`` and are shared with the other per-service
integrations (calendar / drive / docs / youtube).
"""

from __future__ import annotations

import asyncio
import base64
import html
import mimetypes
import os
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import timezone
from email import encoders
from email.mime.base import MIMEBase
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, getaddresses
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple

from ... import (
    BasePlatformClient,
    ConfigStore,
    IntegrationSpec,
    PlatformMessage,
    load_config,
    register_client,
)
from ...contracts import SignedOut
from ...helpers import Result, arequest, clip, failure, request as http_request
from ...logger import get_logger
from .._google_common import (
    GoogleApiClientMixin,
    GoogleCredential,
)

logger = get_logger(__name__)

GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1"
POLL_INTERVAL = 5
RETRY_DELAY = 10

# Incoming mail is forwarded to the agent with its body capped at this many
# chars (token cost); a longer body is flagged as PlatformMessage.truncated
# and the agent can read the rest with get_gmail.
_INBOUND_BODY_CHARS = 2000

# Headers worth showing the agent. Everything else Gmail returns under
# format=full is transport/anti-spam machinery (Received chains, ARC-*, DKIM
# signatures, Authentication-Results, SPF, List-Unsubscribe JWTs, Feedback-ID,
# X-* vendor tags) that the agent never acts on but always pays for — it was
# ~55% of every get_gmail payload before this filter. Matched case-insensitively
# because header casing is not guaranteed.
_USEFUL_HEADERS = (
    "from",
    "to",
    "cc",
    "bcc",
    "reply-to",
    "subject",
    "date",
    "message-id",
    "in-reply-to",
    "references",
    "content-type",
)


# Canonical casing for the format=metadata `metadataHeaders` request — the
# same set as _USEFUL_HEADERS, so metadata and full reads return identical
# headers (previously metadata asked for only From/To/Subject/Date, so Cc,
# Reply-To and Message-ID were silently absent).
_METADATA_HEADERS = [
    "From",
    "To",
    "Cc",
    "Bcc",
    "Reply-To",
    "Subject",
    "Date",
    "Message-ID",
    "In-Reply-To",
    "References",
    "Content-Type",
]


def _filter_headers(headers: List[Dict[str, Any]]) -> Dict[str, str]:
    """Reduce Gmail's raw header list to the fields an agent actually uses."""
    return {
        h["name"]: h["value"]
        for h in headers
        if h.get("name", "").lower() in _USEFUL_HEADERS
    }


def _part_charset(part: Dict[str, Any]) -> str:
    """Charset declared on a MIME part's Content-Type header (utf-8 if none)."""
    for h in part.get("headers", []) or []:
        if h.get("name", "").lower() == "content-type":
            for param in h.get("value", "").split(";")[1:]:
                key, _, val = param.strip().partition("=")
                if key.strip().lower() == "charset" and val:
                    return val.strip().strip('"').strip("'")
    return "utf-8"


def _decode_part(part: Dict[str, Any]) -> str:
    """Decode a part's base64url body.

    Gmail hands text bodies back already transcoded to UTF-8 but keeps the
    original Content-Type charset (a Windows-1252 mail's ``=B7`` arrives as
    ``\\xc2\\xb7``), so decoding by the declared charset turns ``·`` into
    ``Â·``. Bytes that are not valid UTF-8 were passed through untranscoded
    and are decoded by the declared charset instead.

    Never raises: an unknown charset or undecodable byte degrades to
    replacement characters instead of failing the whole read.
    """
    data = (part.get("body") or {}).get("data", "")
    if not data:
        return ""
    try:
        raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except Exception:
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode(_part_charset(part), errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


class _HtmlText(HTMLParser):
    """Minimal HTML → readable text: drops script/style/head, breaks lines
    at block elements, keeps link targets."""

    _BLOCK = {
        "br",
        "p",
        "div",
        "tr",
        "li",
        "table",
        "blockquote",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
    }
    _SKIP = {"script", "style", "head", "title"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: List[str] = []
        self._skip = 0
        self._href: Optional[str] = None

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip += 1
        elif tag in self._BLOCK:
            self.out.append("\n")
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            if href.startswith("http"):
                self._href = href

    def handle_endtag(self, tag):
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self._BLOCK:
            self.out.append("\n")
        elif tag == "a" and self._href:
            self.out.append(f" ({self._href})")
            self._href = None

    def handle_data(self, data):
        if not self._skip:
            self.out.append(data)


# Spaces, nbsp, and the zero-width fillers marketing mail pads preheaders
# (and therefore Gmail snippets) with \u2014 pure token waste for the agent.
_SPACE_RUN = re.compile(r"[ \t\u00a0\u034f\u200b\u200c]+")


def _clean_spaces(text: str) -> str:
    return _SPACE_RUN.sub(" ", text).strip()


def clean_snippet(raw: str) -> str:
    """Gmail's ``snippet`` arrives HTML-escaped (``&#39;`` ``&amp;``);
    decode it and collapse filler whitespace."""
    return _clean_spaces(html.unescape(raw or ""))


def _html_to_text(html: str) -> str:
    parser = _HtmlText()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        pass
    lines = [_clean_spaces(ln) for ln in "".join(parser.out).splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _walk_payload(
    payload: Dict[str, Any],
) -> Tuple[Dict[str, str], List[Dict[str, Any]]]:
    """One pass over a ``format=full`` payload: the first decoded
    text/plain + text/html bodies (by mime), and every attachmentId part."""
    texts: Dict[str, str] = {}
    attachments: List[Dict[str, Any]] = []

    def _visit(part: Dict[str, Any]) -> None:
        body = part.get("body", {}) or {}
        mime = part.get("mimeType", "")
        if body.get("attachmentId"):
            attachments.append(
                {
                    "filename": part.get("filename", ""),
                    "attachment_id": body["attachmentId"],
                    "mimeType": mime,
                    "size": body.get("size", 0),
                }
            )
        elif (
            mime in ("text/plain", "text/html")
            and "data" in body
            and not part.get("filename")  # inline-data text attachment
            and mime not in texts
        ):
            texts[mime] = _decode_part(part)
        for nested in part.get("parts", []) or []:
            _visit(nested)

    _visit(payload)
    return texts, attachments


def _readable_body(texts: Dict[str, str]) -> Tuple[str, str]:
    """``(body, body_format)`` from ``_walk_payload`` texts. Prefers the
    plain-text alternative; HTML-only mail (most newsletters/notifications)
    is converted rather than coming back empty."""
    if texts.get("text/plain", "").strip():
        return texts["text/plain"], "text"
    if texts.get("text/html"):
        return _html_to_text(texts["text/html"]), "html_converted"
    return "", "none"


# ----- Outgoing MIME -----

# <img ... src="..."> — group 3 is the src value.
_IMG_SRC = re.compile(r"""(<img\b[^>]*?\bsrc\s*=\s*)(["'])(.*?)\2""", re.I | re.S)
_CID_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


def _attach_files(msg: MIMEMultipart, paths: Optional[List[str]]) -> None:
    """Attach local files as regular attachments (missing paths are skipped)."""
    for file_path in paths or []:
        if not os.path.isfile(file_path):
            continue
        mime_type, _ = mimetypes.guess_type(file_path)
        if mime_type is None:
            mime_type = "application/octet-stream"
        maintype, subtype = mime_type.split("/", 1)
        with open(file_path, "rb") as f:
            part = MIMEBase(maintype, subtype)
            part.set_payload(f.read())
        encoders.encode_base64(part)
        part.add_header(
            "Content-Disposition",
            f'attachment; filename="{os.path.basename(file_path)}"',
        )
        msg.attach(part)


def _parse_addresses(*values: Optional[str]) -> List[Tuple[str, str]]:
    """(display name, address) pairs from address header values.

    A display name may itself contain a comma (``"Doe, John" <j@z.com>``),
    so a header is parsed as RFC 5322, never split on commas.
    """
    return [
        (name, addr) for name, addr in getaddresses([v for v in values if v]) if addr
    ]


def _reply_recipients(
    headers: Dict[str, str],
    self_email: str,
    reply_all: bool,
    cc: Optional[str] = None,
) -> Tuple[str, str]:
    """``(To, Cc)`` header values for a reply, as Gmail's own Reply builds them.

    Reply goes to the original's Reply-To, or its From. A reply to a
    message the account itself sent goes to that message's To recipients.
    Reply all adds the original To recipients to To and keeps the original
    Cc as Cc. The account's own address is removed from the copied
    recipients by exact match, every address appears once (To wins over
    Cc), and the caller's ``cc`` is added to Cc.
    """
    me = (self_email or "").lower()

    def others(value: Optional[str]) -> List[Tuple[str, str]]:
        return [p for p in _parse_addresses(value) if p[1].lower() != me]

    sender = _parse_addresses(headers.get("From"))
    sent_by_me = bool(me) and any(addr.lower() == me for _, addr in sender)
    if sent_by_me:
        # A note to self has no one else on To: the reply goes back to self.
        to = others(headers.get("To")) or sender
    else:
        to = _parse_addresses(headers.get("Reply-To")) or sender
    copied: List[Tuple[str, str]] = []
    if reply_all:
        if not sent_by_me:
            to = to + others(headers.get("To"))
        copied = others(headers.get("Cc"))
    copied = copied + _parse_addresses(cc)

    seen: set = set()

    def unique(pairs: List[Tuple[str, str]]) -> str:
        out = []
        for name, addr in pairs:
            if addr.lower() not in seen:
                seen.add(addr.lower())
                out.append(formataddr((name, addr)))
        return ", ".join(out)

    to_header = unique(to)
    return to_header, unique(copied)


def _src_to_path(src: str) -> str:
    """An ``<img src>`` value as a local path (``file://`` URLs decoded)."""
    if src.lower().startswith("file:"):
        return urllib.request.url2pathname(urllib.parse.urlparse(src).path)
    return src


def _build_message(
    body: str,
    *,
    as_html: bool = False,
    inline_images: Optional[List[str]] = None,
    attachments: Optional[List[str]] = None,
) -> MIMEMultipart:
    """The MIME tree every outgoing mail (send / reply / draft) is built on.

    A plain-text body with no images stays a single text/plain part. HTML,
    or any inline image, gives::

        mixed
        ├── related                 (only with inline images)
        │   ├── alternative
        │   │   ├── text/plain      (derived from the HTML)
        │   │   └── text/html
        │   └── image/* parts       (Content-ID, disposition inline)
        └── attachments

    Inline images come from ``inline_images`` and from any HTML ``<img src>``
    naming a local file. Each is served as ``cid:<file name>``: an
    ``<img src>`` holding the image's path or file name is rewritten to its
    cid, and an image the HTML never references is appended below the body
    so it still renders inline. A missing or non-image file raises
    ValueError — not sending beats sending a mail with a broken picture.
    """
    if isinstance(inline_images, str):  # a lone path instead of a list
        inline_images = [inline_images]
    msg = MIMEMultipart()
    if not as_html and not inline_images:
        msg.attach(MIMEText(body, "plain"))
        _attach_files(msg, attachments)
        return msg

    html_body = (
        body
        if as_html
        else "<div>" + html.escape(body).replace("\n", "<br>\n") + "</div>"
    )

    # normalized path -> (path, cid), in embed order; aliases maps the names
    # a "cid:" reference may use (cid, raw file name) to the cid.
    images: Dict[str, Tuple[str, str]] = {}
    aliases: Dict[str, str] = {}

    def _embed(path: str) -> str:
        key = os.path.normcase(os.path.abspath(path))
        if key in images:
            return images[key][1]
        if not os.path.isfile(path):
            raise ValueError(f"Inline image not found: {path}")
        mime_type, _ = mimetypes.guess_type(path)
        if not (mime_type or "").startswith("image/"):
            raise ValueError(f"Inline image is not an image file: {path}")
        name = os.path.basename(path)
        stem, ext = os.path.splitext(_CID_UNSAFE.sub("_", name))
        cid, n = stem + ext, 2
        while cid in aliases.values():
            cid, n = f"{stem}-{n}{ext}", n + 1
        images[key] = (path, cid)
        aliases.setdefault(cid, cid)
        aliases.setdefault(name, cid)
        return cid

    for path in inline_images or []:
        _embed(path)

    referenced: set = set()

    def _rewrite(m: re.Match) -> str:
        src = html.unescape(m.group(3)).strip()
        if src.lower().startswith("cid:"):
            cid = aliases.get(urllib.parse.unquote(src[4:]))
        else:
            path = _src_to_path(src)
            cid = _embed(path) if os.path.isfile(path) else None
        if cid is None:
            return m.group(0)
        referenced.add(cid)
        return f"{m.group(1)}{m.group(2)}cid:{cid}{m.group(2)}"

    html_body = _IMG_SRC.sub(_rewrite, html_body)

    unplaced = "".join(
        f'<div><img src="cid:{cid}" alt="{cid}"></div>'
        for _, cid in images.values()
        if cid not in referenced
    )
    if unplaced:
        close = html_body.lower().rfind("</body>")
        html_body = (
            html_body[:close] + unplaced + html_body[close:]
            if close >= 0
            else html_body + unplaced
        )

    # utf-8 → base64 bodies, so long HTML lines never break the 998-char limit.
    alternative = MIMEMultipart("alternative")
    plain = _html_to_text(html_body) if as_html else body
    alternative.attach(MIMEText(plain, "plain", "utf-8"))
    alternative.attach(MIMEText(html_body, "html", "utf-8"))

    if images:
        related = MIMEMultipart("related")
        related.attach(alternative)
        for path, cid in images.values():
            subtype = mimetypes.guess_type(path)[0].split("/", 1)[1]
            with open(path, "rb") as f:
                part = MIMEImage(f.read(), _subtype=subtype)
            part.add_header("Content-ID", f"<{cid}>")
            part.add_header(
                "Content-Disposition", "inline", filename=os.path.basename(path)
            )
            related.attach(part)
        msg.attach(related)
    else:
        msg.attach(alternative)

    _attach_files(msg, attachments)
    return msg


GMAIL = IntegrationSpec(
    name="gmail",
    cred_class=GoogleCredential,
    cred_file="gmail.json",
    platform_id="gmail",
)


@dataclass
class GmailConfig:
    """Runtime knobs persisted to ``gmail_config.json``."""

    # When True (default), every new INBOX message is forwarded to the
    # agent as a PlatformMessage. When False, the listener still polls
    # Gmail history (so send/read REST methods stay live) but does not
    # dispatch incoming emails to the agent - Gmail becomes effectively
    # send-only.
    process_incoming: bool = True


def _gmail_config_file() -> str:
    """``gmail.json`` → ``gmail_config.json``."""
    stem = GMAIL.cred_file
    return (stem[:-5] if stem.endswith(".json") else stem) + "_config.json"


@register_client
class GmailClient(GoogleApiClientMixin, BasePlatformClient):
    # Mixin first so its concrete ``has_credentials`` / ``_load`` / token
    # methods satisfy ``BasePlatformClient``'s abstract slots. See
    # ``_google_common.py`` for the rationale.
    spec = GMAIL
    PLATFORM_ID = GMAIL.platform_id

    def __init__(self):
        super().__init__()
        self._cred: Optional[GoogleCredential] = None
        self._poll_task: Optional[asyncio.Task] = None
        self._history_id: Optional[str] = None
        self._seen_message_ids: set = set()

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Result:
        return self.send_email(
            to=recipient, subject=kwargs.get("subject", ""), body=text
        )

    @property
    def supports_listening(self) -> bool:
        return True

    async def start_listening(self, callback) -> None:
        if self._listening:
            return
        self._message_callback = callback
        self._load()

        try:
            profile = await self._async_get_profile()
            self._history_id = profile.get("historyId")
            logger.info(
                f"[GMAIL] profile: {profile.get('emailAddress')}, historyId: {self._history_id}"
            )
        except Exception as e:
            raise RuntimeError(f"Failed to connect to Gmail: {e}")

        self._listening = True
        self._poll_task = asyncio.create_task(self._poll_loop())

    async def stop_listening(self) -> None:
        if not self._listening:
            return
        self._listening = False
        if self._poll_task and not self._poll_task.done():
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
        self._poll_task = None

    # ----- Listener internals -----

    async def _async_get_profile(self) -> Dict[str, Any]:
        result = await arequest(
            "GET",
            f"{GMAIL_API_BASE}/users/me/profile",
            headers=await self._async_auth_header(),
            expected=(200,),
        )
        if "error" in result:
            error = failure(result)
            if isinstance(error, SignedOut):
                # A renewed token is used by the next try.
                await asyncio.to_thread(self.refresh_access_token)
            raise error
        return result["result"]

    async def _poll_loop(self) -> None:
        while self._listening:
            try:
                await self._check_history()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[GMAIL] Poll error: {e}")
                if "404" in str(e) or "historyId" in str(e).lower():
                    try:
                        profile = await self._async_get_profile()
                        self._history_id = profile.get("historyId")
                    except Exception:
                        pass
                await asyncio.sleep(RETRY_DELAY)
                if isinstance(e, SignedOut):
                    self._listening = False  # start() checks the login next
                continue
            await asyncio.sleep(POLL_INTERVAL)

    async def _check_history(self) -> None:
        if not self._history_id:
            return
        result = await arequest(
            "GET",
            f"{GMAIL_API_BASE}/users/me/history",
            headers=await self._async_auth_header(),
            params={
                "startHistoryId": self._history_id,
                "historyTypes": "messageAdded",
                "labelId": "INBOX",
            },
            expected=(200,),
        )
        if "error" in result:
            if "404" in result["error"]:
                raise RuntimeError("historyId expired (404)")
            raise failure(result)

        data = result["result"] or {}
        new_history_id = data.get("historyId")
        if new_history_id:
            self._history_id = new_history_id

        new_msg_ids = []
        for record in data.get("history", []):
            for added in record.get("messagesAdded", []):
                msg = added.get("message", {})
                msg_id = msg.get("id", "")
                if (
                    msg_id
                    and "INBOX" in msg.get("labelIds", [])
                    and msg_id not in self._seen_message_ids
                ):
                    new_msg_ids.append(msg_id)
                    self._seen_message_ids.add(msg_id)

        if len(self._seen_message_ids) > 500:
            self._seen_message_ids = set(list(self._seen_message_ids)[-200:])

        for msg_id in new_msg_ids:
            try:
                await self._fetch_and_dispatch(msg_id)
            except Exception as e:
                logger.debug(f"[GMAIL] Error processing message {msg_id}: {e}")

    async def _fetch_and_dispatch(self, msg_id: str) -> None:
        cfg = (
            await asyncio.to_thread(load_config, _gmail_config_file(), GmailConfig)
            or GmailConfig()
        )
        if not cfg.process_incoming:
            return

        # format=full + a fields partial-response mask: headers plus the
        # parts skeleton with inline body data (the text/plain + text/html
        # bodies we read; part headers carry their charset). Attachment bytes never come inline — those parts
        # carry only an attachmentId — so the response stays the size of
        # the text. The body, not `snippet`, is what we forward: the snippet
        # is an HTML-escaped ~200-char preview (issue #444). Quota cost is
        # flat regardless of format. Three explicit nesting levels cover
        # mixed / mixed-inside-signed / one spare.
        _part_sel = "partId,mimeType,filename,headers,body(attachmentId,size,data)"
        result = await arequest(
            "GET",
            f"{GMAIL_API_BASE}/users/me/messages/{msg_id}",
            headers=await self._async_auth_header(),
            params=[
                ("format", "full"),
                (
                    "fields",
                    "id,threadId,labelIds,historyId,payload(mimeType,headers,"
                    "body(size,data),"
                    f"parts({_part_sel},parts({_part_sel},parts({_part_sel}))))",
                ),
            ],
            expected=(200,),
        )
        if "error" in result:
            return

        msg = result["result"]
        headers = {
            h["name"]: h["value"] for h in msg.get("payload", {}).get("headers", [])
        }
        from_header = headers.get("From", "")
        subject = headers.get("Subject", "(no subject)")
        texts, _ = _walk_payload(msg.get("payload", {}) or {})
        body, truncated = clip(_readable_body(texts)[0].strip(), _INBOUND_BODY_CHARS)

        sender_name = from_header
        sender_email = from_header
        if "<" in from_header and ">" in from_header:
            parts = from_header.rsplit("<", 1)
            sender_name = parts[0].strip().strip('"')
            sender_email = parts[1].rstrip(">").strip()
        # The host's sender list (Settings > Security > Channels).
        if not ConfigStore.extras.get("email_sender_allowed", lambda _a: True)(
            sender_email
        ):
            return

        cred = self._load()
        if sender_email.lower() == (cred.email or "").lower():
            return

        timestamp = None
        try:
            from email.utils import parsedate_to_datetime

            timestamp = parsedate_to_datetime(headers.get("Date", ""))
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=timezone.utc)
        except Exception:
            pass

        text = f"Subject: {subject}\n{body}" if body else f"Subject: {subject}"

        # Real attachments carry a non-empty filename + attachmentId
        # (Gmail's own paperclip heuristic); nameless attachmentId parts
        # are inline images. Same semantics get_email already reports.
        attachments: list = []

        def _collect(parts: Any) -> None:
            for p in parts or []:
                body = p.get("body") or {}
                if body.get("attachmentId") and p.get("filename"):
                    att: Dict[str, Any] = {
                        "kind": "document",
                        "id": body["attachmentId"],
                        "name": p["filename"],
                        "extra": {"message_id": msg_id},
                    }
                    if p.get("mimeType"):
                        att["mime"] = p["mimeType"]
                    if body.get("size"):
                        att["size"] = body["size"]
                    attachments.append(att)
                _collect(p.get("parts"))

        _collect(msg.get("payload", {}).get("parts"))

        if self._message_callback:
            await self._message_callback(
                PlatformMessage(
                    platform=self.spec.platform_id,
                    sender_id=sender_email,
                    sender_name=sender_name or sender_email,
                    text=text,
                    channel_id=msg.get("threadId", ""),
                    message_id=msg_id,
                    timestamp=timestamp,
                    raw=msg,
                    attachments=attachments,
                    truncated=truncated,
                )
            )

    # ----- REST methods -----

    @staticmethod
    def _encode_email(
        to_email: str,
        from_email: str,
        subject: str,
        body: str,
        attachments: Optional[List[str]] = None,
        html: bool = False,
        inline_images: Optional[List[str]] = None,
        cc: Optional[str] = None,
        bcc: Optional[str] = None,
    ) -> str:
        msg = _build_message(
            body, as_html=html, inline_images=inline_images, attachments=attachments
        )
        msg["to"] = to_email
        msg["from"] = from_email
        msg["subject"] = subject
        if cc:
            msg["cc"] = cc
        if bcc:
            msg["bcc"] = bcc
        return base64.urlsafe_b64encode(msg.as_bytes()).decode()

    def send_email(
        self,
        to: Optional[str] = None,
        subject: str = "",
        body: str = "",
        from_email: Optional[str] = None,
        attachments: Optional[List[str]] = None,
        html: bool = False,
        inline_images: Optional[List[str]] = None,
        cc: Optional[str] = None,
        bcc: Optional[str] = None,
    ) -> Result:
        cred = self._load()
        sender = from_email or cred.email
        # No recipient = the account owner. Callers reaching "the user" (a
        # Agent App's daily digest, an agent self-notification) should never
        # need to know or store the user's address — identity is CraftBot's.
        recipient = to or cred.email
        try:
            raw = self._encode_email(
                recipient,
                sender,
                subject,
                body,
                attachments,
                html,
                inline_images,
                cc=cc,
                bcc=bcc,
            )
        except ValueError as e:
            return {"error": str(e)}
        return http_request(
            "POST",
            f"{GMAIL_API_BASE}/users/me/messages/send",
            headers=self._headers(),
            json={"raw": raw},
            expected=(200,),
        )

    def list_emails(self, n: int = 5, unread_only: bool = True) -> Result:
        params: Dict[str, Any] = {"maxResults": n, "labelIds": ["INBOX"]}
        if unread_only:
            params["q"] = "is:unread"
        return http_request(
            "GET",
            f"{GMAIL_API_BASE}/users/me/messages",
            headers=self._auth_header(),
            params=params,
            expected=(200,),
            transform=lambda d: d.get("messages", []),
        )

    def get_email(self, message_id: str, full_body: bool = False) -> Result:
        format_type = "full" if full_body else "metadata"

        def _shape(msg):
            labels = msg.get("labelIds", []) or []
            email_info: Dict[str, Any] = {
                "id": msg.get("id"),
                "threadId": msg.get("threadId"),
                # Label state is the only place Gmail exposes read/unread,
                # inbox/archive, starred, category — dropping it left the
                # agent unable to answer "is this unread?".
                "labelIds": labels,
                "unread": "UNREAD" in labels,
                # Server receive time (epoch ms) — unlike the Date header it is
                # always present and not set by the sender.
                "internalDate": msg.get("internalDate"),
                "sizeEstimate": msg.get("sizeEstimate"),
                "snippet": clean_snippet(msg.get("snippet", "")),
                # The `metadataHeaders` request param is honoured ONLY for
                # format=metadata — with format=full (full_body=True) Gmail returns
                # the entire raw MIME header block. That is ~55% of the payload and
                # 100% noise to the agent: Received chains, ARC-Seal /
                # ARC-Message-Signature / DKIM-Signature base64 blobs,
                # Authentication-Results, List-Unsubscribe JWTs, Feedback-ID. Filter
                # here so both formats return the same small, useful header set.
                "headers": _filter_headers(msg.get("payload", {}).get("headers", [])),
            }
            if full_body:
                texts, attachments = _walk_payload(msg.get("payload", {}) or {})
                email_info["body"], email_info["body_format"] = _readable_body(texts)
                email_info["attachments"] = attachments
            return email_info

        return http_request(
            "GET",
            f"{GMAIL_API_BASE}/users/me/messages/{message_id}",
            headers=self._auth_header(),
            params={
                "format": format_type,
                "metadataHeaders": _METADATA_HEADERS,
            },
            expected=(200,),
            transform=_shape,
        )

    def read_top_emails(self, n: int = 5, full_body: bool = False) -> Result:
        listing = self.list_emails(n=n, unread_only=False)
        if "error" in listing:
            return listing
        emails: List[Dict[str, Any]] = []
        for msg in listing.get("result", []):
            detail = self.get_email(msg["id"], full_body=full_body)
            emails.append(
                detail.get("result", detail) if "error" not in detail else detail
            )
        return {"ok": True, "result": emails}

    # ----- Messages: search / modify / trash / untrash / delete / batch -----

    def search_messages(
        self,
        query: str,
        max_results: int = 25,
        label_ids: Optional[List[str]] = None,
        include_spam_trash: bool = False,
    ) -> Result:
        """Search messages by Gmail's q syntax (e.g. 'from:alice subject:invoice newer_than:7d')."""
        params: Dict[str, Any] = {
            "q": query,
            "maxResults": max_results,
            "includeSpamTrash": str(include_spam_trash).lower(),
        }
        if label_ids:
            params["labelIds"] = label_ids
        return http_request(
            "GET",
            f"{GMAIL_API_BASE}/users/me/messages",
            headers=self._auth_header(),
            params=params,
            expected=(200,),
            transform=lambda d: {
                "messages": d.get("messages", []),
                "resultSizeEstimate": d.get("resultSizeEstimate", 0),
            },
        )

    def modify_message_labels(
        self,
        message_id: str,
        add_label_ids: Optional[List[str]] = None,
        remove_label_ids: Optional[List[str]] = None,
    ) -> Result:
        payload: Dict[str, Any] = {}
        if add_label_ids:
            payload["addLabelIds"] = add_label_ids
        if remove_label_ids:
            payload["removeLabelIds"] = remove_label_ids
        return http_request(
            "POST",
            f"{GMAIL_API_BASE}/users/me/messages/{message_id}/modify",
            headers=self._headers(),
            json=payload,
            expected=(200,),
            transform=lambda d: {"id": d.get("id"), "labelIds": d.get("labelIds", [])},
        )

    def trash_message(self, message_id: str) -> Result:
        return http_request(
            "POST",
            f"{GMAIL_API_BASE}/users/me/messages/{message_id}/trash",
            headers=self._auth_header(),
            expected=(200,),
            transform=lambda d: {"id": d.get("id"), "trashed": True},
        )

    def untrash_message(self, message_id: str) -> Result:
        return http_request(
            "POST",
            f"{GMAIL_API_BASE}/users/me/messages/{message_id}/untrash",
            headers=self._auth_header(),
            expected=(200,),
            transform=lambda d: {"id": d.get("id"), "trashed": False},
        )

    def batch_modify_messages(
        self,
        message_ids: List[str],
        add_label_ids: Optional[List[str]] = None,
        remove_label_ids: Optional[List[str]] = None,
    ) -> Result:
        payload: Dict[str, Any] = {"ids": message_ids}
        if add_label_ids:
            payload["addLabelIds"] = add_label_ids
        if remove_label_ids:
            payload["removeLabelIds"] = remove_label_ids
        return http_request(
            "POST",
            f"{GMAIL_API_BASE}/users/me/messages/batchModify",
            headers=self._headers(),
            json=payload,
            expected=(204,),
            transform=lambda _d: {"modified": len(message_ids)},
        )

    # ----- Reply / forward (build proper RFC 2822 message and send via threadId) -----

    def _fetch_reply_headers(self, message_id: str) -> Dict[str, str]:
        """Fetch original message metadata + Message-ID/Subject/From headers."""
        result = http_request(
            "GET",
            f"{GMAIL_API_BASE}/users/me/messages/{message_id}",
            headers=self._auth_header(),
            params=[
                ("format", "metadata"),
                ("metadataHeaders", "From"),
                ("metadataHeaders", "To"),
                ("metadataHeaders", "Cc"),
                ("metadataHeaders", "Reply-To"),
                ("metadataHeaders", "Subject"),
                ("metadataHeaders", "Message-ID"),
                ("metadataHeaders", "References"),
            ],
            expected=(200,),
        )
        if "error" in result:
            return {"_error": result["error"], "_thread_id": ""}
        data = result["result"]
        headers = {
            h["name"]: h["value"] for h in data.get("payload", {}).get("headers", [])
        }
        headers["_thread_id"] = data.get("threadId", "")
        return headers

    def reply_to_message(
        self,
        message_id: str,
        body: str,
        reply_all: bool = False,
        attachments: Optional[List[str]] = None,
        html: bool = False,
        inline_images: Optional[List[str]] = None,
        cc: Optional[str] = None,
        bcc: Optional[str] = None,
    ) -> Result:
        try:
            msg = _build_message(
                body, as_html=html, inline_images=inline_images, attachments=attachments
            )
        except ValueError as e:
            return {"error": str(e)}
        info = self._fetch_reply_headers(message_id)
        if info.get("_error"):
            return {"error": info["_error"]}
        cred = self._load()

        orig_subject = info.get("Subject", "")
        reply_subject = (
            orig_subject
            if orig_subject.lower().startswith("re:")
            else f"Re: {orig_subject}"
        )
        msg_id_hdr = info.get("Message-ID") or info.get("Message-Id", "")
        references = info.get("References", "")
        thread_id = info["_thread_id"]

        to_header, cc_header = _reply_recipients(info, cred.email, reply_all, cc)

        msg["to"] = to_header
        msg["from"] = cred.email
        msg["subject"] = reply_subject
        if cc_header:
            msg["cc"] = cc_header
        if bcc:
            msg["bcc"] = bcc
        if msg_id_hdr:
            msg["In-Reply-To"] = msg_id_hdr
            msg["References"] = (
                (references + " " + msg_id_hdr).strip() if references else msg_id_hdr
            )

        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        payload: Dict[str, Any] = {"raw": raw}
        if thread_id:
            payload["threadId"] = thread_id
        return http_request(
            "POST",
            f"{GMAIL_API_BASE}/users/me/messages/send",
            headers=self._headers(),
            json=payload,
            expected=(200,),
            # The recipients are computed here (Reply-To, reply all, self
            # removed), so the result tells the agent who actually got it.
            transform=lambda d: {
                "id": d.get("id"),
                "threadId": d.get("threadId"),
                "replied_to": message_id,
                "to": to_header,
                **({"cc": cc_header} if cc_header else {}),
                **({"bcc": bcc} if bcc else {}),
            },
        )

    def _fetch_full_message(self, message_id: str) -> Dict[str, Any]:
        """Full original message for forward composition: all headers, the
        decoded text/html bodies, and attachment part references.

        ``_fetch_reply_headers`` deliberately stays metadata-only (replies
        never quote the original); forwarding MUST carry the original
        content, which is exactly what this fetch provides.
        """
        result = http_request(
            "GET",
            f"{GMAIL_API_BASE}/users/me/messages/{message_id}",
            headers=self._auth_header(),
            params={"format": "full"},
            expected=(200,),
        )
        if "error" in result:
            return {"_error": result["error"]}
        data = result["result"]
        out: Dict[str, Any] = {
            "headers": {
                h["name"]: h["value"]
                for h in data.get("payload", {}).get("headers", [])
            },
            "_thread_id": data.get("threadId", ""),
            "text_body": "",
            "html_body": "",
            "attachments": [],
        }

        def _walk(parts):
            for part in parts:
                body = part.get("body", {})
                mime = part.get("mimeType", "")
                if body.get("attachmentId") and part.get("filename"):
                    out["attachments"].append(
                        {
                            "filename": part.get("filename", ""),
                            "attachment_id": body["attachmentId"],
                            "mimeType": mime or "application/octet-stream",
                        }
                    )
                elif mime == "text/plain" and "data" in body and not out["text_body"]:
                    out["text_body"] = _decode_part(part)
                elif mime == "text/html" and "data" in body and not out["html_body"]:
                    out["html_body"] = _decode_part(part)
                if part.get("parts"):
                    _walk(part["parts"])

        payload = data.get("payload", {})
        if payload.get("parts"):
            _walk(payload["parts"])
        elif "data" in payload.get("body", {}):
            if payload.get("mimeType") == "text/html":
                out["html_body"] = _decode_part(payload)
            else:
                out["text_body"] = _decode_part(payload)
        return out

    def forward_message(
        self,
        message_id: str,
        to: str,
        body: str = "",
        attachments: Optional[List[str]] = None,
        cc: Optional[str] = None,
        bcc: Optional[str] = None,
    ) -> Result:
        info = self._fetch_full_message(message_id)
        if info.get("_error"):
            return {"error": info["_error"]}
        cred = self._load()

        hdrs = info["headers"]
        orig_subject = hdrs.get("Subject", "")
        fwd_subject = (
            orig_subject
            if orig_subject.lower().startswith("fwd:")
            else f"Fwd: {orig_subject}"
        )
        thread_id = info["_thread_id"]

        msg = MIMEMultipart()
        msg["to"] = to
        msg["from"] = cred.email
        msg["subject"] = fwd_subject
        if cc:
            msg["cc"] = cc
        if bcc:
            msg["bcc"] = bcc

        # Quoted original: standard Gmail-style forwarded block after the
        # (optional) intro text. Prefer the text body; an HTML-only original
        # is forwarded as HTML so its content isn't lost.
        fwd_header_lines = [
            "---------- Forwarded message ----------",
            f"From: {hdrs.get('From', '')}",
            f"Date: {hdrs.get('Date', '')}",
            f"Subject: {orig_subject}",
            f"To: {hdrs.get('To', '')}",
        ]
        if hdrs.get("Cc"):
            fwd_header_lines.append(f"Cc: {hdrs['Cc']}")
        if info["text_body"] or not info["html_body"]:
            text = (
                (f"{body}\n\n" if body else "")
                + "\n".join(fwd_header_lines)
                + f"\n\n{info['text_body']}"
            )
            msg.attach(MIMEText(text, "plain"))
        else:
            import html as _html

            html_parts = (
                (f"<p>{_html.escape(body)}</p>" if body else "")
                + "<div>"
                + "<br>".join(_html.escape(line) for line in fwd_header_lines)
                + "</div><br>"
                + info["html_body"]
            )
            msg.attach(MIMEText(html_parts, "html"))

        # Re-attach the original message's attachments (best-effort: a
        # fetch failure skips that file and is reported in the result).
        skipped: List[str] = []
        for att in info["attachments"]:
            fetched = http_request(
                "GET",
                f"{GMAIL_API_BASE}/users/me/messages/{message_id}"
                f"/attachments/{att['attachment_id']}",
                headers=self._auth_header(),
                expected=(200,),
            )
            data_b64 = (
                (fetched.get("result") or {}).get("data", "")
                if "error" not in fetched
                else ""
            )
            if not data_b64:
                logger.warning(
                    f"[GMAIL] forward: could not fetch attachment "
                    f"'{att['filename']}' — skipped"
                )
                skipped.append(att["filename"])
                continue
            maintype, _, subtype = (
                att["mimeType"] or "application/octet-stream"
            ).partition("/")
            part = MIMEBase(maintype or "application", subtype or "octet-stream")
            part.set_payload(base64.urlsafe_b64decode(data_b64.encode("ASCII")))
            encoders.encode_base64(part)
            part.add_header(
                "Content-Disposition",
                f'attachment; filename="{att["filename"]}"',
            )
            msg.attach(part)

        _attach_files(msg, attachments)

        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        payload: Dict[str, Any] = {"raw": raw}
        if thread_id:
            payload["threadId"] = thread_id
        return http_request(
            "POST",
            f"{GMAIL_API_BASE}/users/me/messages/send",
            headers=self._headers(),
            json=payload,
            expected=(200,),
            transform=lambda d: {
                "id": d.get("id"),
                "threadId": d.get("threadId"),
                "forwarded": message_id,
                "to": to,
                **({"cc": cc} if cc else {}),
                **({"skipped_attachments": skipped} if skipped else {}),
            },
        )

    # ----- Threads -----

    def list_threads(
        self,
        query: Optional[str] = None,
        label_ids: Optional[List[str]] = None,
        max_results: int = 25,
    ) -> Result:
        params: Dict[str, Any] = {"maxResults": max_results}
        if query:
            params["q"] = query
        if label_ids:
            params["labelIds"] = label_ids
        return http_request(
            "GET",
            f"{GMAIL_API_BASE}/users/me/threads",
            headers=self._auth_header(),
            params=params,
            expected=(200,),
            transform=lambda d: {
                "threads": d.get("threads", []),
                "resultSizeEstimate": d.get("resultSizeEstimate", 0),
            },
        )

    def get_thread(self, thread_id: str, fmt: str = "metadata") -> Result:
        return http_request(
            "GET",
            f"{GMAIL_API_BASE}/users/me/threads/{thread_id}",
            headers=self._auth_header(),
            params={"format": fmt},
            expected=(200,),
        )

    def modify_thread_labels(
        self,
        thread_id: str,
        add_label_ids: Optional[List[str]] = None,
        remove_label_ids: Optional[List[str]] = None,
    ) -> Result:
        payload: Dict[str, Any] = {}
        if add_label_ids:
            payload["addLabelIds"] = add_label_ids
        if remove_label_ids:
            payload["removeLabelIds"] = remove_label_ids
        return http_request(
            "POST",
            f"{GMAIL_API_BASE}/users/me/threads/{thread_id}/modify",
            headers=self._headers(),
            json=payload,
            expected=(200,),
            transform=lambda d: {
                "id": d.get("id"),
                "messages": len(d.get("messages", [])),
            },
        )

    def trash_thread(self, thread_id: str) -> Result:
        return http_request(
            "POST",
            f"{GMAIL_API_BASE}/users/me/threads/{thread_id}/trash",
            headers=self._auth_header(),
            expected=(200,),
            transform=lambda d: {"id": d.get("id"), "trashed": True},
        )

    def untrash_thread(self, thread_id: str) -> Result:
        return http_request(
            "POST",
            f"{GMAIL_API_BASE}/users/me/threads/{thread_id}/untrash",
            headers=self._auth_header(),
            expected=(200,),
            transform=lambda d: {"id": d.get("id"), "trashed": False},
        )

    # ----- Drafts -----

    def list_drafts(self, max_results: int = 25, query: Optional[str] = None) -> Result:
        params: Dict[str, Any] = {"maxResults": max_results}
        if query:
            params["q"] = query
        return http_request(
            "GET",
            f"{GMAIL_API_BASE}/users/me/drafts",
            headers=self._auth_header(),
            params=params,
            expected=(200,),
            transform=lambda d: {"drafts": d.get("drafts", [])},
        )

    def get_draft(self, draft_id: str, fmt: str = "metadata") -> Result:
        return http_request(
            "GET",
            f"{GMAIL_API_BASE}/users/me/drafts/{draft_id}",
            headers=self._auth_header(),
            params={"format": fmt},
            expected=(200,),
        )

    def create_draft(
        self,
        to: str,
        subject: str,
        body: str,
        cc: Optional[str] = None,
        bcc: Optional[str] = None,
        attachments: Optional[List[str]] = None,
        html: bool = False,
        inline_images: Optional[List[str]] = None,
    ) -> Result:
        cred = self._load()
        try:
            msg = _build_message(
                body, as_html=html, inline_images=inline_images, attachments=attachments
            )
        except ValueError as e:
            return {"error": str(e)}
        msg["to"] = to
        msg["from"] = cred.email
        msg["subject"] = subject
        if cc:
            msg["cc"] = cc
        if bcc:
            msg["bcc"] = bcc

        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        return http_request(
            "POST",
            f"{GMAIL_API_BASE}/users/me/drafts",
            headers=self._headers(),
            json={"message": {"raw": raw}},
            expected=(200,),
            transform=lambda d: {
                "id": d.get("id"),
                "message_id": d.get("message", {}).get("id"),
            },
        )

    def update_draft(
        self,
        draft_id: str,
        to: str,
        subject: str,
        body: str,
        cc: Optional[str] = None,
        bcc: Optional[str] = None,
        attachments: Optional[List[str]] = None,
        html: bool = False,
        inline_images: Optional[List[str]] = None,
    ) -> Result:
        """Replaces the draft content (PUT)."""
        cred = self._load()
        try:
            msg = _build_message(
                body, as_html=html, inline_images=inline_images, attachments=attachments
            )
        except ValueError as e:
            return {"error": str(e)}
        msg["to"] = to
        msg["from"] = cred.email
        msg["subject"] = subject
        if cc:
            msg["cc"] = cc
        if bcc:
            msg["bcc"] = bcc

        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        return http_request(
            "PUT",
            f"{GMAIL_API_BASE}/users/me/drafts/{draft_id}",
            headers=self._headers(),
            json={"message": {"raw": raw}},
            expected=(200,),
            transform=lambda d: {"id": d.get("id")},
        )

    def send_draft(self, draft_id: str) -> Result:
        return http_request(
            "POST",
            f"{GMAIL_API_BASE}/users/me/drafts/send",
            headers=self._headers(),
            json={"id": draft_id},
            expected=(200,),
            transform=lambda d: {
                "sent": True,
                "message_id": d.get("id"),
                "draft_id": draft_id,
            },
        )

    def delete_draft(self, draft_id: str) -> Result:
        return http_request(
            "DELETE",
            f"{GMAIL_API_BASE}/users/me/drafts/{draft_id}",
            headers=self._auth_header(),
            expected=(204,),
            transform=lambda _d: {"deleted": True, "draft_id": draft_id},
        )

    # ----- Labels -----

    def list_labels(self) -> Result:
        return http_request(
            "GET",
            f"{GMAIL_API_BASE}/users/me/labels",
            headers=self._auth_header(),
            expected=(200,),
            transform=lambda d: {
                "labels": [
                    {
                        "id": lbl.get("id"),
                        "name": lbl.get("name"),
                        "type": lbl.get("type"),
                        "messageListVisibility": lbl.get("messageListVisibility"),
                        "labelListVisibility": lbl.get("labelListVisibility"),
                    }
                    for lbl in d.get("labels", [])
                ]
            },
        )

    def get_label(self, label_id: str) -> Result:
        return http_request(
            "GET",
            f"{GMAIL_API_BASE}/users/me/labels/{label_id}",
            headers=self._auth_header(),
            expected=(200,),
        )

    def create_label(
        self,
        name: str,
        label_list_visibility: str = "labelShow",
        message_list_visibility: str = "show",
        background_color: Optional[str] = None,
        text_color: Optional[str] = None,
    ) -> Result:
        payload: Dict[str, Any] = {
            "name": name,
            "labelListVisibility": label_list_visibility,
            "messageListVisibility": message_list_visibility,
        }
        if background_color and text_color:
            payload["color"] = {
                "backgroundColor": background_color,
                "textColor": text_color,
            }
        return http_request(
            "POST",
            f"{GMAIL_API_BASE}/users/me/labels",
            headers=self._headers(),
            json=payload,
            expected=(200,),
            transform=lambda d: {"id": d.get("id"), "name": d.get("name")},
        )

    def update_label(
        self,
        label_id: str,
        name: Optional[str] = None,
        label_list_visibility: Optional[str] = None,
        message_list_visibility: Optional[str] = None,
        background_color: Optional[str] = None,
        text_color: Optional[str] = None,
    ) -> Result:
        payload: Dict[str, Any] = {}
        if name is not None:
            payload["name"] = name
        if label_list_visibility is not None:
            payload["labelListVisibility"] = label_list_visibility
        if message_list_visibility is not None:
            payload["messageListVisibility"] = message_list_visibility
        if background_color and text_color:
            payload["color"] = {
                "backgroundColor": background_color,
                "textColor": text_color,
            }
        return http_request(
            "PATCH",
            f"{GMAIL_API_BASE}/users/me/labels/{label_id}",
            headers=self._headers(),
            json=payload,
            expected=(200,),
            transform=lambda d: {"id": d.get("id"), "name": d.get("name")},
        )

    def delete_label(self, label_id: str) -> Result:
        return http_request(
            "DELETE",
            f"{GMAIL_API_BASE}/users/me/labels/{label_id}",
            headers=self._auth_header(),
            expected=(204,),
            transform=lambda _d: {"deleted": True, "label_id": label_id},
        )

    # ----- Attachments -----

    def download_attachment(
        self,
        message_id: str,
        attachment_id: str,
        save_to: str,
        filename: Optional[str] = None,
    ) -> Result:
        """Download an attachment to a local path. Decodes Gmail's urlsafe base64 data."""
        import os as _os

        result = http_request(
            "GET",
            f"{GMAIL_API_BASE}/users/me/messages/{message_id}/attachments/{attachment_id}",
            headers=self._auth_header(),
            expected=(200,),
        )

        data_preview = (result.get("result") or {}).get("data", "")
        logger.info(f"DOWNLOAD ATTACHMENT: Result - {result}, data_b64: {data_preview}")

        if "error" in result:
            return result
        data_b64 = (result.get("result") or {}).get("data", "")
        if not data_b64:
            return {"error": "Attachment had no data field"}
        try:
            save_to = _os.path.abspath(save_to)
            if _os.path.isdir(save_to):
                fname = filename or f"attachment_{attachment_id[:8]}.bin"
                save_to = _os.path.join(save_to, fname)
            parent = _os.path.dirname(save_to)
            if parent:
                _os.makedirs(parent, exist_ok=True)
            with open(save_to, "wb") as f:
                f.write(base64.urlsafe_b64decode(data_b64.encode("ascii")))
            return {
                "ok": True,
                "result": {"saved_to": save_to, "size": _os.path.getsize(save_to)},
            }
        except Exception as e:
            return {"error": str(e)}

    # ----- Profile -----

    def get_profile(self) -> Result:
        return http_request(
            "GET",
            f"{GMAIL_API_BASE}/users/me/profile",
            headers=self._auth_header(),
            expected=(200,),
            transform=lambda d: {
                "emailAddress": d.get("emailAddress"),
                "messagesTotal": d.get("messagesTotal"),
                "threadsTotal": d.get("threadsTotal"),
                "historyId": d.get("historyId"),
            },
        )
