#!/usr/bin/env python3
"""Install the ticket orchestration workflow on this machine. Safe to run again: it updates in place.

It copies the helpers and role files from this checkout into <root>/.orchestra; after a `git pull`
here, run it again to update the install. It never touches the repos themselves, a ticket's folder, or text outside
its own marked block in <root>/CLAUDE.md and <root>/AGENTS.md.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = Path.home()
CONFIG = Path(os.environ.get("ORCHESTRA_CONFIG") or HOME / ".config" / "orchestra" / "config.json")
STAMP = time.strftime("%Y-%m-%d-%H%M%S")
BEGIN, END = "<!-- orchestra:begin", "<!-- orchestra:end -->"
problems, notes = [], []


def say(mark, text):
    print(f"  {mark} {text}")


def have(cmd):
    return shutil.which(cmd) is not None


def run(args):
    try:
        return subprocess.run(args, text=True, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None


def digest(path):
    """One hash for a file, or for every file in a folder."""
    h = hashlib.sha256()
    for f in ([path] if path.is_file() else sorted(q for q in path.rglob("*") if q.is_file() and "__pycache__" not in q.parts)):
        h.update(str(f.relative_to(path.parent)).encode() + b"\0" + f.read_bytes())
    return h.hexdigest()


def put(src, dst, seen):
    """Copy src (a file or a folder) to dst. Copies, not links: an agent's sandbox may refuse to run a helper
    that is a link to a file outside the repos folder. `seen` holds the hash of what the last install put there:
    anything else found at dst is the user's own and is kept as a backup."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    want = digest(src)
    if dst.is_symlink():
        dst.unlink()
    elif dst.exists():
        have_now = digest(dst)
        if have_now == want:
            seen[str(dst)] = want
            return False
        if seen.get(str(dst)) != have_now:
            backup = dst.with_name(f"{dst.name}.bak-{STAMP}")
            dst.rename(backup)
            notes.append(f"kept your previous {dst} as {backup.name}")
        elif dst.is_dir():
            shutil.rmtree(dst)
        else:
            dst.unlink()
    if src.is_dir():
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", ".*"))
    else:
        shutil.copy2(src, dst)
    seen[str(dst)] = want
    return True


def block_into(path, block):
    """Put the managed block into an instructions file, replacing an earlier copy and nothing else."""
    text = path.read_text() if path.exists() else ""
    if BEGIN in text and END in text:
        i, j = text.index(BEGIN), text.index(END) + len(END)
        new = text[:i] + block.strip() + text[j:]
    else:
        new = (text.rstrip() + "\n\n" if text.strip() else "") + block.strip() + "\n"
    if new != text:
        path.write_text(new)
        say("+", f"wrote the workflow's section into {path}")


def codex_trusted(text, folder):
    m = re.search(r'^\[projects\.(["\'])' + re.escape(str(folder)) + r'\1\]\s*$(.*?)(?=^\[|\Z)', text, re.M | re.S)
    return bool(m and re.search(r'^\s*trust_level\s*=\s*"trusted"', m.group(2), re.M))


def pretrust(root, found, ask, flag):
    """Claude Code and Codex each ask "trust this folder" once per repo (a worktree counts as its main checkout)
    and record the answer: Claude Code in ~/.claude.json, Codex in ~/.codex/config.toml. A reviewer or worker that
    meets the question stops until the user answers it in that tab. Answering for every repo here is the user's
    decision: asked outright (default no), or given with --trust-repos. Never implied by --yes."""
    cstate, xstate = HOME / ".claude.json", HOME / ".codex" / "config.toml"
    try:
        data = json.loads(cstate.read_text())
    except (OSError, ValueError):
        data = None
    try:
        xtext = xstate.read_text() if have("codex") else None
    except OSError:
        xtext = None
    projects = (data or {}).get("projects", {})
    new_c = [d for d in found if not (projects.get(str(root / d)) or {}).get("hasTrustDialogAccepted")] if have("claude") else []
    # A repo Codex already has a table for (trusted or not) is left alone: a second table would break the file.
    new_x = [d for d in found if not re.search(r'^\[projects\.["\']' + re.escape(str(root / d)) + r'["\']\]', xtext, re.M)] \
        if xtext is not None else []
    if data is None and new_c:
        notes.append("Claude Code has not been run on this machine yet, so the installer cannot record folder trust for it: "
                     "run `claude` once in each repo and accept \"trust this folder\"")
        new_c = []
    if have("codex") and xtext is None:
        notes.append("Codex has not been run on this machine yet, so the installer cannot record folder trust for it: "
                     "run `codex` once in each repo and accept its trust question")
    if not new_c and not new_x:
        if found:
            say("ok", "every repo here is already trusted by the agent CLIs that ask (Claude Code, Codex)")
        return
    pending = "; ".join(f"{label}: {', '.join(v)}" for label, v in (("Claude Code", new_c), ("Codex", new_x)) if v)
    manual = (f"folder trust has not been answered for ({pending}). Run that CLI once in each repo and accept, or its "
              "reviewers and workers on that repo stop at the prompt")
    yes = flag
    if not yes and ask:
        print(f"  Not yet trusted ({pending})")
        print("  Trusting a repo lets the agent CLI read, edit and run files in it, including the repo's own settings and hooks.")
        yes = input("  Mark these repos as trusted now, so no agent stops to ask? Only for code you know. [y/N] ").strip().lower() in ("y", "yes")
    if not yes:
        notes.append(manual + ", or run this installer again with --trust-repos")
        return
    if new_c:
        shutil.copy2(cstate, cstate.with_name(f".claude.json.bak-{STAMP}"))
        data = json.loads(cstate.read_text())                 # again, as late as possible: Claude Code rewrites this file
        for d in new_c:
            data.setdefault("projects", {}).setdefault(str(root / d), {})["hasTrustDialogAccepted"] = True
        tmp = cstate.with_name(".claude.json.orchestra-tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n")
        os.replace(tmp, cstate)
        time.sleep(1.5)
        kept = json.loads(cstate.read_text()).get("projects", {})
        lost = [d for d in new_c if not (kept.get(str(root / d)) or {}).get("hasTrustDialogAccepted")]
        if lost:
            notes.append("a running Claude Code session wrote over the trust setting for: " + ", ".join(lost)
                         + ". Close your Claude Code sessions and run the installer again with --trust-repos")
        say("+", f"Claude Code now trusts: {', '.join(d for d in new_c if d not in lost) or 'nothing new'} "
                 f"(previous file kept as .claude.json.bak-{STAMP})")
    if new_x:
        shutil.copy2(xstate, xstate.with_name(f"config.toml.bak-{STAMP}"))
        text = xstate.read_text()
        add = "".join(f'\n[projects.{json.dumps(str(root / d))}]\ntrust_level = "trusted"\n' for d in new_x)
        tmp = xstate.with_name("config.toml.orchestra-tmp")
        tmp.write_text(text + ("" if text.endswith("\n") or not text else "\n") + add)
        os.chmod(tmp, xstate.stat().st_mode & 0o777)
        os.replace(tmp, xstate)
        say("+", f"Codex now trusts: {', '.join(new_x)} (previous file kept as config.toml.bak-{STAMP})")


# The team's fork of Herdr Power Tools: the pull request, Linear and container panels, the usage widget with
# Gemini costs, the layout and the themes.
HERDR_PACK_URL = "https://github.com/Mothbruh/herdr-powertools.git"


def herdr_look(cfg, source, ask, yes):
    """Install the Herdr side panels and layout from the Power Tools fork (its own team/install.py does the work)."""
    source = source or cfg.get("herdr_pack") or HERDR_PACK_URL
    sibling = HERE.parent / "herdr-powertools"
    if not source and (sibling / "team" / "install.py").exists():
        source = str(sibling)
    if not source:
        notes.append("the Herdr panels (pull requests, Linear, containers, usage) were not installed: no source for the "
                     "Power Tools fork is set. Pass --herdr-pack <git URL or folder>")
        return
    pack = Path(source).expanduser()
    if not pack.is_dir():                                  # a git URL: keep a clone where Herdr packs usually live
        pack = HOME / ".local" / "share" / "herdr-gallery" / "herdr-powertools-team"
        sys.stdout.flush()
        if (pack / ".git").exists():
            r = subprocess.run(["git", "-C", str(pack), "pull", "--ff-only", "--quiet"])
        else:
            pack.parent.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(["git", "clone", "--quiet", "--", source, str(pack)])
        if r.returncode != 0:
            notes.append(f"could not fetch the Power Tools fork from {source}: the Herdr panels were not installed")
            return
    if not (pack / "team" / "install.py").exists():
        notes.append(f"{pack} is not the team's Power Tools fork (no team/install.py): the Herdr panels were not installed")
        return
    if ask and input("  Install the Herdr panels, layout and themes (Power Tools fork)? [Y/n] ").strip().lower() not in ("", "y", "yes"):
        return
    cfg["herdr_pack"] = source
    sys.stdout.flush()
    r = subprocess.run([sys.executable, str(pack / "team" / "install.py")] + (["--yes"] if yes or not ask else []))
    if r.returncode != 0:
        notes.append("the Power Tools fork's installer failed (see above)")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", help="the folder that holds your repos (default: the one already configured, else you are asked)")
    p.add_argument("--yes", action="store_true", help="do not ask anything; take the defaults")
    p.add_argument("--trust-repos", action="store_true",
                   help="mark every repo in the folder as trusted for Claude Code and Codex, so their agents never stop at \"trust this folder\"")
    p.add_argument("--herdr-pack", metavar="URL_OR_DIR",
                   help="the team's fork of Herdr Power Tools (default: the one configured, else ../herdr-powertools)")
    p.add_argument("--no-deps", action="store_true", help="only report missing tools; do not install them with Homebrew")
    a = p.parse_args()
    ask = sys.stdin.isatty() and not a.yes
    try:
        cfg = json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        cfg = {}

    print("1. Tools")
    if sys.version_info < (3, 9):
        problems.append(f"python3 is {sys.version.split()[0]}; 3.9 or newer is needed")
    # (command, what it is for, Homebrew formula, needed?)
    tools = (("git", "worktrees and branches", "git", True),
             ("gh", "opening pull requests", "gh", True),
             ("nvim", "showing you each diff (Diffview)", "neovim", True),
             ("curl", "Linear", "curl", True),
             ("leaf", "reading Linear issues in a pane (Rex palette)", "leaf-markdown-viewer", False),
             ("docker", "the Containers picker (Rex palette)", "", False))
    missing = [t for t in tools if not have(t[0])]
    for cmd, *_ in tools:
        if have(cmd):
            say("ok", cmd)
    brewable = [t for t in missing if t[2]]
    if brewable and have("brew") and not a.no_deps:
        names = ", ".join(t[0] for t in brewable)
        if not ask or input(f"  Missing: {names}. Install with Homebrew? [Y/n] ").strip().lower() in ("", "y", "yes"):
            sys.stdout.flush()
            subprocess.run(["brew", "install", *[t[2] for t in brewable]])
    for cmd, why, formula, needed in missing:
        if have(cmd):
            say("+", f"{cmd} installed")
            continue
        fix = f"brew install {formula}" if formula else "optional: OrbStack or Docker Desktop"
        if not have("brew") and formula:
            fix += " (Homebrew is not installed: https://brew.sh)"
        (problems if needed else notes).append(f"{cmd} is missing (used for {why}): {fix}")
    if have("gh") and (r := run(["gh", "auth", "status"])) and r.returncode != 0:
        problems.append("gh is not signed in: gh auth login")
    agents = (("claude", "Claude Code", "brew install --cask claude-code, then run `claude` once to sign in"),
              ("agy", "Antigravity (Gemini)", "brew install --cask antigravity-cli, then run `agy` once to sign in"),
              ("codex", "Codex (GPT)", "brew install --cask codex, then `codex login`"))
    for cmd, label, fix in agents:
        say("ok" if have(cmd) else "--", f"{label}" + ("" if have(cmd) else f": not installed ({fix})"))
    if not any(have(c) for c, *_ in agents):
        problems.append("no agent CLI is installed: install and sign in to at least one of claude, agy, codex")
    herdr = have("herdr-app") and have("hc")
    rex = (Path("/Applications/Rex.app").exists() or have("rex"))
    say("ok" if herdr else "--", "Herdr (herdr-app and hc on PATH)" + ("" if herdr else ": not found"))
    say("ok" if rex else "--", "Rex" + ("" if rex else ": not found"))
    if not herdr and not rex:
        problems.append("neither Herdr nor Rex is installed: the workflow runs inside one of them")

    print("\n2. Repos folder")
    root = a.root or cfg.get("root")
    if not root:
        default = str(HERE.parent) if any((d / ".git").exists() for d in HERE.parent.iterdir() if d != HERE and d.is_dir()) \
            else str(HOME / "Repos")
        root = (input(f"  Folder that holds your git checkouts [{default}]: ").strip() or default) if ask else default
    root = Path(root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    found = sorted(d.name for d in root.iterdir() if not d.name.startswith(".") and (d / ".git").exists())
    say("ok", f"{root} ({len(found)} git checkouts: {', '.join(found) or 'none yet, clone your repos here'})")
    if have("claude"):
        pretrust(root, found, ask, a.trust_repos)
    for d in found:
        r = run(["git", "-C", str(root / d), "symbolic-ref", "--short", "refs/remotes/origin/HEAD"])
        if not r or r.returncode != 0:
            notes.append(f"{d}: origin/HEAD is not set, so its base branch is unknown. Fix: git -C {root / d} remote set-head origin -a")

    print("\n3. Files")
    orch = root / ".orchestra"
    manifest = orch / ".installed.json"
    try:
        seen = json.loads(manifest.read_text())
    except (OSError, ValueError):
        seen = {}
    changed = [f for f in ("hrd", "rxd", "orchestra_common.py") if put(HERE / "bin" / f, orch / "bin" / f, seen)]
    changed += [f for f in ("guard.py", "roles", "pr-template.md", "models.json") if put(HERE / "herdr" / f, orch / "herdr" / f, seen)]
    manifest.write_text(json.dumps(seen, indent=2) + "\n")
    say("ok", f"{orch}/bin and {orch}/herdr " + (f"updated ({', '.join(changed)})" if changed else "are up to date")
        + f". To update later: git -C {HERE} pull && {HERE}/install.sh")
    cfg["root"] = str(root)
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(cfg, indent=2) + "\n")
    say("ok", f"{CONFIG}")
    block = (HERE / "instructions" / "root-instructions.md").read_text().replace("{{ROOT}}", str(root))
    for name in ("CLAUDE.md", "AGENTS.md"):        # Claude Code reads the first; Codex, AGY and most others the second
        block_into(root / name, block)

    print("\n4. Editor")
    if have("nvim"):
        r = run(["nvim", "--headless", "+lua io.stdout:write(tostring(vim.fn.exists(':DiffviewOpen')))", "+qa"])
        if r and "2" in (r.stdout + r.stderr):
            say("ok", "nvim has Diffview")
        else:
            lazy = HOME / ".config" / "nvim" / "lua" / "plugins"
            if lazy.is_dir() and not (lazy / "diffview.lua").exists():
                shutil.copy(HERE / "nvim" / "diffview.lua", lazy / "diffview.lua")
                say("+", f"added {lazy / 'diffview.lua'} (lazy.nvim installs it the next time nvim starts)")
            else:
                notes.append("nvim has no :DiffviewOpen. Add the plugin sindrets/diffview.nvim (nvim/diffview.lua here is a lazy.nvim spec)")

    print("\n5. Apps")
    if rex:
        target = HOME / ".config" / "rex" / "init.lua"
        src = (HERE / "rex" / "init.lua").read_text()
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(src)
            say("+", f"wrote {target}: palette actions and shortcuts (Rex: `rex config reload`)")
        elif target.read_text() != src:
            (target.parent / "init.lua.orchestra").write_text(src)
            notes.append(f"you already have {target}: the workflow's version is next to it as init.lua.orchestra, merge what you want")
        else:
            say("ok", f"{target}")
    if herdr:
        herdr_look(cfg, a.herdr_pack, ask, a.yes)
        CONFIG.write_text(json.dumps(cfg, indent=2) + "\n")
        say("ok", "Herdr: `hrd init` adds the palette entries and Cmd+Shift+N (see the last step)")

    print("\n6. Linear")
    keys = [CONFIG.parent / "linear-api-key", HOME / ".config/rex/linear-api-key", HOME / ".config/herdr-app/linear-api-key"]
    if os.environ.get("LINEAR_API_KEY") or any(k.exists() for k in keys):
        say("ok", "a Linear API key is present")
    else:
        notes.append(f"no Linear API key. Create a personal key in Linear (Settings > Security & access) and save it alone in "
                     f"{keys[0]} (chmod 600). Without it, finding and creating tickets needs your agent's own Linear tools")

    print("\n7. Models")
    helper = orch / "bin" / ("hrd" if herdr else "rxd")
    sys.stdout.flush()
    subprocess.run([sys.executable, str(helper), "setup"] if ask else [sys.executable, str(helper), "models", "--refresh"])

    print()
    for n in notes:
        print(f"note: {n}")
    for pr in problems:
        print(f"PROBLEM: {pr}")
    print("\nNext:")
    if herdr:
        print(f"  Herdr: open a tab in {root}, run `.orchestra/bin/hrd init` in it (this tab becomes the general window),\n"
              "         then start your agent there (claude, agy or codex). New tickets: palette > \"New ticket orchestrator\".")
    if rex:
        print(f"  Rex:   run `{orch}/bin/rxd init` once, open the Repos session, start your agent in its `general` tab.\n"
              "         New tickets: Option+Cmd+O.")
    print("  Then tell the orchestrator what the task is. README.md has the walkthrough.")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
