"""Command line for Alma Tools. The web pages use the same commands.

For people, in a terminal:
    python -m alma_tools                                  list the tools
    python -m alma_tools basic_connection --mms-id 99...  run a tool (each tool's options: --help)
    python -m alma_tools run <run name> --step apply      run an action a tool offered, e.g. "apply"

For the web pages (output is JSON):
    python -m alma_tools describe --user U                the tools and their form fields, for this user
    python -m alma_tools new TOOL --user U --set f=v... --file f=/path...
                                                          check the form and make a run folder
    python -m alma_tools run NAME --user U [--step S]     run it (the page starts this in the background)

Exit codes: 0 done, 1 the tool reported a problem, 2 unexpected error, 3 the form had errors.
"""

import argparse
import getpass
import json
import sys
import traceback
from pathlib import Path

from . import __version__
from .alma import AlmaError
from .config import ENVIRONMENT_LABELS, ConfigError, Settings, load_settings
from .keycheck import check_key, latest
from .registry import CATEGORY_ORDER, ENVIRONMENT_FIELD_NAME, Context, Result, Tool, ToolError, all_tools
from .runs import STEP_RE, Run, audit, create_run, open_run

EXIT_OK, EXIT_FAILED, EXIT_ERROR, EXIT_INPUT = 0, 1, 2, 3
NO_KEYS = "No Alma API key is set up yet. Ask the administrator to add one to the project's .env file."
NOT_ALLOWED = "You are not on the list of Alma Tools users. Ask an Alma Tools admin to add you on the Users page."
AD_MANAGES = ("Who may use Alma Tools is decided by an Active Directory group on this server (ALMA_ACCESS=ad), so the "
              "Users page is switched off. Ask your IT administrator to add or remove people in the group.")


# ---------------------------------------------------------------- shared steps


def check_form(tool: Tool, settings: Settings, user: str, values: dict, files: dict[str, Path]):
    """Check submitted values against the tool's fields. Returns (params, environment, files, errors)."""
    params, errors, clean_files = {}, {}, {}
    if not settings.allowed(user):
        return params, None, clean_files, {"_": NOT_ALLOWED}
    if not tool.available(settings):
        return params, None, clean_files, {"_": tool.paused}
    fields = tool.form_fields(settings)
    for f in fields:
        if f.type == "file":
            path = files.get(f.name)
            if path is None:
                if f.required:
                    errors[f.name] = "Choose a file."
                continue
            if not path.is_file():
                errors[f.name] = "The file wasn't received."
            elif f.accept and path.suffix.lower().lstrip(".") not in f.accept.split(","):
                errors[f.name] = "Expected a " + " or ".join(f".{a}" for a in f.accept.split(",")) + " file."
            elif path.suffix.lower() == ".xlsx" and path.read_bytes()[:2] != b"PK":
                errors[f.name] = "That is not a valid Excel (.xlsx) file."
            else:
                clean_files[f.name] = path
            continue
        try:
            params[f.name] = f.clean(values.get(f.name))
        except ValueError as e:
            errors[f.name] = str(e)

    if tool.uses_oclc and not settings.oclc_configured:
        from .oclc import not_configured_message
        errors["_"] = not_configured_message()
    environment = None
    environments = settings.environments_for(user)
    if tool.requires_production and not {"sandbox", "production"} <= set(environments):
        errors["_"] = "This tool uses both Alma Sandbox and Production, and both API keys must be set up."
    elif tool.requires_production:
        environment = "production"
    elif tool.uses_alma and not environments:
        errors["_"] = NO_KEYS
    elif tool.uses_alma:
        environment = (values.get(ENVIRONMENT_FIELD_NAME) or environments[0]).strip()
        if environment not in environments:
            errors[ENVIRONMENT_FIELD_NAME] = (f"You can't use {ENVIRONMENT_LABELS.get(environment, environment)}. "
                                              "No API key is set up for it.")
    allowed = {f.name for f in fields} | ({ENVIRONMENT_FIELD_NAME} if not tool.requires_production else set())
    unknown = set(values) - allowed
    for name in unknown:
        errors[name] = "Unknown field."
    return params, environment, clean_files, errors


def execute(settings: Settings, run: Run, step: str, user: str) -> int:
    """Run a tool (step "run") or one of the actions it offered, and save the result in the run folder."""
    info = run.info
    tool = all_tools().get(info.get("tool", ""))
    if tool is None:
        print(f"Unknown tool in run {run.name}.", file=sys.stderr)
        return EXIT_ERROR

    problem = None
    if not settings.allowed(user):
        problem = NOT_ALLOWED
    elif not tool.available(settings):
        problem = tool.paused
    elif not STEP_RE.match(step):
        problem = f"'{step}' is not a step name."
    elif tool.requires_production and not {"sandbox", "production"} <= set(settings.environments_for(user)):
        problem = "This tool uses both Alma Sandbox and Production, and both API keys must be set up."
    elif tool.uses_alma and info.get("environment") not in settings.environments_for(user):
        problem = f"You can't use {ENVIRONMENT_LABELS.get(info.get('environment'), '?')}."
    elif run.status(step):
        problem = "This has already been started." if step != "run" else "This run has already been started."
    elif step != "run":
        offered = {a["name"] for a in run.result("run").get("actions", [])}
        if step not in tool.actions or step not in offered:
            problem = f"'{step}' isn't available for this run."
        elif user != info.get("user"):
            problem = f"Only {info.get('user')}, who started this run, can do this."
        elif any(run.status(a).get("state") in ("running", "done") for a in tool.actions):
            problem = "An action has already been done for this run."
    if problem:
        print(problem, file=sys.stderr)
        return EXIT_INPUT

    ctx = Context(run=run, settings=settings, user=user, environment=info.get("environment"),
                  params=info.get("params", {}))
    run.set_status(step, "running", user)
    audit(settings, user=user, tool=tool.slug, run=run.name, step=step, environment=ctx.environment, event="started")
    code = EXIT_OK
    try:
        result = tool.run(ctx) if step == "run" else getattr(tool, step)(ctx)
        if not result.ok:
            code = EXIT_FAILED
    except (ToolError, ConfigError, AlmaError, ValueError) as e:
        result, code = Result(ok=False, summary=str(e)), EXIT_FAILED
    except Exception:
        traceback.print_exc()
        result = Result(ok=False, summary="Something unexpected went wrong. The log below has the details; "
                                          "please send them to the administrator.")
        code = EXIT_ERROR
    run.save_result(step, result.to_dict())
    checks = [vars(c) for c in ctx.key_checks.values()]
    run.set_status(step, "done" if result.ok else "failed", user,
                   key_check=vars(ctx.key_check) if ctx.key_check else None, key_checks=checks)
    audit(settings, user=user, tool=tool.slug, run=run.name, step=step, environment=ctx.environment,
          event="finished", ok=result.ok, summary=result.summary[:300])
    return code


def describe(settings: Settings, user: str) -> dict:
    environments = settings.environments_for(user)
    allowed = settings.allowed(user)
    visible = [t for t in all_tools().values()
               if allowed and t.available(settings) and (not t.requires_production or {"sandbox", "production"} <= set(environments))]
    tools = sorted(visible, key=lambda t: (
        CATEGORY_ORDER.index(t.category) if t.category in CATEGORY_ORDER else 99, t.name))
    from .users import role
    return {
        "version": __version__,
        "allowed": allowed,
        "access": settings.access,
        "role": role(settings, user),
        "environments": environments,
        "keys_configured": {e: bool(settings.keys.get(e)) for e in environments},
        "oclc_configured": settings.oclc_configured,
        "key_checks": {e: c for e, c in latest(settings).items() if e in environments},
        "tools": [t.manifest(environments, settings) for t in tools],
    }


def parse_pairs(pairs: list[str]) -> dict[str, str]:
    out = {}
    for p in pairs or []:
        if "=" not in p:
            raise SystemExit(f"Expected NAME=VALUE, got '{p}'.")
        k, v = p.split("=", 1)
        out[k] = v
    return out


def users_command(settings: Settings, args) -> int:
    """The users subcommand. With --json: {"users": [...]} for list, {"message": ...} or {"error": ...}."""
    from . import users
    actor = args.user or getpass.getuser()
    if not settings.allowed(actor):
        out, code = {"error": NOT_ALLOWED}, EXIT_INPUT
    elif settings.access == "ad":
        out, code = {"error": AD_MANAGES, "access": "ad"}, EXIT_INPUT
    elif args.action == "list":
        out, code = {"users": users.list_users(settings), "can_manage": users.can_manage(settings, actor)}, EXIT_OK
    else:
        try:
            if args.action == "add":
                message = users.add(settings, actor, args.name, args.role)
            elif args.action == "set-role":
                message = users.set_role(settings, actor, args.name, args.role)
            else:
                message = users.remove(settings, actor, args.name)
            out, code = {"message": message}, EXIT_OK
        except users.UsersError as e:
            out, code = {"error": str(e)}, EXIT_INPUT
    if args.json:
        print(json.dumps(out))
    elif "users" in out:
        for u in out["users"]:
            print(f"  {u['role']:<6} {u['name']}" + (f"   (added by {u['added_by']})" if u["added_by"] else ""))
    else:
        print(out.get("message") or out.get("error"), file=sys.stdout if code == EXIT_OK else sys.stderr)
    return code


def rules_command(settings: Settings, args) -> int:
    """The rules subcommand (see rules.py). Prints JSON: the rules for show, else {"message"} or
    {"error"} / {"errors": {...}}."""
    from . import rules
    actor = args.user or getpass.getuser()
    code = EXIT_OK
    if not settings.allowed(actor):
        out, code = {"error": NOT_ALLOWED}, EXIT_INPUT
    elif args.action == "show":
        out = rules.show(settings)
    else:
        try:
            a = args.args
            need = {"save": 2, "copy": 3, "delete": 2, "default": 2, "restore": 2}[args.action]
            if len(a) != need:
                raise rules.RulesError(f"rules {args.action} needs {need} names after it.")
            if args.action == "save":
                try:
                    raw = json.loads(Path(args.values_file).read_text(encoding="utf-8")) if args.values_file else {}
                except (OSError, ValueError):
                    raise rules.RulesError("The values couldn't be read.") from None
                message = rules.save_profile(settings, actor, a[0], a[1], raw, args.base_version)
            elif args.action == "copy":
                message = rules.copy_profile(settings, actor, a[0], a[1], a[2], args.base_version)
            elif args.action == "delete":
                message = rules.delete_profile(settings, actor, a[0], a[1], args.base_version)
            elif args.action == "default":
                message = rules.set_default(settings, actor, a[0], a[1], args.base_version)
            else:
                if not a[1].isdigit():
                    raise rules.RulesError("Give the version number to restore.")
                message = rules.restore(settings, actor, a[0], int(a[1]), args.base_version)
            out = {"message": message}
        except rules.RulesInvalid as e:
            out, code = {"errors": e.errors}, EXIT_INPUT
        except rules.RulesError as e:
            out, code = {"error": str(e)}, EXIT_INPUT
    print(json.dumps(out, ensure_ascii=False))
    return code


# ---------------------------------------------------------------- terminal output


def print_result(run: Run, step: str = "run") -> None:
    r = run.result(step)
    print()
    print(("✓ " if r.get("ok") else "✗ ") + r.get("summary", ""))
    for s in r.get("sections", []):
        print(f"\n== {s['title']} ==")
        if s["kind"] == "pairs":
            for a, b in s["pairs"]:
                print(f"  {a}: {b}")
        elif s["kind"] == "list":
            for i in s["items"] or [s.get("empty", "None")]:
                print(f"  - {i}")
        elif s["kind"] == "table":
            print("  " + " | ".join(s["columns"]))
            for row in s["rows"][:50]:
                print("  " + " | ".join(row))
            if s.get("note"):
                print(f"  ({s['note']})")
        else:
            print(s["text"])
    for f in r.get("files", []):
        print(f"\nOutput file: {run.outputs / f}")
    for a in r.get("actions", []) if step == "run" else []:
        print(f"\n{a['label']}:\n  {a['confirm']}\n  To do it: python -m alma_tools run {run.name} --step {a['name']}")


def tool_parser(sub, tool: Tool, settings: Settings | None) -> None:
    p = sub.add_parser(tool.slug, help=tool.summary, description=tool.description)
    for f in (tool.form_fields(settings) if settings else tool.fields):
        opt = "--" + f.name.replace("_", "-")
        if f.type == "checkbox":
            p.add_argument(opt, dest=f.name, action="store_true", help=f.help or f.label)
        else:
            extra = {"choices": [v for v, _ in f.choices]} if f.choices else {}
            p.add_argument(opt, dest=f.name, required=f.required and f.default in ("", None),
                           help=(f.help or f.label) + (f" (default: {f.default})" if f.default not in ("", None) else ""),
                           **extra)
    if tool.uses_alma and not tool.requires_production:
        p.add_argument("--environment", default=None, choices=["sandbox", "production"],
                       help="Default: the first environment with a key (Sandbox if both are set up).")
    p.add_argument("--user", default=None, help="Your username, for the audit log (default: your login name).")


# ---------------------------------------------------------------- main


def main(argv=None) -> int:
    tools = all_tools()
    try:
        settings, settings_error = load_settings(), None
    except ConfigError as e:
        settings, settings_error = None, e
    parser = argparse.ArgumentParser(prog="python -m alma_tools", description="Alma Tools")
    parser.add_argument("--version", action="version", version=f"Alma Tools {__version__}")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("describe", help="(web pages) the tools and their forms, as JSON")
    p.add_argument("--user", required=True)

    p = sub.add_parser("new", help="(web pages) check a form and make a run folder")
    p.add_argument("tool", choices=sorted(tools))
    p.add_argument("--user", required=True)
    p.add_argument("--set", action="append", default=[], metavar="FIELD=VALUE")
    p.add_argument("--file", action="append", default=[], metavar="FIELD=PATH")

    p = sub.add_parser("users", help="list, add, change or remove the people who may use Alma Tools")
    p.add_argument("action", choices=["list", "add", "set-role", "remove"])
    p.add_argument("name", nargs="?", default="", help="the username to add, change or remove")
    p.add_argument("--role", default="user", choices=["user", "admin"])
    p.add_argument("--user", default=None, help="who is making the change (default: your login name)")
    p.add_argument("--json", action="store_true", help="(web pages) print the result as JSON")

    p = sub.add_parser("rules", help="show or change the rules on the Rules page (JSON)")
    p.add_argument("action", choices=["show", "save", "copy", "delete", "default", "restore"])
    p.add_argument("args", nargs="*", help="AREA PROFILE (save, delete, default), AREA PROFILE NEW_NAME (copy), "
                                            "AREA VERSION (restore)")
    p.add_argument("--values-file", default=None, help="save: a JSON file with the profile's values")
    p.add_argument("--base-version", type=int, default=None,
                   help="the rules version the change is based on; refused if someone saved since")
    p.add_argument("--user", default=None)

    p = sub.add_parser("check-keys", help="ask Alma which environment each configured key belongs to")
    p.add_argument("--json", action="store_true", help="(web pages) print the results as JSON")

    p = sub.add_parser("run", help="run a run folder's tool, or an action it offered")
    p.add_argument("name")
    p.add_argument("--step", default="run")
    p.add_argument("--user", default=None)

    for tool in tools.values():
        tool_parser(sub, tool, settings)

    args = parser.parse_args(argv)
    if settings is None:
        print(settings_error, file=sys.stderr)
        return EXIT_ERROR

    if args.command is None:
        print("Alma Tools. Run one with: python -m alma_tools <tool> --help\n")
        tools = describe(settings, getpass.getuser())["tools"]
        width = max(len(t["slug"]) for t in tools)
        for t in tools:
            print(f"  {t['slug']:<{width}}  {t['category']}: {t['summary']}")
        return EXIT_OK

    if args.command == "describe":
        print(json.dumps(describe(settings, args.user)))
        return EXIT_OK

    if args.command == "users":
        return users_command(settings, args)

    if args.command == "rules":
        return rules_command(settings, args)

    if args.command == "check-keys":
        results = [check_key(settings, e) for e in ("sandbox", "production") if settings.keys.get(e)]
        if args.json:
            print(json.dumps([vars(r) for r in results]))
        else:
            for r in results or []:
                print(("✓ " if r.ok else "✗ ") + r.message)
            if not results:
                print("No API keys are configured in .env.")
        return EXIT_OK if all(r.ok for r in results) else EXIT_FAILED

    if args.command == "new":
        files = {k: Path(v) for k, v in parse_pairs(args.file).items()}
        tool = tools[args.tool]
        params, env, files, errors = check_form(tool, settings, args.user, parse_pairs(args.set), files)
        if errors:
            print(json.dumps({"errors": errors}))
            return EXIT_INPUT
        run = create_run(settings, tool.slug, args.user, env, params, files)
        print(json.dumps({"run": run.name}))
        return EXIT_OK

    if args.command == "run":
        user = args.user or getpass.getuser()
        try:
            run = open_run(settings, args.name)
        except ValueError as e:
            print(e, file=sys.stderr)
            return EXIT_INPUT
        code = execute(settings, run, args.step, user)
        if sys.stdout.isatty() and run.result(args.step):
            print_result(run, args.step)
        return code

    # A tool run from the terminal: same checks and run folder as the web page.
    tool = tools[args.command]
    user = args.user or getpass.getuser()
    values, files = {}, {}
    for f in tool.form_fields(settings):
        v = getattr(args, f.name)
        if f.type == "file":
            if v:
                files[f.name] = Path(v)
        elif f.type == "checkbox":
            values[f.name] = "1" if v else ""
        elif v is not None:
            values[f.name] = v
    if tool.uses_alma and not tool.requires_production and args.environment:
        values[ENVIRONMENT_FIELD_NAME] = args.environment
    params, env, files, errors = check_form(tool, settings, user, values, files)
    if errors:
        for name, msg in errors.items():
            print(f"--{name.replace('_', '-')}: {msg}", file=sys.stderr)
        return EXIT_INPUT
    run = create_run(settings, tool.slug, user, env, params, files)
    print(f"Run folder: {run.path}")
    code = execute(settings, run, "run", user)
    print_result(run)
    return code


if __name__ == "__main__":
    sys.exit(main())
