"""Tasks received outside Jira. Only explicit saves write here, never the activity or time ledgers."""
import datetime as dt
import re
import uuid

from . import common
from .redact import redact
from .safety import paths

PAGE_SIZE = 8
TEXT_LIMITS = {"title": 240, "requester": 100, "notes": 1000}
SOURCES = ("call", "message")
TASK_ID = re.compile(r"[0-9a-f]{32}")


class Conflict(Exception):
    """The task changed after the user opened it."""


def path():
    return common.hp("data", "work-inbox.json")


def _day(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            dt.date.fromisoformat(value)
            return value
        except ValueError:
            pass
    raise ValueError("Choose a valid workday.")


def _valid_minutes(value):
    return value is None or (type(value) is int and 1 <= value <= 1440)


def _load():
    # A missing file is a new inbox. Refuse to replace an unreadable or newer one with an empty list.
    data = common.read_json(path(), {"schema": 1, "items": []}, strict=True)
    if common.path_mark(path()) or not isinstance(data, dict) or data.get("schema") != 1 \
            or not isinstance(data.get("items"), list):
        raise OSError("Unrecognized task inbox")
    seen = set()
    for item in data["items"]:
        if not isinstance(item, dict):
            raise OSError("Damaged task inbox")
        key, rev, minutes = item.get("id"), item.get("revision"), item.get("spent_minutes")
        if (not isinstance(key, str) or not TASK_ID.fullmatch(key) or key in seen
                or item.get("source") not in SOURCES or type(rev) is not int or rev < 1
                or not _valid_minutes(minutes)
                or not all(isinstance(item.get(k), str) for k in (*TEXT_LIMITS, "day", "created_at", "done_at"))):
            raise OSError("Damaged task inbox")
        seen.add(key)
    return data


def view(day="", state="open", offset=0):
    """All dates on Today, the selected workday on Worklog. Keep closed tasks available by request."""
    if day:
        _day(day)
    if state not in ("open", "done") or not isinstance(offset, int) or offset < 0:
        raise ValueError("Choose open or done and a non-negative offset.")
    items = [t for t in _load()["items"] if not day or t["day"] == day]
    active = sum(not t["done_at"] for t in items)
    rows = [t for t in items if bool(t["done_at"]) == (state == "done")]
    # Closing the last row of a page takes the list back one page.
    offset = min(offset, max(0, len(rows) - 1) // PAGE_SIZE * PAGE_SIZE)
    return {"open": active, "done": len(items) - active, "offset": offset, "page_size": PAGE_SIZE,
            "items": rows[offset:offset + PAGE_SIZE]}


def _fields(body):
    if body.get("source") not in SOURCES:
        raise ValueError("Choose Call or Message.")
    fields = {"source": body["source"]}
    for key, limit in TEXT_LIMITS.items():
        value = body.get(key, "")
        if not isinstance(value, str) or len(value) > limit:
            raise ValueError("Keep the %s to %d characters or fewer." % (key, limit))
        allowed = "\n\t\r" if key == "notes" else ""
        if any((ord(c) < 32 and c not in allowed) or 0xd800 <= ord(c) <= 0xdfff for c in value):
            raise ValueError("Remove control characters from the %s." % key)
        fields[key] = redact(value.strip(), mode="local")
    if not fields["title"]:
        raise ValueError("Enter a task title.")
    minutes = body.get("spent_minutes")
    if not _valid_minutes(minutes):
        raise ValueError("Enter 1 to 1440 whole minutes or leave the field empty.")
    fields["spent_minutes"] = minutes
    return fields


def change(body):
    """Apply one validated operation under a cross-process lock shared by the CLI and dashboard."""
    op, key = body.get("op"), body.get("id")
    if op not in ("add", "edit", "done", "reopen", "delete"):
        raise ValueError("Unknown task action.")
    if not isinstance(key, str) or not TASK_ID.fullmatch(key):
        raise ValueError("Invalid task ID.")
    allowed = {"op", "id", "day" if op == "add" else "revision"}
    if op in ("add", "edit"):
        allowed.update((*TEXT_LIMITS, "source", "spent_minutes"))
    if set(body) - allowed:
        raise ValueError("Unexpected task field.")
    if op != "add" and (type(body.get("revision")) is not int or body["revision"] < 1):
        raise ValueError("Give the saved task revision.")
    fields = _fields(body) if op in ("add", "edit") else {}
    now = common.now()
    at = now.isoformat(timespec="seconds")
    if op == "add":
        today = common.workday(now, common.load_config())
        day = _day(body.get("day", today))
        if day > today:
            raise ValueError("Choose today or an earlier workday.")

    with paths.file_lock(common.wl("work-inbox.lock"), timeout=2) as held:
        data = _load()
        items = data["items"]
        item = next((t for t in items if t["id"] == key), None)
        if op == "add":
            if item:
                # Repeating a submission after a lost response must not add another copy.
                if item["day"] == day and all(item.get(k) == v for k, v in fields.items()):
                    return item
                raise Conflict("This task was already saved with different details. Check the inbox.")
            item = dict(fields, id=key, day=day, revision=1, created_at=at, done_at="")
            items.insert(0, item)
        elif not item or item["revision"] != body["revision"]:
            raise Conflict("This task changed elsewhere. Check the latest version before trying again.")
        elif op == "delete":
            items.remove(item)
        else:
            if op == "edit":
                item.update(fields)
            else:
                item["done_at"] = at if op == "done" else ""
                items.remove(item)
                items.insert(0, item)
            item["revision"] += 1
        if not held():
            raise Conflict("The inbox lock changed. Please try again.")
        common.write_json(path(), data)
        return item


def capture(source, title, day):
    return change({"op": "add", "id": uuid.uuid4().hex, "source": source, "title": title, "day": day})
