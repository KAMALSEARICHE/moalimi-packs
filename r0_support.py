# -*- coding: utf-8 -*-
"""
R0 safety net - shared support code (stdlib only, no new dependency).

Rules baked into this module
  * Tests NEVER run against the real project folder: they work on a disposable copy
    (no .venv, no audio folders, no secrets) and import `main` freshly from that copy.
  * No global search/replace of names. Dependencies are injected only at the point of
    use, scoped by a `with` block, with a pre-flight identity check
    (see `inject`). The caller must also assert that the fake was really called.
  * No real network (a Python-level guard refuses every non-loopback connection, in this
    process and in child processes) and no real audio generation: the engines that could
    generate (`UniversalTTS.generate`, subprocess launches) are replaced by fakes.
  * Golden files are frozen: they are only ever CREATED (never overwritten) and a
    SHA-256 manifest (`golden/frozen.json`) detects silent edits.
Run (from the project root, without writing bytecode):

    python -B -m unittest discover -s tests -p "test_r0_*.py" -v
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = TESTS_DIR.parent
GOLDEN_DIR = TESTS_DIR / "golden"
LEGACY_TEST = TESTS_DIR / "phase4_gui_test.py"
DUMMY_KEY = "R0-DUMMY-KEY-4471-NOT-A-REAL-KEY"

if not sys.platform.startswith("win"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

TEXT_SUFFIXES = {".py", ".json", ".txt", ".md"}

# Files that must never change during the refactoring (byte content, EOL-normalised).
PROTECTED_FILES = [
    "engine/provider_manager.py", "engine/universal_tts.py", "engine/generic_runner.py",
    "engine/audio_jobs.py", "engine/api_discovery.py", "engine/api_connection.py",
    "engine/secure_storage.py", "engine/audio_fixer.py", "engine/build_pack.py",
    "engine/build_pack_sonex.py", "services/curriculum_service.py",
]
# User data (settings, profiles, curriculum) is NOT compared with goldens: the owner may
# change it legitimately. Tests use frozen FIXTURE copies of it, and RealProjectGuard
# proves the real files are untouched by a test run.
FIXTURES_DIR = GOLDEN_DIR / "fixtures"

COPY_EXCLUDE_NAMES = {".venv", "venv", ".git", "__pycache__", "node_modules", "tests"}
COPY_EXCLUDE_REL = {
    "engine/audio", "engine/sonex_output", "test_audio", "engine/test_output",
    "engine/secrets", "engine/audio_fixes_work",
}


# ----------------------------------------------------------------------------- hashing
def normalized_sha256(path) -> str:
    """SHA-256 of a file; text files are normalised to LF so CRLF/LF checkouts agree."""
    path = Path(path)
    data = path.read_bytes()
    if path.suffix.lower() in TEXT_SUFFIXES:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def tree_hashes(root, skip_names=(".venv", "__pycache__", ".git", "tests")) -> dict:
    """Relative-path -> normalised SHA-256 for every file below `root`."""
    root = Path(root)
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip_names)
        for name in sorted(filenames):
            p = Path(dirpath) / name
            out[p.relative_to(root).as_posix()] = normalized_sha256(p)
    return out


# ----------------------------------------------------------------------------- AST tools
def ast_fingerprints(source_text: str) -> dict:
    """Qualified name -> short hash of the normalised AST of every class/function
    (nested ones included). Line numbers and formatting never influence the hash."""
    tree = ast.parse(source_text)
    out: dict = {}

    def digest(node):
        return hashlib.sha256(
            ast.dump(node, annotate_fields=True, include_attributes=False).encode("utf-8")
        ).hexdigest()[:20]

    def visit(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                qual = prefix + child.name
                key, n = qual, 2
                while key in out:
                    key, n = f"{qual}#{n}", n + 1
                out[key] = digest(child)
                visit(child, qual + ".")
            else:
                visit(child, prefix)

    visit(tree, "")
    return out


def _chain_top(node, parents):
    """Climb from Path(__file__) through .attr / call / `/ "x"` to the full expression."""
    cur = node
    while True:
        par = parents.get(cur)
        if isinstance(par, ast.Attribute) and par.value is cur:
            cur = par
        elif isinstance(par, ast.Call) and par.func is cur:
            cur = par
        elif isinstance(par, ast.BinOp) and isinstance(par.op, ast.Div) and par.left is cur:
            cur = par
        else:
            return cur


def file_expression_sites(main_path: Path, project_root: Path) -> list:
    """Every `Path(__file__)...` expression of main.py, evaluated exactly as written.
    Values are stored relative to the project root (portable between machines)."""
    source = Path(main_path).read_text(encoding="utf-8")
    tree = ast.parse(source)
    parents = {c: p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}

    def func_chain(n):
        names = []
        while n in parents:
            n = parents[n]
            if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
                names.append(n.name)
        return ".".join(reversed(names))

    sites = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "__file__":
            call = parents[node]                      # Path(__file__)
            top = _chain_top(call, parents)
            expr = ast.Expression(body=top)
            ast.fix_missing_locations(expr)
            from pathlib import Path as _P
            value = eval(compile(expr, "<site>", "eval"),
                         {"Path": _P, "__file__": str(main_path)})
            value = _P(value)
            try:
                rel = value.relative_to(Path(project_root).resolve()).as_posix()
            except ValueError:
                try:
                    rel = value.relative_to(Path(project_root)).as_posix()
                except ValueError:
                    rel = "<outside-project>:" + value.as_posix()
            sites.append({"function": func_chain(node), "expression": ast.unparse(top),
                          "line": node.lineno, "value_relative_to_root": rel or "."})
    sites.sort(key=lambda s: (s["line"], s["expression"]))
    return sites


def cwd_relative_literals(main_path: Path) -> list:
    """String literals that are used as CWD-relative paths ('_test_curriculum')."""
    source = Path(main_path).read_text(encoding="utf-8")
    out = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and node.value == "_test_curriculum":
            out.append({"line": node.lineno, "literal": node.value})
    return sorted(out, key=lambda d: d["line"])


# ----------------------------------------------------------------------------- golden files
def golden_path(name: str) -> Path:
    return GOLDEN_DIR / f"{name}.json"


def _normalise(value):
    return json.loads(json.dumps(value, ensure_ascii=False, sort_keys=True))


def load_golden(name: str):
    return json.loads(golden_path(name).read_text(encoding="utf-8"))


def check_golden(case: unittest.TestCase, name: str, actual) -> None:
    """Compare with the frozen golden file. A golden file is created ONLY when it does
    not exist AND R0_RECORD_GOLDEN=1; an existing one is never touched or updated."""
    actual = _normalise(actual)
    path = golden_path(name)
    if not path.exists():
        if os.environ.get("R0_RECORD_GOLDEN") == "1":
            GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(actual, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                            encoding="utf-8")
            return
        case.fail(f"golden file '{name}.json' is missing (recording needs R0_RECORD_GOLDEN=1 "
                  f"and is only allowed once, from the baseline version)")
    case.assertEqual(actual, load_golden(name), f"golden mismatch: {name}")


# ----------------------------------------------------------------------------- network guard
NET_GUARD_SOURCE = r'''
import os, socket
_LOG = os.environ.get("GR_NET_BLOCK_LOG")
_LOOP = ("localhost", "127.0.0.1", "::1", "")
_ORIGINALS = {}
def _is_loop(host):
    if isinstance(host, bytes):
        host = host.decode("ascii", "ignore")
    host = (host or "").strip().lower()
    return host in _LOOP or host.startswith("127.")
def _deny(what):
    if _LOG:
        try:
            with open(_LOG, "a", encoding="utf-8") as fh:
                fh.write("%s %s\n" % (os.getpid(), what))
        except OSError:
            pass
    raise OSError("network access blocked by R0 guard: " + what)
def _host_of(address):
    return address[0] if isinstance(address, tuple) and address else None
def _wrap(owner, name, label, getter):
    original = getattr(owner, name)
    _ORIGINALS[(owner, name)] = original
    def replacement(*args, **kwargs):
        host = getter(args)
        if host is None or _is_loop(host):
            return original(*args, **kwargs)
        _deny(label + " " + str(host))
    setattr(owner, name, replacement)
_wrap(socket.socket, "connect", "connect", lambda a: _host_of(a[1]) if len(a) > 1 else None)
_wrap(socket.socket, "connect_ex", "connect_ex", lambda a: _host_of(a[1]) if len(a) > 1 else None)
_wrap(socket.socket, "sendto", "sendto", lambda a: _host_of(a[-1]) if len(a) > 1 else None)
_wrap(socket, "create_connection", "create_connection", lambda a: _host_of(a[0]) if a else None)
_wrap(socket, "getaddrinfo", "getaddrinfo", lambda a: a[0] if a else None)
_wrap(socket, "gethostbyname", "gethostbyname", lambda a: a[0] if a else None)
_wrap(socket, "gethostbyname_ex", "gethostbyname_ex", lambda a: a[0] if a else None)
def uninstall():
    for (owner, name), original in list(_ORIGINALS.items()):
        setattr(owner, name, original)
    _ORIGINALS.clear()
'''

CHILD_STUB_SOURCE = r'''
import os, sys, types
_m = types.ModuleType("secure_storage")
def _load(provider_id):
    keys = [k for k in os.environ.get("R0_STUB_KEYS", "").split(",") if k]
    return os.environ.get("R0_STUB_KEY_VALUE", "R0-DUMMY") if provider_id in keys else None
_m.load_secret = _load
_m.save_secret = lambda *a, **k: None
_m.delete_secret = lambda *a, **k: False
sys.modules["secure_storage"] = _m
sys.modules["engine.secure_storage"] = _m
'''


def display_available() -> bool:
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        return False
    try:
        import tkinter
        root = tkinter.Tk()
        root.destroy()
        return True
    except Exception:
        return False


GUI_SKIP_REASON = "no graphical display available (on Linux run under xvfb-run)"


# ----------------------------------------------------------------------------- injection
@contextlib.contextmanager
def inject(function, **names):
    """Scoped injection at the point of use.

    `function` is a function/method of the code under test. The names are replaced ONLY in
    the namespace that function reads (`function.__globals__`), only inside the `with`
    block, and restored exactly afterwards. Nothing else in the process is affected.
    Refuses to start if a name does not exist there or if the replacement did not land.
    """
    func = getattr(function, "__func__", function)
    namespace = func.__globals__
    missing = [n for n in names if n not in namespace]
    if missing:
        raise AssertionError(f"{func.__name__}: names not read by this function: {missing}")
    originals = {n: namespace[n] for n in names}
    with mock.patch.dict(namespace, names):
        for n, fake in names.items():
            if namespace[n] is not fake or fake is originals[n]:
                raise AssertionError(f"injection of '{n}' did not take effect")
        yield originals


class CallLog:
    """Records the calls of a fake so tests can assert it was really used."""

    def __init__(self, result=None, raises=None):
        self.calls, self.result, self.raises = [], result, raises

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.raises is not None:
            raise self.raises
        return self.result(*args, **kwargs) if callable(self.result) else self.result

    @property
    def count(self):
        return len(self.calls)


class FakeTTS:
    """Replacement for UniversalTTS. `generate` is the ONLY place audio could come from:
    by default it refuses to run, so a real generation can never happen."""

    instances = []
    audio = None            # set to bytes to emulate a successful generation

    def __init__(self, *args, **kwargs):
        self.args, self.kwargs, self.generate_calls = args, kwargs, []
        FakeTTS.instances.append(self)

    def generate(self, text, voice_id=None, *a, **k):
        self.generate_calls.append((text, voice_id))
        if FakeTTS.audio is None:
            raise AssertionError("real audio generation is forbidden in R0 tests")
        return FakeTTS.audio, {"characters_billed": len(text)}


def make_mp3(frames: int = 8) -> bytes:
    """A syntactically valid MPEG-1 Layer III stream (no real speech)."""
    return (bytes([0xFF, 0xFB, 0x90, 0x00]) + bytes(413)) * frames


class DialogRecorder:
    """Scoped replacement of the tkinter message boxes (records every call)."""

    def __init__(self, ask_answers=True):
        self.events: list = []
        self.ask_answers = ask_answers

    def _answer(self):
        if isinstance(self.ask_answers, list):
            return self.ask_answers.pop(0) if self.ask_answers else False
        return bool(self.ask_answers)

    def kinds(self):
        return [e[0] for e in self.events]

    @contextlib.contextmanager
    def active(self):
        from tkinter import messagebox

        def make(kind):
            def fake(title="", message="", **kwargs):
                self.events.append((kind, str(title), str(message)))
                return self._answer() if kind == "askyesno" else None
            return fake
        with contextlib.ExitStack() as stack:
            for kind in ("showinfo", "showwarning", "showerror", "askyesno"):
                stack.enter_context(mock.patch.object(messagebox, kind, make(kind)))
            yield self


class FakeInputDialog:
    """Scoped stand-in for customtkinter.CTkInputDialog (answers consumed in order)."""

    def __init__(self, answers):
        self.answers, self.asked = list(answers), []

    def factory(self):
        outer = self

        class _Dialog:
            def __init__(self, text="", title="", **kwargs):
                outer.asked.append((title, text))

            def get_input(self):
                return outer.answers.pop(0) if outer.answers else None
        return _Dialog


@contextlib.contextmanager
def qt_dialog_driver(callback):
    """Run a PySide6 modal dialog without a human: `exec` calls callback(dialog)."""
    from PySide6.QtWidgets import QDialog

    def fake_exec(self, *args, **kwargs):
        callback(self)
        return self.result()
    with mock.patch.object(QDialog, "exec", fake_exec):
        yield


# ----------------------------------------------------------------------------- disposable env
def _copy_ignore(src_root: Path):
    src_root = Path(src_root)

    def ignore(directory, names):
        skipped = set()
        rel_dir = Path(directory).relative_to(src_root).as_posix()
        for name in names:
            if name in COPY_EXCLUDE_NAMES or "backup" in name.lower() or name.endswith(".pyc"):
                skipped.add(name)
                continue
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            if rel in COPY_EXCLUDE_REL:
                skipped.add(name)
        return skipped
    return ignore


class AppEnv:
    """Disposable copy of the project + a fresh import of `main` from that copy."""

    MUTABLE = ["engine/provider_settings.json", "engine/connection_profiles.json"]

    def __init__(self, stub_keys=("elevenlabs_io",)):
        self.stub_keys = tuple(stub_keys)
        self.secret_store: dict = {}
        self.secret_calls: list = []
        self.app = None
        self.main = None

    # -- lifecycle
    def start(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="r0_"))
        self.root = self.tmp / "Moalimi_Studio"
        shutil.copytree(PROJECT_ROOT, self.root, ignore=_copy_ignore(PROJECT_ROOT))
        self._apply_fixtures()
        self._snapshot_pristine()

        self._cwd = os.getcwd()
        self._sys_path = list(sys.path)
        self._env_backup = {k: os.environ.get(k) for k in
                            ("PYTHONPATH", "R0_STUB_KEYS", "R0_STUB_KEY_VALUE",
                             "GR_NET_BLOCK_LOG", "PYTHONDONTWRITEBYTECODE")}
        self._dont_write = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        self._saved_modules = {k: v for k, v in sys.modules.items()
                               if k.split(".")[0] in ("main", "engine", "services")}
        for k in self._saved_modules:
            sys.modules.pop(k, None)

        self.net_log = self.tmp / "network_blocks.log"
        child_dir = self.tmp / "child_site"
        child_dir.mkdir()
        (child_dir / "sitecustomize.py").write_text(
            NET_GUARD_SOURCE + CHILD_STUB_SOURCE, encoding="utf-8")
        existing = os.environ.get("PYTHONPATH", "")
        os.environ["PYTHONPATH"] = str(child_dir) + (os.pathsep + existing if existing else "")
        os.environ["R0_STUB_KEYS"] = ",".join(self.stub_keys)
        os.environ["R0_STUB_KEY_VALUE"] = DUMMY_KEY
        os.environ["GR_NET_BLOCK_LOG"] = str(self.net_log)
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

        self._guard_ns = {"__name__": "r0_net_guard"}
        exec(compile(NET_GUARD_SOURCE, "<r0-net-guard>", "exec"), self._guard_ns)

        os.chdir(self.root)
        sys.path.insert(0, str(self.root))
        self._install_secret_stub()
        spec = importlib.util.spec_from_file_location("main", self.root / "main.py")
        self.main = importlib.util.module_from_spec(spec)
        sys.modules["main"] = self.main
        spec.loader.exec_module(self.main)
        return self

    def stop(self):
        if self.app is not None:
            with contextlib.suppress(Exception):
                for pending in self.app.tk.splitlist(self.app.tk.call("after", "info")):
                    self.app.tk.call("after", "cancel", pending)    # keeps Tcl commands intact
            with contextlib.suppress(Exception):
                self.app.destroy()
            self.app = None
            # A stale default root would silently bind the next app's StringVars to the
            # old Tcl interpreter (order-dependent failures).
            import tkinter
            tkinter._default_root = None
        with contextlib.suppress(Exception):
            self._guard_ns["uninstall"]()
        for k in [k for k in sys.modules if k.split(".")[0] in ("main", "engine", "services")]:
            sys.modules.pop(k, None)
        sys.modules.update(self._saved_modules)
        sys.path[:] = self._sys_path
        os.chdir(self._cwd)
        sys.dont_write_bytecode = self._dont_write
        for k, v in self._env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- helpers
    def _install_secret_stub(self):
        stub = types.ModuleType("engine.secure_storage")
        env = self

        def save_secret(provider_id, secret):
            env.secret_calls.append(("save", provider_id))
            env.secret_store[provider_id] = secret

        def load_secret(provider_id):
            return env.secret_store.get(provider_id)

        def delete_secret(provider_id):
            env.secret_calls.append(("delete", provider_id))
            return env.secret_store.pop(provider_id, None) is not None
        stub.save_secret, stub.load_secret, stub.delete_secret = save_secret, load_secret, delete_secret
        sys.modules["engine.secure_storage"] = stub

    def _apply_fixtures(self):
        """Settings, profiles and curriculum come from the frozen fixtures, so results do
        not depend on the owner's current data."""
        if not FIXTURES_DIR.is_dir():
            raise AssertionError("tests/golden/fixtures is missing")
        for rel in self.MUTABLE:
            shutil.copy2(FIXTURES_DIR / rel, self.root / rel)
        shutil.rmtree(self.root / "_test_curriculum", ignore_errors=True)
        shutil.copytree(FIXTURES_DIR / "_test_curriculum", self.root / "_test_curriculum")

    def _snapshot_pristine(self):
        self.pristine = self.tmp / "pristine"
        self.pristine.mkdir()
        for rel in self.MUTABLE:
            dst = self.pristine / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.root / rel, dst)
        shutil.copytree(self.root / "_test_curriculum", self.pristine / "_test_curriculum")

    def reset_state(self):
        """Back to the pristine copy: settings, profiles, curriculum, secrets, outputs."""
        for rel in self.MUTABLE:
            shutil.copy2(self.pristine / rel, self.root / rel)
        shutil.rmtree(self.root / "_test_curriculum", ignore_errors=True)
        shutil.copytree(self.pristine / "_test_curriculum", self.root / "_test_curriculum")
        for rel in ("test_audio", "engine/test_output"):
            shutil.rmtree(self.root / rel, ignore_errors=True)
        self.secret_store.clear()
        self.secret_calls.clear()
        FakeTTS.instances.clear()
        FakeTTS.audio = None
        if self.app is not None:
            self.app.provider_manager.reload()      # it keeps the settings in memory

    def start_app(self):
        import tkinter
        tkinter._default_root = None
        self.app = self.main.MoalimiStudio()
        self.app.update()
        if tkinter._default_root is not self.app:
            raise AssertionError("the application window is not the Tk default root")
        return self.app

    @property
    def network_attempts(self) -> int:
        try:
            return len(self.net_log.read_text(encoding="utf-8").splitlines())
        except OSError:
            return 0

    def read_json(self, rel):
        return json.loads((self.root / rel).read_text(encoding="utf-8-sig"))

    def settings(self):
        return self.read_json("engine/provider_settings.json")

    def profiles(self):
        return self.read_json("engine/connection_profiles.json")


# ----------------------------------------------------------------------------- Tk helpers
def walk(widget):
    yield widget
    for child in widget.winfo_children():
        yield from walk(child)


def pump(app, seconds=0.3, condition=None):
    end = time.time() + seconds
    while time.time() < end:
        app.update()
        time.sleep(0.02)
        if condition is not None and condition():
            return True
    return condition() if condition is not None else True


def buttons(root, text=None, contains=None):
    import customtkinter as ctk
    found = []
    for w in walk(root):
        if isinstance(w, ctk.CTkButton):
            label = str(w.cget("text"))
            if (text is None or label == text) and (contains is None or contains in label):
                found.append(w)
    return found


def entries(root, placeholder=None):
    import customtkinter as ctk
    return [w for w in walk(root) if isinstance(w, ctk.CTkEntry)
            and (placeholder is None or str(w.cget("placeholder_text")) == placeholder)]


def option_menus(root):
    import customtkinter as ctk
    return [w for w in walk(root) if isinstance(w, ctk.CTkOptionMenu)]


def toplevels(app):
    import customtkinter as ctk
    return [w for w in app.winfo_children() if isinstance(w, ctk.CTkToplevel)]


# ----------------------------------------------------------------------------- child runs
def run_child(command, cwd, env=None, timeout=180):
    proc = subprocess.run(command, cwd=str(cwd), env=env or os.environ.copy(), text=True,
                          capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
    return proc.returncode, proc.stdout + proc.stderr


def main_source_path(root=None) -> Path:
    return Path(root or PROJECT_ROOT) / "main.py"


# ----------------------------------------------------------------------------- real project guard
REAL_DATA_PATHS = ["content", "_test_curriculum", "engine/audio", "engine/sonex_output", "test_audio",
                   "engine/test_output", "engine/secrets", "engine/provider_settings.json",
                   "engine/connection_profiles.json", "engine/audio_fixes.json", "main.py"]


def real_project_snapshot() -> dict:
    """Fingerprint of everything the tests must never modify in the REAL project folder."""
    snap = {}
    for rel in REAL_DATA_PATHS:
        path = PROJECT_ROOT / rel
        if path.is_file():
            snap[rel] = normalized_sha256(path)
        elif path.is_dir():
            for sub, digest in tree_hashes(path, skip_names=("__pycache__",)).items():
                snap[f"{rel}/{sub}"] = digest
    return snap


class RealProjectGuard:
    """Use in setUpModule/tearDownModule: proves a test module left the real project untouched."""

    def __init__(self):
        self.before = real_project_snapshot()

    def assert_untouched(self):
        after = real_project_snapshot()
        changed = sorted(k for k in set(self.before) | set(after) if self.before.get(k) != after.get(k))
        assert not changed, f"the real project was modified by the tests: {changed[:5]}"


# ----------------------------------------------------------------------------- freezing
def golden_hashes() -> dict:
    """EOL-normalised SHA-256 of every golden file and fixture (frozen.json excluded)."""
    return {p.relative_to(GOLDEN_DIR).as_posix():
            hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            for p in sorted(GOLDEN_DIR.rglob("*")) if p.is_file() and p.name != "frozen.json"}

def freeze_goldens() -> None:
    """One-time: write golden/frozen.json (SHA-256 of every golden file + baseline facts).
    Refuses to run if frozen.json already exists, so the baseline can never be re-frozen
    by accident:   python -B tests/r0_support.py --freeze"""
    target = GOLDEN_DIR / "frozen.json"
    if target.exists():
        raise SystemExit("frozen.json already exists: goldens are frozen (delete it deliberately "
                         "only with the project owner's approval)")
    files = golden_hashes()
    data = {
        "purpose": "R0 golden files recorded from the BASELINE (pre-refactoring) version",
        "baseline_main_py_normalized_sha256": normalized_sha256(PROJECT_ROOT / "main.py"),
        "golden_file_sha256": files,
    }
    target.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("frozen:", len(files), "golden files")


if __name__ == "__main__":
    if "--freeze" in sys.argv:
        freeze_goldens()
    else:
        print(__doc__)
