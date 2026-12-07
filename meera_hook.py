#!/usr/bin/env python3
"""meera_hook.py - Claude Code hook client in Python (used on Windows).

Reads the hook JSON from stdin, POSTs it to the MEERA daemon and, if the
daemon is not reachable, speaks directly through meera.py.
Must ALWAYS exit 0 and print nothing.
"""

import os
import socket
import subprocess
import sys
import urllib.request

MEERA_DIR = os.path.dirname(os.path.realpath(__file__))
TOKEN_PATH = os.path.expanduser("~/.meera/token")
DAEMON_URL = "http://127.0.0.1:7777/hook"


def main():
    body = sys.stdin.buffer.read()
    if not body.strip():
        return

    try:
        with open(TOKEN_PATH) as f:
            token = f.read().strip()
    except OSError:
        token = ""

    if token:
        try:
            req = urllib.request.Request(
                DAEMON_URL, data=body, method="POST",
                headers={"Content-Type": "application/json",
                         "X-Meera-Token": token})
            # Bypass any system proxy: this is always localhost
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            opener.open(req, timeout=1).read()
            return
        except (TimeoutError, socket.timeout):
            return   # daemon is busy but has the request; do not speak twice
        except Exception as e:
            if isinstance(getattr(e, "reason", None), (TimeoutError, socket.timeout)):
                return

    # Daemon unreachable. Only events that are spoken need the direct fallback.
    if not any(name in body for name in (b'"Stop"', b'"PermissionRequest"', b'"PreCompact"')):
        return

    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    try:
        subprocess.run(
            [sys.executable, os.path.join(MEERA_DIR, "meera.py")],
            input=body, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=5, **kwargs)
    except Exception:
        pass


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
