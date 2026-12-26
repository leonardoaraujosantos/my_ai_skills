#!/usr/bin/env python3
"""
Sync Claude Code Skills to GitHub Repository

Syncs skills from ~/.claude/skills/ to the my_ai_skills repository.

Usage:
    python sync_skills.py [options]

Options:
    --skill <name>      Sync only a specific skill
    --message <msg>     Custom commit message
    --dry-run           Show what would be synced without making changes
    --list              List all available skills
    --help              Show this help message

Examples:
    python sync_skills.py                           # Sync all skills
    python sync_skills.py --skill youtube-playlist  # Sync specific skill
    python sync_skills.py --message "Fix bug in CC extraction"
    python sync_skills.py --dry-run                 # Preview changes
"""

import os
import sys
import shutil
import subprocess
from pathlib import Path
from datetime import datetime

# Configuration
SKILLS_DIR = Path.home() / ".claude" / "skills"
REPO_URL = "https://github.com/leonardoaraujosantos/my_ai_skills.git"
REPO_LOCAL = Path("/tmp/my_ai_skills")

# All local skills are synced, including this one (it copies into a throwaway
# clone, so there is no recursion to avoid).
EXCLUDE_SKILLS = set()

# File patterns that must never be pushed to the public skills repo.
# These typically contain secrets, credentials, tokens, or local-only config.
EXCLUDE_FILE_PATTERNS = {
    "tokens.json",
    "profiles.json",
    "credentials.json",
    ".credentials.json",
    "secrets.json",
    "servers.json",
    ".env",
    ".env.local",
    ".env.production",
    "storage_state.json",
    "auth.json",
}

# The pentest scope file ships as a placeholder template, but a user may have
# populated their local copy with real target hostnames. Never push a populated
# scope to the public repo; the template (still carrying the markers) is fine.
SCOPE_FILE_NAME = "security-scope.yaml"
_SCOPE_PLACEHOLDER_MARKERS = ("REPLACE_ME", "YYYY-MM-DD")


def _is_populated_scope(path) -> bool:
    """True if a security-scope.yaml has had its template markers replaced."""
    try:
        text = Path(path).read_text()
    except OSError:
        return False
    return not any(marker in text for marker in _SCOPE_PLACEHOLDER_MARKERS)

# Suffixes/prefixes for files to always skip
EXCLUDE_FILE_SUFFIXES = (".pyc", ".pyo")
EXCLUDE_DIR_NAMES = {
    "__pycache__", ".git", ".DS_Store",
    "node_modules", ".complexipy_cache", ".pytest_cache", ".mypy_cache",
}


def _ignore_sensitive(src, names):
    """shutil.copytree ignore callable: drop sensitive files/dirs."""
    ignored = set()
    for name in names:
        if name in EXCLUDE_FILE_PATTERNS:
            print(f"  [skip secret] {src}/{name}")
            ignored.add(name)
        elif name == SCOPE_FILE_NAME and _is_populated_scope(os.path.join(src, name)):
            print(f"  [skip scope] {src}/{name} (populated — not the template)")
            ignored.add(name)
        elif name in EXCLUDE_DIR_NAMES:
            ignored.add(name)
        elif name.endswith(EXCLUDE_FILE_SUFFIXES):
            ignored.add(name)
    return ignored


def run_cmd(cmd, cwd=None, check=True):
    """Run a shell command and return output."""
    result = subprocess.run(
        cmd, shell=True, cwd=cwd, capture_output=True, text=True
    )
    if check and result.returncode != 0:
        print(f"Error: {result.stderr}")
        return None
    return result.stdout.strip()


def list_skills():
    """List all available skills."""
    if not SKILLS_DIR.exists():
        print("No skills directory found.")
        return []

    skills = []
    for item in SKILLS_DIR.iterdir():
        if item.is_dir() and item.name not in EXCLUDE_SKILLS:
            skill_file = item / "SKILL.md"
            if skill_file.exists():
                skills.append(item.name)
    return sorted(skills)


def clone_or_pull_repo():
    """Clone the repo or pull latest changes."""
    if REPO_LOCAL.exists():
        print("Pulling latest changes...")
        result = run_cmd("git pull origin main", cwd=REPO_LOCAL)
        if result is None:
            # Fail hard: pushing from a stale local clone can clobber commits
            # that landed on the remote since it was cloned.
            print("Error: could not pull latest changes. Refusing to push from a "
                  f"possibly-stale copy. Fix the checkout at {REPO_LOCAL} (or delete "
                  "it to force a fresh clone) and retry.")
            return False
    else:
        print("Cloning repository...")
        if run_cmd(f"git clone {REPO_URL} {REPO_LOCAL}") is None:
            return False

    return REPO_LOCAL.exists()


def sync_skill(skill_name, dry_run=False):
    """Sync a single skill to the repo."""
    source = SKILLS_DIR / skill_name
    dest = REPO_LOCAL / skill_name

    if not source.exists():
        print(f"Skill not found: {skill_name}")
        return False

    if dry_run:
        print(f"Would sync: {skill_name}")
        for root, dirs, files in os.walk(source):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIR_NAMES]
            for name in files:
                if (name in EXCLUDE_FILE_PATTERNS
                        or name in EXCLUDE_DIR_NAMES
                        or name.endswith(EXCLUDE_FILE_SUFFIXES)):
                    continue
                if name == SCOPE_FILE_NAME and _is_populated_scope(os.path.join(root, name)):
                    print(f"  [skip scope] {name} (populated)")
                    continue
                rel_path = Path(root, name).relative_to(source)
                print(f"  - {rel_path}")
        return True

    # Remove existing destination
    if dest.exists():
        shutil.rmtree(dest)

    # Copy skill, excluding sensitive files
    shutil.copytree(source, dest, ignore=_ignore_sensitive)
    print(f"Synced: {skill_name}")
    return True


def get_changes(repo_path):
    """Get list of changed files."""
    result = run_cmd("git status --porcelain", cwd=repo_path, check=False)
    if result:
        return [line.strip() for line in result.split("\n") if line.strip()]
    return []


def has_unpushed_commits(repo_path):
    """True if a previous run committed but failed to push."""
    count = run_cmd("git rev-list --count origin/main..HEAD", cwd=repo_path)
    return count not in (None, "0")


def commit_changes(message, repo_path):
    """Commit the staged changes. Returns False on failure."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    full_message = f"{message}\n\nSynced at: {timestamp}"

    # Use a file for commit message to handle special characters
    msg_file = repo_path / ".commit_msg"
    msg_file.write_text(full_message)

    result = run_cmd("git commit -F .commit_msg", cwd=repo_path)
    msg_file.unlink()  # Clean up

    if result is None:
        print("Commit failed.")
        return False

    print(f"Committed: {message}")
    return True


def commit_and_push(message, repo_path):
    """Commit and push changes. Returns False if any git step failed."""
    if run_cmd("git add .", cwd=repo_path) is None:
        return False

    if get_changes(repo_path):
        if not commit_changes(message, repo_path):
            return False
    elif not has_unpushed_commits(repo_path):
        print("No changes to commit.")
        return True

    if run_cmd("git push origin main", cwd=repo_path) is None:
        print("Push failed. You may need to push manually.")
        return False

    print("Pushed to GitHub.")
    return True


def generate_commit_message(synced_skills):
    """Generate a commit message based on synced skills."""
    if len(synced_skills) == 1:
        return f"Update {synced_skills[0]} skill"
    elif len(synced_skills) <= 3:
        return f"Update skills: {', '.join(synced_skills)}"
    else:
        return f"Update {len(synced_skills)} skills"


def print_help():
    """Print help message."""
    print(__doc__)


def main():
    args = sys.argv[1:]

    # Parse arguments
    skill_name = None
    message = None
    dry_run = False
    show_list = False

    i = 0
    while i < len(args):
        if args[i] == '--help':
            print_help()
            return
        elif args[i] == '--skill' and i + 1 < len(args):
            skill_name = args[i + 1]
            i += 2
        elif args[i] == '--message' and i + 1 < len(args):
            message = args[i + 1]
            i += 2
        elif args[i] == '--dry-run':
            dry_run = True
            i += 1
        elif args[i] == '--list':
            show_list = True
            i += 1
        else:
            i += 1

    # List skills
    if show_list:
        skills = list_skills()
        print("Available skills:")
        for s in skills:
            print(f"  - {s}")
        return

    # Clone/pull repo
    if not dry_run:
        if not clone_or_pull_repo():
            print("Error: Could not access repository.")
            sys.exit(1)
    else:
        print("=== DRY RUN ===\n")

    # Determine which skills to sync
    if skill_name:
        skills_to_sync = [skill_name]
    else:
        skills_to_sync = list_skills()

    if not skills_to_sync:
        print("No skills to sync.")
        return

    # Sync skills
    synced = []
    for skill in skills_to_sync:
        if sync_skill(skill, dry_run):
            synced.append(skill)

    if dry_run:
        print(f"\n=== Would sync {len(synced)} skill(s) ===")
        return

    if not synced:
        print("No skills were synced.")
        return

    # Commit and push
    if not message:
        message = generate_commit_message(synced)

    if not commit_and_push(message, REPO_LOCAL):
        sys.exit(1)

    print(f"\nSynced {len(synced)} skill(s) to {REPO_URL}")


if __name__ == "__main__":
    main()
