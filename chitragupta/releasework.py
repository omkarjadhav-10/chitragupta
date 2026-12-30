"""Local release checklist. Script names and human confirmations only, never executable content.

The tick and dashboard use the same projection. Completion belongs to the selected release,
its target branches and the ticket's patch identities. Keep old proof visible after a change.
"""
import datetime as dt
import hashlib
import json
import re

from . import common, profile, release
from .redact import redact

ENVIRONMENTS = ("QA", "UAT", "Staging", "Production", "Release")
MAX_ITEMS = 80


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:24]


def _scripts(tk):
    """Only show file names. A saved SQL file isn't proof that it ran, or that it belongs in a release."""
    found = {}

    def add(path, revision=""):
        name = str(path or "").replace("\\", "/").split("/")[-1].strip()
        if name.lower().endswith(".sql") and len(name) <= 160 and name.isprintable():
            found.setdefault(name, set()).add(revision)

    for path in tk.get("files") or {}:
        add(path)
    for a in (tk.get("artifacts") or {}).values():
        if isinstance(a, dict):
            add(a.get("name") or a.get("path"), str(a.get("sha") or ""))
    for qid, q in (tk.get("queries") or {}).items():
        if isinstance(q, dict) and str(q.get("purpose") or "").startswith("SQL script "):
            add(q["purpose"][11:], qid)
    return {k: _digest(sorted(v)) for k, v in found.items()}


def selected(rel):
    return next((v for v in rel.get("releases") or [] if v.get("key") == rel.get("selected")), {})


def _live(rel):
    return {n: e for n, e in (rel.get("repos") or {}).items() if not e.get("candidate")}


def _basis(tk, rel):
    git = (tk.get("git") or {}).get("repos") or {}
    changes = {n: [release.pinned(e.get("branch") or {}), (e.get("uat_conf") or {}).get("branch"),
                   sorted(str(r.get("id") or r.get("shas")) for r in (git.get(n) or {}).get("rows") or [])]
               for n, e in _live(rel).items()}
    return _digest([rel.get("selected"), selected(rel).get("planned_date"), changes])


def _yes(u, kind):
    ev = u.get(kind) or {}
    rev = (u.get("revision") or {}).get("rev")
    return bool(rev and ev.get("rev") == rev and ev.get("state") == "yes")


def expired(rel, cfg, now):
    limit = release.settings(cfg)["stale_hours"] * 3600
    def old(s):
        at = common.parse_ts(s)
        return not at or (now - at).total_seconds() > limit
    return old(rel.get("computed_at")) or any(f.get("stale") or old(f.get("fetched_at"))
                                              for f in (e.get("freshness") or {} for e in _live(rel).values()))


def checklist(tk, rel, today):
    work = tk.get("release_work") or {}
    scripts, basis = _scripts(tk), _basis(tk, rel)
    u = rel.get("uat") or {}
    req = (u.get("requirement") or {}).get("state") or "unknown"
    items, pending = [], []
    done = 0
    for item in work.get("items") or []:
        runs = []
        for env in item["targets"]:
            proof = item.get("proof", {}).get(env) or {}
            token = _digest([basis, scripts.get(item["label"]), env])
            complete = bool(proof and proof.get("basis") == token)
            runs.append({"env": env, "done": complete, "at": proof.get("at"), "note": proof.get("note", "")})
            if complete:
                done += 1
            else:
                pending.append((env, item, bool(proof)))
        items.append({k: item[k] for k in ("id", "label", "kind", "due")} | {"runs": runs})
    review = _digest([basis, scripts, req, [i["id"] for i in items]])
    reviewed = work.get("review") == review
    return {"items": items, "done": done, "total": done + len(pending), "reviewed": reviewed,
            "review_at": work.get("review_at"), "review": review,
            "suggestions": sorted(set(scripts) - {i["label"] for i in items if i["kind"] == "script"}),
            "pending": pending, "basis": basis, "due": sum(bool(i["due"] and i["due"] <= today) for _, i, _ in pending)}


def refresh(tk, rel, cfg, now):
    """Rebuild the local gates without advancing any Git/Jira timestamp. Called on save and on tick."""
    today = profile.today(cfg, now)
    plan = checklist(tk, rel, today)
    missing, reminders = [], []
    date = selected(rel).get("planned_date")
    u = rel.get("uat") or {}
    live = _live(rel)
    stale = expired(rel, cfg, now)
    waiting = bool(rel.get("pending_check"))

    def remind(kind, text, urgent=False):
        reminders.append({"id": "work:" + kind, "kind": kind.split(":")[0], "repo": "",
                          "severity": "alert" if urgent else "warn", "text": text})

    if stale and not waiting:
        missing.append("Refresh branch evidence with /cg:check %s" % tk.get("id", ""))
    if waiting:
        missing.append("Waiting for the next branch check")
    if not date:
        missing.append("Confirm the release date")
    if date and not waiting:
        for name, e in live.items():
            for stage, title in (("release", "release"), ("qa", "QA")):
                s = (e.get("stages") or {}).get(stage) or {}
                if s.get("state") in ("missing", "partial"):
                    if stale:
                        remind("verify:" + name, "Refresh branch evidence for %s." % name)
                    else:
                        remind("commits:" + name, "%s · Check %s delivery. %s" % (name, title, s.get("detail") or ""), True)
                    break
    if (date or plan["items"]) and not plan["reviewed"]:
        missing.append("Review the scripts and other required work")
        remind("review", "Review scripts and release tasks for %s." % (date or "this ticket"))
    if plan["pending"]:
        missing.append("%d outstanding environment checks" % len(plan["pending"]))
        for env, item, previous in plan["pending"]:
            due = item["due"] or date
            moved = (env == "UAT" and not stale and not waiting and u.get("revision"))
            if previous or moved or (due and due <= today):
                if previous:
                    text = "Changes since the last confirmation. Recheck %s" % env
                elif moved:
                    text = "Changes reached UAT. Verify the UAT run" if item["kind"] == "script" else "Check the UAT task"
                else:
                    text = "Due %s · Check %s" % (due, env)
                remind("task:%s:%s" % (item["id"], env), "%s · %s" % (text, item["label"]), True)
    rd = release.readiness(rel)
    rd["missing"].extend(missing)
    rd["ready"] = not rd["missing"]
    if date and not rd["ready"] and date <= (dt.date.fromisoformat(today) + dt.timedelta(days=3)).isoformat():
        remind("deadline", "Release %s · %s" % (date, rd["missing"][0]), True)
    old = [r for r in rel.get("reminders") or [] if not str(r.get("id", "")).startswith("work:")]
    rel["reminders"] = sorted(old + reminders, key=lambda r: (r.get("kind") not in ("uat-unknown", "release-ambiguous"),
                                                              r.get("severity") != "alert"))
    rel["readiness"] = rd
    return plan


def decorate(row, tk, rel, cfg, now, today, heads):
    """Extra fields for the interactive board only. Do not publish SQL, paths or the private work record."""
    plan = checklist(tk, rel, today)
    row["work"] = {k: v for k, v in plan.items() if k not in ("review", "basis", "pending")}
    row["token"] = _digest([tk.get("release_work"), tk.get("release_override"), plan["review"], rel.get("uat"),
                            rel.get("pending_check"), row.get("planned_date"), row.get("release")])
    row["pending_check"] = bool(rel.get("pending_check"))
    row["stale"] = bool(rel and expired(rel, cfg, now))
    row["versions"] = [{"key": v["key"], "name": v.get("name") or v["key"]} for v in rel.get("releases") or []]
    row["local_date"] = (tk.get("release_override") or {}).get("local_date") or ""
    row["assigned"] = row["why"] == "assigned to you"
    row["tracked"] = bool(rel)
    row["gaps"] = 0
    if rel:
        blockers = []
        if row["stale"]:
            blockers.append("Refresh branch evidence with /cg:check %s" % row["key"])
        if row.get("scope_stale") or (rel.get("jira") or {}).get("error"):
            blockers.append("Verify the latest Jira assignment and release")
        if not release.enabled(cfg):
            blockers.append("Release tracking is off")
        if not plan["reviewed"]:
            blockers.append("Review the scripts and other required work")
        if plan["pending"]:
            blockers.append("%d outstanding environment checks" % len(plan["pending"]))
        if row["pending_check"]:
            blockers.append("Waiting for the next branch check")
        if not row["planned_date"]:
            blockers.append("Confirm the release date")
        row["missing"] = list(dict.fromkeys(blockers + row["missing"]))
        row["ready"] = row["ready"] and not row["missing"]
    for x in row["repos"]:
        n = x["repo"]
        e = rel["repos"][n]
        if n not in heads:
            meta = release._meta(n)
            view = release.RepoView(n, cfg, meta={"_heads": meta.get("_heads") or []})
            heads[n] = {"release": view.release_branches(),
                        "uat": sorted(b for b in view.remote_names if view.role(b) == "uat")}
        x["candidates"] = [c["name"] for c in (e.get("branch") or {}).get("candidates") or []]
        x["uat_target"] = (e.get("uat_conf") or {}).get("branch") or ""


def _text(value, limit, optional=False):
    if not isinstance(value, str) or not value.isprintable() or len(value) > limit or not (optional or value.strip()):
        raise ValueError("Use a single line of up to %d characters." % limit)
    return redact(value.strip())


def _date(value):
    if not isinstance(value, str) or value and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Choose a calendar date.")
    return dt.date.fromisoformat(value).isoformat() if value else ""


def change(store, key, body, row, heads, cfg, now):
    """Validate one explicit change under the agent lock. The server supplies the ticket and release revision."""
    tk = store.ticket(key)
    op, at = body.get("op"), now.isoformat(timespec="seconds")
    if not row["tracked"]:
        if op != "start" or row.get("scope_stale"):
            raise ValueError("Start tracking from a current ticket first.")
    rel = tk.get("release") or {}
    work = tk.setdefault("release_work", {})
    ov = tk.setdefault("release_override", {})
    items = work.setdefault("items", [])
    plan = checklist(tk, rel, profile.today(cfg, now))
    u = rel.get("uat") or {}
    req = (u.get("requirement") or {}).get("state")
    if op == "add":
        label = _text(body.get("label"), 160)
        kind, targets = body.get("kind"), body.get("targets")
        if kind not in ("script", "task") or not isinstance(targets, list) or not targets or \
                len(targets) > len(ENVIRONMENTS) or any(e not in ENVIRONMENTS for e in targets):
            raise ValueError("Choose the type of work and at least one environment.")
        if len(items) >= MAX_ITEMS or any(i["label"].casefold() == label.casefold() for i in items):
            raise ValueError("Use a unique name. A ticket can have up to %d items." % MAX_ITEMS)
        work["serial"] = work.get("serial", 0) + 1
        items.append({"id": str(work["serial"]), "kind": kind, "label": label, "due": _date(body.get("due", "")),
                      "targets": [env for env in ENVIRONMENTS if env in targets], "proof": {}})
    elif op in ("log", "undo", "remove"):
        item = next((i for i in items if i["id"] == body.get("id")), None)
        if not item:
            raise ValueError("No such checklist item.")
        env = body.get("env")
        if op == "remove":
            items.remove(item)
            work["removed"] = (work.get("removed", []) + [dict(item, removed_at=at)])[-MAX_ITEMS:]
        elif env not in item["targets"]:
            raise ValueError("No such environment for this item.")
        elif op == "undo":
            item["proof"].pop(env, None)
        else:
            if not row["planned_date"] or row["pending_check"]:
                raise ValueError("Confirm the release and wait for the next branch check first.")
            token = _digest([plan["basis"], _scripts(tk).get(item["label"]), env])
            item["proof"][env] = {"basis": token, "at": at, "note": _text(body.get("note", ""), 180, True)}
    elif op == "review":
        if not row["planned_date"] or row["pending_check"]:
            raise ValueError("Confirm the release and wait for the next branch check first.")
        work.update(review=plan["review"], review_at=at)
    elif op in ("deployed", "accepted"):
        if req != "required" or not (u.get("revision") or {}).get("rev") or row["stale"] or row["pending_check"]:
            raise ValueError("Refresh first. Every repository must have the current changes in UAT.")
        if op == "accepted" and (not _yes(u, "deployed") or any(e == "UAT" for e, _, _ in plan["pending"])):
            raise ValueError("Confirm deployment and the outstanding UAT work first.")
        release.apply_directive({"ticket": key, "kind": "uat-" + op}, store, cfg, at)
        u[op] = {"state": "yes", "rev": u["revision"]["rev"], "at": at, "source": "confirmed by you"}
        rel["reminders"] = [r for r in rel.get("reminders") or [] if r.get("kind") != "uat-" + op]
    elif op in ("start", "date", "pick", "uat", "branch", "uat_target"):
        value = body.get("value", "")
        if op == "start":
            if row["tracked"]:
                raise ValueError("Already tracking this ticket.")
        elif op == "date":
            if row["planned_date"] and row["date_source"] != "set by you" or len(row["versions"]) > 1 and not rel.get("selected"):
                raise ValueError("Choose the Jira version first. Its scheduled date takes priority.")
            ov["local_date"] = _date(value)
            ov["local_for"] = "" if selected(rel).get("local") else rel.get("selected") or ""
        elif op == "pick":
            if not isinstance(value, str) or value and not any(v["key"] == value for v in row["versions"]):
                raise ValueError("Choose a version on this ticket.")
            release._set(ov, "pick", value)
        elif op == "uat":
            if value not in ("required", "not_required", ""):
                raise ValueError("Choose a UAT requirement.")
            release._set(ov, "uat", value)
        else:
            repo = body.get("repo")
            entry = next((x for x in row["repos"] if x["repo"] == repo), None)
            role = "release" if op == "branch" else "uat"
            if not entry or not isinstance(value, str) or value and value not in heads[repo][role]:
                raise ValueError("Choose an existing target from the latest fetched refs.")
            release._set(ov.setdefault("branches" if op == "branch" else "uat_targets", {}), repo, value)
            if op == "branch":
                if value and not rel.get("selected"):
                    raise ValueError("Choose the release first.")
                release._set(ov.setdefault("branch_versions", {}), repo, rel.get("selected") if value else "")
        ov["at"] = at
        release.resolve(store, key, {}, cfg, now, deciding=True)
        rel = tk["release"]
        rel.update(pending_check=True, reminders=[], uat={"requirement": rel["uat"]["requirement"],
                   "history": u.get("history", []), "promotions": u.get("promotions", []),
                   "observations": u.get("observations", [])})
        for e in rel.get("repos", {}).values():
            e.update(stages={}, next="Waiting for the next branch check.", flags=[])
    else:
        raise ValueError("Unknown release action.")
    refresh(tk, rel, cfg, now)
    store.touch_ticket(key)
    return {"ok": True, "date": selected(rel).get("planned_date"), "pending": bool(rel.get("pending_check"))}
