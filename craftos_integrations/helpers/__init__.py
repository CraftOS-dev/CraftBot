"""Internal helpers for integration authors.

These are package-internal utilities used by integration files
(``craftos_integrations/providers/<name>.py``). They're not part of the
public consumer API — host applications interact with the package via the
top-level facade (``configure``, ``get_client``, ``list_metadata``, etc.).

Submodules:
    http: thin wrappers around httpx that handle the standard REST
          ``status_code → {ok, result} | {error, details}`` envelope shape.
    result: ``Result`` / ``Ok`` / ``Err`` TypedDict aliases for the envelope —
            use as return annotations for static type-checking benefits.
            ``failure`` turns an error envelope into the exception to raise.
    text: ``clip`` — word-boundary length cap for listener message bodies
          that reports whether it cut (→ ``PlatformMessage.truncated``).
"""

from .http import arequest, request
from .result import Err, Ok, Result, failure
from .text import clip

__all__ = [
    "Err",
    "Ok",
    "Result",
    "arequest",
    "clip",
    "failure",
    "request",
]
