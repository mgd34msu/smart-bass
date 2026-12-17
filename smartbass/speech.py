"""Turn a reply into a single timeline of 20 ms sound and movement blocks."""

import audioop
import re
import struct
from pathlib import Path

import numpy as np
import soxr

RATE = 16_000
SAMPLES = 320
BLOCK_BYTES = 4 + SAMPLES // 2
MAX_BLOCKS = 2250  # 45 seconds
MOUTH, BODY = 1, 2
VOICE = Path(__file__).resolve().parents[1] / ".voices" / "en_US-joe-medium.onnx"


def speakable(text: str, limit: int = 360) -> str:
    """Use a short, plain-text excerpt. Never read fenced code or link targets."""
    text = re.sub(r"(?ms)^\s*(```|~~~).*?(?:^\s*\1[^\n]*|\Z)", " ", text)
    text = re.sub(r"(?m)^(?: {4}|\t).*", " ", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(?:\b(?:https?://|www\.)|sandbox:/)\S+", " ", text)
    text = re.sub(r"(?m)^\s*(?:#{1,6}|[-+*>]|\d+[.)])\s+", "", text)
    text = re.sub(r"[`*~]|__|[\x00-\x08\x0b-\x1f]", " ", text)
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    sentences = re.split(r"(?<=[.!?])\s+", text[: limit + 1])
    if len(sentences) > 1:
        return " ".join(sentences[:-1])
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def synthesize(text: str, voice: Path = VOICE) -> np.ndarray:
    from piper_tts import PiperVoice, SynthesisConfig

    if not voice.is_file() or not Path(str(voice) + ".json").is_file():
        raise ValueError(f"Missing Piper voice {voice}. Run ./bass setup.")
    model = PiperVoice.load(voice)
    parts = []
    for chunk in model.synthesize(text, syn_config=SynthesisConfig(length_scale=1.04)):
        if parts:
            parts.append(np.zeros(RATE // 10, dtype=np.float32))
        parts.append(soxr.resample(chunk.audio_float_array, chunk.sample_rate, RATE))
        if sum(len(p) for p in parts) > MAX_BLOCKS * SAMPLES:
            raise ValueError("Speech exceeds 45 seconds. Try a shorter reply.")
    if not parts:
        raise ValueError("The voice produced no audio.")
    samples = np.concatenate(parts)
    # Give both mechanisms room to start moving before the first sound.
    audible = np.flatnonzero(np.abs(samples) > 0.003)
    if not audible.size:
        raise ValueError("The voice produced only silence.")
    samples = samples[max(0, audible[0] - 160) : audible[-1] + 321]
    samples = np.pad(samples, (8 * SAMPLES, 8 * SAMPLES + (-len(samples)) % SAMPLES))
    if len(samples) > MAX_BLOCKS * SAMPLES:
        raise ValueError("Speech exceeds 45 seconds. Try a shorter reply.")
    return np.rint(np.clip(samples, -1, 1) * 29000).astype(np.int16).reshape(-1, SAMPLES)


def motion(pcm: np.ndarray, lead_ms: int = 40) -> np.ndarray:
    """Choose syllable peaks and stronger phrase accents before transmission."""
    flags = np.zeros(len(pcm), dtype=np.uint8)
    rms = np.sqrt(np.mean(np.square(pcm.astype(np.float32)), axis=1))
    loud = rms[rms > 100]
    if not len(loud):
        return flags
    level = np.convolve(np.pad(rms, 1), [0.2, 0.6, 0.2], "valid")
    level /= np.percentile(loud, 90)
    padded = np.pad(level, 1)
    peaks = np.flatnonzero((level >= 0.22) & (level > padded[:-2]) & (level >= padded[2:]))
    # Keep stronger vowels when two compete for the same mechanical stroke.
    chosen = []
    for peak in sorted(peaks, key=lambda i: -level[i]):
        if all(abs(i - peak) >= 12 for i in chosen):
            chosen.append(int(peak))

    last_close, last_turn = -5, -200
    for peak in sorted(chosen):
        onset = peak
        while onset > max(0, peak - 3) and level[onset - 1] > 0.15:
            onset -= 1
        start = max(0, onset - lead_ms // 20, last_close + 5)
        width = 7 if level[peak] >= 0.7 else 5
        flags[start : start + width] |= MOUTH
        last_close = start + width

        phrase = np.max(level[max(0, onset - 11) : onset], initial=0) < 0.15
        strong = level[peak] >= 0.9 and onset - last_turn >= 115
        if onset - last_turn >= 78 and (phrase or strong or last_turn < 0):
            turn = max(0, onset - 6)
            flags[turn : turn + 14] |= BODY
            last_turn = turn
    return flags


def encode(pcm: np.ndarray, flags: np.ndarray) -> list[bytes]:
    if pcm.shape != (len(flags), SAMPLES) or pcm.dtype != np.int16:
        raise ValueError("Expected 320 signed 16-bit samples per motion cue.")
    blocks = []
    state = (0, 0)
    for row, cue in zip(pcm, flags, strict=True):
        header = struct.pack("<BhB", cue, *state)
        data, state = audioop.lin2adpcm(row.tobytes(), 2, state)
        blocks.append(header + data)
    return blocks


def decode(blocks: list[bytes]) -> np.ndarray:
    """Reference decoder for the preview and firmware conformance tests."""
    rows = []
    for block in blocks:
        state = struct.unpack_from("<hB", block, 1)
        data, _ = audioop.adpcm2lin(block[4:], 2, state)
        rows.append(np.frombuffer(data, dtype=np.int16))
    return np.stack(rows)


def test_pulse(channel: str) -> list[bytes]:
    # No custom motor opcode or unbounded hold. Just a short, silent clip.
    cue, frames = {"mouth": (MOUTH, 4), "body": (BODY, 7)}[channel]
    flags = np.zeros(30, dtype=np.uint8)
    flags[5 : 5 + frames] = cue
    return encode(np.zeros((len(flags), SAMPLES), dtype=np.int16), flags)
