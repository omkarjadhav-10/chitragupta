"""Browser guard: the only place Chitragupta asks the operating system to open a web page.

One kind of address only: Chitragupta's own dashboard on the loopback interface at the configured port,
`http://127.0.0.1:<port>/` optionally followed by `#/<route>` of plain route characters. No other host, scheme,
port, path, credentials or file is ever opened. A refused address is recorded in security.log and raised.

Tests replace `LAUNCHER` (and every test home turns the dashboard off); nothing here starts the dashboard itself.
"""
import re

from .log import block

LAYER = "browser"
_ROUTE = re.compile(r"^#/[A-Za-z0-9_./?&=%:-]{0,400}$")


def _launch(url):
    import webbrowser
    return bool(webbrowser.open(url, new=2))


LAUNCHER = _launch   # replaced in tests; the default hands the address to the OS's registered browser


def reason(url, port):
    """Why this address may not be opened, or '' when it is exactly a loopback dashboard address on `port`."""
    if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
        return "the dashboard port is invalid"
    if not isinstance(url, str) or len(url) > 600:
        return "not a dashboard address"
    prefix = "http://127.0.0.1:%d/" % port
    if not url.startswith(prefix):
        return "only http://127.0.0.1:<dashboard port>/ may be opened"
    rest = url[len(prefix):]
    if rest and not _ROUTE.fullmatch(rest):
        return "only a dashboard route (#/...) may follow the address"
    return ""


def open_dashboard(url, port, purpose="dashboard"):
    """Ask the OS to open one validated loopback dashboard address. -> True when the launcher accepted it (which
    does not prove a page painted). A refused address raises safety.Blocked after it is logged."""
    why = reason(url, port)
    if why:
        block(LAYER, why, str(url)[:300], purpose)
    try:
        return bool(LAUNCHER(url))
    except Exception:  # noqa: BLE001 - a launcher failure is reported, never raised
        return False
