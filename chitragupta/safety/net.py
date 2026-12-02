"""Network guard: the only direct HTTP calls Chitragupta makes. Fixed destinations and methods.

  api.github.com   /repos/<owner>/<repo>  (the data-home repo's privacy check)
  127.0.0.1        Chitragupta's own dashboard (health probe, shutdown with its token)
  generativelanguage.googleapis.com   POST /v1beta/decisions (opt-in Companion review)
Everything else on the network happens inside git / gh / glab / az / claude, under the command guard.
"""
import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from .log import block

LAYER = "network"
_GITHUB = re.compile(r"^/repos/[^/]+/[^/]+$")


def github_status(url, headers=None, timeout=15):
    """HTTP status of a GET to api.github.com/repos/<o>/<r> (404 and other errors returned as status), or None."""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or u.hostname != "api.github.com" or not _GITHUB.match(u.path) or u.query:
        block(LAYER, "only GET https://api.github.com/repos/<owner>/<repo>", url, "github")
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:  # noqa: BLE001
        return None


def local_get(port, path, host_header=None, timeout=0.5, max_body=None):
    """GET http://127.0.0.1:<port><path> -> (status, body bytes). Raises OSError like http.client."""
    if not path.startswith("/api/"):
        block(LAYER, "dashboard calls are GET /api/*", path, "dashboard")
    conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=timeout)
    try:
        conn.request("GET", path, headers={"Host": host_header or "127.0.0.1:%d" % int(port), "Accept": "application/json"})
        r = conn.getresponse()
        return r.status, (r.read(max_body) if max_body else r.read())
    finally:
        conn.close()


def port_free(p):
    """True when nothing listens on the port. Checked by binding (and closing at once) because on Windows a
    connect() to a closed local port is refused only after ~2 s of SYN retries — far past a 150 ms probe."""
    import socket
    for host in ("127.0.0.1", "0.0.0.0"):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            s.bind((host, p))
        except OSError:
            return False
        finally:
            s.close()
    return True


def gemini_decisions(body, key):
    """Send a bounded Decisions request to one TLS endpoint. No redirects, retries or provider error text."""
    from ..geminireview import MAX_BYTES, MODEL, OPTIONS
    from ..jev import risk
    if not key or not key.isascii() or not key.isprintable():
        raise ValueError("A valid GEMINI_API_KEY is required.")
    if not isinstance(body, bytes) or len(body) > MAX_BYTES:
        raise ValueError("Invalid Gemini request size.")
    request = json.loads(body)
    if (not isinstance(request, dict) or set(request) != {"model", "input", "questions"} or
            request["model"] != MODEL or not isinstance(request["input"], str)):
        raise ValueError("Only text-only Gemini Decision 1 requests are allowed.")
    questions = request["questions"]
    if not isinstance(questions, dict) or not 1 <= len(questions) <= 50:
        raise ValueError("Invalid Gemini questions.")
    for name, q in questions.items():
        if (not re.fullmatch(r"q[0-9]{1,2}", name) or not isinstance(q, dict) or
                set(q) != {"type", "instructions", "criteria"} or q["type"] != "choice" or
                q["criteria"] != OPTIONS or not isinstance(q["instructions"], str)):
            raise ValueError("Only Companion review choices are allowed.")
    if key.encode("ascii") in body or risk(request["input"]) or risk(questions):
        raise ValueError("Sensitive or disallowed Gemini review content.")
    conn = http.client.HTTPSConnection("generativelanguage.googleapis.com", timeout=30)
    try:
        conn.request("POST", "/v1beta/decisions", body=body,
                     headers={"Content-Type": "application/json", "x-goog-api-key": key})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("Gemini Decisions returned HTTP %d." % response.status)
        result = response.read(MAX_BYTES + 1)
        if len(result) > MAX_BYTES:
            raise ValueError("Gemini response exceeds 128 KiB.")
        return result
    except http.client.HTTPException:
        raise OSError("Gemini connection interrupted.") from None
    finally:
        conn.close()
