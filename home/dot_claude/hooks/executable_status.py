#!/usr/bin/env python3
"""Display a pretty, information-dense status line in Claude Code."""
import json
import os
import subprocess
import sys
from datetime import datetime

# ANSI color codes
CYAN = "\033[36m"
YELLOW = "\033[33m"
GREEN = "\033[32m"
BLUE = "\033[34m"
MAGENTA = "\033[35m"
RED = "\033[31m"
DIM = "\033[2m"
BOLD = "\033[1m"
RESET = "\033[0m"

TRANSCRIPT_TAIL_BYTES = 1024 * 1024


def pct_color(pct):
    if pct is None:
        return DIM
    if pct > 85:
        return RED
    if pct > 60:
        return YELLOW
    return GREEN


def fmt_time_left(epoch_seconds):
    try:
        delta = epoch_seconds - datetime.now().timestamp()
        if delta <= 0:
            return None
        hours, rem = divmod(int(delta), 3600)
        minutes = rem // 60
        if hours >= 24:
            days, hours = divmod(hours, 24)
            return f"{days}d{hours}h"
        if hours:
            return f"{hours}h{minutes}m"
        return f"{minutes}m"
    except Exception:
        return None


def fmt_tokens(n):
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


def context_used_tokens(*, context_window, transcript_path):
    """Tokens in the last turn's context: Claude Code's own count, else the transcript's latest usage."""
    return usage_total_tokens(context_window.get("current_usage")) or usage_total_tokens(
        latest_transcript_usage(transcript_path)
    )


def usage_total_tokens(usage):
    if not usage:
        return None
    return (
        usage.get("input_tokens", 0)
        + usage.get("cache_read_input_tokens", 0)
        + usage.get("cache_creation_input_tokens", 0)
    ) or None


def latest_transcript_usage(transcript_path):
    """Usage of the newest assistant entry, read from the transcript's tail only (transcripts reach tens of MB)."""
    if not transcript_path:
        return None
    try:
        with open(transcript_path, "rb") as f:
            f.seek(max(0, os.path.getsize(transcript_path) - TRANSCRIPT_TAIL_BYTES))
            lines = f.read().splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            entry = json.loads(line)  # no-smell: stdlib-only script on system python3, run on every redraw
        except ValueError:
            continue
        usage = entry.get("message", {}).get("usage") if entry.get("type") == "assistant" else None
        if usage:
            return usage
    return None


def git_branch(cwd):
    try:
        result = subprocess.run(
            ["git", "-C", cwd, "--no-optional-locks", "status", "--porcelain=v2", "--branch", "--untracked-files=no"],
            capture_output=True, text=True, timeout=2,
        )
        if result.returncode != 0:
            return None
        branch = None
        dirty = False
        for line in result.stdout.splitlines():
            if line.startswith("# branch.head"):
                branch = line.split()[-1]
            elif not line.startswith("#"):
                dirty = True
        if branch is None or branch == "(detached)":
            return None
        return branch, dirty
    except Exception:
        return None


try:
    payload = json.loads(sys.stdin.read())
except Exception:
    sys.exit(0)

# ---- Line 1: model, directory, git branch ----
line1 = []

model = payload.get("model", {}).get("display_name", "")
if model:
    line1.append(f"{CYAN}◆{RESET} {BOLD}{model}{RESET}")

cwd = payload.get("workspace", {}).get("current_dir") or payload.get("cwd", "")
if cwd:
    dirname = cwd.rstrip("/").split("/")[-1] or "/"
    line1.append(f"{BLUE}📁{RESET} {dirname}")

git_info = git_branch(cwd) if cwd else None
if git_info:
    branch, dirty = git_info
    marker = f"{YELLOW}*{RESET}" if dirty else ""
    line1.append(f"{MAGENTA}⎇{RESET} {branch}{marker}")

pr = payload.get("pr") or {}
pr_number = pr.get("number")
pr_url = pr.get("url")
if pr_number:
    label = f"{CYAN}⇄{RESET} #{pr_number}"
    if pr_url:
        label = f"\033]8;;{pr_url}\033\\{label}\033]8;;\033\\"
    line1.append(label)

# ---- Line 2: context %, rate limits, cost, lines changed ----
line2 = []

context_window = payload.get("context_window") or {}
used = context_window.get("used_percentage")
if used is not None:
    tokens = context_used_tokens(
        context_window=context_window, transcript_path=payload.get("transcript_path")
    )
    window = context_window.get("context_window_size")
    # Models behind a gateway that converts formats (GPT, Gemini) report input tokens only at
    # the end of a streamed reply, so Claude Code's percentage stays 0; the transcript has
    # the real usage.
    if not used and tokens and window:
        used = min(100, tokens / window * 100)
    color = pct_color(used)
    tokens_str = f" ({fmt_tokens(tokens)})" if tokens is not None else ""
    line2.append(f"{color}◉{RESET} ctx {used:.0f}%{tokens_str}")

rate_limits = payload.get("rate_limits") or {}
five_hour_data = rate_limits.get("five_hour", {})
seven_day_data = rate_limits.get("seven_day", {})
five_hour = five_hour_data.get("used_percentage")
seven_day = seven_day_data.get("used_percentage")
if five_hour is not None:
    color = pct_color(five_hour)
    left = fmt_time_left(five_hour_data.get("resets_at"))
    left_str = f" {DIM}({left} left){RESET}" if left else ""
    line2.append(f"{color}⏱{RESET} 5h {five_hour:.0f}%{left_str}")
if seven_day is not None:
    color = pct_color(seven_day)
    left = fmt_time_left(seven_day_data.get("resets_at"))
    left_str = f" {DIM}({left} left){RESET}" if left else ""
    line2.append(f"{color}📅{RESET} 7d {seven_day:.0f}%{left_str}")

cost = payload.get("cost") or {}
total_cost = cost.get("total_cost_usd")
if total_cost is not None:
    line2.append(f"{YELLOW}${total_cost:.2f}{RESET}")

sep = f" {DIM}│{RESET} "
print("  " + sep.join(line1))
if line2:
    print("  " + sep.join(line2))
