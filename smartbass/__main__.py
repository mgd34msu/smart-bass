import argparse
import asyncio
import fcntl
import json
import os
import sys
import tomllib
from pathlib import Path

from . import codex

DEMO = "I used to sing on a wall. Now I can answer questions. Go ahead, ask me something!"


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bass", description="Send a spoken reply to your bass.")
    commands = p.add_subparsers(dest="cmd", required=True)
    commands.add_parser("setup", help="install local dependencies and the default Piper voice")
    commands.add_parser("scan", help="list nearby Smart Bass peripherals")
    pair = commands.add_parser(
        "pair", help="pair with the XIAO using a passkey from its USB monitor"
    )
    pair.add_argument("address", nargs="?", help="device address from scan")
    commands.add_parser(
        "codex", help="launch normal Codex with speech enabled (needs hook install)"
    )
    for name, help_text in [
        ("ask", "ask Codex a one-off spoken question"),
        ("say", "read text without contacting Codex"),
        ("demo", "play a short sound and movement test"),
        ("test", "pulse a single motor with no sound"),
        ("hook", "manage the opt-in Codex Stop hook"),
    ]:
        cmd = commands.add_parser(name, help=help_text)
        if name in ("ask", "say"):
            cmd.add_argument("text", nargs="?", help="quoted text, or omit to read stdin")
        if name == "test":
            cmd.add_argument("channel", choices=["mouth", "body"])
        if name == "hook":
            cmd.add_argument("action", choices=["install", "remove", "show", "run"])
        cmd.add_argument(
            "--preview", action="store_true", help="write a WAV and timing page without Bluetooth"
        )
        cmd.add_argument(
            "--out-dir", type=Path, default=codex.ROOT / "preview", help="preview destination"
        )
        if name != "test":
            cmd.add_argument("--still", action="store_true", help="audio only, motors off")
            cmd.add_argument("--voice", type=Path, help="path to a local Piper .onnx model")
            cmd.add_argument("--volume", type=int, help="speaker level 1–35 (default in bass.toml)")
            cmd.add_argument(
                "--lead-ms",
                type=int,
                choices=range(0, 121, 20),
                help="how early to start opening the mouth (default in bass.toml)",
            )
    return p


def input_text(text: str | None) -> str:
    if text is not None and text != "-":
        return text.strip()
    if sys.stdin.isatty():
        return input("> ").strip()
    return sys.stdin.read().strip()


def load_tuning(args):
    """Use this project's settings even if the hook runs in another directory."""
    from .link import MAX_VOLUME

    with (codex.ROOT / "bass.toml").open("rb") as f:
        settings = tomllib.load(f)
    volume = args.volume if args.volume is not None else settings["volume"]
    lead = args.lead_ms if args.lead_ms is not None else settings["lead_ms"]
    motors = settings["motors"]
    if type(volume) is not int or not 1 <= volume <= MAX_VOLUME:
        raise ValueError(f"Volume must be 1–{MAX_VOLUME}.")
    if type(lead) is not int or lead not in range(0, 121, 20):
        raise ValueError("lead_ms must be 0–120 in 20 ms steps.")
    if not isinstance(motors, bool):
        raise TypeError("Set motors to true or false in bass.toml.")
    voice = args.voice
    if not voice and settings.get("voice"):
        voice = codex.ROOT / Path(settings["voice"]).expanduser()
    return volume, lead, motors and not args.still, voice


def perform(args, text: str) -> None:
    from . import link, speech

    if not args.preview:
        link.saved_address()
    if args.cmd == "test":
        blocks = speech.test_pulse(args.channel)
        volume = 0
    else:
        volume, lead, motors, voice = load_tuning(args)
        if args.cmd == "ask":
            text = codex.ask(text)
            print(text, flush=True)
        text = speech.speakable(text)
        if not text:
            if args.cmd == "hook":
                return
            raise ValueError("No speakable text.")
        pcm = speech.synthesize(text, voice or speech.VOICE)
        cues = speech.motion(pcm, lead)
        if not motors:
            cues.fill(0)
        blocks = speech.encode(pcm, cues)

    if args.preview:
        from .preview import write_preview

        page = write_preview(args.out_dir, text, blocks)
        if args.cmd != "hook":
            print(f"Preview: {page.resolve().as_uri()}")
        return

    result = asyncio.run(link.play(blocks, volume))
    if args.cmd != "hook":
        print(
            f"Played {result.played / 50:.2f} s  ·  MTU {result.mtu}  ·  {result.pauses} buffer pauses"
        )


def run(args) -> None:
    if args.cmd == "scan":
        from .link import scan

        devices = asyncio.run(scan())
        if not devices:
            print("No Smart Bass peripherals found.")
        for device in devices:
            print(device.address, device.name or "Bass-C6")
        return
    if args.cmd == "pair":
        from .link import pair

        print("Paired", asyncio.run(pair(args.address)))
        return

    if args.cmd == "hook":
        if args.action != "run":
            print(codex.configure(args.action))
            return
        mode = os.environ.get("SMART_BASS")
        if mode not in ("preview", "1"):
            return
        args.preview = args.preview or mode == "preview"
        text = codex.hook_reply(json.load(sys.stdin))
        if not text:
            return
    elif args.cmd == "demo":
        text = DEMO
    elif args.cmd == "test":
        text = f"Single {args.channel} pulse"
    else:
        text = input_text(args.text)
        if not text:
            raise ValueError("Enter a question or text to read.")

    # Don't interleave two replies or interrupt one fish with a second session.
    with (codex.ROOT / ".play.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("The bass is busy with another reply.") from exc
        perform(args, text)


def main() -> int:
    args = parser().parse_args()
    try:
        run(args)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001 - never feed a traceback to a Codex hook
        if args.cmd == "hook" and args.action == "run":
            # Hook output must be JSON. Never block or request another Codex turn.
            print(
                json.dumps(
                    {
                        "systemMessage": "Smart Bass could not play this reply. Run ./bass demo to diagnose."
                    }
                )
            )
            return 0
        print(f"bass: {exc or type(exc).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
