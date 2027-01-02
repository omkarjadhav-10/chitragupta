"""Private release evidence. Only the scheduled writer reads Git or Jira. Readers recheck identity."""
import datetime as dt
import hashlib
import json
import os
import re

from . import activity, common, delivery, gitcmd, gitro, gittrack, jiraevidence, mcpjobs, profile, release
from .redact import redact
from .safety import commands

INTERVAL = 3600
WINDOW = 90
GAPS = ("missing", "open", "reverted")
ROLES = ("release", "uat")


def path():
    return common.wl("cache", "personal-releases.json")


def reviews_path():
    return common.wl("release-replacements.json")


def _review_owner(cfg):
    who = [jiraevidence.scope(cfg)["source_key"], sorted(profile.Policy(cfg).emails)]
    return hashlib.sha256(json.dumps(who).encode()).hexdigest()[:24]


def _reviewed(cfg):
    saved = common.read_json(reviews_path(), {})
    if not isinstance(saved, dict) or saved.get("owner") != _review_owner(cfg):
        return {}
    return saved.get("replacements") if isinstance(saved.get("replacements"), dict) else {}


def _delivered(changes):
    return {(c["origin"], sha) for group in changes.values() for c in group
            if c.get("origin") and c["states"].get("release") in delivery.GOOD
            for sha in c.get("ids", [])}


def record_reviews(agent, replacements):
    """Persist a local review of rewritten work using full object IDs from a fresh, profile-bound snapshot.

    The caller has compared the changes. Never infer equivalent behavior from ticket numbers or subjects.
    A mapping may cross tickets and versions, but never a repository or developer boundary.
    """
    cfg = agent.cfg
    current = read(cfg)
    now = common.now()
    maximum = release.settings(cfg)["stale_hours"] * 3600
    if not current or any(_age(current.get(k), now) > maximum for k in ("jira_at", "checked")):
        raise ValueError("Refresh Git and Jira before recording a replacement.")
    changes = current["commits"]
    good = _delivered(changes)
    sources = {(c["origin"], sha) for group in changes.values() for c in group if c.get("origin")
               and c["states"].get("release") in GAPS for sha in c.get("ids", [])}
    old = common.read_json(reviews_path(), {}, strict=True) if os.path.exists(reviews_path()) else {}
    if old and old.get("owner") != _review_owner(cfg):
        raise ValueError("These reviews belong to a different profile.")
    result = dict(_reviewed(cfg))
    for sha, targets in replacements.items():
        repos = {origin for origin, s in sources if sha == s}
        if len(repos) != 1 or not isinstance(targets, list) or not targets or sha in targets:
            raise ValueError("Choose a unique missing change and its replacements.")
        origin = next(iter(repos))
        if not all((origin, h) in good for h in targets):
            raise ValueError("Every replacement must be verified on its release branch in this repository.")
        result[sha] = {"origin": origin, "by": sorted(set(targets)), "at": common.now_iso()}
    agent.owned()
    common.write_json(reviews_path(), {"owner": _review_owner(cfg), "replacements": result})


def binding(cfg):
    fields = [profile.signature(cfg), jiraevidence.scope(cfg)["source_key"], cfg.get("watched_repos"),
              cfg.get("branching"), cfg.get("releases"), cfg.get("ticket_prefixes")]
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()[:24]


def read(cfg):
    if not release.enabled(cfg):
        return {}
    saved = release._read_cached(path())
    return saved if saved and saved.get("profile") == binding(cfg) else {}


def _age(at, now):
    when = common.parse_ts(at)
    return (now - when).total_seconds() if when else float("inf")


def _source(cfg, pol, repo, since):
    """One metadata walk per clone. A ticket label or branch by itself never establishes authorship."""
    if not pol.emails:
        return {}
    args = ["log", "--branches", "--remotes=" + repo.remote, "--no-merges", "--source",
            "--since=" + since, "--format=%H%x1f%ae%x1f%cI%x1f%S%x1f%T%x1f%P%x1f%s",
            "--fixed-strings", "--regexp-ignore-case"] + ["--author=" + e for e in sorted(pol.emails)]
    rc, out, _ = gitro.run(cfg, repo.path, args, timeout=35)
    if rc:
        raise ValueError("Could not read commit history")
    found, trees, undo = {}, {}, set()
    prefixes = cfg.get("ticket_prefixes") or []
    for line in out.splitlines():
        bits = line.split("\x1f", 6)
        if len(bits) != 7:
            continue
        sha, email, date, ref, tree, parent, subject = bits
        if not pol.email_mine(email) or not re.fullmatch("[a-f0-9]{40,64}", sha):
            continue
        branch = re.sub(r"^refs/(?:heads|remotes/[^/]+)/", "", ref)
        keys = common.find_tickets(subject, prefixes)
        if not keys and gitcmd.role_of(branch, repo.conf["bases"]):
            continue
        key = keys[0] if keys else common.ticket_from_branch(branch, prefixes)
        if not key or not pol.project_in_scope(key) or gitcmd.ignored(cfg, key) or common.is_placeholder(key):
            continue
        found[sha] = dict(sha=sha, date=date, branch=branch, subject=redact(subject)[:200], key=key, mine=True)
        trees[sha] = (tree, parent)
    # Two consecutive local changes which exactly cancel each other leave no patch to promote.
    for sha, (_, parent) in trees.items():
        if parent not in trees or found[sha]["key"] != found[parent]["key"]:
            continue
        if not re.search(r"\b(revert|restore|undo|bring back)\b", found[sha]["subject"], re.I):
            continue
        before = trees[parent][1]
        if before and gitro.ok(cfg, repo.path, ["rev-parse", "--verify", before + "^{tree}"]).strip() == trees[sha][0]:
            undo.update([sha, parent])
    return {sha: c for sha, c in found.items() if sha not in undo}


def _repos(cfg, pol, since, alive):
    """Collect the primary and any local-only work in sibling clones, once per Git directory."""
    groups, failures, dirs = {}, [], set()
    paths = cfg.get("watched_repos") or []
    # Prefer the primary checkout. If only a linked worktree is watched, use its own path to read shared refs.
    for p in sorted(paths, key=lambda x: not os.path.isdir(os.path.join(x, ".git"))):
        if not pol.repo_in_scope(p):
            continue
        gd = gitro.git_dir(p)
        if not gd:
            continue
        shared = common.read_text(os.path.join(gd, "commondir")).strip()
        directory = common.norm_path(os.path.realpath(os.path.join(gd, shared)))
        if directory in dirs:
            continue
        dirs.add(directory)
        alive()
        try:
            repo = gittrack.Repo(cfg, p)
            names = release.RepoView(repo.name, cfg, repo=repo)
            if not repo.refs:
                failures.append(gitcmd.repo_key(p))
                continue
            if not names.release_branches():
                continue
            identity = activity.repo_identity(cfg, p)
            origin = (identity or {}).get("id") or activity.location_id(p)
            commits = _source(cfg, pol, repo, since)
            if commits:
                groups.setdefault(origin, []).append((repo, commits))
        except (ValueError, OSError):
            failures.append(gitcmd.repo_key(p))
    return groups, failures


def _search(cfg, health, keys):
    """One guarded Jira read. The only non-assignee exception is an exact key from verified Git work."""
    pol = profile.Policy(cfg)
    ids = jiraevidence.scope(cfg)["ids"]
    if not ids:
        raise mcpjobs.JobError("Confirm a Jira account first", skip=True)
    clauses = ["assignee in (%s)" % ", ".join(json.dumps(i) for i in ids)]
    allowed = {k for k in keys if re.fullmatch(r"[A-Z][A-Z0-9_]{0,19}-\d{1,7}", k) and pol.project_in_scope(k)}
    if allowed:
        clauses.append("key in (%s)" % ", ".join(sorted(allowed)))
    projects = [p for p in pol.p["projects"] if re.fullmatch(r"[A-Z][A-Z0-9_]{0,19}", p)]
    project = "project in (%s) AND " % ", ".join(projects) if projects else ""
    jql = project + "(" + " OR ".join(clauses) + ") AND fixVersion in unreleasedVersions() ORDER BY key ASC"
    fields = release.scope_fields(cfg)
    srv = mcpjobs.server_name(cfg, "jira")
    task = ("Call jira_search with jql=%s, fields=%s, limit=50, start_at=0. Follow nextPageToken with page_token "
            "or use the next start_at if there is another page. At most 4 pages. Never read files. "
            'Return {"done":true}.' % (json.dumps(jql), json.dumps(fields)))
    res = mcpjobs.run("jira-personal-releases", {srv: ["jira_search"]}, [mcpjobs.mcp_tool(srv, "jira_search")],
                      mcpjobs._writes(srv, cfg), task, mcpjobs.DONE_SCHEMA, cfg, health, max_turns=6, timeout=210)
    issues, offset, token = {}, 0, None
    for inp, value in mcpjobs.tool_results(res, "jira_search"):
        if not isinstance(inp, dict) or inp.get("jql") != jql or inp.get("fields") != fields or inp.get("limit") != 50:
            continue
        if (token and inp.get("page_token") != token) or (not token and inp.get("start_at", 0) != offset):
            break
        rows, total, start, nxt, last, err = release._page_shape(mcpjobs.unwrap(value))
        if err or (not token and start is not None and start != offset) or (not rows and total and offset < total):
            break
        for item in rows:
            k = item.get("key", "") if isinstance(item, dict) else ""
            if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,19}-\d{1,7}", k) or not pol.project_in_scope(k) or gitcmd.ignored(cfg, k):
                continue
            f = release.issue_facts(item, cfg, k, fields)
            if not f["versions"] or not f["status"]:
                raise mcpjobs.JobError("Jira omitted release details. Keeping previous results.", skip=True)
            if (f["assignee_me"] is True or k in allowed) and not release._excluded({}, cfg, f["status"]):
                f["summary"] = redact(f["summary"])
                issues[k] = f
        offset += len(rows)
        if (total is None or offset >= total) and (last is True or (
                not nxt and last is not False and (total is not None or len(rows) < 50))):
            return issues
        token = nxt
    raise mcpjobs.JobError("Incomplete personal release search. Keeping previous results.", skip=True)


def _target(names, date):
    """Exact dated release head only. A QA sync, another year or two matching branches cannot select a target."""
    day = dt.date.fromisoformat(date)
    hits = []
    for name in names:
        leaf = name.rsplit("/", 1)[-1].lower()
        if not (leaf.endswith("release") or re.fullmatch(r"20\d\d[._-]\d\d[._-]\d\d", leaf)):
            continue
        stamp = release.name_date(leaf)
        if stamp and (stamp.get("year", day.year), stamp["month"], stamp["day"]) == (day.year, day.month, day.day):
            hits.append(name)
    return hits[0] if len(hits) == 1 else None


def _ticket(key):
    return common.read_json(common.hp("data", "tickets", key + ".json"), {}) or {}


def _basis(issue, tk):
    versions = [(v.get("id"), v.get("name"), v.get("release_date")) for v in release.enrich(issue.get("versions"))]
    ov = tk.get("release_override") or {}
    pins = {k: ov[k] for k in ("branches", "pick", "uat_targets", "uat", "local_date") if k in ov}
    return hashlib.sha256(json.dumps([versions, pins], sort_keys=True).encode()).hexdigest()[:16]


def _targets(repo, cfg, key, issue, names):
    tk = _ticket(key)
    ov = tk.get("release_override") or {}
    view = release.RepoView(repo.name, cfg, meta={"_heads": list(names)})
    versions = release.enrich(issue.get("versions"))
    for v in versions:
        v["key"] = release.rel_key(v)
    version, _ = release.select(versions, ov)
    date = (version or {}).get("release_date") or issue.get("planned_date")
    if version and date:
        version["planned_date"] = date
    if (ov.get("branch_versions") or {}).get(repo.name) not in (None, (version or {}).get("key")):
        ov = dict(ov, branches={})
    br = release.resolve_branch(version, view, cfg, ov)
    ship = release.pinned(br)
    if not ship and date and version and br["state"] in ("suggested", "unresolved"):
        ship = _target(view.release_branches(), date)
    uat = (ov.get("uat_targets") or {}).get(repo.name) or (release._uat_conf(cfg, repo.name, None) or {}).get("branch")
    bases = repo.conf["bases"]
    req = release.uat_requirement(dict(issue, source="scope"), ov, cfg)
    return {"release": ship, "uat": None if req["state"] == "not_required" else uat or bases.get("uat") or "",
            "qa": bases.get("qa")}


def _check(repo, key, commits, targets, fresh, local):
    """Reuse the delivery engine's patch, PR, squash and revert evidence on the developer's changes only."""
    branches = [{"branch": c["branch"], "own": [c]} for c in commits]
    rows = delivery.rows_for(repo, key, branches, repo.cfg)
    prs = [p for p in repo.data.prs.values() if p.get("source") in {c["branch"] for c in commits} or
           key in common.find_tickets(p.get("title") or "", repo.cfg.get("ticket_prefixes") or [])]
    ck = delivery.Checker(repo, key, rows, prs, branches, repo.cfg)
    ck.all_refs = [repo.remote + "/" + b for b in targets.values() if isinstance(b, str) and b in fresh]
    results = []
    for row in rows:
        states = {}
        for role, b in targets.items():
            states[role] = "unknown"
            if role == "uat" and b is None:
                states[role] = "n/a"
            if not isinstance(b, str) or b not in fresh:
                continue
            ref = repo.remote + "/" + b
            if ref not in repo.refs or repo.sha(ref) != fresh[b]:
                continue
            cell = ck.cell(row, {"role": role, "name": b, "refs": [ref]})
            if repo.containment_errors or ck.history(ref).state == delivery.dh.UNAVAILABLE:
                continue
            states[role] = cell["s"]
        results.append({"sha": row["shas"][0][:9], "ids": row["shas"], "subject": row["subject"], "states": states,
                        "local": all(sha in local for sha in row["shas"]),
                        "patch": row["id"], "date": row["date"][:10]})
    return results


def _inspect(cfg, groups, issues, alive, failures):
    """Fetch relevant branch tips once per remote, then track patches even on local-only branches."""
    evidence = {}
    for origin, clones in groups.items():
        seen = set()
        for repo, candidates in clones:
            name = gitcmd.repo_key(repo.path)
            wanted = {}
            for sha, c in candidates.items():
                if c["key"] in issues and sha not in seen:
                    wanted.setdefault(c["key"], []).append(c)
            if not wanted:
                continue
            alive()
            remote = repo.remote
            heads = {}
            if repo.conf["fetch"] and commands.allow_fetch(cfg) and gitcmd.settings(cfg)["fetch"].get("enabled", True):
                rc, out, _ = gitro.run(cfg, repo.path, ["ls-remote", "--heads", remote], timeout=40)
                if not rc:
                    heads = {s[1][11:]: s[0] for s in (line.split("\t") for line in out.splitlines())
                             if len(s) == 2 and s[1].startswith("refs/heads/")}
            targets = {k: _targets(repo, cfg, k, issues[k], heads) for k in wanted}
            fetch = {b for t in targets.values() for b in t.values() if isinstance(b, str) and b in heads}
            fetch.update(b for b in heads if common.ticket_from_branch(b, cfg.get("ticket_prefixes")) in wanted)
            changed = [b for b in fetch if (repo.refs.get(remote + "/" + b) or {}).get("sha") != heads[b]]
            if changed:
                gitro.fetch(cfg, repo.path, remote, changed, timeout=60)
                repo.load_refs()
            if not heads or any((repo.refs.get(remote + "/" + b) or {}).get("sha") != heads[b] for b in fetch):
                failures.append(name)
            # Include work which arrived on the fetched branches during this pass.
            if changed:
                since = (common.now().date() - dt.timedelta(days=WINDOW)).isoformat() + "T00:00:00"
                for sha, c in _source(cfg, profile.Policy(cfg), repo, since).items():
                    if sha not in candidates and sha not in seen and c["key"] in wanted:
                        wanted[c["key"]].append(c)
            dates = [common.parse_ts(c["date"]) for cc in wanted.values() for c in cc]
            repo._hist["since"] = (min(dates) - dt.timedelta(days=3)).isoformat()
            local = set(gitro.ok(cfg, repo.path, ["rev-list", "--branches", "--since=" + repo.history_since(),
                                                   "--not", "--remotes=" + remote]).splitlines())
            for k, commits in wanted.items():
                alive()
                try:
                    changes = _check(repo, k, commits, targets[k], heads, local)
                except (OSError, ValueError, KeyError, TypeError):
                    failures.append(name)
                    continue
                seen.update(c["sha"] for c in commits)
                for c in changes:
                    dst = evidence.setdefault(k, {})
                    identity = (origin, c.pop("patch"))
                    repository = hashlib.sha256(origin.encode()).hexdigest()[:24]
                    item = dst.setdefault(identity, dict(c, repo=name, origin=repository, targets=targets[k]))
                    item["ids"] = sorted(set(item["ids"]) | set(c["ids"]))
    return {k: list(v.values()) for k, v in evidence.items()}


def sync(agent, manual=False):
    """Run under the existing single writer before lengthy enrichment can exhaust the tick."""
    from .kbjobs import enrichment_reserve
    cfg, now = agent.cfg, common.now()
    if not release.enabled(cfg):
        return
    old = read(cfg)
    if not manual and _age(old.get("checked"), now) < INTERVAL:
        return
    pol = profile.Policy(cfg)
    if not pol.emails or not pol.jira_ids():
        return
    groups, failures = _repos(cfg, pol, (now.date() - dt.timedelta(days=WINDOW)).isoformat() + "T00:00:00", agent.owned)
    keys = {c["key"] for clones in groups.values() for _, cc in clones for c in cc.values()}
    data = dict(old, profile=binding(cfg))
    day = common.workday(now, cfg)
    due = _age(old.get("jira_at"), now) >= 3600 * float(release.settings(cfg)["jira"]["scope_refresh_hours"])
    new = {k for k in keys if not (old.get("searched") or {}).get(k)}
    if manual or due or new:
        def update():
            # Include new work first and cycle through older keys on subsequent checks.
            ordered = sorted(keys, key=lambda k: (k not in new, (old.get("searched") or {}).get(k) or "", k))
            batch = ordered[:60]
            try:
                issues = _search(cfg, agent.health, batch)
            except mcpjobs.JobError as exc:
                agent.jobs._skipped("jira", exc)
                data["warning"] = "Jira search incomplete. Showing the last verified results."
                return 0
            at = common.now_iso()
            searched = {k: at if k in batch else (old.get("searched") or {}).get(k) for k in keys}
            kept = {k: v for k, v in (old.get("issues") or {}).items() if k in keys and k not in batch and not v["assignee_me"]}
            for item in issues.values():
                item["seen_at"] = at
            data.update(jira_at=at, issues={**kept, **issues}, searched=searched, warning="")
            return 1

        if mcpjobs.enabled(cfg, "jira") and not common.env("NO_MCP_JOBS"):
            if manual:
                with mcpjobs.asked_for():
                    update()
            elif mcpjobs.budget_left(agent.health, cfg, day) > enrichment_reserve(cfg, day):
                agent.jobs._job("jira", update)
        if data.get("jira_at") == old.get("jira_at") and not data.get("warning"):
            data["warning"] = "Jira refresh deferred. Using cached assignments."
    current = data.get("issues") or {}
    if not manual and mcpjobs.enabled(cfg, "jira") and not common.env("NO_MCP_JOBS"):
        max_age = float(release.settings(cfg)["jira"].get("versions_refresh_hours") or 24) * 3600
        for project in sorted({key.split("-")[0] for key in current}):
            cat = release.catalog(project)
            if _age(cat.get("fetched_at"), now) < max_age:
                continue
            if mcpjobs.budget_left(agent.health, cfg, day) > enrichment_reserve(cfg, day):
                try:
                    agent.jobs._job("jira", mcpjobs.jira_versions, project, cfg, agent.health)
                except mcpjobs.JobError as exc:
                    agent.jobs._skipped("jira", exc)
                    data["warning"] = "Jira version dates could not be refreshed."
            break
    data["basis"] = {k: _basis(v, _ticket(k)) for k, v in current.items()}
    data["commits"] = _inspect(cfg, groups, current, agent.owned, failures)
    # A temporary Git failure cannot erase a contributor or declare stale changes delivered.
    for k, changes in (old.get("commits") or {}).items():
        if k not in current:
            continue
        for c in changes:
            if c["repo"] in failures and not any(x["repo"] == c["repo"] for x in data["commits"].get(k, [])):
                prior = [dict(x, states={r: "unknown" for r in x["states"]}) for x in changes if x["repo"] == c["repo"]]
                data["commits"].setdefault(k, []).extend(prior)
    data.update(checked=common.now_iso(), failures=sorted(set(failures)))
    agent.owned()
    if binding(common.load_config()) != data["profile"]:
        return
    common.write_json(path(), data)
    return data


def visible(saved, cfg, now):
    """Project only verified work. A stale check cannot certify either a gap or completion."""
    if not saved:
        return {}
    pol = profile.Policy(cfg)
    max_age = release.settings(cfg)["stale_hours"] * 3600
    out = {}
    reviewed = _reviewed(cfg)
    for key, issue in (saved.get("issues") or {}).items():
        if not pol.project_in_scope(key) or gitcmd.ignored(cfg, key):
            continue
        tk = _ticket(key)
        at = issue.get("seen_at") or saved.get("jira_at")
        ownership = pol.ticket_ownership(key, tk)
        if (ownership["checked_at"] or "") > (at or ""):
            issue = dict(issue, assignee_me=ownership["state"] == "assigned")
        stale = _age(at, now) > max_age or _age(saved.get("checked"), now) > max_age
        changed = (saved.get("basis") or {}).get(key) != _basis(issue, tk)
        commits = []
        for c in (saved.get("commits") or {}).get(key, []):
            states = dict(c["states"])
            if stale or changed:
                states = {k: "unknown" if v != "n/a" else v for k, v in states.items()}
            commits.append(dict(c, states=states, missing=[r for r in ROLES if states.get(r) in GAPS]))
        if not commits and issue.get("assignee_me") is not True:
            continue
        versions = release.enrich(issue.get("versions"))
        for v in versions:
            v["key"] = release.rel_key(v)
        out[key] = dict(issue, versions=versions, commits=commits, stale=stale, seen_at=at)
    delivered = _delivered({k: item["commits"] for k, item in out.items()})
    for key, issue in list(out.items()):
        active = []
        for c in issue["commits"]:
            origin = c.pop("origin", None)
            ids = c.pop("ids", [])
            decisions = [reviewed.get(sha) for sha in ids]
            # Grouped patches may include a delivered copy. A review cannot hide a new independent patch.
            if origin and c["states"].get("release") not in delivery.GOOD and any(
                    isinstance(d, dict) and d.get("origin") == origin and isinstance(d.get("by"), list)
                    and d["by"] and all(isinstance(s, str) and (origin, s) in delivered for s in d["by"])
                    for d in decisions):
                continue
            active.append(c)
        issue["commits"] = active
        if not active and issue.get("assignee_me") is not True:
            del out[key]
    return out


def attach(row, evidence):
    commits = (evidence or {}).get("commits", [])
    # The public board receives aggregate delivery counts and only the changes requiring action.
    row["personal"] = [c for c in commits if c["missing"]]
    row["commit_count"] = len(commits)
    row["unverified"] = sum(any(c["states"].get(r) in ("check", "unknown") for r in ROLES) for c in commits)
    row["commit_stages"] = {role: {"in": sum(c["states"].get(role) in delivery.GOOD for c in commits),
                                   "missing": sum(c["states"].get(role) in GAPS for c in commits)}
                            for role in ("release", "qa", "uat")}
    row["reminders"] = [r for r in row["reminders"] if r.get("kind") != "commits"]
    row["contributor"] = bool(evidence and evidence.get("assignee_me") is not True)
    if row["contributor"]:
        row["missing"] = []
        row.pop("token", None)
    if row["unverified"]:
        row["ready"] = False
        row["missing"] = ["Verify delivery of your commits"] + row["missing"]
    row["gaps"] = len(row["personal"])
    if row["gaps"]:
        row["ready"] = False
        row["missing"] = ["Review the missing commits"] + row["missing"]
    if evidence and evidence.get("stale"):
        row["scope_stale"] = True
        row["ready"] = False


def alerts(cfg, now):
    result = {}
    for key, item in visible(read(cfg), cfg, now).items():
        gaps = [c for c in item["commits"] if c["missing"]]
        if gaps:
            result[key] = len(gaps)
    return result
