#!/usr/bin/env python3
"""meera_chats.py - find Claude desktop chats whose work is merged.

Read-only. Looks at the Claude desktop app's list of chats and at git, and
reports which chats are ready to be archived. MEERA never archives anything
itself: the dashboard hands the chosen list to Claude, which archives through
the app's own archive feature.

Run directly to print the report:  python3 meera_chats.py
"""

import glob
import json
import os
import subprocess
import sys
import time

IS_WINDOWS = sys.platform == "win32"
RECENT_S = 15 * 60          # a chat touched this recently is left alone
GIT_TIMEOUT = 6


def sessions_dir():
    if IS_WINDOWS:
        base = os.environ.get("APPDATA") or os.path.expanduser("~/AppData/Roaming")
        return os.path.join(base, "Claude", "claude-code-sessions")
    return os.path.expanduser("~/Library/Application Support/Claude/claude-code-sessions")


def _git(cwd, *args):
    """Run git; returns (ok, stdout)."""
    kwargs = {}
    if IS_WINDOWS:
        kwargs["creationflags"] = 0x08000000  # no console window
    try:
        p = subprocess.run(["git", "-C", cwd, *args], capture_output=True,
                           text=True, timeout=GIT_TIMEOUT, **kwargs)
        return p.returncode == 0, p.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return False, ""


def _load_sessions():
    out = []
    for path in glob.glob(os.path.join(sessions_dir(), "*", "*", "local_*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and d.get("sessionId") and not d.get("isArchived"):
            out.append(d)
    return out


def _project_name(d):
    for anchor in d.get("gitAnchors") or []:
        root = anchor.get("gitRoot") if isinstance(anchor, dict) else None
        if root and "/.claude/worktrees/" not in root.replace("\\", "/"):
            return os.path.basename(root.rstrip("/\\"))
    return os.path.basename(str(d.get("originCwd") or d.get("cwd") or "").rstrip("/\\"))


def _main_repo(d):
    for anchor in d.get("gitAnchors") or []:
        root = anchor.get("gitRoot") if isinstance(anchor, dict) else None
        if root and "/.claude/worktrees/" not in root.replace("\\", "/") and os.path.isdir(root):
            return root
    return ""


def _check_worktree(d):
    """Chat with its own branch. Returns (ready, preselect, reason)."""
    wt = d.get("worktreePath")
    base = d.get("sourceBranch") or ""
    repo = wt if wt and os.path.isdir(wt) else _main_repo(d)
    if not repo:
        return False, False, "Its folder no longer exists"

    if wt and os.path.isdir(wt):
        ok, branch = _git(wt, "rev-parse", "--abbrev-ref", "HEAD")
        ref = "HEAD"
        if not ok:
            return False, False, "Could not read its git branch"
        ok, dirty = _git(wt, "status", "--porcelain")
        if ok and dirty:
            n = len(dirty.splitlines())
            return False, False, f"{n} uncommitted change{'s' if n != 1 else ''}"
    else:
        branch = d.get("branch") or ""
        ref = branch
        ok, _ = _git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
        if not ok:
            return True, True, "Its branch was deleted (already cleaned up)"

    if not base:
        ok, head = _git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
        base = head.split("/", 1)[1] if ok and "/" in head else ""
    if not base:
        for cand in ("main", "master"):
            if _git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{cand}")[0]:
                base = cand
                break
    if not base:
        return False, False, "Could not find the main branch to compare with"

    ok, ahead = _git(repo, "rev-list", "--count", f"{base}..{ref}")
    if not ok:
        return False, False, f"Could not compare with {base}"
    if ahead != "0":
        # Commits may have landed as copies (rebase / cherry-pick)
        ok, cherry = _git(repo, "cherry", base, ref)
        missing = [l for l in cherry.splitlines() if l.startswith("+")] if ok else ["?"]
        if missing:
            n = len(missing)
            return False, False, f"{n} commit{'s' if n != 1 else ''} not in {base} yet"
        return True, True, f"Merged into {base}"

    ok, moves = _git(repo, "reflog", "show", "--format=%h", branch)
    if ok and len(moves.splitlines()) <= 1:
        return True, False, "No commits were made in this chat"
    return True, True, f"Merged into {base}"


_shared_cache = {}


def _check_shared(d):
    """Chat that worked directly in the project folder (no branch of its own).
    Many chats share one folder, so the answer is computed once per folder."""
    cwd = d.get("cwd") or ""
    if cwd not in _shared_cache:
        _shared_cache[cwd] = _check_shared_folder(cwd)
    return _shared_cache[cwd]


def _check_shared_folder(cwd):
    if not cwd or not os.path.isdir(cwd):
        return False, False, "Its folder no longer exists"
    ok, inside = _git(cwd, "rev-parse", "--is-inside-work-tree")
    if not ok or inside != "true":
        return False, False, "Not a git project, so nothing to merge"
    ok, branch = _git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
    ok2, dirty = _git(cwd, "status", "--porcelain")
    if ok2 and dirty:
        return False, False, f"The project folder has uncommitted changes (on {branch})"
    ok, upstream_ahead = _git(cwd, "rev-list", "--count", "@{upstream}..HEAD")
    if not ok:
        return False, False, f"{branch} has no remote to check against"
    if upstream_ahead != "0":
        return False, False, f"{upstream_ahead} commit(s) on {branch} not pushed yet"
    return True, False, f"Worked directly on {branch}; everything is committed and pushed"


def ready_chats(live_states=None):
    """Classify every open chat. live_states: {cli_session_id: state} from the daemon."""
    live_states = live_states or {}
    _shared_cache.clear()
    now_ms = time.time() * 1000
    ready, not_ready = [], []
    for d in _load_sessions():
        row = {
            "session_id": d["sessionId"],
            "title": d.get("title") or "Untitled chat",
            "project": _project_name(d),
            "branch": d.get("branch") or "",
            "last_activity": (d.get("lastActivityAt") or 0) / 1000.0,
        }
        state = live_states.get(d.get("cliSessionId") or "")
        if state in ("working", "waiting", "compacting"):
            row["reason"] = "Waiting for you" if state == "waiting" else "Still working"
            not_ready.append(row)
            continue
        if now_ms - (d.get("lastActivityAt") or 0) < RECENT_S * 1000:
            row["reason"] = "Active in the last 15 minutes"
            not_ready.append(row)
            continue

        if d.get("worktreePath"):
            ok, preselect, reason = _check_worktree(d)
        else:
            ok, preselect, reason = _check_shared(d)
        row["reason"] = reason
        if ok:
            row["preselect"] = preselect
            ready.append(row)
        else:
            not_ready.append(row)

    ready.sort(key=lambda r: (not r["preselect"], r["project"], -r["last_activity"]))
    not_ready.sort(key=lambda r: (r["project"], -r["last_activity"]))
    return {"ready": ready, "not_ready": not_ready,
            "app_found": os.path.isdir(sessions_dir())}


if __name__ == "__main__":
    report = ready_chats()
    for key in ("ready", "not_ready"):
        print(f"\n{key.upper().replace('_', ' ')} ({len(report[key])})")
        for r in report[key]:
            mark = "[x]" if r.get("preselect") else "[ ]"
            print(f"  {mark if key == 'ready' else '   '} {r['project'][:18]:<18} "
                  f"{r['title'][:44]:<44} {r['reason']}")
