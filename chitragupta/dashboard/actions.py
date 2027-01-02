"""Allowlisted dashboard actions (POST /api/actions/<name>). Exact preview uses the daily MCP budget and keeps the evening
reserve; worklog refresh counts with the runs you ask for. Brief refresh uses the brief and model budgets."""
import datetime as _dt
import os
import re

from .. import common
from ..safety import paths
from .writes import action, record_action


@action("release-work", cap=4096)
def release_work(body):
    """One local decision at a time, serialized with the tick. Never start a fetch or an MCP job."""
    from .. import agent, release, releasework, store
    key = body.get("key")
    if not isinstance(key, str) or not store.TICKET_RX.fullmatch(key):
        record_action("release-work", False)
        return 422, {"error": "Choose a ticket."}
    lock, saved = agent.Lock(), False
    try:
        if not lock.acquire_wait(2):
            return 409, {"error": "A background check is running. Try again shortly."}
        cfg, now = common.load_config(), common.now()
        if not release.enabled(cfg):
            return 409, {"error": "Enable release tracking first."}
        records = store.Store()
        row, heads = release.month_overview(cfg=cfg, now=now, workspace=True, only_key=key)
        if not row:
            return 404, {"error": "Ticket outside the current release list."}
        if row["token"] != body.get("token"):
            return 409, {"error": "This ticket changed. Refresh and check its latest details."}
        result = releasework.change(records, key, body, row, heads, cfg, now)
        if not lock.held():
            return 409, {"error": "Another run took over. Refresh and try again."}
        records.save()
        saved = True
        return 200, result
    except ValueError as exc:
        return 422, {"error": str(exc)}
    except (agent.LockUnavailable, common.Unreadable, OSError):
        return 409, {"error": "Could not save the ticket safely. Check Health and retry."}
    finally:
        lock.release()
        record_action("release-work", saved, key)


@action("capture-pause", cap=256)
def capture_pause(body):
    p = common.wl("PAUSED")
    if not os.path.exists(p):
        common.write_text(p, common.now_iso() + "\n")
    record_action("capture-pause", True)
    return 200, {"ok": True, "paused": True}


@action("capture-resume", cap=256)
def capture_resume(body):
    p = common.wl("PAUSED")
    if os.path.exists(p):
        from .. import reconcile
        reconcile.resume()
        paths.delete(p, caller="dashboard")
    record_action("capture-resume", True)
    return 200, {"ok": True, "paused": False}


@action("mcp-check", cap=256)
def mcp_check(body):
    """The live check: the same call /cg:doctor makes (`claude mcp list`, no model call), cached for the page."""
    import time
    from .. import setup
    t0 = time.monotonic()
    try:
        st = setup.mcp_status(common.load_config(), probe=True)
    except Exception as e:  # noqa: BLE001
        common.write_json(common.wl("cache", "mcp-check.json"), {"at": common.now_iso(), "error": str(e)[:300]})
        record_action("mcp-check", False, str(e)[:200])
        return 502, {"error": "The check couldn't run: %s" % (str(e)[:200] or e.__class__.__name__)}
    took = round(time.monotonic() - t0, 1)
    common.write_json(common.wl("cache", "mcp-check.json"), {"at": common.now_iso(), "seconds": took})
    record_action("mcp-check", True, "%.1f s" % took)
    return 200, {"ok": True, "seconds": took, "status": st}


@action("relations-detect", cap=512)
def relations_detect(body):
    """Propose base relations for one watched repo from its local refs: read-only git through gitro, no fetch, nothing
    saved. The page shows the proposals; saving them is a normal settings change."""
    from .. import gitcmd, relations
    cfg = common.load_config()
    repos = {os.path.basename(str(r).rstrip("/\\")): r for r in cfg.get("watched_repos") or [] if r}
    name = body.get("repo")
    if not isinstance(name, str) or name not in repos:
        return 404, {"error": "Not a watched repo."}
    conf = gitcmd.repo_conf(cfg, name)
    try:
        res = relations.detect(cfg, repos[name], conf["bases"], conf["remote"])
    except Exception as e:  # noqa: BLE001
        record_action("relations-detect", False, str(e)[:200])
        return 502, {"error": "Detection couldn't run: %s" % (str(e)[:200] or e.__class__.__name__)}
    record_action("relations-detect", True, name)
    return 200, {"ok": True, "repo": name, "proposals": res.get("proposals") or []}


DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _day(body):
    d = body.get("day")
    if not isinstance(d, str) or not DAY.match(d):
        return None
    try:
        _dt.date.fromisoformat(d)
    except ValueError:
        return None
    return d


def _preview_buttons():
    from .. import configstore
    return configstore.on(common.load_config(), "dashboard.preview_buttons")


def _preview_answer(name, res):
    ok = bool(res.get("ok"))
    record_action(name, ok, res.get("skipped") or "")
    out = {"ok": ok, "preview": res.get("preview")}
    if not ok:
        out["skipped"] = res.get("skipped") or "skipped"
    if "model_calls" in res:
        out["model_calls"] = res["model_calls"]
    return 200, out


@action("worklog-refresh", cap=256)
def worklog_refresh(body):
    """Refresh from Jira: the status of your tickets and the day's evening facts, at most two read-only jobs outside the
    daily MCP budget, then the preview from the fresh data."""
    from .. import jiraworklog
    day = _day(body)
    if not day:
        return 400, {"error": "Give the day as YYYY-MM-DD."}
    if not _preview_buttons():
        return 403, {"error": "The preview buttons are switched off in Settings."}
    return _preview_answer("worklog-refresh", jiraworklog.refresh_facts(day, wait_s=3))


@action("worklog-exact", cap=256)
def worklog_exact(body):
    """Preview exactly: condense now the lines the preview marks "condensed at 20:00" and cache them for the sender."""
    from .. import jiraworklog
    day = _day(body)
    if not day:
        return 400, {"error": "Give the day as YYYY-MM-DD."}
    if not _preview_buttons():
        return 403, {"error": "The preview buttons are switched off in Settings."}
    return _preview_answer("worklog-exact", jiraworklog.preview_exact(day, wait_s=3))


@action("brief-refresh", cap=256)
def brief_refresh(body):
    """Refresh brief: write one ticket's brief now, the same as `/cg:ticket <KEY> --brief`. Writes only that ticket's
    record and hub in the data home; no call when its inputs are unchanged."""
    from .. import brief, store
    key = body.get("key")
    if not isinstance(key, str) or not store.TICKET_RX.match(key):
        return 400, {"error": "Give a ticket key such as ABC-1001."}
    if not os.path.exists(store.ticket_path(key)):
        return 404, {"error": "Nothing is recorded for %s." % key}
    res = brief.refresh(key, wait_s=3)
    record_action("brief-refresh", bool(res.get("ok")), "%s %s" % (key, res.get("skipped") or "written"))
    out = {"ok": bool(res.get("ok")), "view": res.get("view")}
    if res.get("skipped"):
        out["skipped"] = res["skipped"]
    return 200, out


@action("worklog-resend", cap=256)
def worklog_resend(body):
    """Send again: one `resend: <day>` line in inbox.md (the next tick sends it); a repeated request id within two
    minutes (a double click) counts once."""
    from .. import jiraworklog
    day, rid = _day(body), body.get("request_id")
    if not day or not isinstance(rid, str) or not rid.strip():
        return 400, {"error": "Give the day as YYYY-MM-DD and a request id."}
    if day > common.workday(common.now(), common.load_config()):
        return 400, {"error": "That day hasn't happened yet."}
    try:
        res = jiraworklog.request_resend(day, rid[:100])
    except ValueError as e:  # a day outside the resend window (today - late_days .. today)
        return 400, {"error": str(e)}
    record_action("worklog-resend", True, day + (" (duplicate)" if res["duplicate"] else ""))
    out = {"ok": True, "duplicate": res["duplicate"], "day": day}
    if res.get("warning"):
        out["warning"] = res["warning"]
    return 200, out


@action("inbox-task", cap=8192)
def inbox_task(body):
    """Record only the outcome in the dashboard history. Task text stays in the local inbox."""
    from .. import workinbox
    try:
        item = workinbox.change(body)
    except ValueError as e:
        status, result = 400, {"error": str(e)}
    except workinbox.Conflict as e:
        status, result = 409, {"error": str(e)}
    except OSError:
        status, result = 503, {"error": "Couldn’t save the task. Check the local inbox and try again."}
    else:
        status, result = 200, {"ok": True, "id": item["id"]}
    record_action("inbox-task", status == 200)
    return status, result


CAL_KINDS = ("leave", "half-day", "holiday", "workday", "clear")


@action("calendar-mark", cap=512)
def calendar_mark(body):
    """Mark a day as leave, a half day, a holiday (with a name) or an extra workday, or clear its mark: one line in
    inbox.md, the same as /cg:log; the next background run applies it to the calendar."""
    from .. import jiraworklog
    from .. import timesheet as T
    day, kind = _day(body), body.get("kind")
    if not day or kind not in CAL_KINDS:
        return 400, {"error": "Give the day as YYYY-MM-DD and one of: " + ", ".join(CAL_KINDS) + "."}
    name = body.get("name") if kind == "holiday" else ""
    name = " ".join(str(name or "").split())[:60]  # one line, no control characters
    line = ("%s: %s %s" % (kind, day, name)).strip()
    d = T.parse_directive(line, common.workday(common.now(), common.load_config()))
    if not d or d["kind"] in ("invalid", "time", "resend") or d["days"] != [day]:
        return 400, {"error": "That mark couldn't be read."}
    jiraworklog.append_inbox(line, repeat=True)
    record_action("calendar-mark", True, line)
    return 200, {"ok": True, "line": line}


@action("search-rebuild", cap=256)
def search_rebuild(body):
    """Rebuild the search index from the data home (the same as /cg:search --rebuild); it is a cache in the data home."""
    from .. import searchidx
    try:
        res = searchidx.rebuild()
    except Exception as e:  # noqa: BLE001
        record_action("search-rebuild", False, str(e)[:200])
        return 502, {"error": "The index couldn't be rebuilt: %s" % (str(e)[:200] or e.__class__.__name__)}
    record_action("search-rebuild", True)
    return 200, {"ok": True, "stats": searchidx.stats(), "result": res if isinstance(res, dict) else None}


@action("scheduler-repair", cap=256)
def scheduler_repair(body):
    """Re-register the background job when it is missing or differs (the same as `setup scheduler --repair`)."""
    from .. import scheduler
    try:
        res = scheduler.repair(common.load_config())
    except Exception as e:  # noqa: BLE001
        record_action("scheduler-repair", False, str(e)[:200])
        return 502, {"error": "The repair couldn't run: %s" % (str(e)[:200] or e.__class__.__name__)}
    record_action("scheduler-repair", res.get("ok"), res.get("detail"))
    return (200 if res.get("ok") else 502), dict(res, status=scheduler.status(common.load_config()))


@action("profile-discover", cap=256)
def profile_discover(body):
    """Find identity suggestions: git config in the watched repos always (local); with {"hosts": true} the account each
    host CLI is signed in as (one read each); with {"jira": true} one Jira lookup for your primary email (a read-only
    MCP job within the daily MCP budget, the 20:00 reserve kept). Nothing is confirmed: suggestions only."""
    from .. import jiraworklog, mcpjobs, profile
    hosts_too, jira = body.get("hosts", False), body.get("jira", False)
    if not isinstance(hosts_too, bool) or not isinstance(jira, bool):
        return 400, {"error": "hosts and jira are true or false."}
    if jira:
        def go(a):
            if not mcpjobs.enabled(a.cfg, "jira"):
                return {"ok": False, "skipped": "Jira is off (mcp.jira.enabled)"}
            if jiraworklog._over_budget(a):
                return {"ok": False, "skipped": jiraworklog._BUDGET}
            return {"ok": True, "res": profile.discover(a.cfg, hosts_too=hosts_too, jira=True, health=a.health)}
        got = jiraworklog._locked(3, go)
    else:
        try:
            got = {"ok": True, "res": profile.discover(common.load_config(), hosts_too=hosts_too)}
        except Exception as e:  # noqa: BLE001
            got = {"ok": False, "skipped": str(e)[:200] or e.__class__.__name__}
    if not got.get("ok"):
        record_action("profile-discover", False, got.get("skipped") or "")
        return 200, {"ok": False, "skipped": got.get("skipped") or "skipped"}
    res = got["res"]
    errors = res.get("errors") or {}
    record_action("profile-discover", True, "%d suggestion(s)%s" % (len(res.get("candidates") or []),
                                                                    "; " + ", ".join(sorted(errors)) if errors else ""))
    return 200, {"ok": True, "candidates": len(res.get("candidates") or []), "errors": errors}


@action("pbc-note", cap=4096)
def pbc_note(body):
    """Write only a self-reported contribution. Never include the note in the audit log."""
    from .. import pbc
    saved = False
    try:
        pbc.change(body, common.load_config())
        saved = True
        return 200, {"ok": True}
    except pbc.Conflict as e:
        return 409, {"error": str(e)}
    except ValueError as e:
        return 422, {"error": str(e)}
    except (OSError, common.Unreadable):
        return 409, {"error": "Cannot save this note safely. Check Health and try again."}
    finally:
        record_action("pbc-note", saved)


@action("reflection-save", cap=2048)
def reflection_save(body):
    """Your note for a day ("What moved forward today?"): self-reported, kept in data/reflections on this machine, never
    in the pushed daily files."""
    from .. import configstore, profile, progress
    cfg = common.load_config()
    if not configstore.on(cfg, "profile.reflection"):
        return 403, {"error": "The daily reflection is switched off in your profile."}
    day, text = _day({"day": body.get("date")}), body.get("text")
    if not day or not isinstance(text, str):
        return 400, {"error": "Give the date as YYYY-MM-DD and the note as text."}
    if day > max(profile.today(cfg), common.workday(common.now(), cfg)):  # days follow the profile's zone
        return 400, {"error": "That day hasn't happened yet."}
    try:
        rec = progress.save_reflection(day, text)
    except ValueError as e:
        return 400, {"error": str(e)}
    record_action("reflection-save", True, day)
    return 200, {"ok": True, "date": day, "reflection": rec}


@action("team-connect", cap=4096)
def team_connect(body):
    """Connect the first destination only. Validate through Settings, guard against a concurrent edit."""
    from .. import configstore, settings
    saved = False
    try:
        target = body.get("target")
        author = body.get("author")
        if not isinstance(target, dict) or not isinstance(author, str) or not author.strip():
            return 422, {"error": "Choose a destination and enter a display name."}
        changes = {"share.targets": [target], "share.author": author.strip(),
                   "share.auto_sync": body.get("auto_sync", False), "share.debug_hints": body.get("debug_hints", False)}
        clean, errors = settings.validate(changes)
        if errors:
            return 422, {"error": next(iter(errors.values()))}

        def first(raw):
            if configstore.get(raw, "share.targets"):
                raise configstore.ConfigError("A destination already exists. Refresh and open Team sharing settings.")
            for key, value in clean.items():
                configstore.set_key(raw, key, value)
        configstore.update(first, "dashboard")
        saved = True
        return 200, {"ok": True}
    except configstore.ConfigError as exc:
        return 409, {"error": str(exc)}
    finally:
        record_action("team-connect", saved)


@action("team-sync", cap=256)
def team_sync(body):
    from .. import share, teamnotes
    ok = False
    try:
        if set(body) != {"target"} or not isinstance(body["target"], str) or not body["target"]:
            return 400, {"error": "Choose a destination."}
        cfg = common.load_config()
        t = share.resolve_target(body["target"], cfg)
        result = teamnotes.sync(t, cfg)
        ok = result["ok"]
        if ok and share._conf(cfg).get("debug_hints") is True:
            teamnotes.index_hints(cfg)
        return (200 if ok else 409), result
    except share.ShareError as exc:
        return 400, {"error": str(exc)}
    except OSError:
        return 409, {"error": "Check the destination and file permissions."}
    finally:
        record_action("team-sync", ok)


@action("team-search", cap=4096)
def team_search(body):
    """POST keeps pasted errors out of URLs. The request and excerpts never enter the action log."""
    return _team_query(body, False)


@action("team-answer", cap=4096)
def team_answer(body):
    return _team_query(body, True)


def _team_query(body, answer):
    from .. import teamsearch
    ok = False
    try:
        cfg = common.load_config()
        q, target, mine = body.get("q"), body.get("target") or None, body.get("mine", False)
        if (target is not None and not isinstance(target, str)) or not isinstance(mine, bool):
            return 400, {"error": "Choose a valid destination and author filter."}
        result = (teamsearch.answer(q, cfg, body.get("token"), target, mine) if answer else
                  teamsearch.prepare(q, cfg, target, mine))
        ok = True
        return 200, result
    except ValueError as exc:
        return 422, {"error": str(exc)}
    except OSError:
        return 409, {"error": "Team notes are busy or unavailable. Try again shortly."}
    finally:
        record_action("team-answer" if answer else "team-search", ok)


@action("share-ticket", cap=2048)
def share_ticket(body):
    """Share a ticket: the same as `cli share KEY --yes`. The bundle is written only when the scan passes."""
    from .. import share
    key, level, target = body.get("key"), body.get("level"), body.get("target")
    sections = body.get("sections")
    if not isinstance(key, str) or not isinstance(sections, (list, type(None))) or \
            not all(isinstance(x, (str, type(None))) for x in (level, target)):
        return 400, {"error": "Give key, sections (a list), level and target."}
    if sections is not None and not all(isinstance(s, str) for s in sections):
        return 400, {"error": "sections must be names"}
    try:
        res = share.share(key, sections or None, level or None, target or None)
    except share.ShareError as e:
        return 400, {"error": str(e)}
    record_action("share-ticket", bool(res.get("ok")), "%s %s -> %s%s" % (
        res.get("key"), res.get("level"), res.get("target"), " (blocked by the scan)" if res.get("blocked") else ""))
    out = {k: res.get(k) for k in ("ok", "blocked", "hits", "problems", "path", "committed", "pushed", "push_error",
                                   "key", "level", "sections", "target", "recorded")}
    return 200, out


@action("assignment-refresh", cap=64)
def assignment_refresh(body):
    """Queue only. No provider, task launcher or worklog action on the request thread."""
    from .. import assignment_sync
    if body:
        return 400, {"error": "This action takes no arguments."}
    status, out = assignment_sync.request_refresh(common.load_config(), common.now())
    record_action("assignment-refresh", status == 200, out.get("state", "deferred"))
    return status, out


@action("planner-add", cap=256)
def planner_add(body):
    """Add to planner: ask the next background run to add one ticket of Home's list to your tickets. Only a small request
    file is written here; the run reads and verifies the ticket's Jira card first (assignment_sync.imports)."""
    from .. import assignment_sync, store
    key, generation = body.get("key"), body.get("generation")
    if set(body) != {"key", "generation"} or not isinstance(key, str) or not store.TICKET_RX.fullmatch(key) or \
            not isinstance(generation, str) or not re.fullmatch(r"[0-9a-f]{16}", generation):
        return 400, {"error": "Give a ticket key such as ABC-1001 and the list's generation."}
    status, out = assignment_sync.queue(common.load_config(), key, generation, common.now())
    record_action("planner-add", status == 200, key + (" (duplicate)" if out.get("duplicate") else ""))
    return status, out


from . import dbactions  # noqa: E402,F401 — registers the database workspace's db-* actions
from . import jiraactions  # noqa: E402,F401 — registers the worklog editor and confirmation actions
