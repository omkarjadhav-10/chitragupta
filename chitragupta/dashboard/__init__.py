"""Chitragupta's local, read-only dashboard: daemon control.

The port is the lock (no pid file). `GET /api/health` on 127.0.0.1:<port> says who holds it:
  down     nothing listens (connection refused)
  ours     {"app": "chitragupta", "version": str, "pid": int, "home": str, "build_id": str (optional)}
  foreign  anything else, a timeout included — never touched

A healthy, matching or newer dashboard stays up. Replacement needs a verified target and token shutdown.
"""
import json
import os
import sys
import time

from .. import __version__ as VERSION
from .. import APP
from .. import common
from ..safety import commands, net

DEFAULT_PORT = 7419
PROBE_BODY_MAX = 4096


def port(cfg=None):
    """$CHITRAGUPTA_DASHBOARD_PORT, else config `dashboard.port`, else 7419."""
    v = common.env("DASHBOARD_PORT")
    if not v:
        try:
            v = ((cfg if cfg is not None else common.load_config()).get("dashboard") or {}).get("port")
        except Exception:  # noqa: BLE001
            v = None
    try:
        p = int(v)
        if 0 < p < 65536:
            return p
    except (TypeError, ValueError):
        pass
    return DEFAULT_PORT


def url(p=None, route=""):
    p = p or port()
    route = (route or "").lstrip("#/")
    return "http://127.0.0.1:%d/%s" % (p, ("#/" + route) if route else "")


def vtuple(v):
    out = []
    for part in str(v or "").split("+")[0].split("-")[0].split("."):
        try:
            out.append(int(part))
        except ValueError:
            out.append(0)
    return tuple(out + [0] * (3 - len(out)))


def _same_home(a, b):
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except (TypeError, ValueError, OSError):
        return False


port_free = net.port_free


def probe(p=None, timeout=0.15):
    """{"state": "down"|"ours"|"foreign", "port", "health"?, "detail"?}."""
    p = p or port()
    if port_free(p):
        return {"state": "down", "port": p}
    try:
        status, body = net.local_get(p, "/api/health", timeout=timeout, max_body=PROBE_BODY_MAX + 1)
    except ConnectionRefusedError:
        return {"state": "down", "port": p}
    except OSError as e:  # timeouts, resets: something holds the port but does not answer like us
        return {"state": "foreign", "port": p, "detail": "%s: %s" % (e.__class__.__name__, e)}
    except Exception as e:  # noqa: BLE001 — garbage on the port
        return {"state": "foreign", "port": p, "detail": "%s: %s" % (e.__class__.__name__, e)}
    if status != 200 or len(body) > PROBE_BODY_MAX:
        return {"state": "foreign", "port": p, "detail": "HTTP %s" % status}
    try:
        h = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {"state": "foreign", "port": p, "detail": "not JSON"}
    if (isinstance(h, dict) and h.get("app") == APP and isinstance(h.get("version"), str)
            and isinstance(h.get("pid"), int) and not isinstance(h.get("pid"), bool) and h["pid"] > 0
            and isinstance(h.get("home"), str) and os.path.isabs(h["home"])
            and ("build_id" not in h or isinstance(h["build_id"], str))):
        return {"state": "ours", "port": p, "health": h}
    return {"state": "foreign", "port": p, "detail": "another app answers on this port"}


def log_path():
    return common.wl("logs", "dashboard.log")


def _runtime_version():
    return common.read_text(os.path.join(common.user_dir(), "runtime", "current")).strip()


def serve_command(p, cfg=None):
    """Prefer the verified active version. Only a standalone checkout runs without the stable launcher."""
    if os.path.isfile(common.launcher()) and _runtime_version():
        return common.self_command("dashboard", "serve", "--port", p, cfg=cfg, windowless=True), {}
    root = os.path.dirname(common.PACKAGE_DIR)
    env = {"PYTHONPATH": root + ((os.pathsep + os.environ["PYTHONPATH"]) if os.environ.get("PYTHONPATH") else "")}
    return [common.python_exe(cfg, windowless=True), "-m", "chitragupta", "dashboard", "serve", "--port", str(p)], env


def spawn(p, cfg=None):
    """Start a detached, windowless server; never waits for it. Returns the Popen pid (or None)."""
    argv, extra = serve_command(p, cfg)
    extra = dict(extra, PYTHONDONTWRITEBYTECODE="1")
    cwd = common.home() if os.path.isdir(common.home()) else common.user_dir()
    if not os.path.isdir(cwd):
        cwd = None
    lp = None
    try:
        common.write_text(log_path(), "%s starting: %s\n" % (common.now_iso(), " ".join(argv)))  # truncated on every start
        lp = log_path()
    except OSError:
        pass
    try:
        return commands.spawn(argv, cwd=cwd, env_extra=extra, log_path=lp, internal=False, cfg=cfg).pid
    except OSError as e:
        if lp:
            common.append_line(lp, "spawn failed: %s" % e)
        return None


def _wait_state(p, want, timeout, probe_timeout=0.5):
    end = time.monotonic() + timeout
    st = probe(p, probe_timeout)
    while st["state"] not in want and time.monotonic() < end:
        time.sleep(0.1)
        st = probe(p, probe_timeout)
    return st


def _token_for(p, pid):
    from .server import token_path
    try:
        with open(token_path(p), encoding="utf-8") as f:
            rec = json.load(f)
        return rec.get("token") if isinstance(rec, dict) and rec.get("pid") == pid else None
    except (OSError, ValueError):
        return None


def stop(p=None, timeout=1.5, expected=None):
    """Re-probe ownership immediately before token shutdown. A health response alone cannot authorize a kill."""
    p = p or port()
    st = probe(p, timeout)
    if st["state"] == "down":
        return {"stopped": False, "state": "down", "detail": "not running"}
    h = st.get("health", {})
    if (st["state"] != "ours" or not _same_home(h.get("home"), common.home())
            or (expected is not None and h != expected)):
        return {"stopped": False, "state": st["state"], "detail": "port owner changed or unverified"}
    pid = h["pid"]
    tok = _token_for(p, pid)
    if not isinstance(tok, str) or not tok:
        return {"stopped": False, "state": "ours", "detail": "no matching shutdown token"}
    try:
        if net.local_get(p, "/api/shutdown?token=" + tok, timeout=timeout)[0] == 200:
            if _wait_state(p, ("down",), 2.0)["state"] == "down":
                return {"stopped": True, "state": "down", "detail": "stopped pid %d" % pid}
    except OSError:
        pass
    return {"stopped": False, "state": "ours", "detail": "token shutdown did not release the port"}


def enabled(cfg):
    if (common.env("DASHBOARD") or "").lower() in ("0", "off", "false", "no"):
        return False
    return ((cfg.get("dashboard") or {}).get("autostart", True)) is not False


def ensure(cfg=None, timeout=0.15, wait=0.0, replace=True, activated=None):
    """Reconcile only an owned listener to the verified target. Companion passes replace=False."""
    try:
        cfg = cfg if cfg is not None else common.load_config()
        p = port(cfg)
        out = {"port": p, "url": url(p)}
        if not enabled(cfg):
            return dict(out, status="disabled", detail="dashboard autostart is off")
        from .. import runtime
        # Also serialize competing ensures. Never hold this lock across a tick or a server's lifetime.
        with runtime.publication_lock() as held:
            st = probe(p, timeout)
            if st["state"] == "foreign":
                return dict(out, status="other", detail="another app holds the port: " + st.get("detail", "")[:100])
            if st["state"] == "ours" and not _same_home(st["health"].get("home"), common.home()):
                return dict(out, status="other", detail="a dashboard for a different data home holds the port")
            target = runtime.dashboard_target(activated)
            if not target or not held():
                return dict(out, status="failed", detail="unverified runtime. " + runtime.ACTION)
            return _reconcile(cfg, out, st, target, timeout, wait, replace)
    except Exception as e:  # noqa: BLE001 — called from maintenance
        return {"status": "failed", "detail": "dashboard check failed (%s)" % type(e).__name__}


def _reconcile(cfg, out, st, target, timeout, wait, replace):
    p = out["port"]
    version, build = target
    status = "started"
    attempts = 0
    failed = os.path.join(common.user_dir(), "dashboard", "%d.mismatch" % p)
    if st["state"] == "ours":
        h = st["health"]
        info = dict(out, version=h["version"], pid=h["pid"], build_id=h.get("build_id"))
        if vtuple(h["version"]) > vtuple(version) or (h["version"], h.get("build_id")) == target:
            return dict(info, status="running")
        if not replace:
            return dict(info, status="older", detail="a different dashboard build was left running")
        # Bound replacement even across workers if a broken launcher always starts the wrong build.
        last = common.read_json(failed)
        if isinstance(last, dict) and last.get("pid") == h["pid"] and last.get("build") == build:
            attempts = last["attempts"]
            if attempts >= 2:
                return dict(info, status="failed", detail="persistent build mismatch. Run /cg:setup from the intended plugin.")
        result = stop(p, max(timeout, 1.5), expected=h)
        if not result["stopped"]:
            return dict(info, status="other", detail=result["detail"])
        status = "replaced"
    pid = spawn(p, cfg)
    if pid is None:
        return dict(out, status="failed", detail="could not start the server. See dashboard.log.")
    out.update(status=status, pid=pid, version=version, build_id=build)
    if wait > 0 or status == "replaced":
        st = _wait_state(p, ("ours", "foreign"), wait or 6.0)
        h = st.get("health", {})
        if st["state"] != "ours":
            return dict(out, status="failed", detail="dashboard did not become healthy. See dashboard.log.")
        if not _same_home(h.get("home"), common.home()) or h["pid"] != pid:
            return dict(out, status="failed", detail="unexpected dashboard process or data home")
        if (h["version"], h.get("build_id")) != target:
            common.write_json(failed, {"pid": pid, "build": build, "attempts": attempts + 1})
            return dict(out, status="failed", detail="started dashboard returned an unexpected version or build")
    return out


__all__ = ["ensure", "stop", "probe", "port", "url", "spawn", "DEFAULT_PORT", "VERSION"]
