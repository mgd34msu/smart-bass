import io
import itertools
import json
import os
import shlex
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

from smartbass import codex, speech
from smartbass.__main__ import load_tuning, parser, run
from smartbass.preview import write_preview


def intervals(flags, bit):
    changes = np.diff(np.pad(((flags & bit) != 0).astype(int), 1))
    return list(zip(np.flatnonzero(changes == 1), np.flatnonzero(changes == -1)))


class Movement(unittest.TestCase):
    def test_no_motion_on_silence(self):
        for samples in [0, 50]:
            quiet = np.full((40, 320), samples, np.int16)
            self.assertFalse(speech.motion(quiet).any())

    def test_lead_and_body_for_separated_phrases(self):
        pcm = np.zeros((240, 320), np.int16)
        pcm[20:25] = 1700
        pcm[140:145] = 2400
        flags = speech.motion(pcm)
        self.assertEqual(len(intervals(flags, speech.BODY)), 2)
        self.assertEqual(len(intervals(flags, speech.MOUTH)), 2)
        early = speech.motion(pcm, lead_ms=80)
        self.assertEqual(
            intervals(early, speech.MOUTH)[0][0] + 2, intervals(flags, speech.MOUTH)[0][0]
        )
        self.assertFalse(flags[45:120].any())

    def test_motion_limits_under_dense_speech(self):
        rng = np.random.default_rng(6)
        for lead in (0, 40, 120):
            pcm = rng.integers(0, 12000, (1400, 1), dtype=np.int16) * np.ones((1, 320), np.int16)
            flags = speech.motion(pcm, lead)
            for bit, max_length, min_rest in [(1, 7, 5), (2, 14, 45)]:
                spans = intervals(flags, bit)
                self.assertGreater(len(spans), 3)
                self.assertTrue(all(end - start <= max_length for start, end in spans))
                self.assertTrue(all(b[0] - a[1] >= min_rest for a, b in itertools.pairwise(spans)))

    def test_preview_uses_codec_output_and_escapes_reply(self):
        original = np.arange(12 * 320, dtype=np.int16).reshape(12, 320)
        blocks = speech.encode(original, np.zeros(12, np.uint8))
        with tempfile.TemporaryDirectory() as tmp:
            page = write_preview(Path(tmp), "</script><script>alert(123)</script>", blocks)
            self.assertNotIn("<script>alert(123)", page.read_text())
            with wave.open(str(Path(tmp) / "speech.wav"), "rb") as wav:
                self.assertEqual(wav.getframerate(), 16000)
                self.assertEqual(wav.getnchannels(), 1)
                self.assertEqual(
                    wav.readframes(12 * 320), speech.decode(blocks).astype("<i2").tobytes()
                )

    @unittest.skipUnless(speech.VOICE.exists(), "run ./bass setup to exercise Piper")
    def test_real_synthesis(self):
        pcm = speech.synthesize("Hello from the lake. This is a short test.")
        self.assertEqual(pcm.shape[1], 320)
        self.assertGreater(len(pcm), 40)
        self.assertFalse(pcm[:8].any())
        self.assertFalse(pcm[-8:].any())
        flags = speech.motion(pcm)
        self.assertGreater(len(intervals(flags, 1)), 2)
        self.assertGreater(len(intervals(flags, 2)), 0)
        decoded = speech.decode(speech.encode(pcm, flags))
        self.assertGreater(np.corrcoef(pcm.ravel(), decoded.ravel())[0, 1], 0.95)


class Tuning(unittest.TestCase):
    def test_tuning_overrides_and_bounds(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(codex, "ROOT", Path(tmp)):
            config = Path(tmp) / "bass.toml"
            config.write_text('volume=6\nlead_ms=80\nmotors=false\nvoice="alt.onnx"')
            for command in (["ask", "hi"], ["hook", "run"]):
                self.assertEqual(
                    load_tuning(parser().parse_args(command)),
                    (6, 80, False, Path(tmp) / "alt.onnx"),
                )
            args = parser().parse_args(["demo", "--volume", "12", "--lead-ms", "0"])
            self.assertEqual(load_tuning(args)[:3], (12, 0, False))
            args = parser().parse_args(["demo"])
            for value in ("36", "0", "false"):
                config.write_text(f"volume={value}\nlead_ms=40\nmotors=true")
                with self.assertRaises(ValueError):
                    load_tuning(args)


class Codex(unittest.TestCase):
    def test_trims_markdown_and_limits_excerpt(self):
        sample = "**Done**\n\n```py\nprint(123)\n```\nSee [guide](https://a.co/)\n\n~~~\nignored"
        self.assertEqual(speech.speakable(sample), "Done See guide")
        self.assertEqual(
            speech.speakable("One sentence. A rather long second one.", 18), "One sentence."
        )
        self.assertEqual(speech.speakable("    hidden\n```py\ncode\n```"), "")

    def test_dedicated_prompt_is_stdin_and_uses_only_final_file(self):
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / "codex"
            exe.write_text("""#!/usr/bin/env python3
import sys, os, pathlib
assert sys.argv[1] == 'exec'
assert '--ignore-user-config' in sys.argv and '--ephemeral' in sys.argv
assert sys.argv[sys.argv.index('--sandbox')+1] == 'read-only'
assert sys.argv[-1] == '-' and sys.stdin.read().endswith('$(exit 33)')
assert os.environ['SMART_BASS'] == '0'
print('internal status')
pathlib.Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text('Hello, lake!')
""")
            exe.chmod(0o700)
            with patch.dict(os.environ, PATH=f"{temp}:{os.environ['PATH']}", SMART_BASS="1"):
                self.assertEqual(codex.ask("$(exit 33)"), "Hello, lake!")

    def test_missing_final_message_is_an_error(self):
        failure = subprocess.CompletedProcess([], 0, stdout="other output")
        with (
            patch("subprocess.run", return_value=failure),
            self.assertRaisesRegex(RuntimeError, "no final message"),
        ):
            codex.ask("Hello")

    def test_hook_keeps_unrelated_entries_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, CODEX_HOME=temp):
            other = {
                "description": "Example",
                "hooks": {
                    "Stop": [{"hooks": [{"type": "command", "command": "echo hello"}]}],
                    "SessionStart": [],
                },
            }
            path = codex.hook_path()
            path.write_text(json.dumps(other))
            codex.configure("install")
            codex.configure("install")
            data = json.loads(path.read_text())
            self.assertEqual(len(data["hooks"]["Stop"]), 2)
            command = data["hooks"]["Stop"][1]["hooks"][0]["command"]
            self.assertEqual(shlex.split(command), [str(codex.ROOT / "bass"), "hook", "run"])
            codex.configure("remove")
            self.assertEqual(json.loads(path.read_text()), other)
            path.write_text("{oops")
            with self.assertRaises(ValueError):
                codex.configure("install")
            self.assertEqual(path.read_text(), "{oops")

    def test_only_stop_final_message_is_eligible(self):
        event = {"hook_event_name": "Stop", "last_assistant_message": "Reply", "input": "secret"}
        self.assertEqual(codex.hook_reply(event), "Reply")
        for changes in (
            {"hook_event_name": "SubagentStop"},
            {"last_assistant_message": None},
            {"stop_hook_active": True},
            {"hook_event_name": "PostToolUse"},
        ):
            self.assertFalse(codex.hook_reply({**event, **changes}))

    def test_ordinary_sessions_silent_and_opt_in_uses_only_reply(self):
        payload = json.dumps({"hook_event_name": "Stop", "last_assistant_message": "Hello!"})
        args = parser().parse_args(["hook", "run"])
        with (
            patch("smartbass.__main__.perform") as perform,
            patch("sys.stdin", io.StringIO(payload)),
        ):
            with patch.dict(os.environ, SMART_BASS="0"):
                run(args)
            perform.assert_not_called()
            with patch.dict(os.environ, SMART_BASS="1"):
                run(args)
            perform.assert_called_once_with(args, "Hello!")

    @unittest.skipUnless(speech.VOICE.exists(), "needs voice")
    def test_shell_hook_from_other_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            cmd = [str(codex.ROOT / "bass"), "hook", "run", "--out-dir", temp]
            payload = json.dumps({"hook_event_name": "Stop", "last_assistant_message": "Ready."})
            for mode in ("0", "preview"):
                proc = subprocess.run(
                    cmd,
                    cwd=temp,
                    input=payload,
                    text=True,
                    capture_output=True,
                    check=True,
                    env={**os.environ, "SMART_BASS": mode},
                )
                self.assertFalse(proc.stdout)
                self.assertEqual((Path(temp) / "index.html").exists(), mode == "preview")
