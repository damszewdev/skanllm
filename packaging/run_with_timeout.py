"""Run a command with a wall-clock limit, for packaging smoke tests.

GitHub runners differ in what `timeout` they ship, and a hung GUI bundle should
fail the build in minutes rather than sit in the queue until someone cancels it.
Output is pumped as it arrives, so a timeout still shows the last line reached.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading


def _pump(stream, sink, chunks: list[str]) -> None:
    if stream is None:
        return
    try:
        for line in stream:
            chunks.append(line)
            sink.write(line)
            sink.flush()
    finally:
        stream.close()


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
        bufsize=1,
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
    )
    chunks: list[str] = []
    threads = [
        threading.Thread(target=_pump, args=(process.stdout, sys.stdout, chunks), daemon=True),
        threading.Thread(target=_pump, args=(process.stderr, sys.stderr, chunks), daemon=True),
    ]
    for thread in threads:
        thread.start()
    try:
        code = process.wait(timeout=limit)
    except subprocess.TimeoutExpired:
        print(f"command exceeded {limit:.0f}s: {' '.join(command)}", file=sys.stderr, flush=True)
        process.kill()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        for thread in threads:
            thread.join(timeout=5)
        return 2
    for thread in threads:
        thread.join(timeout=5)
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
