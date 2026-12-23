# -*- coding: utf-8 -*-
"""R0 - READ-ONLY path manifest of the CURRENT version, to run on the real Windows project.

    cd C:\\project\\Moalimi_Studio
    .venv\\Scripts\\python.exe -X utf8 -B tests\\r0_windows_paths_manifest.py

Guarantees enforced and checked: no network, no file written inside the project, no process
launched, no API key read. The manifest is written to the TEMP folder (or --out, which must
be outside the project). Expected result: 13 PASS, 0 FAIL."""

import sys

sys.dont_write_bytecode = True

import argparse
import builtins
import io
import json
import os
import platform
import subprocess
import tempfile
from pathlib import Path

import r0_support as S

EXPECTED_CHECKS = 13
PATH_FIELDS = ("root", "content_dir", "output_dir", "script", "level", "subject",
               "provider_id", "voice_arg", "extra_args")
REQUIRED_PROVIDERS = ("nutq", "sonex", "elevenlabs_io")

results = []


def check(cid, name, ok, detail=""):
    results.append({"id": cid, "name": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("[PASS] " if ok else "[FAIL] ") + f"{cid} {name}" + (f"  ->  {detail}" if detail and not ok else ""))


def inside(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError, TypeError):
        return False


def install_write_and_process_guards(root, writes, launches):
    """Refuse writes inside the project (outside .venv) and refuse to start any process."""
    venv = root / ".venv"
    original_open = builtins.open

    def scoped(path):
        if isinstance(path, int):
            return False
        p = Path(os.fspath(path))
        p = p if p.is_absolute() else Path.cwd() / p
        return inside(p, root) and not inside(p, venv)

    def guarded_open(file, mode="r", *a, **k):
        if any(c in str(mode) for c in "wax+") and scoped(file):
            writes.append(f"open {mode} {file}")
            raise PermissionError("write refused by the read-only manifest script")
        return original_open(file, mode, *a, **k)

    builtins.open = guarded_open
    io.open = guarded_open
    for name in ("replace", "rename", "remove", "unlink", "mkdir", "rmdir"):
        original = getattr(os, name)

        def wrapper(*a, _orig=original, _name=name, **k):
            if any(scoped(x) for x in a if isinstance(x, (str, bytes, os.PathLike))):
                writes.append(f"os.{_name} {a}")
                raise PermissionError("write refused by the read-only manifest script")
            return _orig(*a, **k)
        setattr(os, name, wrapper)

    def refuse(*a, **k):
        launches.append(str(a[0] if a else k.get("args"))[:200])
        raise RuntimeError("process launch refused by the read-only manifest script")
    subprocess.Popen = refuse


def normalise(root, value):
    text = str(value)
    for r in {str(root), str(root.resolve())}:
        text = text.replace(r, "<ROOT>")
    return text.replace(sys.executable, "<python>").replace("\\", "/")


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Read-only path manifest (R0).")
    ap.add_argument("--project", default=str(S.PROJECT_ROOT))
    ap.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "r0_windows_paths_manifest.json"))
    args = ap.parse_args()
    root = Path(args.project).resolve()
    out = Path(args.out).resolve()
    if inside(out, root):
        print("--out must be outside the project folder.")
        return 2
    S.PROJECT_ROOT = root
    print(f"Project: {root}\nPython : {platform.python_version()}  ({sys.platform})\nMode   : READ-ONLY, offline")

    def snapshot():
        data = S.real_project_snapshot()
        for rel in S.PROTECTED_FILES:
            if (root / rel).is_file():
                data[rel] = S.normalized_sha256(root / rel)
        return data

    before = snapshot()
    work = Path(tempfile.mkdtemp(prefix="r0_manifest_"))
    os.environ["GR_NET_BLOCK_LOG"] = str(work / "net.log")
    guard_ns = {"__name__": "r0_guard"}
    exec(compile(S.NET_GUARD_SOURCE, "<r0-net-guard>", "exec"), guard_ns)
    writes, launches, key_reads = [], [], []
    install_write_and_process_guards(root, writes, launches)

    main_py = root / "main.py"
    manifest = {"platform": sys.platform, "project_root": str(root)}

    golden = S.load_golden("paths_manifest")
    sites = S.file_expression_sites(main_py, root)
    manifest["file_sites"] = sites
    manifest["file_sites_absolute"] = [str((root / s["value_relative_to_root"]).resolve()) for s in sites]
    check("W1", "the Path(__file__) expressions give the golden values", sites == golden["file_sites"],
          [s for s in sites if s not in golden["file_sites"]][:2])
    check("W2", "the cwd-relative curriculum literal is unchanged",
          S.cwd_relative_literals(main_py) == golden["cwd_relative_literals"])
    os.chdir(tempfile.gettempdir())
    check("W3", "same values from another working directory", S.file_expression_sites(main_py, root) == sites)
    check("W4", "every expression resolves inside the project",
          all(not s["value_relative_to_root"].startswith("<outside") for s in sites))

    os.chdir(root)
    sys.path.insert(0, str(root))
    matrix, problems, app = {}, [], None
    try:
        import importlib.util
        import engine.provider_manager as pm_module

        def no_keys(provider_id):
            key_reads.append(provider_id)
            raise RuntimeError("reading API keys is not allowed in this script")
        pm_module.load_secret = no_keys

        spec = importlib.util.spec_from_file_location("main", main_py)
        module = importlib.util.module_from_spec(spec)
        sys.modules["main"] = module
        spec.loader.exec_module(module)
        app = module.MoalimiStudio()
        app.update()
        app.navigate("G\u00e9n\u00e9ration audio")
        app.update()
        golden_matrix = S.load_golden("audio_config_matrix")
        for key, expected in sorted(golden_matrix.items()):
            pid, level, subject, selection = key.split("|")
            if selection != "explicit_voice":
                continue
            try:
                label = next(l for l, v in app._audio_level_options.items() if v == level)
                app._audio_level_menu.set(label)
                app._on_audio_level_changed(label)
                label = next(l for l, v in app._audio_subject_options.items() if v == subject)
                app._audio_subject_menu.set(label)
                app._on_audio_subject_changed(label)
                label = next(l for l, v in app._audio_provider_options.items() if v == pid)
                app._audio_provider_menu.set(label)
                app._on_audio_provider_changed(label)
                default = app.provider_manager.get_default_voice(pid)
                voice = default["voice_id"] if default and default.get("enabled", True) else next(
                    v["voice_id"] for v in app.provider_manager.list_voices(pid) if v.get("enabled", True))
                app._audio_voice_menu.set(next(l for l, v in app._audio_voice_options.items() if v == voice))
                cfg = app._get_audio_generation_config()
                view = {k: ([normalise(root, x) for x in v] if isinstance(v, list) else normalise(root, v))
                        for k, v in cfg.items()}
                matrix[key] = view
                wrong = [f for f in PATH_FIELDS if view.get(f) != expected.get(f)]
                if wrong:
                    problems.append(f"{key}: differs in {wrong}")
            except Exception as exc:
                problems.append(f"{key}: {type(exc).__name__}: {exc}")
    except Exception as exc:
        problems.append(f"{type(exc).__name__}: {exc}")
    finally:
        if app is not None:
            try:
                app.destroy()
            except Exception:
                pass
    manifest["config_matrix"] = matrix
    covered = {k.split("|")[0] for k in matrix}
    check("W5", "engine paths/commands for nutq, sonex and elevenlabs_io match the golden matrix",
          not problems and set(REQUIRED_PROVIDERS) <= covered, "; ".join(problems[:3]) or f"covered={covered}")

    golden_code = S.load_golden("protected_files")
    actual_code = {rel: S.normalized_sha256(root / rel) for rel in S.PROTECTED_FILES if (root / rel).exists()}
    check("W6", "protected source files equal the baseline", actual_code == golden_code,
          sorted(k for k in set(actual_code) | set(golden_code) if actual_code.get(k) != golden_code.get(k)))
    frozen = S.load_golden("frozen")
    check("W7", "main.py is the baseline version the goldens were recorded from",
          S.normalized_sha256(main_py) == frozen["baseline_main_py_normalized_sha256"])

    after = snapshot()
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    check("W8", "no project file changed while the script ran", not changed, changed[:5])
    net_log = work / "net.log"
    attempts = len(net_log.read_text(encoding="utf-8").splitlines()) if net_log.exists() else 0
    check("W9", "zero network attempts", attempts == 0, attempts)
    check("W10", "zero write attempts inside the project", not writes, writes[:3])
    risky = [c for c in launches if "python" in c.lower() or ".py" in c]
    for c in launches:
        if c not in risky:
            print("[NOTE] refused an unrelated helper command: " + c[:120])
    manifest["refused_commands"] = launches
    check("W11", "no Python/engine process was launched (every launch attempt is refused)",
          not risky, risky[:2])
    check("W12", "no API key was read", not key_reads, key_reads)
    check("W13", "the manifest file is outside the project", not inside(out, root))

    failed = [r for r in results if not r["ok"]]
    if len(results) != EXPECTED_CHECKS:
        print(f"[FAIL] expected {EXPECTED_CHECKS} checks, ran {len(results)}")
    manifest["checks"] = results
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSUMMARY: {len(results) - len(failed)} passed, {len(failed)} failed "
          f"(expected {EXPECTED_CHECKS} passed)\nManifest written to: {out}")
    return 0 if not failed and len(results) == EXPECTED_CHECKS else 1


if __name__ == "__main__":
    sys.exit(main())
