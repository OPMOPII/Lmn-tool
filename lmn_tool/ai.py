"""AI developer assistant commands (ask, explain, review, fix, commit)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

from lmn_tool.utils import error, load_config, ok, run_command, title, warn


def _read_target_or_text(raw: str, max_chars: int = 14_000) -> tuple[str, bool]:
    path = Path(raw).expanduser()
    if path.is_file():
        content = path.read_text(encoding="utf-8", errors="replace")
        if len(content) > max_chars:
            content = content[:max_chars] + "\n... [truncated]"
        return f"File: {path}\n\n{content}", True
    return raw, False


def _call_gemini(prompt: str, system_instruction: str) -> Optional[str]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        error("GEMINI_API_KEY is not set in your environment.")
        print("In Termux/Linux, export it first: export GEMINI_API_KEY=\"your-key\"")
        return None

    cfg = load_config()
    model = str(cfg.get("ai_model") or "gemini-4-hydrogen").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"parts": [{"text": prompt}]}],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "lmn-tool"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        candidates = data.get("candidates") or []
        parts = (candidates[0].get("content") or {}).get("parts") or [] if candidates else []
        text = "".join(str(p.get("text", "")) for p in parts).strip()
        if not text:
            warn("Model returned an empty response.")
            return None
        return text
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        error(f"AI API returned HTTP {exc.code}: {body}")
        return None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        error(f"AI request failed: {exc}")
        return None


def cmd_ask(args: argparse.Namespace) -> int:
    prompt = " ".join(getattr(args, "prompt", None) or []).strip()
    if not prompt:
        error("Usage: lmn ai ask <question>")
        return 2
    title("Lmn AI • ask")
    answer = _call_gemini(
        prompt,
        "You are a concise, practical Termux and Linux software engineering assistant. Answer clearly in plain terminal-friendly text.",
    )
    if answer is None:
        return 1
    print(answer)
    return 0


def cmd_explain(args: argparse.Namespace) -> int:
    raw = " ".join(getattr(args, "target", None) or []).strip()
    if not raw:
        error("Usage: lmn ai explain <file_or_snippet>")
        return 2
    content, is_file = _read_target_or_text(raw)
    title(f"Lmn AI • explain ({'file' if is_file else 'snippet'})")
    answer = _call_gemini(
        f"Explain clearly what this does, key parts, and any gotchas:\n\n{content}",
        "You explain code and shell commands concisely for developers working in a terminal.",
    )
    if answer is None:
        return 1
    print(answer)
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    raw = " ".join(getattr(args, "target", None) or []).strip()
    if not raw:
        error("Usage: lmn ai review <file>")
        return 2
    content, _ = _read_target_or_text(raw)
    title("Lmn AI • review")
    answer = _call_gemini(
        f"Review this for bugs, edge cases, security issues, and improvements:\n\n{content}",
        "You are a senior code reviewer. Be direct, prioritized, and concise.",
    )
    if answer is None:
        return 1
    print(answer)
    return 0


def cmd_fix(args: argparse.Namespace) -> int:
    raw = " ".join(getattr(args, "target", None) or []).strip()
    if not raw:
        error("Usage: lmn ai fix <file_or_error>")
        return 2
    content, _ = _read_target_or_text(raw)
    title("Lmn AI • fix")
    answer = _call_gemini(
        f"Diagnose the issue and provide the minimal concrete fix:\n\n{content}",
        "You are a debugging specialist. Provide exact root cause and patch.",
    )
    if answer is None:
        return 1
    print(answer)
    return 0


def cmd_commit(args: argparse.Namespace) -> int:
    res = run_command(["git", "diff", "--staged"], timeout=10)
    diff = (res.stdout or "").strip()
    if not diff:
        res_unstaged = run_command(["git", "diff"], timeout=10)
        diff = (res_unstaged.stdout or "").strip()
    if not diff:
        warn("No git changes found to generate a commit message.")
        return 0
    if len(diff) > 12_000:
        diff = diff[:12_000] + "\n... [truncated]"

    title("Lmn AI • commit message")
    msg = _call_gemini(
        f"Write a single concise Conventional Commit message (e.g. feat: ..., fix: ...) for this diff. Return ONLY the commit message:\n\n{diff}",
        "Return only a clean single-line or short conventional commit message without markdown fences.",
    )
    if msg is None:
        return 1
    clean_msg = msg.strip().strip("`").splitlines()[0]
    print(clean_msg)
    if getattr(args, "apply", False):
        commit_res = subprocess.run(["git", "commit", "-m", clean_msg], check=False)
        if commit_res.returncode == 0:
            ok("Committed staged changes.")
        return commit_res.returncode
    return 0
