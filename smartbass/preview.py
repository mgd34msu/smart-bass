"""Self-contained offline preview of the audio actually carried by BLE."""

import base64
import json
import wave
from html import escape
from io import BytesIO
from pathlib import Path
from string import Template

import numpy as np

from .speech import RATE, decode


def write_preview(directory: Path, text: str, blocks: list[bytes]) -> Path:
    decoded = decode(blocks)
    audio = BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", ""))
        wav.writeframes(decoded.astype("<i2").tobytes())
    data = audio.getvalue()
    peaks = np.abs(decoded.astype(np.int32)).max(axis=1)
    doc = Template(Path(__file__).with_name("preview.html").read_text()).substitute(
        quote=escape(text),
        audio=base64.b64encode(data).decode("ascii"),
        peaks=json.dumps(peaks.tolist()),
        cues=json.dumps([block[0] for block in blocks]),
    )
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    page = directory / "index.html"
    (directory / "speech.wav").write_bytes(data)
    page.write_text(doc)
    return page
