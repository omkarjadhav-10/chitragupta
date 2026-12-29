"""Stable runtime installation and read-only diagnostics.

The public run.py and version-only current remain stable. Within a version, build.json selects a
verified generation. A version without it still runs from its original directory.
"""
import hashlib
import json
import os
import re
import secrets
import sys
from dataclasses import dataclass

from . import __version__, common, runtimebuild
from .safety import paths

KEEP = 2
ACTION = "Run /cg:setup from the intended plugin to repair or select it."
_GENERATION = re.compile(r"g-[0-9a-f]{16}")


def runtime_dir():
    return os.path.join(common.user_dir(), "runtime")


def launcher_path():
    return common.launcher()


def current_version():
    try:
        with open(os.path.join(runtime_dir(), "current"), encoding="utf-8-sig") as f:
            return f.read().strip() or None
    except FileNotFoundError:
        return None


def package_version(pkg_dir=None):
    if not pkg_dir:
        return __version__
    m = re.search(r"""__version__\s*=\s*["']([^"']+)["']""", common.read_text(os.path.join(pkg_dir, "__init__.py")))
    return m.group(1) if m else None


def vkey(v):
    if v and re.fullmatch(r"\d+(\.\d+)*", v):
        return tuple(int(x) for x in v.split("."))
    return None


def newer(a, b):
    ka, kb = vkey(a), vkey(b)
    return ka is not None and (kb is None or ka > kb)


def _base(version):
    if not version or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._+-]*", version):
        raise ValueError("invalid runtime version")
    base = os.path.join(runtime_dir(), version)
    if os.path.islink(base):
        raise ValueError("linked runtime version")
    return base


def _metadata(version, repair=False):
    base = _base(version)
    try:
        return _selection(base)
    except ValueError:
        if not repair:
            raise
        # Only explicit installation can reselect after unreadable metadata. Never follow its path.
        return {}, base


def _selection(base):
    try:
        with open(os.path.join(base, "build.json"), encoding="utf-8") as f:
            meta = json.load(f)
    except FileNotFoundError:
        return {}, base
    if (not isinstance(meta, dict) or not isinstance(meta.get("components"), dict)
            or not isinstance(meta.get("build_id"), str) or not isinstance(meta.get("source"), str)):
        raise ValueError("invalid install metadata")
    gen = meta.get("generation")
    if gen != "" and (not isinstance(gen, str) or not _GENERATION.fullmatch(gen)):
        raise ValueError("invalid generation")
    target = os.path.join(base, gen) if gen else base
    if os.path.islink(target):
        raise ValueError("linked runtime generation")
    return meta, target


def _pending():
    return os.path.join(runtime_dir(), "pending.json")


def _real(path):
    return os.path.normcase(os.path.realpath(path))


def _installed(src):
    return common.path_within(_real(src), _real(runtime_dir()))


def _source_id(src):
    return hashlib.sha256(os.fsencode(_real(src))).hexdigest()


def launcher_source(pkg_dir):
    if _installed(pkg_dir):
        return launcher_path()
    return os.path.join(os.path.dirname(pkg_dir), "hooks", "run.py")


def user_skill_source(pkg_dir):
    d = os.path.join(os.path.dirname(pkg_dir), "user-skill")
    return d if os.path.isdir(d) else None


def source_build(pkg_dir=None):
    src = pkg_dir or common.PACKAGE_DIR
    return runtimebuild.scan(os.path.dirname(src), launcher_source(src), source=True)


def versions():
    """Only version directories with an installed package. Ignore installer state and unknown folders."""
    rt = runtime_dir()
    out = []
    for name in os.listdir(rt) if os.path.isdir(rt) else ():
        if vkey(name) is None and name not in ("test", "dev"):
            continue
        base = _base(name)
        if os.path.isfile(os.path.join(base, "chitragupta", "__init__.py")) or os.path.isfile(
                os.path.join(base, "build.json")):
            out.append(name)
    return sorted(out, key=lambda v: (vkey(v) is not None, vkey(v) or (), os.path.getmtime(_base(v))))


def _generations(base):
    return [os.path.join(base, n) for n in os.listdir(base) if _GENERATION.fullmatch(n)
            and not os.path.islink(os.path.join(base, n)) and os.path.isfile(os.path.join(base, n, "in-use"))]


def _retire(folder):
    if paths.retire_marker(os.path.join(folder, "in-use")):
        paths.rmtree(folder)


def prune(keep_version, keep=KEEP):
    """Retire only managed, idle generations and old versions after a successful commit."""
    base = _base(keep_version)
    _, active = _metadata(keep_version)
    for folder in _generations(base):
        if folder != active:
            _retire(folder)
    others = [v for v in versions() if v != keep_version]
    removed = []
    for version in others[:max(0, len(others) - keep + 1)]:
        folder = _base(version)
        for old in _generations(folder):
            _retire(old)
        marker = os.path.join(folder, "in-use")
        if _generations(folder) or (os.path.exists(marker) and not paths.retire_marker(marker)):
            continue
        paths.rmtree(folder)
        if not os.path.exists(folder):
            removed.append(version)
    return removed


@dataclass
class _Comparison:
    state: str
    component: str | None
    trusted: bool
    metadata: dict
    target: str
    disk: runtimebuild.Build
    desired: runtimebuild.Build | None


def _inspect(src, ver, cur, repair=False):
    """One installed scan and (for a plugin) one source scan, reused for staging and diagnostics."""
    meta, target = _metadata(cur or ver, repair=repair)
    disk = runtimebuild.scan(target, launcher_path())
    own = _installed(src)
    desired = None if own or newer(cur, ver) else source_build(src)
    ready = not meta or os.path.isfile(os.path.join(target, "in-use"))
    trusted = bool(ready and meta and disk.id == meta.get("build_id") and disk.launcher
                   and "chitragupta/__init__.py" in disk.files)
    component = disk.difference(desired.components if desired else meta["components"]) if desired or meta else None
    if not disk.launcher:
        component = "launcher"
    elif not ready:
        component = "generation marker"
    if os.path.exists(_pending()):
        state = "interrupted"
    elif newer(cur, ver):
        state = "newer"
    elif not cur:
        state = "missing"
    elif own:
        state = "installed" if trusted else "mismatch" if meta else "unavailable"
    elif cur != ver:
        state = "older"
    elif meta.get("source") and meta["source"] != _source_id(src) and meta.get("build_id") != desired.id:
        state = "conflict"
    elif disk.id != desired.id or not ready:
        state = "mismatch"
    else:
        state = "verified"
    return _Comparison(state, component, trusted, meta, target, disk, desired)


def _detail(st):
    state, component = st["state"], st["component"]
    summary = {"installed": "installed files verified against metadata; separate checkout not compared",
               "verified": "files match the plugin", "newer": "newer runtime kept",
               "missing": "runtime missing", "older": "older runtime",
               "interrupted": "interrupted runtime update", "unavailable": "comparison unavailable",
               "conflict": "different checkout selected", "mismatch": "same version, different files"}[state]
    if component:
        summary += " (%s missing or changed)" % component
    if not st["verified"]:
        summary += ". " + ("Run /cg:setup from the newer plugin to verify or repair it." if state == "newer" else ACTION)
    return "Runtime %s, package %s, build %s: %s" % (
        st["current"] or "missing", st["package_version"], st["build_id"] or "unknown", summary)


def status(pkg_dir=None):
    src = os.path.abspath(pkg_dir or common.PACKAGE_DIR)
    st = dict(package_version=__version__, current=None, current_ok=False, launcher=launcher_path(),
              launcher_exists=os.path.isfile(launcher_path()), versions=[], needs_refresh=False, path=runtime_dir(),
              state="unavailable", component=None, verified=False, build_id=None, source_build_id=None)
    try:
        cur = current_version()
        ver = package_version(src) if pkg_dir else __version__
        st.update(current=cur, package_version=ver, current_ok=cur == ver, versions=versions())
        check = _inspect(src, ver, cur)
        state = check.state
        st.update(state=state, component=check.component if state in ("newer", "mismatch", "conflict") else None,
                  verified=state in ("verified", "installed") or (state == "newer" and check.trusted),
                  build_id=check.disk.id[:16] if cur and check.disk.files else None,
                  source_build_id=check.desired.id[:16] if check.desired else None,
                  needs_refresh=bool(check.desired and state in ("missing", "older", "mismatch", "interrupted")))
    except (OSError, RuntimeError, ValueError):
        pass
    st["detail"] = _detail(st)
    return st


def needs_refresh():
    """Authoritative, detached-only comparison. SessionStart uses plugin.runtime_current()."""
    return status()["needs_refresh"]


def differs(pkg_dir=None):
    st = status(pkg_dir)
    return bool(st["current_ok"] and st["source_build_id"] and st["source_build_id"] != st["build_id"])


def dashboard_target(activated=None):
    """Verify the exact tree serve_command will run. Maintenance can reuse its just-validated build."""
    cur = current_version()
    if os.path.isfile(_pending()):
        return None
    if not cur:
        return None if _installed(common.PACKAGE_DIR) else (__version__, source_build().id[:16])
    meta, target = _metadata(cur)
    if meta and not os.path.isfile(os.path.join(target, "in-use")):
        return None
    expected = meta.get("build_id", "")[:16]
    if (activated and activated.get("verified") and activated["version"] == cur
            and activated["path"] == target and expected and activated["build_id"] == expected):
        return cur, expected
    disk = runtimebuild.scan(target, launcher_path())
    if disk.id == meta.get("build_id") and disk.launcher and "chitragupta/__init__.py" in disk.files:
        return cur, expected
    if not meta and cur == __version__ and not _installed(common.PACKAGE_DIR) and source_build().id == disk.id:
        return cur, disk.id[:16]
    return None


def publication_lock():
    return paths.file_lock(os.path.join(runtime_dir(), "install.lock"), message="another runtime publication is active")


def _check(held):
    if not held():
        raise RuntimeError("runtime publication lock lost")


def _json(path, value):
    paths.write_bytes(path, (json.dumps(value, sort_keys=True) + "\n").encode())


def _stage(stage, src, desired, target, disk):
    """Reuse matching installed trees, copy changed ones from the source. Never operate on a live tree."""
    for tree in runtimebuild.TREES:
        wanted = desired.tree(tree)
        if not wanted:
            continue
        dest = os.path.join(stage, tree)
        if wanted == disk.tree(tree):
            paths.clone_tree(os.path.join(target, tree), dest, ignore=runtimebuild.IGNORE)
        else:
            paths.copytree(os.path.join(os.path.dirname(src), tree), dest, ignore=runtimebuild.IGNORE)
    paths.write_bytes(os.path.join(stage, "in-use"), b"1")
    if runtimebuild.scan(stage, launcher_source(src)).id != desired.id:
        raise RuntimeError("staged build failed validation")


def _restore(path, data):
    if data is None:
        if os.path.isfile(path):
            paths.delete(path)
    else:
        paths.write_bytes(path, data)


def _publish(ver, cur, stage, target, record, meta, disk, desired, held):
    """Commit point: build.json within the current version, otherwise the version-only current file.
    The original generation never moves. An abandoned candidate cannot be selected by a launcher."""
    # A running tick keeps its generation. Do not claim agent.lock here: a crashed publisher
    # must never strand a tick lock, nor make a scheduled child skip its only pass. A lock whose tick
    # was killed holds nothing up; the next tick takes it over.
    from .agent import Lock
    if os.path.exists(common.wl("locks", "agent.lock")) and not Lock().abandoned():
        raise RuntimeError("agent tick active, runtime refresh deferred")
    base = _base(ver)
    descriptor = os.path.join(base, "build.json")
    launcher_changed = disk.launcher != desired.launcher
    promoted = wrote_launcher = wrote_meta = False

    try:
        _check(held)
        if stage:
            paths.replace(stage, target, retry=True)
            promoted = True
        elif not os.path.isfile(os.path.join(target, "in-use")):
            _check(held)
            paths.write_bytes(os.path.join(target, "in-use"), b"1")
        if launcher_changed:
            _check(held)
            paths.write_bytes(launcher_path(), desired.launcher)
            wrote_launcher = True
            with open(launcher_path(), "rb") as f:
                if f.read() != desired.launcher:
                    raise RuntimeError("launcher failed validation")
        if record != meta:
            _check(held)
            _json(descriptor, record)
            wrote_meta = True
        if cur != ver:
            _check(held)
            paths.write_bytes(os.path.join(runtime_dir(), "current"), (ver + "\n").encode())
    except BaseException:
        if held():
            if wrote_meta:
                if meta:
                    _json(descriptor, meta)
                else:
                    _restore(descriptor, None)
            if wrote_launcher:
                _restore(launcher_path(), disk.launcher)
            if promoted:
                paths.rmtree(target)
        raise


def install(pkg_dir=None, force=False, *, automatic=False, owner=None):
    """All writers, including setup and detached maintenance, enter through the same OS lock."""
    with publication_lock() as locked:
        def held():
            return locked() and (owner is None or owner())
        return _install(os.path.abspath(pkg_dir or common.PACKAGE_DIR), force, automatic, held)


def _install(src, force, automatic, held):
    _check(held)
    ver, cur = package_version(src), current_version()
    if not ver or (src == common.PACKAGE_DIR and ver != __version__):
        raise RuntimeError("missing or changed source version")
    base = _base(ver)
    check = _inspect(src, ver, cur, repair=not automatic and not _installed(src) and not newer(cur, ver))
    meta, target, disk, desired = check.metadata, check.target, check.disk, check.desired
    res = dict(version=cur or ver, path=target, previous=cur, copied=False, launcher_updated=False,
               current_changed=False, removed=[], changed=False, verified=check.trusted,
               build_id=disk.id[:16] if check.trusted else None)
    if _installed(src):
        res.update(self_install=True)
        if not check.trusted:
            res.update(detail="Installed files unverified. " + ACTION)
        return res
    if newer(cur, ver) and not force:
        res.update(kept_newer=True)
        if not check.trusted:
            res.update(detail="Newer runtime needs verification or repair. Run /cg:setup from the newer plugin.")
        return res
    if cur != ver and cur:
        meta, target = _metadata(ver, repair=not automatic)
        disk = runtimebuild.scan(target, launcher_path())
        desired = desired or source_build(src)
    selected = _source_id(src)
    if automatic and cur == ver and meta.get("source") not in (None, selected):
        if desired.id != meta.get("build_id"):
            return dict(res, conflict=True, detail="A different checkout is selected. " + ACTION)
        selected = meta["source"]  # identical copy cannot silently take ownership

    copy = any(disk.tree(t) != desired.tree(t) for t in runtimebuild.TREES)
    previous_target = target
    generation = meta.get("generation", "")
    if copy:
        generation = "g-" + secrets.token_hex(8) if os.path.exists(base) else ""
        target = os.path.join(base, generation) if generation else base
    record = dict(generation=generation, build_id=desired.id, source=selected, components=desired.components)
    launcher_changed = disk.launcher != desired.launcher
    repair_marker = not copy and not os.path.isfile(os.path.join(target, "in-use"))
    if record != meta or launcher_changed or copy or cur != ver or repair_marker or check.state == "interrupted":
        stage = os.path.join(runtime_dir(), "stage-" + secrets.token_hex(8)) if copy else None
        _check(held)
        previous = common.read_json(_pending())
        if isinstance(previous, dict) and re.fullmatch(r"stage-[0-9a-f]{16}", str(previous.get("stage"))):
            paths.rmtree(os.path.join(runtime_dir(), previous["stage"]))
        _check(held)
        _json(_pending(), {"stage": os.path.basename(stage) if stage else None})
        try:
            if copy:
                _stage(stage, src, desired, previous_target, disk)
            if source_build(src).id != desired.id or package_version(src) != ver:
                raise RuntimeError("plugin changed during installation")
            _publish(ver, cur, stage, target, record, meta, disk, desired, held)
        finally:
            if held():
                if stage and os.path.exists(stage):
                    paths.rmtree(stage)
                paths.delete(_pending())
        res.update(copied=copy, launcher_updated=launcher_changed, current_changed=cur != ver, changed=True)
    res.update(version=ver, path=target, verified=True, build_id=desired.id[:16])
    _check(held)
    res["removed"] = prune(ver)
    res["changed"] = res["changed"] or bool(res["removed"])
    return res


def main(argv):
    cmd = argv[0] if argv else "status"
    if cmd == "install":
        try:
            result = install(force="--force" in argv)
        except (OSError, RuntimeError, ValueError) as e:
            cause = str(e) if isinstance(e, (TimeoutError, RuntimeError)) else type(e).__name__
            print(json.dumps({"changed": False, "verified": False, "detail": cause + ". " + ACTION}))
            return 1
        print(json.dumps(result, indent=1))
        return 0 if result["verified"] else 1
    if cmd == "status":
        st = status()
        print(json.dumps(st, indent=1) if "--json" in argv else "\n".join("%s: %s" % kv for kv in st.items()))
        return 0 if st["verified"] else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass  # pythonw has no console
    sys.exit(main(sys.argv[1:]))
