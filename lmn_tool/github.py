"""Git and GitHub workflow commands (clone, push, pull, release, sync, status)."""

from __future__ import annotations

import argparse
import shutil
import subprocess

from lmn_tool.utils import error, ok, passthrough, run_command, title, warn


def _require_git() -> bool:
    if not shutil.which("git"):
        error("Git is not installed. In Termux, install it with: pkg install git")
        return False
    return True


def _normalize_repo(repo: str) -> str:
    if repo.startswith(("http://", "https://", "git@", "ssh://")):
        return repo
    if "/" in repo and not repo.startswith((".", "/")):
        return f"https://github.com/{repo}.git"
    return repo


def cmd_clone(args: argparse.Namespace) -> int:
    if not _require_git():
        return 127
    url = _normalize_repo(args.repo)
    cmd = ["git", "clone", url]
    if getattr(args, "dest", None):
        cmd.append(args.dest)
    return passthrough(cmd)


def cmd_status(_args: argparse.Namespace) -> int:
    if not _require_git():
        return 127
    title("Git repository status")
    res = run_command(["git", "status", "-sb"])
    if res.returncode != 0:
        error((res.stdout or "Not inside a Git repository.").strip())
        return res.returncode
    print((res.stdout or "").strip())
    rem = run_command(["git", "remote", "-v"])
    if rem.returncode == 0 and rem.stdout.strip():
        print("\nRemotes:")
        print(rem.stdout.strip())
    return 0


def cmd_pull(args: argparse.Namespace) -> int:
    if not _require_git():
        return 127
    cmd = ["git", "pull"]
    if getattr(args, "remote", None):
        cmd.append(args.remote)
    if getattr(args, "branch", None):
        cmd.append(args.branch)
    return passthrough(cmd)


def cmd_push(args: argparse.Namespace) -> int:
    if not _require_git():
        return 127
    cmd = ["git", "push"]
    if getattr(args, "remote", None):
        cmd.append(args.remote)
    if getattr(args, "branch", None):
        cmd.append(args.branch)
    return passthrough(cmd)


def cmd_sync(_args: argparse.Namespace) -> int:
    if not _require_git():
        return 127
    title("Syncing repository")
    rc = passthrough(["git", "fetch", "--all", "--prune"])
    if rc != 0:
        return rc
    rc = passthrough(["git", "pull", "--rebase"])
    if rc == 0:
        ok("Repository synced.")
    return rc


def cmd_release(args: argparse.Namespace) -> int:
    if not _require_git():
        return 127
    tag = args.tag
    release_title = getattr(args, "title", None) or tag
    notes = getattr(args, "notes", None) or f"Release {tag}"

    if shutil.which("gh"):
        cmd = ["gh", "release", "create", tag, "--title", release_title, "--notes", notes]
        return passthrough(cmd)

    warn("GitHub CLI ('gh') not found; creating annotated Git tag locally instead.")
    res = subprocess.run(["git", "tag", "-a", tag, "-m", release_title], check=False)
    if res.returncode != 0:
        return res.returncode
    ok(f"Created tag '{tag}'. Push it with: lmn github push origin {tag}")
    return 0
