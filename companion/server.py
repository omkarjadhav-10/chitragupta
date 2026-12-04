"""Start the Companion bridge from a development checkout or the installed core runtime."""
import os
from pathlib import Path
import re
import sys


def package_root():
    checkout = Path(__file__).resolve().parents[1]
    if (checkout / "chitragupta" / "companion_mcp.py").is_file():
        return checkout
    runtime = Path(os.environ.get("CHITRAGUPTA_USER_DIR") or Path.home() / ".chitragupta") / "runtime"
    try:
        version = (runtime / "current").read_text(encoding="utf-8-sig").strip()
    except OSError:
        version = ""
    if re.fullmatch(r"\d+(?:\.\d+)+", version) and (runtime / version / "chitragupta" / "companion_mcp.py").is_file():
        return runtime / version
    raise SystemExit("Install or update cg and run /cg:setup before opening Chitragupta Companion.")


if __name__ == "__main__":
    sys.path.insert(0, str(package_root()))
    from chitragupta.companion_mcp import serve
    serve()
