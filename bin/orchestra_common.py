"""Shared by hrd and rxd: this machine's config, the model list, each vendor's command line, Linear.

A "family" is one vendor's agent CLI (claude, agy, codex, or codex with a local model server).
Each family lists its models per tier, best first:

  orchestrator   the top reasoning model: plans with the user and runs the ticket
  reviewer       one step down: reviews the plan
  worker         one step below that: implements the approved plan
  mechanical     the cheapest, only when asked for (`--model haiku`)

A family is used only when its CLI is installed AND signed in; a model only when the CLI
lists it. `hrd models` / `rxd models` shows the result on this machine.
"""
import json
import os
import random
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

CONFIG = Path(os.environ.get("ORCHESTRA_CONFIG") or Path.home() / ".config" / "orchestra" / "config.json")
CACHE = Path.home() / ".cache" / "orchestra" / "available.json"
CACHE_SECONDS = 600
TIERS = ["orchestrator", "reviewer", "worker", "mechanical"]
SHELLS = {"zsh", "bash", "fish", "sh", "dash", "ksh", "nu"}

GIT_WRITE_VERBS = ["push", "commit", "add", "checkout", "switch", "reset", "restore", "stash", "merge", "rebase",
                   "cherry-pick", "apply", "am", "rm", "mv", "clean", "tag", "revert"]
# Read-only research commands no agent should have to ask for.
READ_COMMANDS = ["git log", "git diff", "git show", "git status", "git blame", "git grep", "git ls-files",
                 "git ls-tree", "git rev-parse", "git branch --list", "git remote -v", "git worktree list",
                 "ls", "cat", "head", "tail", "wc", "grep", "rg", "tree", "stat", "file", "pwd", "which",
                 "sort", "uniq", "cut", "diff", "jq", "yq",
                 "gh pr view", "gh pr list", "gh pr diff", "gh pr checks", "gh issue view", "gh issue list",
                 "gh run view", "gh run list", "gh repo view", "gh search"]
PR_VERBS = ("create", "merge", "ready", "edit", "close", "reopen")

PROG = Path(sys.argv[0]).name


def die(msg):
    print(f"{PROG}: {msg}", file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------- this machine

def config():
    try:
        return json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        return {}


def root(env_name):
    """The folder that holds the repos and `.orchestra/`."""
    v = os.environ.get(env_name) or os.environ.get("ORCHESTRA_ROOT") or config().get("root")
    if v:
        return Path(v).expanduser()
    here = Path(sys.argv[0]).absolute()                 # installed as <root>/.orchestra/bin/<helper>
    if here.parent.name == "bin" and here.parent.parent.name == ".orchestra":
        return here.parents[2]
    die(f"no repos folder is configured: run install.sh, or set \"root\" in {CONFIG}")


def repos(root_dir):
    """The repos tickets may touch: the configured list, else every git checkout directly in the root."""
    listed = config().get("repos")
    if listed:
        return list(listed)
    return sorted(p.name for p in root_dir.iterdir() if not p.name.startswith(".") and (p / ".git").exists())


def helper_path(root_dir, name):
    """Where an agent should call the helper: the installed path, not the checkout a symlink points to."""
    p = root_dir / ".orchestra" / "bin" / name
    return str(p if p.exists() else Path(sys.argv[0]).absolute())


# ---------------------------------------------------------------- model list

def registry(shared):
    for f in (CONFIG.parent / "models.json", Path(shared) / "models.json"):
        if f.exists():
            try:
                return json.loads(f.read_text())
            except ValueError as e:
                die(f"{f} is not valid JSON: {e}")
    die(f"no models.json in {shared}: run install.sh again")


def _run(args, timeout=45):
    try:
        r = subprocess.run(args, text=True, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            return json.loads(r.read())
    except Exception:
        return None


def probe(cli):
    """Is this CLI installed and signed in? Returns (ok, why not, model ids it lists or None if it cannot say)."""
    binary = "codex" if cli == "codex-oss" else cli
    if not shutil.which(binary):
        return False, f"{binary} is not installed", None
    if cli == "claude":
        rc, out = _run(["claude", "auth", "status"])
        try:
            ok = bool(json.loads(out).get("loggedIn"))
        except ValueError:
            ok = rc == 0
        return ok, None if ok else "not signed in (run `claude`, then /login)", None
    if cli == "agy":
        _, out = _run(["agy", "models"])
        ids = [m.group(1) for l in out.splitlines() if (m := re.match(r"^([a-z0-9][a-z0-9.-]+)\s+\S", l))]
        return bool(ids), None if ids else "not signed in, or it lists no models (run `agy login`)", ids
    if cli == "codex":
        rc, _ = _run(["codex", "login", "status"])
        if rc != 0:
            return False, "not signed in (run `codex login`)", None
        _, out = _run(["codex", "debug", "models"])
        try:
            d = json.loads(out)
            ids = [m.get("slug") or m.get("id") for m in (d.get("models", d) if isinstance(d, dict) else d)]
        except (ValueError, AttributeError):
            ids = None
        return True, None, ids
    if cli == "codex-oss":
        d = _get("http://localhost:11434/api/tags")
        if d is not None:
            names = [m["name"] for m in d.get("models", [])]
            return True, None, names + [n.removesuffix(":latest") for n in names]
        d = _get("http://localhost:1234/v1/models")
        if d is not None:
            return True, None, [m["id"] for m in d.get("data", [])]
        return False, "no local model server answers (Ollama on 11434 or LM Studio on 1234)", None
    return False, f"unknown cli '{cli}'", None


def available(shared, refresh=False):
    """{family: {ok, why, cli, tiers: {tier: model id or None}}} for this machine, cached for ten minutes."""
    reg = registry(shared)
    stamp = json.dumps(reg, sort_keys=True)
    cached = None
    try:
        c = json.loads(CACHE.read_text())
        cached = c["families"] if c.get("stamp") == stamp else None
    except (OSError, ValueError, KeyError):
        pass
    if cached and not refresh and time.time() - CACHE.stat().st_mtime < CACHE_SECONDS:
        return cached
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        open(CACHE, "a").close()
    except OSError:
        # An agent's command sandbox (Codex) keeps this process out of the cache folder. What a sandboxed check
        # of the other CLIs' sign-ins reports cannot be relied on either, so the last answer stands.
        if cached:
            return cached
    out = {}
    for name, fam in reg["families"].items():
        ok, why, ids = probe(fam["cli"])
        tiers = {}
        for tier in TIERS:
            cands = fam.get("tiers", {}).get(tier) or []
            tiers[tier] = next((m for m in cands if ids is None or m in ids), None) if ok else None
        if ok and not any(tiers.values()):
            ok, why = False, "signed in, but it offers none of the models listed for it in models.json"
        out[name] = {"ok": ok, "why": why, "cli": fam["cli"], "label": fam.get("label", name), "tiers": tiers}
    try:
        CACHE.write_text(json.dumps({"stamp": stamp, "families": out}, indent=2) + "\n")
    except OSError:
        pass
    return out


def family_of(reg, model):
    """Which family runs a model id: the one that lists it, else by the id's prefix."""
    for name, fam in reg["families"].items():
        if any(model in (fam.get("tiers", {}).get(t) or []) for t in TIERS):
            return name
    for name, fam in reg["families"].items():
        if any(model.startswith(p) for p in fam.get("prefixes", [])):
            return name
    return None


def effort_for(reg, family, tier):
    return (reg["families"][family].get("effort") or {}).get(tier)


def resolve(shared, spec, tier):
    """(family, model) for what the user named: nothing, a family, an alias, a model id or family:model."""
    reg, av = registry(shared), available(shared)
    usable = [f for f in reg["families"] if av[f]["ok"] and av[f]["tiers"].get(tier)]
    if not spec and tier == "orchestrator":
        pool = orchestrator_pool(shared)
        if pool:                                    # one vendor per new ticket, at random
            spec = random.choice(pool)
    if not spec:
        if not usable:
            die(f"no {tier} model is available on this machine: run `{PROG} models` to see why")
        return usable[0], av[usable[0]]["tiers"][tier]
    if ":" in spec and spec.split(":", 1)[0] in reg["families"]:
        fam, model = spec.split(":", 1)
    elif spec in reg["families"]:
        fam, model = spec, av[spec]["tiers"].get(tier)
        if not model:
            die(f"{spec} has no {tier} model available here: {av[spec]['why'] or 'none of its listed models is offered'}")
    else:
        model = reg.get("aliases", {}).get(spec, spec)
        fam = family_of(reg, model)
        if not fam:
            die(f"cannot tell which CLI runs '{spec}': name it as <family>:<model> (families: {', '.join(reg['families'])})")
    if not av[fam]["ok"]:
        die(f"{fam} is not usable on this machine: {av[fam]['why']}")
    return fam, model


def orchestrator_pool(shared):
    """The vendors a new ticket's orchestrator is picked from at random.

    The config's "orchestrator" is one family (always that one) or a list; without it, "orchestrator_random"
    in models.json, or every family. Only vendors usable on this machine are kept."""
    reg, av = registry(shared), available(shared)
    want = config().get("orchestrator") or reg.get("orchestrator_random") or list(reg["families"])
    want = [want] if isinstance(want, str) else want
    return [f for f in want if f in av and av[f]["ok"] and av[f]["tiers"].get("orchestrator")]


def reviewers(shared, wanted=None):
    """The plan reviewers: different vendors, picked at random when more are usable than a review takes. [(family, model)]"""
    reg, av = registry(shared), available(shared)
    if wanted:
        return [resolve(shared, w, "reviewer") for w in wanted]
    fams = [f for f in reg["families"] if av[f]["ok"] and av[f]["tiers"].get("reviewer")]
    chosen = [f for f in config().get("reviewers") or [] if f in fams]
    fams, count = chosen or fams, int(reg.get("reviewers", 2))
    if len(fams) > count:
        picked = random.sample(fams, count)
        fams = [f for f in fams if f in picked]
    if not fams:
        die(f"no reviewer model is available on this machine: run `{PROG} models` to see why")
    return [(f, av[f]["tiers"]["reviewer"]) for f in fams]


def worker(shared, spec):
    """(family, model, picked at random?) for a worker round."""
    if spec and spec != "random":
        tier = "mechanical" if spec in registry(shared).get("mechanical_aliases", []) else "worker"
        return (*resolve(shared, spec, tier), False)
    reg, av = registry(shared), available(shared)
    pool = [f for f in (config().get("workers") or reg.get("worker_random", list(reg["families"]))) if f in av and av[f]["ok"] and av[f]["tiers"].get("worker")]
    if not pool:
        die(f"no worker model is available on this machine: run `{PROG} models` to see why")
    fam = random.choice(pool)
    return fam, av[fam]["tiers"]["worker"], len(pool) > 1


def cmd_models(shared, as_json=False, refresh=False):
    av = available(shared, refresh=refresh)
    if as_json:
        print(json.dumps(av, indent=2))
        return
    print(f"{'family':8} {'cli':10} {'orchestrator':24} {'reviewer':24} {'worker':24} mechanical")
    for name, f in av.items():
        if f["ok"]:
            t = f["tiers"]
            print(f"{name:8} {f['cli']:10} {t['orchestrator'] or '-':24} {t['reviewer'] or '-':24} {t['worker'] or '-':24} {t['mechanical'] or '-'}")
        else:
            print(f"{name:8} {f['cli']:10} not available: {f['why']}")
    print(f"\nChecked at most {CACHE_SECONDS // 60} minutes ago; `{PROG} models --refresh` checks again. "
          f"The list is {Path(shared) / 'models.json'}; a copy at {CONFIG.parent / 'models.json'} overrides it.")


def cmd_config(root_dir):
    c = config()
    print(json.dumps({"config_file": str(CONFIG), "root": str(root_dir), "repos": repos(root_dir),
                      "teams": c.get("teams", {}), "orchestrator": c.get("orchestrator"),
                      "reviewers": c.get("reviewers"), "workers": c.get("workers")}, indent=2))


def cmd_setup(shared):
    """Ask which of the available vendors this machine uses for each tier, and save it in the config file."""
    av = available(shared, refresh=True)
    cmd_models(shared)
    ok = [f for f, v in av.items() if v["ok"]]
    if not ok:
        die("no agent CLI is installed and signed in: sign in to at least one (claude, agy, codex), then run setup again")
    c = config()
    if not sys.stdin.isatty():
        print("\nNot a terminal: keeping the defaults above. Run this command in a terminal to choose.")
        return

    def ask(question, default, many):
        opts = [f for f in ok if av[f]["tiers"].get(question[1])]
        print(f"\n{question[0]}")
        for i, f in enumerate(opts, 1):
            print(f"  {i}. {f:7} {av[f]['tiers'][question[1]]}")
        dflt = ",".join(str(opts.index(f) + 1) for f in default if f in opts) or "1"
        raw = input(f"Number{'s, comma-separated' if many else ''} [{dflt}]: ").strip() or dflt
        try:
            picked = [opts[int(x) - 1] for x in raw.split(",")]
        except (ValueError, IndexError):
            die(f"'{raw}' is not one of the numbers above")
        return picked if many else picked[0]

    old = c.get("orchestrator") or ok
    c["orchestrator"] = ask(("Orchestrators, the models you plan with (one is picked at random per new ticket):", "orchestrator"),
                            [old] if isinstance(old, str) else old, True)
    c["reviewers"] = ask((f"Plan reviewers ({registry(shared).get('reviewers', 2)} are picked at random per review, always different vendors):",
                          "reviewer"), c.get("reviewers") or ok, True)
    c["workers"] = ask(("Workers (one is picked at random per round):", "worker"), c.get("workers") or ok, True)
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(c, indent=2) + "\n")
    print(f"\nSaved to {CONFIG}. Run setup again any time, or pass --model / --with for one run.")


def add_common_commands(sub, shared, root_dir):
    s = sub.add_parser("models"); s.add_argument("--json", action="store_true"); s.add_argument("--refresh", action="store_true")
    s.set_defaults(fn=lambda a: cmd_models(shared, a.json, a.refresh))
    sub.add_parser("setup").set_defaults(fn=lambda a: cmd_setup(shared))
    sub.add_parser("config").set_defaults(fn=lambda a: cmd_config(root_dir))
    add_ticket_commands(sub)


def running_agent(name):
    """Is this foreground program one of the agent CLIs?"""
    return name in ("claude", "agy", "codex", "node")


def claude_untrusted(repo_dir):
    """True when Claude Code would stop at "trust this folder" in this repo's worktrees. It asks once per repo
    (a worktree counts as its main checkout) and records the answer in ~/.claude.json. Read only: the answer is the user's."""
    try:
        projects = json.loads((Path.home() / ".claude.json").read_text()).get("projects", {})
    except (OSError, ValueError):
        return False
    return not (projects.get(str(repo_dir)) or {}).get("hasTrustDialogAccepted")


def codex_trusted(text, folder):
    """True when Codex's config.toml text marks this folder as trusted."""
    m = re.search(r'^\[projects\.(["\'])' + re.escape(str(folder)) + r'\1\]\s*$(.*?)(?=^\[|\Z)', text, re.M | re.S)
    return bool(m and re.search(r'^\s*trust_level\s*=\s*"trusted"', m.group(2), re.M))


def codex_untrusted(repo_dir):
    """True when Codex would stop at "Trust this folder?" in this repo's worktrees. Like Claude Code it asks once
    per repo (a worktree counts as its main checkout); the answer is in ~/.codex/config.toml. Read only."""
    try:
        return not codex_trusted((Path.home() / ".codex" / "config.toml").read_text(), repo_dir)
    except OSError:
        return True


def trust_note(shared, repo_dir):
    """Warn about the folder-trust question of each vendor that can review or work on this machine."""
    av, cfg = available(shared), config()
    used = set((cfg.get("reviewers") or list(av)) + (cfg.get("workers") or list(av)))
    for fam, cli, label, untrusted in (("claude", "claude", "Claude Code", claude_untrusted), ("codex", "codex", "Codex", codex_untrusted)):
        if fam in used and av.get(fam, {}).get("ok") and untrusted(repo_dir):
            print(f"{PROG}: {label} has never been trusted in {repo_dir}. Tell the user now: run `{cli}` once in that "
                  f"folder and accept its trust question, or every {label} reviewer and worker on this repo stops at that prompt.",
                  file=sys.stderr)


def md_viewer(path):
    """The command that shows a Markdown file for reading: leaf (reloads when the file changes), else glow, else less."""
    if shutil.which("leaf"):
        return ["leaf", "--watch", str(path)]
    if shutil.which("glow"):
        return ["glow", "-p", str(path)]
    return ["less", str(path)]


def remove_worktree(repo_dir, wt):
    """Remove a finished ticket's worktree if nothing in it is uncommitted. The branch stays. Returns a note."""
    if not Path(wt).exists():
        return "worktree already gone"
    if subprocess.run(["git", "-C", str(wt), "status", "--porcelain"], text=True, capture_output=True).stdout.strip():
        return f"worktree kept, it has uncommitted changes: {wt}"
    r = subprocess.run(["git", "-C", str(repo_dir), "worktree", "remove", str(wt)], text=True, capture_output=True)
    return "worktree removed (the branch is kept)" if r.returncode == 0 else f"worktree kept: {r.stderr.strip()}"


# ---------------------------------------------------------------- command lines

def claude_settings(tdir, shared, role, name, report_cmd):
    guard = f"HRD_ROLE={role} HRD_TASK_DIR={shlex.quote(str(tdir))} python3 {shlex.quote(str(Path(shared) / 'guard.py'))}"
    cfg = {
        "permissions": {"allow": [f"Edit(/{tdir}/**)", f"Write(/{tdir}/**)", f"Read(/{tdir}/**)",
                                  f"Read(/{shared}/**)", f"Bash({report_cmd}:*)"]},
        "hooks": {"PreToolUse": [{"matcher": "Bash|Edit|Write|NotebookEdit",
                                  "hooks": [{"type": "command", "command": guard}]}]},
    }
    cfg["permissions"]["allow"] += ["Read", "Grep", "Glob", "WebSearch", "WebFetch"] + [f"Bash({c}:*)" for c in READ_COMMANDS]
    if role == "worker":   # runs in auto mode; the role requires a local commit
        cfg["permissions"]["allow"] += ["Bash(git add:*)", "Bash(git commit:*)"]
    f = Path(tdir) / f".settings-{name}.json"
    f.write_text(json.dumps(cfg, indent=2) + "\n")
    return f


def agy_settings(tdir, shared, wt, name, role, report_cmd):
    """Session-only settings for an AGY reviewer or worker. Deny beats ask beats allow.

    A reviewer may write only in the task folder and may not change the repo. A worker (auto mode)
    writes in the worktree and commits locally; pushing and changing pull requests stay denied,
    as guard.py denies them for a Claude worker."""
    blocked = GIT_WRITE_VERBS if role == "reviewer" else ["push"]
    cfg = {
        "agentMode": "auto",
        "allowNonWorkspaceAccess": True,
        # AGY trusts exact paths only (a trusted parent does not count). The worktree is the user's own repo,
        # made by this helper, so trust it for this session and skip the "trust this folder" prompt.
        "trustedWorkspaces": [str(wt)],
        "permissions": {
            "allow": ["read_file(*)", "read_url(*)", f"write_file({tdir})", f"command({report_cmd})"]
                     + [f"command({c})" for c in READ_COMMANDS],
            # Rule forms verified against agy 1.5.29: word-prefix rules also catch compound lines
            # (`cd x && git commit`); `\\b` and nested groups in a regex silently never match.
            "deny": ([f"write_file({wt})"] if role == "reviewer" else []) + [f"write_file({shared})", f"write_file({Path(shared).parent / 'bin'})"]
                    + [f"command(git {v})" for v in blocked]
                    + [f"command(regex:.*git -[cC] .* ({'|'.join(blocked)}))",
                       f"command(regex:.*git -[cC] .* ({'|'.join(blocked)}) .*)"]
                    + [f"command(gh pr {v})" for v in PR_VERBS],
        },
    }
    if role == "worker":
        cfg["permissions"]["allow"] += [f"write_file({wt})", "command(git add)", "command(git commit)"]
    f = Path(tdir) / f".settings-{name}.json"
    f.write_text(json.dumps(cfg, indent=2) + "\n")
    return f


def codex_base(reg, family, model, tier):
    argv = ["codex", "-m", model]
    if reg["families"][family]["cli"] == "codex-oss":
        argv.append("--oss")
    eff = effort_for(reg, family, tier)
    if eff:
        argv += ["-c", f'model_reasoning_effort="{eff}"']
    return argv


def agent_argv(shared, family, model, role, tdir, wt, name, msg, report_cmd):
    """The command line that starts a reviewer or a worker. `role` is "reviewer" or "worker"."""
    reg = registry(shared)
    cli = reg["families"][family]["cli"]
    roles = str(Path(shared) / "roles")
    eff = effort_for(reg, family, role)
    if cli == "claude":
        argv = ["claude", "-n", name, "--model", model]
        argv += ["--effort", eff] if eff else []
        argv += ["--permission-mode", "auto"] if role == "worker" else []
        return argv + ["--add-dir", str(tdir), roles, "--settings", str(claude_settings(tdir, shared, role, name, report_cmd)), msg]
    if cli == "agy":
        cfg = str(agy_settings(tdir, shared, Path(wt), name, role, report_cmd))
        if role == "worker":
            # No --add-dir: with one, agy 1.5.29 runs its commands in the added folder, not in the worktree
            # (tested with agy 1.5.29). The settings let it read anywhere and write the task folder without it.
            return ["agy", "--model", model, "--mode", "auto", "--settings", cfg, "-i", msg]
        return ["agy", "--add-dir", str(tdir), "--add-dir", roles, "--model", model, "--mode", "auto", "--settings", cfg, "-i", msg]
    if cli in ("codex", "codex-oss"):
        # Codex limits writes with its own sandbox instead of permission rules. Network access is on for every
        # role: without it the sandbox also blocks the unix socket `hc` and `rex` talk to (tested with codex 0.172).
        argv = codex_base(reg, family, model, role) + ["-s", "workspace-write", "-a", "never",
                                                       "-c", "sandbox_workspace_write.network_access=true"]
        if role == "reviewer":
            # The ticket folder is the working root, so it is the only place a reviewer can write.
            return argv + ["-C", str(tdir), "--search",
                           msg + f" Your working root is the ticket folder, the only place you can write; the code to "
                                 f"review is the worktree at {wt}: read it there (`git -C {wt} ...`)."]

        def gitpath(flag):
            r = subprocess.run(["git", "-C", str(wt), "rev-parse", "--path-format=absolute", flag], text=True, capture_output=True)
            return r.stdout.strip() or str(Path(wt) / ".git")
        # A commit writes the worktree's own git folder (index, HEAD) and the main checkout's (objects, refs).
        # Codex keeps the working root's git folder read-only unless it is named as a writable folder itself.
        extra = [str(tdir)] + list(dict.fromkeys([gitpath("--absolute-git-dir"), gitpath("--git-common-dir")]))
        return argv + ["-C", str(wt)] + [x for d in extra for x in ("--add-dir", d)] + [msg]
    die(f"models.json: family {family} has an unknown cli '{cli}'")


def orchestrator_argv(shared, family, model, prompt, claude_settings_path, root_dir, helper):
    """The command line that starts a ticket orchestrator in the repos folder."""
    reg = registry(shared)
    cli = reg["families"][family]["cli"]
    if cli == "claude":
        return ["claude", "--model", model, "--settings", claude_settings_path, prompt]
    if cli == "agy":
        # Publishing goes through `<helper> pr`, which checks the user's sign-off: the direct commands are denied.
        cfg = {"agentMode": "auto", "allowNonWorkspaceAccess": True, "trustedWorkspaces": [str(root_dir)],
               "permissions": {"allow": ["read_file(*)", "read_url(*)", f"write_file({Path(root_dir) / '.orchestra'})",
                                         f"command({helper})", "command(hc)"] + [f"command({c})" for c in READ_COMMANDS],
                               # The ticket folders are writable; the helpers and role files next to them are not.
                               "deny": [f"write_file({Path(root_dir) / '.orchestra' / 'bin'})", f"write_file({shared})",
                                        "command(git push)", "command(regex:.*git -[cC] .* push)",
                                        "command(regex:.*git -[cC] .* push .*)"] + [f"command(gh pr {v})" for v in PR_VERBS]}}
        f = Path(shared) / ".orchestrator-agy-settings.json"
        f.write_text(json.dumps(cfg, indent=2) + "\n")
        return ["agy", "--model", model, "--mode", "auto", "--settings", str(f), "-i", prompt]
    if cli in ("codex", "codex-oss"):
        return codex_base(reg, family, model, "orchestrator") + [
            "-C", str(root_dir), "-s", "workspace-write", "-a", "on-request",
            "-c", "sandbox_workspace_write.network_access=true", "--search", prompt]
    die(f"models.json: family {family} has an unknown cli '{cli}'")


def orchestrate(mux, shared, root_dir, helper, model_spec, resume, task, claude_settings_path):
    """Start (or bring back) a ticket orchestrator in this terminal. Does not return."""
    role = Path(shared) / "roles" / "orchestrator.md"
    who = (f"You are a {mux} ticket orchestrator. Read {role} and follow it exactly; your helper is {helper} "
           f"and the repos are in {root_dir}. ")
    os.chdir(root_dir)
    if resume:
        prompt = (f"{mux} was restarted (reboot, update or crash) and you have just been brought back as the ticket "
                  f"orchestrator for {resume}. Follow 'After a restart' in {role} now.")
        rec = task.get("orchestrator_agent") or {}
        sid = task.get("claude_session")
        if sid and rec.get("family", "claude") == "claude" and not model_spec:
            transcript = Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(root_dir)) / f"{sid}.jsonl"
            if transcript.exists():     # the same conversation, with its history
                os.environ["ORCHESTRA_AGENT"] = f"claude:{rec.get('model', '')}"
                os.execvp("claude", ["claude", "--resume", sid, "--settings", claude_settings_path, prompt])
            print(f"{PROG}: session {sid} is not on disk; starting a new orchestrator from the ticket folder", file=sys.stderr)
        spec = model_spec or (f"{rec['family']}:{rec['model']}" if rec.get("family") and rec.get("model") else None)
        prompt = who + prompt
    else:
        spec = model_spec
        prompt = (who + "This is a new session that will own exactly one new task. Your first reply is only this "
                  "question, nothing else: what is the task, and which repo does it belong to?")
    family, model = resolve(shared, spec, "orchestrator")
    os.environ["ORCHESTRA_AGENT"] = f"{family}:{model}"         # `task` and `adopt` record it in task.json
    argv = orchestrator_argv(shared, family, model, prompt, claude_settings_path, root_dir, helper)
    how = ", picked at random" if not spec and len(orchestrator_pool(shared)) > 1 else ""
    print(f"{PROG}: orchestrator on {model} ({family}{how})", file=sys.stderr)
    os.execvp(argv[0], argv)


def record_orchestrator(task):
    """Remember which family and model orchestrate a ticket, so a restart brings back the same one."""
    spec = os.environ.get("ORCHESTRA_AGENT", "")
    if ":" in spec:
        fam, model = spec.split(":", 1)
        task["orchestrator_agent"] = {"family": fam, "model": model}


# ---------------------------------------------------------------- Linear

STOPWORDS = set("the and for with from into that this are was not has have all any new add fix update use via per out its "
                "our are can will should when then than them they you your".split())
SEARCH = """query($t: String!) { searchIssues(term: $t, first: 25) { nodes {
  identifier title url createdAt state { name type } assignee { name isMe } } } }"""
ISSUE = """query($id: String!) { issue(id: $id) { id identifier title url createdAt state { name type }
  team { id key states { nodes { id name type position } } } } }"""
TEAM = """query($k: String!) { teams(filter: { key: { eq: $k } }) { nodes { id key name } } viewer { id } }"""
CREATE = """mutation($i: IssueCreateInput!) { issueCreate(input: $i) { success issue { identifier title url } } }"""
UPDATE = """mutation($id: String!, $i: IssueUpdateInput!) { issueUpdate(id: $id, input: $i) { success issue { identifier state { name } } } }"""
LINK = """mutation($id: String!, $u: String!, $t: String) { attachmentLinkURL(issueId: $id, url: $u, title: $t) { success } }"""


def linear_key():
    if os.environ.get("LINEAR_API_KEY"):
        return os.environ["LINEAR_API_KEY"].strip()
    for f in (CONFIG.parent / "linear-api-key", Path.home() / ".config/rex/linear-api-key",
              Path.home() / ".config/herdr-app/linear-api-key"):
        if f.exists():
            return f.read_text().strip()
    return None


def linear(query, variables):
    """Call Linear's API with the user's key. None when there is no key or the call fails."""
    key = linear_key()
    if not key:
        return None
    r = subprocess.run(["curl", "-sS", "--max-time", "20", "-X", "POST", "https://api.linear.app/graphql",
                        "-H", "Content-Type: application/json", "--data", json.dumps({"query": query, "variables": variables}),
                        "-K", "-"], input=f'header = "Authorization: {key}"\n',
                       text=True, capture_output=True)     # the key goes in on stdin, never on the command line
    try:
        d = json.loads(r.stdout)
    except ValueError:
        return None
    if d.get("errors"):
        print(f"{PROG}: Linear: {d['errors'][0].get('message')}", file=sys.stderr)
    return d.get("data")


def words(text):
    return {w for w in re.findall(r"[a-z0-9]{3,}", text.lower()) if w not in STOPWORDS}


def open_matches(term):
    """Open (not completed, not canceled) Linear tickets that match a search term, best first. None if Linear is unreachable."""
    d = linear(SEARCH, {"t": term})
    if d is None:
        return None
    return [n for n in d["searchIssues"]["nodes"]
            if n["state"]["type"] not in ("completed", "canceled", "duplicate") and n["state"]["name"] != "Duplicate"][:8]


def likely_duplicates(ticket):
    """Open tickets that look like the same work as a ticket created in the last hour. Empty when unsure."""
    d = linear(ISSUE, {"id": ticket})
    if not d or not d.get("issue"):
        return []
    issue = d["issue"]
    created = time.mktime(time.strptime(issue["createdAt"][:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
    if time.time() - created > 3600:
        return []                                # an existing ticket being picked up: nothing to check
    mine = words(issue["title"])
    out = []
    for n in open_matches(issue["title"]) or []:
        shared = mine & words(n["title"])
        if n["identifier"] != ticket and len(shared) >= 2 and len(shared) >= 0.5 * min(len(mine), len(words(n["title"]))):
            out.append(n)
    return out


NO_KEY = (f"no Linear API key: put one in {CONFIG.parent / 'linear-api-key'} (Linear > Settings > Security & access > "
          "Personal API keys), or use your own Linear tools")


def cmd_ticket_new(a):
    """Create a ticket assigned to the user. Run only after `find` and the user's answer."""
    d = linear(TEAM, {"k": a.team.upper()})
    if d is None:
        die(NO_KEY)
    if not d["teams"]["nodes"]:
        die(f"Linear has no team with the key {a.team.upper()}")
    inp = {"teamId": d["teams"]["nodes"][0]["id"], "title": a.title, "assigneeId": d["viewer"]["id"]}
    if a.description_file:
        inp["description"] = Path(a.description_file).read_text()
    r = linear(CREATE, {"i": inp})
    if not r or not r["issueCreate"]["success"]:
        die("Linear did not create the ticket")
    i = r["issueCreate"]["issue"]
    print(f"{i['identifier']}  {i['title']}\n{i['url']}")


def cmd_ticket_state(a):
    """Move a ticket: `started` is In Progress, `review` is In Review."""
    d = linear(ISSUE, {"id": a.ticket})
    if d is None:
        die(NO_KEY)
    if not d.get("issue"):
        die(f"Linear has no ticket {a.ticket}")
    states = sorted((s for s in d["issue"]["team"]["states"]["nodes"] if s["type"] == "started"), key=lambda s: s["position"])
    if not states:
        die(f"team {d['issue']['team']['key']} has no 'started' workflow state")
    want = next((s for s in states if "review" in s["name"].lower()), states[-1]) if a.state == "review" else \
        next((s for s in states if "progress" in s["name"].lower()), states[0])
    r = linear(UPDATE, {"id": d["issue"]["id"], "i": {"stateId": want["id"]}})
    if not r or not r["issueUpdate"]["success"]:
        die("Linear did not move the ticket")
    print(f"{a.ticket} is now {want['name']}")


def cmd_ticket_link(a):
    d = linear(ISSUE, {"id": a.ticket})
    if d is None:
        die(NO_KEY)
    if not d.get("issue"):
        die(f"Linear has no ticket {a.ticket}")
    r = linear(LINK, {"id": d["issue"]["id"], "u": a.url, "t": a.title})
    if not r or not r["attachmentLinkURL"]["success"]:
        die("Linear did not attach the link")
    print(f"{a.url} linked to {a.ticket}")


def add_ticket_commands(sub):
    s = sub.add_parser("ticket-new"); s.add_argument("team"); s.add_argument("title")
    s.add_argument("--description-file"); s.set_defaults(fn=cmd_ticket_new)
    s = sub.add_parser("ticket-state"); s.add_argument("ticket"); s.add_argument("state", choices=["started", "review"])
    s.set_defaults(fn=cmd_ticket_state)
    s = sub.add_parser("ticket-link"); s.add_argument("ticket"); s.add_argument("url"); s.add_argument("--title")
    s.set_defaults(fn=cmd_ticket_link)
