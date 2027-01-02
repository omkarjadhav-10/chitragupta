"""Bounded, stat-validated JSON reads shared by dashboard projections."""
import os
import threading

from .. import common

_cache = {}
_cache_lock = threading.Lock()


# --------------------------------------------------------------------------- cached reads

def _stat_key(path):
    try:
        st = os.stat(path)
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def read_json_cached(path, default=None):
    """JSON file contents, re-parsed only when mtime/size change. Callers must not mutate the result."""
    key = _stat_key(path)
    if key is None:
        return {} if default is None else default
    with _cache_lock:
        hit = _cache.get(path)
        if hit and hit[0] == key:
            return hit[1]
    data = common.read_json(path, {} if default is None else default)
    with _cache_lock:
        if len(_cache) > 4000:
            _cache.clear()
        _cache[path] = (key, data)
    return data
