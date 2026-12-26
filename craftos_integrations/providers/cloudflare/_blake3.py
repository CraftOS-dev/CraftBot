"""BLAKE3 in plain Python.

Cloudflare Pages names each uploaded file by its BLAKE3 hash, and Python's
hashlib does not have it. This is the default mode (no key), which is all
Pages needs.

BLAKE3 hashes 1024-byte chunks independently, so all of them go through the
rounds together: one Python integer holds the same 32-bit word of every
chunk, 64 bits apart, and each arithmetic step works on all of them at once
in C. The gap above every word takes the carry of an addition.
"""

from __future__ import annotations

import sys
from array import array
from typing import List, Sequence

_IV = (
    0x6A09E667,
    0xBB67AE85,
    0x3C6EF372,
    0xA54FF53A,
    0x510E527F,
    0x9B05688C,
    0x1F83D9AB,
    0x5BE0CD19,
)
_PERMUTATION = (2, 6, 3, 10, 7, 0, 4, 13, 1, 11, 12, 5, 9, 14, 15, 8)
_MIXES = (
    (0, 4, 8, 12),
    (1, 5, 9, 13),
    (2, 6, 10, 14),
    (3, 7, 11, 15),
    (0, 5, 10, 15),
    (1, 6, 11, 12),
    (2, 7, 8, 13),
    (3, 4, 9, 14),
)
_CHUNK_START, _CHUNK_END, _PARENT, _ROOT = 1, 2, 4, 8
_BLOCK, _CHUNK = 64, 1024
_BATCH = 1024  # chunks hashed together


def _lanes(words: Sequence[int]) -> int:
    """One word per lane, packed into an integer."""
    return int.from_bytes(array("Q", words).tobytes(), sys.byteorder)


def _words(value: int, count: int) -> array:
    out = array("Q")
    out.frombytes(value.to_bytes(count * 8, sys.byteorder))
    return out


def _compress(
    chaining: List[int],
    message: List[int],
    counter: int,
    length: int,
    flags: int,
    count: int,
) -> List[int]:
    """The compression function on ``count`` lanes."""
    ones = _lanes([1] * count)
    mask = ones * 0xFFFFFFFF
    v = [
        *chaining,
        *(iv * ones for iv in _IV[:4]),
        counter,
        0,  # high half of the counter: files stay far below 4 TB
        length * ones,
        flags * ones,
    ]
    m = message
    for _ in range(7):
        words = iter(m)
        for a, b, c, d in _MIXES:
            va, vb, vc, vd = v[a], v[b], v[c], v[d]
            for right, other in ((16, 12), (8, 7)):
                va = (va + vb + next(words)) & mask
                x = vd ^ va
                vd = ((x >> right) | (x << (32 - right))) & mask
                vc = (vc + vd) & mask
                x = vb ^ vc
                vb = ((x >> other) | (x << (32 - other))) & mask
            v[a], v[b], v[c], v[d] = va, vb, vc, vd
        m = [m[i] for i in _PERMUTATION]
    return [v[i] ^ v[i + 8] for i in range(8)]


def _chunks(data: bytes, first: int, root: int) -> List[array]:
    """Chaining values of chunks of equal length: eight arrays, one word
    each, indexed by chunk. ``root`` is the flag of a lone chunk."""
    count = max(1, len(data) // _CHUNK)
    size = len(data) // count
    blocks = max(1, (size + _BLOCK - 1) // _BLOCK)
    padded = data + b"\0" * (blocks * _BLOCK * count - len(data))
    words = array("I")
    words.frombytes(padded)
    if sys.byteorder == "big":
        words.byteswap()
    stride = blocks * 16
    counter = _lanes(range(first, first + count))
    value = [iv * _lanes([1] * count) for iv in _IV]
    for block in range(blocks):
        message = [_lanes(words[block * 16 + i :: stride]) for i in range(16)]
        flags = _CHUNK_START if block == 0 else 0
        if block == blocks - 1:
            flags |= _CHUNK_END | root
        length = min(_BLOCK, size - block * _BLOCK)
        value = _compress(value, message, counter, length, flags, count)
    return [_words(word, count) for word in value]


def blake3(data: bytes) -> bytes:
    """The 32-byte BLAKE3 hash of ``data``."""
    if len(data) <= _CHUNK:
        level = _chunks(data, 0, _ROOT)
        return b"".join(int(w[0]).to_bytes(4, "little") for w in level)
    level = [array("Q") for _ in range(8)]
    whole = len(data) // _CHUNK
    for first in range(0, whole, _BATCH):
        last = min(first + _BATCH, whole)
        part = _chunks(data[first * _CHUNK : last * _CHUNK], first, 0)
        for all_words, some in zip(level, part):
            all_words.extend(some)
    if len(data) % _CHUNK:
        for all_words, some in zip(level, _chunks(data[whole * _CHUNK :], whole, 0)):
            all_words.extend(some)
    # Join neighbours level by level; an odd one out moves up as it is.
    while len(level[0]) > 1:
        count = len(level[0])
        pairs = count // 2
        message = [_lanes(w[0 : pairs * 2 : 2]) for w in level]
        message += [_lanes(w[1 : pairs * 2 : 2]) for w in level]
        flags = _PARENT | (_ROOT if count == 2 else 0)
        start = [iv * _lanes([1] * pairs) for iv in _IV]
        joined = _compress(start, message, 0, _BLOCK, flags, pairs)
        rest = [w[pairs * 2 :] for w in level]
        level = [_words(j, pairs) + r for j, r in zip(joined, rest)]
    return b"".join(int(w[0]).to_bytes(4, "little") for w in level)
