"""Who may use Alma Tools: owners (in .env), and admins and users (managed on the Users page).

    owner   ALMA_OWNERS in .env. Can do everything an admin can. Can't be changed on the page,
            so someone can always get back in.
    admin   Added on the Users page. Can add, remove and change the level of anyone except
            owners and themselves.
    user    Added on the Users page. Can use the tools.

None of this is used with ALMA_ACCESS=ad (config.py): then an Active Directory group in Apache
decides who gets in, and the Users page is switched off (its list is kept, unused, in case
the setting is changed back).

Admins and users are kept in <runs>/users.json, next to the run folders (the web server can
already write there). Every change is checked here, not in PHP, and written to the audit log.

    python -m alma_tools users list   --user U [--json]
    python -m alma_tools users add    NAME --role user|admin --user U
    python -m alma_tools users set-role NAME --role user|admin --user U
    python -m alma_tools users remove NAME --user U
"""

import fcntl
import json
import os
import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .config import Settings
from .runs import audit

OWNER, ADMIN, USER = "owner", "admin", "user"
ROLES = (USER, ADMIN)                     # the levels the page can give
# A campus username as sign-in reports it: a CCID, or an address such as ccid@ualberta.ca.
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._@-]{0,99}\Z")


class UsersError(Exception):
    """A change that isn't allowed or doesn't make sense. The message says why."""


def normalize(name: str) -> str:
    return (name or "").strip().lower()


def _path(settings: Settings) -> Path:
    return settings.runs_dir / "users.json"


def _read(settings: Settings) -> dict:
    try:
        data = json.loads(_path(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data.get("users", {}) if isinstance(data, dict) else {}


@contextmanager
def _locked(settings: Settings):
    """Hold the users lock while reading, changing and saving the list, so two changes can't mix."""
    settings.runs_dir.mkdir(parents=True, exist_ok=True)
    with open(settings.runs_dir / "users.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _write(settings: Settings, users: dict) -> None:
    path = _path(settings)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"users": users}, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def role(settings: Settings, user: str) -> str | None:
    """owner, admin, user, or None if this person may not use Alma Tools."""
    name = normalize(user)
    if not name:
        return None
    if name in settings.owners:
        return OWNER
    entry = _read(settings).get(name)
    return entry.get("role") if entry and entry.get("role") in ROLES else None


def can_manage(settings: Settings, user: str) -> bool:
    return role(settings, user) in (OWNER, ADMIN)


def list_users(settings: Settings) -> list[dict]:
    """Everyone, owners first, then admins, then users, each alphabetically."""
    people = [{"name": o, "role": OWNER, "added_by": ".env", "added": ""} for o in sorted(settings.owners)]
    rest = [{"name": n, "role": e.get("role", USER), "added_by": e.get("added_by", ""), "added": e.get("added", ""),
             "changed_by": e.get("changed_by", ""), "changed": e.get("changed", "")}
            for n, e in _read(settings).items() if n not in settings.owners]
    rest.sort(key=lambda p: (p["role"] != ADMIN, p["name"]))
    return people + rest


def _check(settings: Settings, actor: str, target: str) -> str:
    """The target's normalized name, after checking actor may change target. Raises UsersError."""
    if not can_manage(settings, actor):
        raise UsersError("Only admins and owners can change who may use Alma Tools.")
    name = normalize(target)
    if not USERNAME_RE.match(name):
        raise UsersError(f"“{target}” doesn't look like a campus username (letters, digits, and . _ @ - only).")
    if name in settings.owners:
        raise UsersError(f"{name} is an owner. Owners are set in the project's .env file (ALMA_OWNERS), "
                         "not on this page.")
    if name == normalize(actor):
        raise UsersError("You can't change your own access. Ask another admin or an owner.")
    return name


def _check_role(new_role: str) -> None:
    if new_role not in ROLES:
        raise UsersError(f"The level must be one of: {', '.join(ROLES)}.")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def add(settings: Settings, actor: str, target: str, new_role: str = USER) -> str:
    _check_role(new_role)
    name = _check(settings, actor, target)
    with _locked(settings):
        users = _read(settings)
        if name in users:
            raise UsersError(f"{name} can already use Alma Tools (as {users[name].get('role', USER)}).")
        users[name] = {"role": new_role, "added_by": normalize(actor), "added": _now()}
        _write(settings, users)
    audit(settings, user=actor, event="users", action="add", target=name, role=new_role)
    return f"Added {name} as {'an admin' if new_role == ADMIN else 'a user'}."


def set_role(settings: Settings, actor: str, target: str, new_role: str) -> str:
    _check_role(new_role)
    name = _check(settings, actor, target)
    with _locked(settings):
        users = _read(settings)
        if name not in users:
            raise UsersError(f"{name} isn't on the list. Add them first.")
        old = users[name].get("role", USER)
        if old == new_role:
            return f"{name} is already {'an admin' if new_role == ADMIN else 'a user'}."
        users[name].update({"role": new_role, "changed_by": normalize(actor), "changed": _now()})
        _write(settings, users)
    audit(settings, user=actor, event="users", action="set_role", target=name, role=new_role, old_role=old)
    return f"{name} is now {'an admin' if new_role == ADMIN else 'a user'}."


def remove(settings: Settings, actor: str, target: str) -> str:
    name = _check(settings, actor, target)
    with _locked(settings):
        users = _read(settings)
        if name not in users:
            raise UsersError(f"{name} isn't on the list.")
        old = users.pop(name).get("role", USER)
        _write(settings, users)
    audit(settings, user=actor, event="users", action="remove", target=name, old_role=old)
    return f"Removed {name}. They can no longer use Alma Tools."
