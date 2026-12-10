"""Maintainer release driver — mechanical steps automatic, prose manual.

Moon's release has three kinds of work:

  1. MECHANICAL — version strings that always move together
     (APP_VERSION, the updater fallback, the npm package version, the
     README headline, the docs download page). `bump` rewrites these and
     NOTHING else.
  2. PROSE — "What's new", the versions.html release section, README
     prose, npm history. `bump` never touches these; it prints exactly
     what to write and where.
  3. OUTWARD — tag + GitHub release + npm publish. `tag` pushes the tag
     and creates the release; npm is NEVER touched (it is the
     maintainer's phone-side call, always).

Nothing happens without an explicit --execute. The default is a dry-run
plan. `bump --execute` additionally requires a clean working tree.
`tag --execute` requires APP_VERSION already at the new version and the
test suite green (tools/ci_report.py).
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")

# Mechanical rewrites, in order. Patterns are built from the OLD version
# at call time — never a bare \d+ wildcard, or historical changelog
# entries (**v2.3.0** …) would be rewritten too.

DOCS = ["docs/index.html"]  # token replace of vX.Y.Z — safe there (no historical sections)

PROSE_REMINDERS = [
    "docs/docs.html     — rewrite the \"What’s new in vX.Y.Z\" section (heading + body)",
    "docs/versions.html — add a new vX.Y.Z section (copy the v2.4.0 one); keep old sections untouched",
    "README.md           — refresh the one-line description if the release theme changed",
    "docs/docs.html      — check the release notes list covers what actually shipped",
    "pkg/npm/README.md   — add a history entry IF launch.py changed; npm version stays frozen otherwise",
    "SHA256SUMS          — attached automatically by the release-sums workflow after the release publishes",
]

NPM_REMINDER = """\
npm (maintainer's phone only — NEVER from here):
  cd ~/moon-test && git fetch origin && git checkout v{new}
  cd pkg/npm && npm pack --dry-run    # sanity: file list, version {new}
  npm publish                          # only if launch.py/bin changed since the last cut"""


def _read(root, rel):
    with open(os.path.join(root, rel), "r", encoding="utf-8") as f:
        return f.read()


def _write(root, rel, content):
    with open(os.path.join(root, rel), "w", encoding="utf-8") as f:
        f.write(content)


def bump_content(rel: str, content: str, old: str, new: str):
    """Return (new_content, n_replacements). Pure — no I/O."""
    esc = re.escape(old)
    if rel == "core/updater.py":
        # Only the except-branch fallback carries a literal APP_VERSION;
        # the imported value stays untouched.
        pat = re.compile(r'APP_VERSION = "' + esc + r'"')
        return pat.subn(f'APP_VERSION = "{new}"', content)
    if rel == "config/settings.py":
        pat = re.compile(r'APP_VERSION = "' + esc + r'"')
        return pat.subn(f'APP_VERSION = "{new}"', content)
    if rel == "pkg/npm/package.json":
        pat = re.compile(r'"version": "' + esc + r'"')
        return pat.subn(f'"version": "{new}"', content)
    if rel == "README.md":
        pat = re.compile(r'\*\*v' + esc + r'\*\*')
        return pat.subn(f'**v{new}**', content)
    if rel == "docs/index.html":
        return content.replace(f"v{old}", f"v{new}"), content.count(f"v{old}")
    raise ValueError(f"no rule for {rel}")


def git(root, *args):
    r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def tree_dirty(root) -> bool:
    code, out = git(root, "status", "--porcelain")
    return code != 0 or bool(out.strip())


def current_version(root) -> str:
    m = re.search(r'APP_VERSION = "(\d+\.\d+\.\d+)"',
                  _read(root, "config/settings.py"))
    if not m:
        raise SystemExit("could not read APP_VERSION from config/settings.py")
    return m.group(1)


def tag_exists(root, tag) -> bool:
    code, out = git(root, "tag", "-l", tag)
    return code == 0 and bool(out.strip())


def find_repo_root(start: str) -> str:
    code, out = git(start, "rev-parse", "--show-toplevel")
    if code != 0:
        raise SystemExit("not inside a git repository")
    return out.strip()


TARGETS = ["config/settings.py", "core/updater.py", "pkg/npm/package.json",
           "README.md"] + DOCS


def cmd_check(args) -> int:
    root = find_repo_root(".")
    old = current_version(root)
    new = args.version
    if not SEMVER_RE.match(new):
        raise SystemExit(f"not a semver version: {new!r}")
    if old == new:
        print(f"version is already {new} — nothing to bump")
        return 1
    tag = f"v{new}"
    print(f"release plan: v{old} → v{new}\n")
    print("mechanical (bump --execute rewrites these):")
    for rel in TARGETS:
        content = _read(root, rel)
        out, n = bump_content(rel, content, old, new)
        print(f"  {rel:28} {n} replacement(s)")
    print("\nmanual prose (NOT rewritten — your job):")
    for line in PROSE_REMINDERS:
        print(f"  - {line.replace('X.Y.Z', new)}")
    print(f"\noutward (tag --execute does 1 and 2; npm never):")
    print(f"  1. git tag {tag} && git push origin {tag}")
    print(f"  2. gh release create {tag} --title {tag} --notes-file <notes.md>")
    print(f"  3. the release-sums workflow attaches SHA256SUMS automatically")
    print("\n" + NPM_REMINDER.format(new=new))
    if tag_exists(root, tag):
        print(f"\nWARNING: tag {tag} already exists")
    return 0


def cmd_bump(args) -> int:
    root = find_repo_root(".")
    old = current_version(root)
    new = args.version
    if not SEMVER_RE.match(new):
        raise SystemExit(f"not a semver version: {new!r}")
    if old == new:
        raise SystemExit(f"version is already {new}")
    print(f"bump v{old} → v{new}")
    changes = []
    for rel in TARGETS:
        content = _read(root, rel)
        out, n = bump_content(rel, content, old, new)
        changes.append((rel, out, n))
        print(f"  {rel:28} {n} replacement(s)")
    if not args.execute:
        print("\ndry-run — re-run with --execute to write the changes")
        return 0
    if tree_dirty(root):
        raise SystemExit("working tree is dirty — commit or stash first (bump --execute writes files)")
    for rel, out, n in changes:
        if n:
            _write(root, rel, out)
    print("\nwritten. Now: rewrite the prose sections listed under `check`, run the")
    print("tests, then `tools/release.py tag v%s --execute`." % new)
    return 0


def cmd_tag(args) -> int:
    root = find_repo_root(".")
    new = args.version
    if not SEMVER_RE.match(new):
        raise SystemExit(f"not a semver version: {new!r}")
    tag = f"v{new}"
    cur = current_version(root)
    if cur != new:
        raise SystemExit(f"APP_VERSION is {cur}, expected {new} — run bump first")
    if tag_exists(root, tag):
        raise SystemExit(f"tag {tag} already exists")
    print(f"tag plan: {tag}")
    print("  1. python3 tools/ci_report.py   (suite must be green)")
    print(f"  2. git tag {tag}")
    print(f"  3. git push origin {tag}")
    print(f"  4. gh release create {tag} --title {tag} --notes-file {args.notes or '<notes.md>'}")
    if not args.execute:
        print("\ndry-run — re-run with --execute to do it")
        return 0
    if tree_dirty(root):
        raise SystemExit("working tree is dirty — commit the release first")
    notes = args.notes if not args.notes or os.path.isabs(args.notes) else os.path.join(root, args.notes)
    if notes and not os.path.isfile(notes):
        raise SystemExit(f"notes file not found: {notes} — refusing to tag")
    if notes:
        try:
            with open(notes, "rb") as f:
                f.read(1)
        except OSError:
            raise SystemExit(f"notes file not readable: {notes} — refusing to tag")
    if not args.skip_tests:
        r = subprocess.run([sys.executable, os.path.join(root, "tools", "ci_report.py")],
                           cwd=root)
        if r.returncode != 0:
            raise SystemExit("test suite is not green — refusing to tag")
    for cmd in (["tag", tag], ["push", "origin", tag]):
        code, out = git(root, *cmd)
        print(out)
        if code != 0:
            raise SystemExit(f"git {' '.join(cmd)} failed")
    if args.notes:
        r = subprocess.run(["gh", "release", "create", tag, "--title", tag,
                            "--notes-file", notes], cwd=root)
        if r.returncode != 0:
            raise SystemExit("gh release create failed — create the release manually (tag already pushed)")
    else:
        print("no --notes given — create the GitHub release with:")
        print(f"  gh release create {tag} --title {tag} --notes-file <notes.md>")
        print("the release-sums workflow attaches SHA256SUMS automatically afterwards")
    print("\n" + NPM_REMINDER.format(new=new))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, notes=False):
        p = sub.add_parser(name)
        p.add_argument("version", help="X.Y.Z (no leading v)")
        p.add_argument("--execute", action="store_true", help="actually do it (default: dry-run plan)")
        if notes:
            p.add_argument("--notes", default=None, help="markdown notes for the GitHub release")
            p.add_argument("--skip-tests", action="store_true", help="tag without running the suite (not recommended)")
        p.set_defaults(fn=fn)

    add("check", cmd_check)
    add("bump", cmd_bump)
    add("tag", cmd_tag, notes=True)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
