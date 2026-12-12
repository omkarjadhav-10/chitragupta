"""One content policy for installation, diagnostics and the dashboard's startup identity. Reads only."""
import hashlib
import os
import shutil
import stat
from dataclasses import dataclass

TREES = ("chitragupta", "user-skill", "third_party")
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "*.tmp")


def _raise(error):
    raise error


def _bytes(path):
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise OSError("expected a regular runtime file")
    with open(path, "rb") as f:
        return f.read()


def _component(name):
    if name == "run.py":
        return "launcher"
    if name.startswith("chitragupta/dashboard/app/"):
        return "dashboard asset"
    if name.startswith("chitragupta/prompts/"):
        return "prompt"
    return name.split("/", 1)[0]


def _digest(files):
    # Length-prefixed UTF-8 path followed by a fixed-size SHA-256 of its bytes.
    h = hashlib.sha256()
    for name, digest in sorted(files.items()):
        key = name.encode("utf-8")
        h.update(len(key).to_bytes(8, "big"))
        h.update(key)
        h.update(digest)
    return h.hexdigest()


@dataclass
class Build:
    files: dict
    launcher: bytes | None

    def __post_init__(self):
        self.id = _digest(self.files)
        groups = {}
        for name, digest in self.files.items():
            groups.setdefault(_component(name), {})[name] = digest
        self.components = {k: _digest(v) for k, v in groups.items()}

    def tree(self, name):
        return {p: v for p, v in self.files.items() if p.startswith(name + "/")}

    def difference(self, expected):
        for name in sorted(set(self.components) | set(expected)):
            if self.components.get(name) != expected.get(name):
                return name
        return None


def scan(root, launcher, *, source=False):
    """Absent optional trees are allowed. Never treat a failed walk as a complete empty tree."""
    files = {}
    for name in TREES:
        tree = os.path.join(root, name)
        try:
            mode = os.lstat(tree).st_mode
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(mode):
            raise OSError("invalid runtime tree")
        for folder, dirs, names in os.walk(tree, onerror=_raise):
            skip = IGNORE(folder, dirs + names)
            dirs[:] = [d for d in dirs if d not in skip]
            for d in dirs:
                if os.path.islink(os.path.join(folder, d)):
                    raise OSError("linked runtime directory")
            for fn in names:
                if fn not in skip:
                    path = os.path.join(folder, fn)
                    key = os.path.relpath(path, root).replace(os.sep, "/")
                    files[key] = hashlib.sha256(_bytes(path)).digest()
    try:
        data = _bytes(launcher)
        files["run.py"] = hashlib.sha256(data).digest()
    except FileNotFoundError:
        data = None
    if source:
        if not data or "chitragupta/__init__.py" not in files:
            raise RuntimeError("incomplete source package or launcher")
        # A full distribution needs the templates and vendored files its entry points consume.
        if "chitragupta/plugin.py" in files or "chitragupta/__main__.py" in files:
            required = ("chitragupta/__main__.py", "chitragupta/plugin.py", "chitragupta/runtime.py",
                        "chitragupta/dashboard/server.py", "chitragupta/dashboard/app/index.html",
                        "user-skill/chitragupta/SKILL.md", "third_party/preact/preact.module.js")
            if any(key not in files for key in required):
                raise RuntimeError("incomplete source package, dashboard or shipped extras")
    return Build(files, data)
