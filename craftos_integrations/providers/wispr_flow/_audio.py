"""Audio files as Wispr Flow takes them: WAV, 16 kHz, one channel, 16 bit, at
most 6 minutes.

WAV files are converted here. Other formats need ffmpeg, when it is there.
Longer recordings are cut at quiet moments.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import sys
import wave
from array import array
from pathlib import Path
from typing import List

RATE = 16000
MOST_SECONDS = 350
_LOOK_BACK = 20  # seconds in which a quiet moment is looked for
_STEP = RATE // 10


def _samples(raw: bytes, width: int) -> array:
    """The samples as 16 bit numbers."""
    if width == 2:
        out = array("h")
        out.frombytes(raw[: len(raw) // 2 * 2])
        if sys.byteorder == "big":
            out.byteswap()
        return out
    if width == 1:  # unsigned
        return array("h", [(b - 128) << 8 for b in raw])
    if width in (3, 4):  # the two highest bytes of each sample
        out = array("h")
        pairs = bytearray(len(raw) // width * 2)
        pairs[0::2] = raw[width - 2 :: width][: len(pairs) // 2]
        pairs[1::2] = raw[width - 1 :: width][: len(pairs) // 2]
        out.frombytes(bytes(pairs))
        if sys.byteorder == "big":
            out.byteswap()
        return out
    raise ValueError(f"WAV files with {width * 8} bits are not supported.")


def _mono(samples: array, channels: int) -> array:
    if channels == 1:
        return samples
    parts = [samples[n::channels] for n in range(channels)]
    return array("h", [sum(frame) // channels for frame in zip(*parts)])


def _resample(samples: array, rate: int) -> array:
    """To 16 kHz. Going down, each new sample is the mean of the ones it
    stands for, which also keeps high tones from folding back."""
    if rate == RATE or not samples:
        return samples
    count = len(samples) * RATE // rate
    step = rate / RATE
    if step >= 2:
        width = int(step)
        return array(
            "h",
            [
                sum(samples[(at := int(n * step)) : at + width]) // width
                for n in range(count - 1)
            ],
        )
    last = len(samples) - 1
    out = array("h", bytes(2 * count))
    for n in range(count):
        place = n * step
        at = int(place)
        part = place - at
        ahead = samples[at + 1] if at < last else samples[at]
        out[n] = int(samples[at] + (ahead - samples[at]) * part)
    return out


def _with_ffmpeg(file: Path) -> bytes:
    tool = shutil.which("ffmpeg")
    if not tool:
        raise ValueError(
            f"{file.name} is no WAV file, and other formats need ffmpeg on this "
            "computer. Install ffmpeg or give a WAV file."
        )
    done = subprocess.run(
        [tool, "-v", "error", "-i", str(file), "-ac", "1", "-ar", str(RATE)]
        + ["-c:a", "pcm_s16le", "-f", "wav", "-"],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=600,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if done.returncode or not done.stdout:
        said = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise ValueError(
            f"ffmpeg cannot read {file.name}: {(said or ['no sound'])[-1]}"
        )
    return done.stdout


def _pack(samples: array) -> bytes:
    if sys.byteorder == "big":
        samples = array("h", samples)
        samples.byteswap()
    out = io.BytesIO()
    with wave.open(out, "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(RATE)
        sound.writeframes(samples.tobytes())
    return out.getvalue()


def _cut(samples: array) -> List[array]:
    """Parts of at most MOST_SECONDS, cut where it is quietest."""
    parts, most = [], MOST_SECONDS * RATE
    while len(samples) > most:
        best, loudness = most, None
        for at in range(most - _LOOK_BACK * RATE, most, _STEP):
            piece = samples[at : at + _STEP : 8]
            level = sum(map(abs, piece))
            if loudness is None or level <= loudness:
                best, loudness = at + _STEP // 2, level
        parts.append(samples[:best])
        samples = samples[best:]
    return [*parts, samples]


def load(file: str) -> List[bytes]:
    """The recording as WAV parts that Wispr Flow takes."""
    path = Path(file).expanduser()
    if not path.is_file():
        raise ValueError(f"There is no file {path}.")
    try:
        sound = wave.open(str(path), "rb")
    except (wave.Error, EOFError):  # another format, or a compressed WAV
        sound = wave.open(io.BytesIO(_with_ffmpeg(path)), "rb")
    with sound:
        samples = _samples(sound.readframes(sound.getnframes()), sound.getsampwidth())
        samples = _mono(samples, sound.getnchannels())
        samples = _resample(samples, sound.getframerate())
    if len(samples) < RATE // 10:
        raise ValueError(f"{path.name} holds no sound.")
    return [_pack(part) for part in _cut(samples)]
