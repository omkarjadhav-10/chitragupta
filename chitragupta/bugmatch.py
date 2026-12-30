"""Match one transient diagnostic against individual, current symptoms on a ticket.

The index only narrows the field. Score one symptom at a time so that unrelated
words from different errors on the same ticket can't add up to a match.
"""
import hashlib
import re
from dataclasses import dataclass

from .redact import redact

# Ignore run-specific values, runner boilerplate and line numbers. Keep identifiers
# such as order_id, exception classes, compiler diagnostics and named system errors.
_ANSI = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
_VOLATILE = re.compile(r"(?i)\b(?:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|0x[0-9a-f]+|[0-9a-f]{12,})\b")
_CODE = re.compile(r"(?i)\b(?:[a-z]\w{1,60}(?:error|exception)|econn\w{1,30}|etimedout|eaddrinuse|"
                   r"enotfound|enoent|eacces|epipe|ehostunreach|err_[a-z_]{1,60}|(?:ts|cs|ora-?)\d{4,5}|"
                   r"sqlstate[ :=\[]*[a-z0-9]{5})\b")
_DIAGNOSTIC = re.compile(r"(?im)^\s*(?:\[?(?:error|fatal|panic|failed|failure)\b|caused by:|traceback \()")
_HTTP = re.compile(r"(?i)\bhttp(?:/[\d.]+)?\s+([45]\d\d)\b")
_BOILERPLATE = re.compile(r"\b(?:no module named|cannot read propert(?:y|ies) of (?:undefined|null)\s*\(?reading|"
                          r"(?:nonetype['\"]? )?object has no attribute|most recent call last)\b")
_WORD = re.compile(r"\b[^\W\d_]\w{2,63}\b")
_SKIP = set("""the an and with for this that from into are was has not when while after before
    cannot could would does did have had but can failed failure failing failures error errors exception
    traceback caused most recent call last file line code exit process command returned status fatal
    panic uncaught unexpected occurred test tests pytest run running http https api java lang python
    undefined null value none true false password secret token bearer authorization jwt named""".split())
_GENERIC = {"typeerror", "valueerror", "assertionerror", "keyerror", "runtimeerror", "syntaxerror",
            "attributeerror", "indexerror", "referenceerror", "systemexception", "illegalargumentexception"}


@dataclass(frozen=True)
class Signature:
    codes: tuple
    words: tuple

    def terms(self):
        return self.codes + self.words


def _unique(values, limit):
    return tuple(dict.fromkeys(values))[:limit]


def signature(text):
    text = _VOLATILE.sub(" ", _ANSI.sub("", text)).lower()
    text = _BOILERPLATE.sub(" ", text)
    codes = _unique([re.sub(r"[^a-z0-9_]", "", m[0]) for m in _CODE.finditer(text)]
                    + ["http" + n for n in _HTTP.findall(text)], 3)
    words = _unique((w for w in _WORD.findall(text) if w not in _SKIP and w not in codes
                     and not w.startswith(("sqlstate", "xxx")) and not re.search(r"\d{3}", w)), 12)
    return Signature(codes, words)


def diagnostic(text, *, explicit=False):
    """Prefer the nested cause/exception over stack frames or a test runner's footer.
    Free-form prompts need an actual diagnostic. Only known failures get a fallback."""
    if not isinstance(text, str) or not text:
        return None
    sample = text if len(text) <= 8192 else text[:2048] + "\n" + text[-6144:]
    sample = _ANSI.sub("", sample)
    lines = sample.splitlines()
    marked = [line for line in lines if _CODE.search(line) or _HTTP.search(line)]
    if not marked:
        marked = [line for line in lines if _DIAGNOSTIC.search(line)]
    if not marked and not explicit:
        return None
    selected = "\n".join(reversed(marked[-3:])) if marked else sample
    sig = signature(redact(selected[:2048]))
    if len(sig.terms()) < 2 and explicit and marked:
        sig = signature(redact(selected[:512] + "\n" + sample[-1024:]))
    return sig if sig.codes or len(sig.words) >= 2 else None


def _text(item):
    title, detail = (str(item.get(k) or "").strip() for k in ("title", "detail"))
    return " — ".join(dict.fromkeys(s for s in (title, detail) if s))[:1500]


def _items(tk):
    from . import brief
    return [i for i in brief.current_items(tk) if i.get("relevance") != "noise" and not i.get("superseded_by")]


def symptoms(tk, items):
    """An error may have been recorded as a finding or in the ticket's problem."""
    has_bug = any(i.get("kind") in ("root_cause", "error", "fix") for i in items)
    for item in items:
        if item.get("kind") == "error":
            text = _text(item)
            yield text, signature(text), item
    problem = " ".join(str(tk.get(k) or "")[:700] for k in ("title", "problem")).strip()
    if problem:
        sig = signature(problem)
        if has_bug or sig.codes or _DIAGNOSTIC.search(problem):
            yield problem, sig, {}
    for item in items:
        if item.get("kind") in ("finding", "root_cause", "repro_test"):
            text = _text(item)
            sig = signature(text)
            if item["kind"] == "root_cause" or sig.codes or _DIAGNOSTIC.search(text):
                yield text, sig, item


def index_terms(tk):
    """The small set of search keys added on a ticket change, never from a live tool result."""
    terms = {}
    for _, sig, _ in symptoms(tk, _items(tk)):
        terms.update(dict.fromkeys(sig.terms()))
        if len(terms) >= 48:
            break
    return tuple(terms)[:48]


def similarity(query, symptom):
    shared = set(query.words).intersection(symptom.words)
    codes = set(query.codes).intersection(symptom.codes)
    if query.codes and symptom.codes and not codes:
        return 0, ""
    if codes:
        # A generic class or an HTTP status by itself is far too common.
        if not shared and (query.words or not any(c not in _GENERIC and not c.startswith("http") for c in codes)):
            return 0, ""
        reason = "Same exception" if any(c.endswith(("error", "exception")) for c in codes) else "Same error code"
        if shared:
            reason += " · %d shared term%s" % (len(shared), "" if len(shared) == 1 else "s")
        return 10 + 2 * len(shared), reason
    if len(shared) < 2 or len(shared) * 2 < min(len(query.words), len(symptom.words)):
        return 0, ""
    return 2 * len(shared), "%d matching message terms" % len(shared)


def display_text(value):
    # Redact before shortening. In particular, don't cut a credential mid-token.
    clean = redact(str(value or ""), mode="public")
    clean = re.sub(r"(?i)\b(?:https?|file)://\S+", "[link]", clean)
    clean = re.sub(r"[\x00-\x1f\x7f<>\u202a-\u202e\u2066-\u2069]", " ", clean)
    clean = " ".join(clean.split())
    return clean[:177] + "…" if len(clean) > 180 else clean


def _rerun(tk, fix):
    """A previously failing command passed after the edit in the same session.
    An unrelated green test, or an older pass followed by a failure, proves nothing."""
    from . import brief, store
    session, day, clock = (fix.get(k) for k in ("session", "date", "time"))
    clock = store.hhmm_of(clock)
    if not session or not day or not clock or fix.get("applied_at") != day:
        return False
    runs = {}
    for test in (tk.get("tests") or {}).values():
        if (isinstance(test, dict) and test.get("session") == session and test.get("day") == day
                and test.get("command") and brief.is_current(test) and test.get("relevance") != "noise"):
            at = test.get("at") or ""
            if at.startswith(day + "T") and store.hhmm_of(at):
                runs.setdefault(test["command"], []).append((at, test.get("status") or ""))
    for history in runs.values():
        last = max(at for at, _ in history)
        if {state for at, state in history if at == last} == {"passed"} and last[11:16] > clock and any(
                state == "failed" and at[11:16] <= clock for at, state in history):
            return True
    return False


def _ref(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def recall(tk, key, ref, cfg):
    """Rebuild the dashboard row from live evidence. A changed symptom expires the match."""
    items = _items(tk)
    for text, _, source in symptoms(tk, items):
        if _ref(text) == ref:
            return _evidence(tk, key, items, text, source, cfg)
    return None


def match(tk, key, query, cfg, repo):
    """One historical bug, with the ticket's own evidence. Never promote a proposed fix."""
    items = _items(tk)
    best = None
    for text, sig, item in symptoms(tk, items):
        score, why = similarity(query, sig)
        if score and (not best or score > best[0]):
            best = score, why, text, item
    if not best:
        return None
    score, why, text, source = best
    row = _evidence(tk, key, items, text, source, cfg)
    same_repo = bool(repo and repo in (tk.get("repos") or []))
    score += 2 * same_repo + bool(row["cause"]) + bool(row["fix"]) + 2 * row["qa"] + row["rerun"]
    return score, dict(row, reason=why), _ref(text)


def _evidence(tk, key, items, text, source, cfg):
    from . import brief, store
    session = source.get("session")

    def pick(kind):
        choices = [i for i in items if i.get("kind") == kind and (kind != "fix" or i.get("state") == "applied")]
        if session and any(i.get("kind") == "error" and i.get("session") not in (None, session) for i in items):
            choices = [i for i in choices if i.get("session") == session]
        return max(choices, key=lambda i: (bool(session and i.get("session") == session),
                                          brief.CONF_RANK.get(i.get("confidence"), 0)), default={})

    cause, fix = pick("root_cause"), pick("fix")
    override = brief.overrides(tk).get("root_cause") if any(i.get("kind") == "note" for i in items) else None
    confidence = cause.get("confidence")
    cause_text = _text(cause)
    if override and override[0] in items:
        cause_text, confidence = override[1], "confirmed"
    if confidence not in brief.CONF_RANK:
        confidence = "hypothesis"
    qa = bool(fix and brief.qa_verified(store.jira_status(tk), cfg))
    rerun = bool(fix and not qa and _rerun(tk, fix))
    date = str(tk.get("last") or source.get("date") or "")[:10]
    return {"key": key, "symptom": display_text(text), "cause": display_text(cause_text),
            "confidence": confidence, "fix": display_text(_text(fix)), "qa": qa, "rerun": rerun,
            "date": date if re.fullmatch(r"\d{4}-\d\d-\d\d", date) else ""}
