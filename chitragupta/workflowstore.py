"""Immutable, hash-validated workflow checkpoints under the existing data home.

Payload first, head last: the atomic head is the only publication point. Orphan or
incomplete payloads are never read; recovery quarantines them. No transcript or
second activity stream is collected here, and nothing here sends or dispatches.

The writer also keeps `.summaries/`: the few facts of each published checkpoint that a task list needs. It is derived
and disposable. A reader uses an entry only when it names the published head and its checkpoint file is the
one it was made from; otherwise it reads the checkpoint. Reading never writes or repairs a summary.
"""
import copy
import json
import os
import re

from . import common, workflowmodel as model
from .safety import paths, workflowio

_ID = re.compile(r"^w_[a-f0-9]{64}$")
_HASH = re.compile(r"^[a-f0-9]{64}$")
SUMMARY = 1  # raise it whenever slim() changes: older summaries are then ignored and the checkpoints read


class Conflict(Exception):
    def __init__(self, current, unsaved):
        super().__init__("workflow changed; review current state and keep your unsaved draft")
        self.current, self.unsaved = current, copy.deepcopy(unsaved)


class NotSaved(OSError):
    """Storage failed (disk full, permissions): the prior checkpoint stays current, nothing was sent."""


def root(wid):
    if not isinstance(wid, str) or not _ID.fullmatch(wid):
        raise ValueError("invalid workflow ID")
    return common.hp("data", "workflows", wid)


def identity(binding):
    return "w_" + model.digest(binding)


def _checkpoint(folder, digest):
    """A complete checkpoint, or None: its content must hash to its own name."""
    if not _HASH.fullmatch(str(digest or "")):
        return None
    record = common.read_json(os.path.join(folder, "checkpoints", digest + ".json"), None)
    if not isinstance(record, dict) or not record:
        return None
    try:
        return record if model.digest(record) == digest else None
    except (TypeError, ValueError):
        return None


def last_complete(wid):
    """(digest, revision) of the newest checkpoint whose parent chain is complete, or (None, 0)."""
    folder = root(wid)
    try:
        names = os.listdir(os.path.join(folder, "checkpoints"))
    except FileNotFoundError:
        return None, 0
    found = {}
    for name in names:
        if name.endswith(".json") and _checkpoint(folder, name[:-5]) is not None:
            found[name[:-5]] = common.read_json(os.path.join(folder, "checkpoints", name), {})
    best = (None, 0)
    for digest, record in found.items():
        node, seen = record, set()
        while node.get("parent") and node["parent"] in found and node["parent"] not in seen:
            seen.add(node["parent"])
            node = found[node["parent"]]
        if node.get("revision") == 1 and not node.get("parent") and record.get("revision", 0) > best[1]:
            best = (digest, record["revision"])
    return best


def _head(wid):
    folder = root(wid)
    head_path = os.path.join(folder, "head.json")
    if not os.path.exists(head_path):
        return None, None
    head = common.read_json(head_path, None)
    record = _checkpoint(folder, (head or {}).get("digest")) if isinstance(head, dict) else None
    if record is None:
        digest, revision = last_complete(wid)
        hint = (" Last complete checkpoint: %s (revision %d)." % (digest, revision)) if digest else ""
        raise ValueError("invalid or incomplete workflow head; recovery required." + hint)
    if record.get("schema_version", 0) > model.SCHEMA:
        raise ValueError("workflow saved by a newer version; read-only until upgrade")
    if record.get("id") != wid or record.get("revision") != head.get("revision"):
        raise ValueError("workflow checkpoint identity mismatch; recovery required")
    return head, record


def load(wid):
    """The published checkpoint, normalized for older records. Never a mixed or orphan version."""
    head, record = _head(wid)
    return model.normalize(record) if record else None


# ---------------------------------------------------------------- derived summary of a published head

def slim(rec):
    """What the planner and summaries need of a normalized record: never plan text, criterion wording, evaluations
    or evidence."""
    base = rec["baselines"][rec["baseline"]]
    return {"id": rec["id"], "binding": dict(rec["binding"]), "stage": rec["stage"], "revision": rec["revision"],
            "archived": rec.get("archived"), "baseline": rec["baseline"],
            "baselines": {rec["baseline"]: {"id": base["id"], "completeness": base["completeness"],
                                            "criteria": [{"excluded": bool(c["excluded"])} for c in base["criteria"]]}},
            "overlays": dict(rec.get("overlays") or {}),
            "jobs": {k: {"status": j.get("status")} if isinstance(j, dict) else j
                     for k, j in (rec.get("jobs") or {}).items()},
            "updated_at": rec.get("updated_at"), "selected_plan": rec.get("selected_plan"),
            "approved_plan": rec.get("approved_plan"), "next_action": rec.get("next_action"),
            "owner": rec.get("owner"), "resume_stage": rec.get("resume_stage"), "plans": len(rec.get("plans") or {})}


def _stat(path):
    try:
        st = os.stat(path)
        return [st.st_mtime_ns, st.st_size]
    except OSError:
        return None


def _shard(wid):
    """The summary file of a workflow: sixteen in all, so a first read opens sixteen files instead of one or two per
    task and a save rewrites a sixteenth of them."""
    return common.hp("data", "workflows", ".summaries", wid[2] + ".json")


def _read_shard(path):
    """{workflow: entry}; {} for a missing, damaged, older or newer file: its entries must hash to `check`."""
    try:
        with open(path, "rb", buffering=0) as f:
            body = json.loads(f.read())
        ok = body["v"] == SUMMARY and body["check"] == model.digest(body["entries"])
        return body["entries"] if ok else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _valid(entry, folder):
    """Whether an entry describes the checkpoint and revision published now, and that checkpoint file is still the one
    it was made from (same time and size: its content was hashed when it was written)."""
    if not entry:
        return False
    try:
        with open(os.path.join(folder, "head.json"), "rb", buffering=0) as f:
            head = json.loads(f.read())
        return entry["digest"] == head["digest"] and entry["slim"]["revision"] == head["revision"] \
            and entry["schema_version"] <= model.SCHEMA and entry["slim"]["id"] == os.path.basename(folder) \
            and bool(_HASH.fullmatch(entry["digest"])) and entry["checkpoint"] is not None \
            and entry["checkpoint"] == _stat(os.path.join(folder, "checkpoints", entry["digest"] + ".json"))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _write_summary(wid, digest, rec):
    """The caller holds the writer lock and has published `digest`. Best effort: without it readers are slower,
    never wrong, so no failure here may fail or undo a save. -> True when written."""
    try:
        path, folder = _shard(wid), root(wid)
        entries = _read_shard(path)
        entries[wid] = {"digest": digest, "schema_version": rec["schema_version"], "slim": slim(rec),
                        "checkpoint": _stat(os.path.join(folder, "checkpoints", digest + ".json"))}
        workflowio.durable_json(path, {"v": SUMMARY, "check": model.digest(entries), "entries": entries})
        return True
    except Exception:  # noqa: BLE001 - derived data
        return False


def summaries():
    """A reader for one pass over many workflows: `read(wid)` -> slim(load(wid)), from the writer's summary when it is
    valid, else from the checkpoint. Read-only. Raises like load(); None when nothing is published."""
    shards, base = {}, common.hp("data", "workflows")

    def read(wid):
        if wid[2] not in shards:
            shards[wid[2]] = _read_shard(_shard(wid))
        entry = shards[wid[2]].get(wid)
        if _valid(entry, os.path.join(base, wid)):
            return entry["slim"]
        rec = load(wid)
        return slim(rec) if rec else None
    return read


def write_summaries(limit=200):
    """Maintenance: write the missing or stale summaries of at most `limit` published heads, e.g. after an upgrade.
    Never from a read. Checkpoints and heads are not touched; an unreadable workflow is left for recovery. -> written"""
    done = 0
    for wid in ids():
        if done >= limit:
            break
        if _valid(_read_shard(_shard(wid)).get(wid), root(wid)):
            continue
        with workflowio.lock():
            try:
                published, rec = _head(wid)
            except ValueError:
                continue
            if rec is not None:
                done += _write_summary(wid, published["digest"], model.normalize(rec))
    return done


def save(record, expected_revision, authorize, timeout=5.0):
    """authorize runs inside the short lock with current config; never a provider call.

    Lock timeout raises TimeoutError and storage failure NotSaved: both say `Not saved`, keep the draft
    with the caller and leave the prior checkpoint current."""
    wid = record["id"]
    with workflowio.lock(timeout):
        head, current = _head(wid)
        if (current or {}).get("revision", 0) != expected_revision:
            raise Conflict(model.normalize(current) if current else None, record)
        authorize(record)
        out = copy.deepcopy(record)
        out.update(schema_version=model.SCHEMA, revision=expected_revision + 1,
                   updated_at=common.now_iso(), parent=head["digest"] if head else None)
        digest = model.digest(out)
        folder = root(wid)
        try:
            workflowio.durable_json(os.path.join(folder, "checkpoints", digest + ".json"), out)
            workflowio.durable_json(os.path.join(folder, "head.json"), {"digest": digest, "revision": out["revision"]})
        except OSError as exc:
            raise NotSaved("Not saved: %s. Your draft is kept, the previous checkpoint is unchanged and "
                           "nothing was sent." % (exc.strerror or exc.__class__.__name__)) from exc
        out = model.normalize(out)
        _write_summary(wid, digest, out)
        return out


def attach_ticket(record, timeout=5.0):
    """Backed additive reference migration. Store.save shares this short writer lock.

    The immutable head remains authoritative if attachment is interrupted. Recovery
    calls this again; no approved text or ticket evidence is reconstructed.
    Returns True when the reference was added.
    """
    from . import store
    with workflowio.lock(timeout):
        return _attach(record, store.ticket_path(record["binding"]["ticket"]))


def _attach(record, path):
    tk = common.read_json(path, {}) or {}
    refs = tk.get("workflows") or {"schema_version": 1, "ids": []}
    if refs.get("schema_version") != 1:
        raise ValueError("unsupported ticket workflow-reference schema")
    if record["id"] in refs["ids"]:
        return False
    backup = common.hp("data", "workflows", "backups", record["id"] + ".ticket.json")
    if os.path.exists(path) and not os.path.exists(backup):
        paths.copy(path, backup, caller="workflow reference migration")
    tk["workflows"] = {"schema_version": 1, "ids": sorted(set(refs["ids"]) | {record["id"]})}
    common.write_json(path, tk)
    return True


def recover(wid, restore=None):
    """Idempotent repair under the writer lock; never sends or dispatches anything.

    Validates head -> checkpoint digest and parent chain, quarantines orphan, incomplete and temp
    files (never exposed), and re-attaches the ticket reference. An invalid head is not guessed:
    the report names the last complete checkpoint; `restore` republishes exactly that one."""
    from . import store
    folder = root(wid)
    report = {"workflow": wid, "state": "ok", "quarantined": [], "chain": "complete", "ticket_reference": None}
    with workflowio.lock():
        try:
            head, record = _head(wid)
        except ValueError as exc:
            digest, revision = last_complete(wid)
            if not restore or restore != digest:
                report.update(state="recovery_required", reason=str(exc), last_complete=digest,
                              last_revision=revision)
                return report
            bad = os.path.join(folder, "head.json")
            workflowio.move(bad, os.path.join(folder, "quarantine", "head.%s.json" % common.now().strftime("%Y%m%d%H%M%S")))
            workflowio.durable_json(bad, {"digest": digest, "revision": revision})
            head, record = _head(wid)
            _write_summary(wid, digest, model.normalize(record))
            report["restored"] = digest
        keep = set()
        node, digest = record, (head or {}).get("digest")
        while node is not None and digest:
            keep.add(digest)
            digest = node.get("parent")
            node = _checkpoint(folder, digest) if digest else None
            if digest and node is None:
                report["chain"] = "missing parent %s" % digest
        cdir = os.path.join(folder, "checkpoints")
        for name in sorted(os.listdir(cdir)) if os.path.isdir(cdir) else []:
            if name.endswith(".json") and name[:-5] in keep:
                continue
            workflowio.move(os.path.join(cdir, name), os.path.join(folder, "quarantine", name))
            report["quarantined"].append("checkpoints/" + name)
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            if name.endswith(".tmp"):
                workflowio.move(os.path.join(folder, name), os.path.join(folder, "quarantine", name))
                report["quarantined"].append(name)
        if record is not None:
            report.update(head=head["digest"], revision=record["revision"])
            path = store.ticket_path(record["binding"]["ticket"])
            report["ticket_reference"] = "repaired" if _attach(record, path) else "present"
        else:
            report["state"] = "no_published_checkpoint"
    return report


def ids():
    try:
        return sorted(x for x in os.listdir(common.hp("data", "workflows")) if _ID.fullmatch(x))
    except FileNotFoundError:
        return []
