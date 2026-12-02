"""Run a command with a wall-clock limit, for packaging smoke tests.

GitHub runners differ in what `timeout` they ship, and a hung GUI bundle should
fail the build in minutes rather than sit in the queue until someone cancels it.
"""

from __future__ import annotations

import subprocess
import sys


def main(argv: list[str]) -> int:
    if len(argv) < 4 or argv[2] != "--":
        print("usage: run_with_timeout.py SECONDS -- COMMAND [ARG...]", file=sys.stderr)
        return 64
    limit = float(argv[1])
    command = argv[3:]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=limit)
    except subprocess.TimeoutExpired:
        print(f"command exceeded {limit:.0f}s: {' '.join(command)}", file=sys.stderr)
        return 2
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
