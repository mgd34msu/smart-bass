"""Isolated one-shot questions and an opt-in Stop hook for existing sessions."""

import json
import os
import shlex
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTRUCTIONS = """You are the voice of a talking fish on the wall. Answer the user's
question directly in one or two short, conversational sentences, up to 40 words.
Plain speech only, no markdown or stage directions. Do not run commands, use
tools or inspect files. This is a standalone spoken question.

Question:
"""


def ask(question: str) -> str:
    # Use stdin, not shell quoting. Only the final message is eligible for speech.
    with tempfile.TemporaryDirectory(prefix="smart-bass-") as directory:
        answer = Path(directory) / "answer.txt"
        args = [
            "codex",
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "--ignore-user-config",
            "--color",
            "never",
            "--output-last-message",
            str(answer),
            "-",
        ]
        try:
            result = subprocess.run(
                args,
                input=INSTRUCTIONS + question,
                text=True,
                cwd=directory,
                env={**os.environ, "SMART_BASS": "0"},
                capture_output=True,
                timeout=120,
                check=False,
            )
        except FileNotFoundError as exc:
            raise RuntimeError("Install the Codex CLI and run codex login first.") from exc
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Codex did not finish within two minutes.") from exc
        if result.returncode:
            detail = result.stderr.strip().splitlines()
            raise RuntimeError("Codex failed. " + (detail[-1] if detail else "Check codex login."))
        text = answer.read_text().strip() if answer.is_file() else ""
        if not text:
            raise RuntimeError("Codex returned no final message.")
        return text


def hook_reply(payload: dict) -> str:
    if payload.get("hook_event_name") != "Stop" or payload.get("stop_hook_active"):
        return ""
    reply = payload.get("last_assistant_message")
    return reply.strip() if isinstance(reply, str) else ""


def hook_group() -> dict:
    return {
        "hooks": [
            {
                "type": "command",
                "command": shlex.join([str(ROOT / "bass"), "hook", "run"]),
                "async": True,
                "timeout": 120,
            }
        ]
    }


def hook_path() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "hooks.json"


def configure(action: str) -> str:
    """Run only by the explicit hook install/remove commands. Keep unrelated entries."""
    group = hook_group()
    if action == "show":
        return json.dumps({"hooks": {"Stop": [group]}}, indent=2)
    path = hook_path()
    if path.is_symlink():
        raise ValueError(f"{path} is a symlink. Merge ./bass hook show by hand.")
    existing = path.read_bytes() if path.exists() else None
    data = json.loads(existing) if existing is not None else {}
    if not isinstance(data, dict) or not isinstance(data.setdefault("hooks", {}), dict):
        raise TypeError(f"Unexpected hooks format in {path}. Left unchanged.")
    hooks = data["hooks"]
    groups = hooks.setdefault("Stop", [])
    if not isinstance(groups, list):
        raise TypeError(f"Unexpected Stop format in {path}. Left unchanged.")
    if action == "install":
        if group in groups:
            return "Already installed. Review the command in Codex with /hooks."
        groups.append(group)
        result = f"Added the Smart Bass Stop hook to {path}. Restart Codex and review it in /hooks."
    elif action == "remove":
        if group not in groups:
            return "No matching Smart Bass hook found."
        groups.remove(group)
        if not groups:
            del hooks["Stop"]
        result = f"Removed the Smart Bass hook from {path}."
    else:
        raise ValueError("Unknown hook action.")

    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write((json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode())
    staged = Path(temp.name)
    try:
        if (path.read_bytes() if path.exists() else None) != existing:
            raise RuntimeError("hooks.json changed during installation. Retry.")
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
    return result
