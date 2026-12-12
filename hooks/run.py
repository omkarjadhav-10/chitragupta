"""Chitragupta launcher.

Two homes, one file:
  * plugin hooks:   <python> ${CLAUDE_PLUGIN_ROOT}/hooks/run.py hook <event>
  * stable runtime: <python> ~/.chitragupta/runtime/run.py <module> [args…]
    (setup copies this file there; it loads runtime/<version in "current">/chitragupta)

Hooks fail open: any problem → exit 0 silently. The launcher never waits on a model.
`safety session` (the /cg: skills' PreToolUse guard) fails open the same way when the package can't load: it is
registered without onFailure: block, so a broken install never blocks the session. Once the package has loaded, the
guard itself fails closed while a /cg: command is confirmed running (chitragupta/safety/hook.py).
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_lease = None


def package_root():
    """Resolve one complete build. Keep a read handle until exit so pruning cannot race a lazy import."""
    plugin_root = os.path.dirname(HERE)
    if os.path.basename(HERE) == "hooks" and os.path.isfile(os.path.join(plugin_root, "chitragupta", "__init__.py")):
        return plugin_root
    import json
    import re
    global _lease
    for _ in range(3):  # a concurrent promotion can retire the last selection; never wait
        marker = None
        try:
            with open(os.path.join(HERE, "current"), encoding="utf-8-sig") as f:
                version = f.read().strip()
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._+-]*", version):
                return None
            root = os.path.join(HERE, version)
            try:
                with open(os.path.join(root, "build.json"), encoding="utf-8") as f:
                    generation = json.load(f)["generation"]
            except FileNotFoundError:
                generation = ""  # legacy, version-only layout
            if generation:
                if not re.fullmatch(r"g-[0-9a-f]{16}", generation):
                    return None
                root = os.path.join(root, generation)
            lease = os.path.join(root, "in-use")
            if generation or os.path.isfile(lease):
                marker = open(lease, "rb")
                if os.name != "nt":
                    import fcntl
                    fcntl.flock(marker.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
                    if not os.path.samestat(os.fstat(marker.fileno()), os.stat(lease)):
                        marker.close()
                        continue
            if os.path.isfile(os.path.join(root, "chitragupta", "__init__.py")):
                _lease = marker
                return root
        except (OSError, ValueError, TypeError, KeyError):
            pass
        if marker:
            marker.close()
    return None


def is_hook(argv):
    return bool(argv) and argv[0] == "hook"


def fails_open(argv):
    """Hooks, and the session guard: a launcher or package-load failure exits 0 silently."""
    return is_hook(argv) or list(argv[:2]) == ["safety", "session"]


def main(argv):
    hook = is_hook(argv)
    quiet = fails_open(argv)
    try:
        if os.environ.get("CHITRAGUPTA_INTERNAL") == "1" and hook:
            return 0  # the engine's own child processes are never captured
        root = package_root()
        if root is None:
            return 0 if quiet else 3
        # Equal-size edits with preserved mtimes must not pick up timestamp-based bytecode.
        if not quiet:
            sys.pycache_prefix = os.path.join(root, "__pycache__", "launch-%d" % os.getpid())
            sys.dont_write_bytecode = True
        sys.path.insert(0, root)
        from chitragupta.__main__ import run
        rc = run(argv)
        return 0 if hook else rc
    except BaseException:  # noqa: BLE001 — hooks (and the session guard) must never break a session
        if quiet:
            return 0
        raise
    finally:
        if _lease:
            _lease.close()


if __name__ == "__main__":
    code = main(sys.argv[1:])
    if is_hook(sys.argv[1:]):
        sys.stdout.flush()
        os._exit(0)
    sys.exit(code)
