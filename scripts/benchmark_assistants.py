"""Measure the JSON Lines hook on a synthetic session in a fresh process per size."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def measure(count):
    with tempfile.TemporaryDirectory(prefix="cg-hooks-") as folder:
        base = Path(folder)
        work = base / "shop"
        (work / ".git").mkdir(parents=True)
        (work / ".git" / "HEAD").write_text("ref: refs/heads/feature/ABC-1001-orders\n", encoding="utf-8")
        log = base / "home" / ".worklog"
        log.mkdir(parents=True)
        (log / "config.json").write_text('{"ticket_prefixes":["ABC"]}', encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CHITRAGUPTA_", "WORKLOG_"))}
        env.update(CHITRAGUPTA_HOME=str(log.parent), CHITRAGUPTA_USER_DIR=str(base / "user"),
                   CHITRAGUPTA_CLAUDE_DIR=str(base / "claude"), CHITRAGUPTA_NO_TASK="1")
        payload = {"tool": "Bash", "input": {"command": "pytest orders"},
                   "response": {"exit_code": 0, "stdout": "x" * 8192 + "\n=== 4 passed in 0.2s ==="}}
        line = (json.dumps({"version": 1, "assistant": "editor", "session_id": "same", "cwd": str(work),
                            "event": "post-tool", "payload": payload}) + "\n").encode()
        launcher = Path(__file__).resolve().parents[1] / "hooks" / "run.py"
        start = time.perf_counter()
        with subprocess.Popen([sys.executable, "-I", str(launcher), "hook", "event"], cwd=work, env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as proc:
            for _ in range(count):
                proc.stdin.write(line)
            proc.stdin.close()
            if proc.wait(timeout=60):
                raise RuntimeError("hook exited unsuccessfully")
        elapsed = time.perf_counter() - start
        rows = 0
        for path in (log / "raw").glob("*/*.jsonl"):
            with path.open("rb") as stream:
                for raw in stream:
                    if len(raw) >= 2048 or json.loads(raw)["payload"]["outcome"]["test"]["counts"]["passed"] != 4:
                        raise RuntimeError("invalid captured event")
                    rows += 1
        if rows != count:
            raise RuntimeError("expected %d rows, got %d" % (count, rows))
        rss = "n/a"
        if sys.platform in ("linux", "darwin"):
            import resource
            peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
            rss = "%.2f MiB" % (peak / (1024 if sys.platform == "linux" else 1024 ** 2))
        print("%6d events   %6.2f MiB input   %6.2f s   peak RSS %s" % (count, count * len(line) / 1024 ** 2, elapsed, rss))


if __name__ == "__main__":
    if len(sys.argv) == 1:
        # RUSAGE_CHILDREN is cumulative, so isolate each measurement.
        for size in (1000, 10000):
            subprocess.run([sys.executable, __file__, str(size)], check=True)
    else:
        measure(int(sys.argv[1]))
