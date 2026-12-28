"""Git answers that never change, kept between background runs.

A commit id fixes its whole history, so "is commit A in commit B?" has one answer for good, in every clone. So has the
patch-id of a commit or of its reverse. The delivery check asks both a lot, and starting git is most of their cost, so
the answers are kept in .worklog/cache/git-facts.json. The file is derived: deleting it only makes the next run ask git
again. Nothing about a branch name goes in here (a branch moves), and nothing a shallow clone says (its history is cut).
"""
import re

from . import common

KEEP_DAYS = 30      # an answer nobody used for this long is dropped
MAX_TIPS = 20000    # the commits asked about; the least recently used go first
FULL = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def full_id(x):
    return bool(FULL.fullmatch(x or ""))


def _path():
    return common.wl("cache", "git-facts.json")


class Facts:
    """{"tips": {B: {"at": day last used, "in": [A in B], "out": [A not in B]}},
    "undo": {commit: {"at": day, "f": patch-id, "r": patch-id of its reverse}}}, loaded on first use."""

    def __init__(self, day=None):
        self.day = day or common.now().date().isoformat()
        self.dirty = False
        self._tips = self._undo = None

    def _load(self):
        if self._tips is None:
            got = common.read_json(_path())
            got = got if isinstance(got, dict) else {}
            self._tips, self._undo = {}, {}
            for tip, x in (got.get("tips") if isinstance(got.get("tips"), dict) else {}).items():
                if isinstance(x, dict) and full_id(tip):
                    known = {a: False for a in _strs(x.get("out"))}
                    known.update({a: True for a in _strs(x.get("in"))})
                    self._tips[tip] = [str(x.get("at") or ""), known]
            for sha, x in (got.get("undo") if isinstance(got.get("undo"), dict) else {}).items():
                if isinstance(x, dict) and full_id(sha):
                    self._undo[sha] = {k: v for k, v in x.items() if isinstance(v, str)}

    def contains(self, tip, sha):
        """Is `sha` in `tip` (itself included)? True, False or None (not known yet)."""
        self._load()
        x = self._tips.get(tip)
        got = x[1].get(sha) if x else None
        if got is not None and x[0] != self.day:
            x[0], self.dirty = self.day, True
        return got

    def put_contains(self, tip, sha, yes):
        if full_id(tip) and full_id(sha):
            self._load()
            x = self._tips.setdefault(tip, [self.day, {}])
            x[0], x[1][sha], self.dirty = self.day, bool(yes), True

    def undo(self, sha, reverse):
        """The patch-id of a commit, or of its reverse ("" = it has no patch), or None (not known yet)."""
        self._load()
        x = self._undo.get(sha)
        got = x.get("r" if reverse else "f") if x else None
        if got is not None and x.get("at") != self.day:
            x["at"], self.dirty = self.day, True
        return got

    def put_undo(self, sha, reverse, pid):
        if full_id(sha) and isinstance(pid, str):
            self._load()
            self._undo.setdefault(sha, {}).update({"at": self.day, "r" if reverse else "f": pid})
            self.dirty = True

    def save(self):
        """Write what is new. A cache that can't be written is logged and costs the next run some time, no more."""
        if not self.dirty:
            return
        old = (common.parse_ts(self.day + "T00:00:00") - _days(KEEP_DAYS)).date().isoformat()
        tips = {t: x for t, x in self._tips.items() if x[0] >= old}
        if len(tips) > MAX_TIPS:
            tips = dict(sorted(tips.items(), key=lambda kv: kv[1][0], reverse=True)[:MAX_TIPS])
        self._tips = tips
        self._undo = {s: x for s, x in self._undo.items() if (x.get("at") or "") >= old}
        try:
            common.write_json(_path(), {"v": 1, "undo": self._undo, "tips": {
                t: {"at": at, "in": sorted(a for a, yes in known.items() if yes),
                    "out": sorted(a for a, yes in known.items() if not yes)} for t, (at, known) in tips.items()}})
            self.dirty = False
        except OSError as e:
            common.log("agent", "git-facts.json not saved: %s" % e)


def _strs(xs):
    return [x for x in xs if isinstance(x, str)] if isinstance(xs, list) else []


def _days(n):
    import datetime as _dt
    return _dt.timedelta(days=n)
