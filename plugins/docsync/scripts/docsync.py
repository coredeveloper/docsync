#!/usr/bin/env python3
"""docsync.py · the docsync command line. Every decision and every hash happens here.

Standard library only. No network, no credential, no ATLASSIAN_* variable:
the Atlassian MCP session is the only transport. This script plans the MCP
calls, the model makes them verbatim, the capture hook stages each response,
and this script reads what was staged.

Run state machine (one compact JSON line each):
  start [--binding NAME]... [--mode pull|check] [--force-sweep] [--if-due] [--force]
      Creates .docsync/active-run.json and prints the first step.
  next
      Consumes the captures, advances every binding, prints the next calls,
      or finishes: writes .docsync/last-report.md and prints status done.
  abort
      Removes the active run and its staging files.

Project:
  init [--site HOST]               .docsync/config.json and .docsync/.gitignore
  config show [--sources]          the effective config, with each key's source
  config set KEY VALUE [--dry-run] change one key, print the diff
  config unset KEY [--dry-run]     remove one key, print the diff
  bind add --name N (--confluence ID|URL | --jira JQL) [--area A] [--feature F]
           [--feature-from binding|depth1|epic|component] [--include-root|--no-include-root]
           [--max-depth N] [--names roles|keep] [--dry-run]
  bind list | bind remove NAME [--dry-run]
  jira-field add --id customfield_N --heading TEXT [--dry-run]
  jira-field list | jira-field remove --id customfield_N [--dry-run]
                                   the Jira custom fields each issue mirror shows (jira_fields)
  status [--json]                  local only: last check, due, items, local edits
  prune                            old backups and stale staging files
  adopt [FOLDER] --binding NAME [--dry-run]
                                   index id-tagged files in place (or the config's adopt list)

Install check:
  doctor                           runs ../doctor.py for the working folder and prints its report;
                                   works with no .docsync/ folder and from inside the plugin folder;
                                   exit 0 when the last line is "doctor: OK", else 1

Publish (not available in this release; Jira is never written):
  publish-check FILE [--continue | --save-remote | --accept-remote] [--force] [--claim]
  publish-record FILE
      Both stop at once with one line (exit 1), plan no call and touch no file:
      publishing is not available in this release: the current Atlassian write
      tools are not supported yet; Jira is never written

Global options (before or after the command): --root DIR (the folder that
holds .docsync/; default: found by walking up from the working folder) and
--set KEY=VALUE (a config override for this command only, highest
precedence).

Exit codes: 0 done, 1 error (one line), 2 usage.
"""
import argparse
import json
import os
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import docsync_lib as lib  # noqa: E402

JSON_COMMANDS = {"start", "next", "abort", "publish-check", "publish-record"}


def emit(obj):
    sys.stdout.write(lib.compact(obj) + "\n")


def out(text):
    sys.stdout.write(text if text.endswith("\n") else text + "\n")


def overrides(args):
    result = {}
    for item in args.set or []:
        if "=" not in item:
            raise lib.ConfigError(f"--set needs KEY=VALUE, not {item!r}")
        key, value = item.split("=", 1)
        result[key.strip()] = lib.parse_value(value)
    return result


def project_root(args, create=False):
    if args.root:
        root = os.path.abspath(args.root)
        if not create and not os.path.isdir(os.path.join(root, lib.DOC_DIR)):
            raise lib.DocSyncError(f"{lib.posix(root)} has no {lib.DOC_DIR}/ folder", "run: docsync.py init")
        return root
    plugin = os.path.normcase(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    here = os.path.normcase(os.path.abspath(os.getcwd()))
    if here == plugin or here.startswith(plugin + os.sep):
        # Checked before the walk up: a plugin copy kept inside a synced repository would otherwise
        # find that repository's .docsync/ and act on it from the wrong folder.
        raise lib.DocSyncError("this is the docsync plugin folder, not a project",
                               "cd to the project you are syncing (the folder that holds .docsync/) and run again")
    if create:
        return os.getcwd()
    root = lib.find_root()
    if root is None and os.environ.get("CLAUDE_PROJECT_DIR"):
        root = lib.find_root(os.environ["CLAUDE_PROJECT_DIR"])
    if root is None:
        raise lib.DocSyncError(f"no {lib.DOC_DIR}/ folder here or above", "run: docsync.py init --site <your-site>.atlassian.net")
    return root


def config(args, root):
    cfg, sources = lib.load_config(root, overrides(args))
    return cfg, sources


# ---------------------------------------------------------------- commands

def cmd_init(args):
    root = project_root(args, create=True)
    for line in lib.init_project(root, args.site):
        out(line)
    out("next: docsync.py bind add --name <name> --confluence <page URL>   (or --jira \"<jql>\")")


def cmd_config(args):
    root = project_root(args)
    if args.action == "show":
        cfg, sources = config(args, root)
        if not args.sources:
            shown = {k: v for k, v in cfg.items()}
            out(json.dumps(shown, indent=2, ensure_ascii=False))
            return
        flat = []
        for key in sorted(lib.TOP_SCHEMA):
            if key.startswith("layout."):
                value = cfg["layout"].get(key.split(".", 1)[1])
            else:
                value = cfg.get(key)
            flat.append((key, value, sources.get(key, "default")))
        for b in cfg["bindings"]:
            for field in ["source", "root", "jql"] + [f for f in lib.BINDING_SCHEMA if f not in ("source", "root", "jql")]:
                if field in b:
                    flat.append((f"bindings.{b['name']}.{field}", b[field],
                                 sources.get(f"bindings.{b['name']}.{field}", "default")))
        for key, value, src in flat:
            out(f"{key} = {json.dumps(value, ensure_ascii=False)}  ({src})")
        return
    if not args.key:
        raise lib.ConfigError(f"config {args.action} needs a dotted key")
    if args.action == "set":
        if args.value is None:
            raise lib.ConfigError("config set needs KEY VALUE")
        diff, _ = lib.config_set(root, args.key, args.value, dry_run=args.dry_run)
    else:
        diff, _ = lib.config_set(root, args.key, None, unset=True, dry_run=args.dry_run)
    out(diff)
    if args.dry_run:
        out("dry run: nothing was written; run the same command without --dry-run to apply it")


def cmd_bind(args):
    root = project_root(args)
    if args.action == "add":
        if not args.name or bool(args.confluence) == bool(args.jira):
            raise lib.ConfigError("bind add needs --name and exactly one of --confluence or --jira")
        source = "confluence" if args.confluence else "jira"
        diff = lib.bind_add(root, args.name, source, args.confluence or args.jira, area=args.area,
                            feature=args.feature, feature_from=args.feature_from, include_root=args.include_root,
                            max_depth=args.max_depth, names=args.names, dry_run=args.dry_run)
        out(diff)
        if args.dry_run:
            out("dry run: nothing was written; run the same command without --dry-run to apply it")
        else:
            out(f"next: /docsync check --binding {args.name}   (or: docsync.py start --mode check --binding {args.name})")
            out(lib.FORMATTER_NOTE)
        return
    if args.action == "list":
        cfg, _ = config(args, root)
        state = lib.load_state(root)
        if not cfg["bindings"]:
            out("no bindings; add one with: docsync.py bind add --name <name> --confluence <page URL>")
            return
        for b in cfg["bindings"]:
            bs = state["bindings"].get(b["name"], {})
            what = f"confluence root {b['root']}" if b["source"] == "confluence" else f"jira {json.dumps(b['jql'])}"
            out(f"{b['name']}: {what} · area {b.get('area') or lib.safe_token(b['name'])} · feature "
                f"{b.get('feature') or '(from ' + b['feature_from'] + ')'} · names {b['names']} · "
                f"{len(bs.get('items', {}))} items · last check {bs.get('last_check') or 'never'}")
        return
    if args.action == "remove":
        if not args.target:
            raise lib.ConfigError("bind remove needs the binding name")
        diff, kept = lib.bind_remove(root, args.target, dry_run=args.dry_run)
        out(diff)
        if args.dry_run:
            out("dry run: nothing was written; run the same command without --dry-run to apply it")
        else:
            out(f"{kept} mirror file(s) stay on disk; delete them by hand if you no longer want them")


def cmd_jira_field(args):
    root = project_root(args)
    if args.action == "list":
        cfg, _ = config(args, root)
        lines = lib.jira_field_list(cfg)
        if not lines:
            out('no Jira fields; add one with: docsync.py jira-field add --id customfield_<digits> --heading "<heading>"')
        for line in lines:
            out(line)
        return 0
    if not args.id:
        raise lib.ConfigError(f"jira-field {args.action} needs --id customfield_<digits>")
    if args.action == "add":
        if args.heading is None:
            raise lib.ConfigError('jira-field add needs --heading "<heading>"')
        diff = lib.jira_field_add(root, args.id, args.heading, dry_run=args.dry_run)
    else:
        diff = lib.jira_field_remove(root, args.id, dry_run=args.dry_run)
    out(diff)
    if args.dry_run:
        out("dry run: nothing was written; run the same command without --dry-run to apply it")
    else:
        out("next: /docsync pull rewrites each Jira mirror once with the changed sections")
    return 0


def cmd_start(args):
    root = project_root(args)
    cfg, _ = config(args, root)
    engine, skip = lib.Engine.start(root, cfg, names=args.binding, mode=args.mode, force_sweep=args.force_sweep,
                                    if_due=args.if_due, force=args.force)
    if skip is not None:
        emit(skip)
        return 0
    result = engine.step()
    emit(result)
    return 1 if result.get("status") == "error" else 0


def cmd_next(args):
    root = project_root(args)
    cfg, _ = config(args, root)
    run = lib.load_run(root)
    state = lib.load_state(root)
    engine = lib.Engine(root, cfg, state, run)
    result = engine.step()
    emit(result)
    return 1 if result.get("status") == "error" else 0


def cmd_abort(args):
    root = project_root(args)
    emit(lib.abort_run(root))
    return 0


def cmd_status(args):
    root = project_root(args)
    cfg, _ = config(args, root)
    state = lib.load_state(root)
    now = lib.now_utc()
    if args.json:
        data = {"bindings": []}
        for b in cfg["bindings"]:
            bs = state["bindings"].get(b["name"], {})
            data["bindings"].append({"name": b["name"], "source": b["source"], "items": len(bs.get("items", {})),
                                     "last_check": bs.get("last_check"), "due": lib.Engine.is_due(bs, cfg, now)})
        data["local_edited"] = [{"binding": n, "id": i, "path": p} for n, i, p in lib.local_edits(root, state)]
        emit(data)
        return 0
    for line in lib.status_lines(root, cfg, state, now):
        out(line)
    return 0


def cmd_prune(args):
    root = project_root(args)
    cfg, _ = config(args, root)
    backups, staging, runs = lib.prune(root, cfg, lib.now_utc())
    extra = f", removed stale {', '.join(runs)}" if runs else ""
    out(f"pruned {backups} backup folder(s) older than {cfg['backups_days']} days and {staging} staging file(s){extra}")
    return 0


def cmd_adopt(args):
    root = project_root(args)
    cfg, _ = config(args, root)
    jobs = []
    if args.folder:
        if not args.binding:
            raise lib.DocSyncError("adopt FOLDER needs --binding NAME")
        jobs.append((args.folder, args.binding))
    else:
        for entry in cfg["adopt"]:
            jobs.append((os.path.join(root, entry["folder"]), entry["binding"]))
        if not jobs:
            raise lib.DocSyncError("adopt needs a folder and --binding, or adopt entries in the config")
    total_a = total_s = 0
    every = []
    for folder, binding in jobs:
        lines, adopted, skipped = lib.adopt(root, cfg, folder, binding, dry_run=args.dry_run)
        every += lines
        total_a += adopted
        total_s += skipped
    for line in lib.capped(root, lib.ADOPT_FILE, every, "adopt lines"):
        out(line)
    verb = "would adopt" if args.dry_run else "adopted"
    out(f"Totals: {verb} {total_a}, skipped {total_s}." + (" Nothing was indexed (dry run)." if args.dry_run else ""))
    return 0


def cmd_publish_check(args):
    # The gate comes first: no project, no config and no file is read, so the line is the same everywhere.
    mode = "continue" if args.cont else "save-remote" if args.save_remote else "accept-remote" if args.accept_remote else None
    result = lib.publish_check(None, None, args.file, mode=mode, force=args.force, claim=args.claim)
    emit(result)
    return 1 if result.get("status") == "error" else 0


def cmd_doctor(args):
    """Run <plugin>/doctor.py for the working folder. Needs no .docsync/ folder and never calls project_root()."""
    # realpath, not abspath: a link to this script must not let the link's own folder choose the doctor.py that runs
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "doctor.py")
    if not os.path.isfile(script):
        out("FAIL doctor.py is missing: this copy of docsync is incomplete; copy the whole folder again")
        return 1
    sys.stdout.flush()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, script, "--project", os.getcwd()], env=env).returncode


def cmd_publish_record(args):
    result = lib.publish_record(None, None, args.file)
    emit(result)
    return 1 if result.get("status") in ("FAIL", "error") else 0


# ---------------------------------------------------------------- parser

def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=argparse.SUPPRESS, help="the folder that holds .docsync/")
    common.add_argument("--set", action="append", default=argparse.SUPPRESS, metavar="KEY=VALUE",
                        help="a config override for this command only")
    parser = argparse.ArgumentParser(prog="docsync.py", parents=[common],
                                     description="docsync: Confluence and Jira mirrors through the Atlassian MCP session.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", parents=[common], help="create .docsync/config.json and .gitignore")
    p.add_argument("--site", help="the Atlassian site, for example example.atlassian.net")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("config", parents=[common], help="show, set or unset config keys")
    p.add_argument("action", choices=("show", "set", "unset"))
    p.add_argument("key", nargs="?")
    p.add_argument("value", nargs="?")
    p.add_argument("--sources", action="store_true", help="show where each key comes from")
    p.add_argument("--dry-run", action="store_true", help="validate and print the diff, write nothing")
    p.set_defaults(func=cmd_config)

    p = sub.add_parser("bind", parents=[common], help="add, list or remove bindings")
    p.add_argument("action", choices=("add", "list", "remove"))
    p.add_argument("target", nargs="?", help="the binding name, for remove")
    p.add_argument("--name")
    p.add_argument("--confluence", help="the root page id or URL")
    p.add_argument("--jira", help="the JQL filter")
    p.add_argument("--area")
    p.add_argument("--feature")
    p.add_argument("--feature-from", choices=("binding", "depth1", "epic", "component"))
    g = p.add_mutually_exclusive_group()
    g.add_argument("--include-root", dest="include_root", action="store_true", default=None)
    g.add_argument("--no-include-root", dest="include_root", action="store_false")
    p.add_argument("--max-depth", type=int)
    p.add_argument("--names", choices=("roles", "keep"))
    p.add_argument("--dry-run", action="store_true", help="validate and print the diff, write nothing")
    p.set_defaults(func=cmd_bind)

    p = sub.add_parser("jira-field", parents=[common], help="add, list or remove the Jira custom fields mirrors show")
    p.add_argument("action", choices=("add", "list", "remove"))
    p.add_argument("--id", help="the field id, for example customfield_10050")
    p.add_argument("--heading", help="the section heading in each issue mirror, one line, at most 60 characters")
    p.add_argument("--dry-run", action="store_true", help="validate and print the diff, write nothing")
    p.set_defaults(func=cmd_jira_field)

    p = sub.add_parser("start", parents=[common], help="start a run and print its first step")
    p.add_argument("--binding", action="append", help="limit the run to this binding (repeatable)")
    p.add_argument("--mode", choices=("pull", "check"), default="pull")
    p.add_argument("--force-sweep", action="store_true", help="run the structure sweep even if it is not due")
    p.add_argument("--if-due", action="store_true", help="print status skip when no binding is due")
    p.add_argument("--force", action="store_true", help="replace an active run")
    p.set_defaults(func=cmd_start)

    p = sub.add_parser("next", parents=[common], help="consume captures and print the next step")
    p.set_defaults(func=cmd_next)

    p = sub.add_parser("abort", parents=[common], help="remove the active run and its staging files")
    p.set_defaults(func=cmd_abort)

    p = sub.add_parser("status", parents=[common], help="local status: last check, due, items, local edits")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("doctor", parents=[common], help="check this copy of docsync and the working folder")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("prune", parents=[common], help="remove old backups and stale staging files")
    p.set_defaults(func=cmd_prune)

    p = sub.add_parser("adopt", parents=[common], help="index existing id-tagged Markdown files in place")
    p.add_argument("folder", nargs="?")
    p.add_argument("--binding")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_adopt)

    p = sub.add_parser("publish-check", parents=[common],
                       help="publishing is not available in this release: stops with one line")
    p.add_argument("file")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--continue", dest="cont", action="store_true", help="after the concurrency calls")
    g.add_argument("--save-remote", action="store_true", help="after a conflict: save the remote copy")
    g.add_argument("--accept-remote", action="store_true", help="after a merge: accept the remote stamp")
    p.add_argument("--force", action="store_true", help="replace an active publish of another file")
    p.add_argument("--claim", action="store_true",
                   help="the person's yes that this file owns its page (page_id, or the same title under parent_id)")
    p.set_defaults(func=cmd_publish_check)

    p = sub.add_parser("publish-record", parents=[common],
                       help="publishing is not available in this release: stops with one line")
    p.add_argument("file")
    p.set_defaults(func=cmd_publish_record)
    return parser


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
        sys.stderr.reconfigure(encoding="utf-8", newline="\n")
    except Exception:
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "root"):
        args.root = None
    if not hasattr(args, "set"):
        args.set = None
    try:
        code = args.func(args)
        return code or 0
    except lib.DocSyncError as exc:
        if args.cmd in JSON_COMMANDS:
            payload = {"status": "error", "error": exc.message}
            if exc.hint:
                payload["hint"] = exc.hint
            emit(payload)
        else:
            sys.stderr.write("ERROR: " + exc.message + "\n")
            if exc.hint:
                sys.stderr.write("HINT: " + exc.hint + "\n")
        return 1
    except Exception as exc:  # a bug: still one line, so the relaying model has something exact to print
        message = f"internal error: {type(exc).__name__}: {lib.oneline(exc)[:300]}"
        hint = "this is a docsync bug; run 'docsync.py abort' to clear the run, then report it"
        if args.cmd in JSON_COMMANDS:
            emit({"status": "error", "error": message, "hint": hint})
        else:
            sys.stderr.write("ERROR: " + message + "\nHINT: " + hint + "\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
