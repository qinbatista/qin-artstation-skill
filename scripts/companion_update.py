"""Daily fast-forward for one Qin companion. Also shipped with standalone Git installs."""

import argparse
import os
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import date
from pathlib import Path


REPOSITORIES = ("qin-game-enhancement-skill", "qin-optimization-skill", "qin-artstation-skill")
MAIN = "refs/heads/main"


def hidden_process_options():
    if sys.platform != "win32":
        return {}
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    return {"creationflags": subprocess.CREATE_NO_WINDOW, "startupinfo": startup}


def git(root, *arguments):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(key, None)
    result = subprocess.run(["git", *arguments], cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=20, **hidden_process_options())
    return result.stdout.decode("utf-8").strip()


def eligible_head(root, name):
    if Path(git(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise ValueError("Unexpected checkout root")
    host = r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
    if not re.fullmatch(rf"{host}qinbatista/{re.escape(name)}(?:\.git)?/?", git(root, "remote", "get-url", "origin"), re.I):
        return None
    if git(root, "branch", "--show-current") != "main" or git(root, "status", "--porcelain", "--untracked-files=normal"):
        return None
    if any((root / ".git" / flag).exists() for flag in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-apply", "rebase-merge")):
        return None
    return git(root, "rev-parse", "HEAD")


def fast_forward(root, name):
    before = eligible_head(root, name)
    if not before:
        return "protected"
    tip, ref = git(root, "ls-remote", "--exit-code", "--refs", "origin", MAIN).split()
    if ref != MAIN or not re.fullmatch("[a-f0-9]{40}", tip):
        raise ValueError("Unexpected main revision")
    if tip == before:
        return "current"
    git(root, "fetch", "--no-tags", "--no-recurse-submodules", "origin", MAIN)
    if git(root, "rev-parse", "FETCH_HEAD") != tip:
        return "changed"
    git(root, "merge-base", "--is-ancestor", before, tip)
    if git(root, "rev-list", "--min-parents=2", f"{before}..{tip}") or eligible_head(root, name) != before:
        return "protected"
    git(root, "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", tip)
    if git(root, "rev-parse", "HEAD") != tip:
        raise ValueError("Unexpected revision after fast-forward")
    return "updated"


def check_daily(root, name, *, cloned=False):
    """Claim the local date before network I/O. A failed check never blocks ordinary use."""
    if os.environ.get("QIN_SKILLS_OFFLINE") == "1" or name not in REPOSITORIES:
        return
    try:
        if root.resolve() != root or not (root / ".git").is_dir() or (root / ".git").is_symlink():
            return
        state = root / "Cache" / "skill-updates" / "daily.sqlite3"
        if state.resolve() != state:
            return
        if not state.exists():
            # Never turn an older checkout into a dirty tree by recording the check.
            git(root, "check-ignore", "-q", "--", "Cache/skill-updates/daily.sqlite3")
            state.parent.mkdir(parents=True, exist_ok=True)
        today = date.today().isoformat()
        with closing(sqlite3.connect(state, timeout=3)) as db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE IF NOT EXISTS checks (id INTEGER PRIMARY KEY, day TEXT, result TEXT)")
                if db.execute("SELECT 1 FROM checks WHERE id=1 AND day=?", (today,)).fetchone():
                    return
                db.execute("INSERT OR REPLACE INTO checks VALUES (1, ?, 'started')", (today,))
            result = "failed"
            try:
                result = "cloned" if cloned else fast_forward(root, name)
            finally:
                with db:
                    db.execute("UPDATE checks SET result=? WHERE id=1 AND day=?", (result, today))
            return result
    except (OSError, ValueError, RuntimeError, sqlite3.Error, subprocess.SubprocessError):
        return "failed"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=REPOSITORIES)
    outcome = check_daily(Path(__file__).resolve().parents[1], parser.parse_args().name)
    if outcome == "updated":
        print(outcome)
    elif outcome == "failed":
        print("Update unavailable. Using the local checkout.", file=sys.stderr)
