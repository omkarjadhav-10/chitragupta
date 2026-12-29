"""Resolve legacy worklog table and column references without guessing a schema.

These are display identities. Connection authorization and engine-specific identifiers
still belong to dbaccess and dbingest.
"""
from collections import defaultdict
import re


def clean(name):
    return ".".join(p.strip().strip('`"[]') for p in str(name or "").split("."))


def key(name):
    return clean(name).lower()


class Tables:
    def __init__(self, names):
        self.labels = {key(n): clean(n) for n in names if n}
        self.names = set(self.labels)
        self.qualified = defaultdict(set)
        for name in self.names:
            if "." in name:
                self.qualified[name.rsplit(".", 1)[-1]].add(name)

    def table(self, ref):
        """Resolve only bare names. An unknown qualified name never borrows another schema."""
        name = key(ref)
        if not name or any(not part for part in name.split(".")):
            return ""
        matches = self.qualified.get(name)
        if matches:
            return next(iter(matches)) if len(matches) == 1 else ""
        return name

    def end(self, ref):
        """Return (owner, column) for a relation endpoint, including legacy table-only refs."""
        name = key(ref)
        owner, dot, col = name.rpartition(".")
        if not dot or name in self.names:
            return self.table(name), ""
        if not col or not owner:
            return "", ""
        if "." in owner or owner in self.names or owner in self.qualified:
            return self.table(owner), col
        return self.table(name), ""

    def pair(self, row):
        """A reversible comparison key. Two different column pairs remain separate."""
        a, b = self.end(row.get("from")), self.end(row.get("to"))
        return tuple(sorted((a, b))) if a[0] and b[0] else None

    def column(self, ref):
        """Qualify table.column with one known owner, retaining the original identifier spelling."""
        owner, col = self.end(ref)
        if not col or not owner:
            return ""
        raw, _, field = clean(ref).rpartition(".")
        return (self.labels.get(owner, raw) if "." not in raw else raw) + "." + field


def eligible(row):
    return (isinstance(row, dict) and not row.get("archived") and not row.get("review")
            and not row.get("variant_of") and row.get("relevance", "core") in ("core", "supporting")
            and row.get("confidence") != "hypothesis")


def sample_counts(row):
    """Bad counters or a skipped check cannot provide positive evidence."""
    try:
        s, m = int(row.get("sampled") or 0), int(row.get("matched") or 0)
    except (TypeError, ValueError, OverflowError):
        return 0, 0
    return (s, m) if row.get("checked", True) and 0 <= m <= s and s > 0 else (0, 0)


_ID = r"[a-z_][a-z0-9_$]*"
_SOURCE = re.compile(rf"({_ID}(?:\.{_ID}){{0,2}})(?:\s+(?:as\s+)?({_ID}))?")
_EQUAL = re.compile(rf"({_ID})\.({_ID})\s*=\s*({_ID})\.({_ID})")


def sql_joins(row):
    """Recover direct alias.column equalities from one flat, sent SELECT. No SQL or values leave here."""
    from .safety import query
    text = row.get("text")
    if row.get("sent") is not True or not isinstance(text, str) or len(text) > 65536 or "join" not in text.lower():
        return []
    names = []
    tag = "cgquotedid"
    if tag in text.lower():
        return []
    sql, error = query._lex(text, names, tag)
    if error or "#" in sql or "--" in sql or any(not re.fullmatch(_ID, n.lower()) for n in names):
        return []
    sql = re.sub(tag + r"(\d+)", lambda m: names[int(m[1])], sql).strip().lower().removesuffix(";")
    sql = re.sub(r" ?\. ?", ".", " ".join(sql.split()))
    if (";" in sql or not re.match(r"select\b", sql) or len(re.findall(r"\bselect\b", sql)) != 1
            or len(re.findall(r"\bfrom\b", sql)) != 1):
        return []
    body = re.split(r"\bfrom\b", sql)[1]
    body = re.split(r"\b(?:where|group by|order by|having|limit|offset|fetch)\b", body)[0]
    parts = re.split(r"\s+(?:(?:left|right|full|inner)(?:\s+outer)?\s+)?join\s+", body)
    aliases, result = {}, []
    for i, part in enumerate(parts):
        source, *conditions = re.split(r"\s+on\s+", part.strip())
        match = _SOURCE.fullmatch(source)
        if not match or len(conditions) != int(i > 0):
            return []
        table, alias = match.groups()
        alias = alias or table.split(".")[-1]
        if alias in aliases:
            return []
        aliases[alias] = table
        if not i:
            continue
        for condition in re.split(r"\s+and\s+", conditions[0]):
            eq = _EQUAL.fullmatch(condition.strip())
            if not eq:
                return []
            a, x, b, y = eq.groups()
            if a == b or alias not in (a, b) or a not in aliases or b not in aliases:
                return []
            result.append({"from": aliases[a] + "." + x, "to": aliases[b] + "." + y, "kind": "join"})
    return result
