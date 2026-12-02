"""Run a command with a wall-clock limit, for packaging smoke tests.

GitHub runners differ in what `timeout` they ship, and a hung GUI bundle should
fail the build in minutes rather than sit in the queue until someone cancels it.
On a timeout the partial output is printed, so the log shows how far the command
got before it stalled.
"""

from __future__ import annotations

import os
import subprocess
import sys


def _text(value: str | bytes | None) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value or ""


def main(argv: list[str]) -> int:
    if len(argv) < 4 or argv[2] != "--":
        print("usage: run_with_timeout.py SECONDS -- COMMAND [ARG...]", file=sys.stderr)
        return 64
    limit = float(argv[1])
    command = argv[3:]
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
    )
    try:
        stdout, stderr = process.communicate(timeout=limit)
    except subprocess.TimeoutExpired as expired:
        sys.stdout.write(_text(expired.stdout))
        sys.stderr.write(_text(expired.stderr))
        sys.stdout.flush()
        print(f"command exceeded {limit:.0f}s: {' '.join(command)}", file=sys.stderr)
        process.kill()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()
        return 2
    sys.stdout.write(stdout or "")
    sys.stderr.write(stderr or "")
    return process.returncode


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
