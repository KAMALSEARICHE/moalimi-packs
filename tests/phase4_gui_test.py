# GUI test harness for Phase 4. Usage: python gui_phase4.py <project_copy> <variant: patched|baseline> <out.json>
import sys, os, json, time, copy
from pathlib import Path
root = Path(sys.argv[1]); variant = sys.argv[2]; out_path = sys.argv[3]
os.chdir(root); sys.path.insert(0, str(root))
KEY = "DUMMY-GUI-TEST-KEY-12345"
R = {"variant": variant, "checks": [], "data": {}}
dialogs = []

def check(name, cond, detail=""):
    R["checks"].append({"name": name, "ok": bool(cond), "detail": str(detail)[:400]})
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(detail)[:200]) if (detail and not cond) else ""))

from tkinter import messagebox
for n in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, n, lambda title, message, _n=n, **k: dialogs.append((_n, title, message)))
def ask(title, message, **k):
    dialogs.append(("askyesno", title, message)); return False
messagebox.askyesno = ask

import importlib.util
spec = importlib.util.spec_from_file_location("main", root / "main.py")
main = importlib.util.module_from_spec(spec); spec.loader.exec_module(main)
import customtkinter as ctk

app = main.MoalimiStudio()
def walk(w):
    yield w
    for c in w.winfo_children():
        yield from walk(c)
def pump(cond, timeout=90):
    t = time.time()
    while time.time() - t < timeout:
        app.update()
        if cond(): return True
        time.sleep(0.05)
    return False
def settle():
    for _ in range(5): app.update()

settings_path = root / "engine" / "provider_settings.json"
def disk_engine(pid):
    return json.loads(settings_path.read_text(encoding="utf-8"))["providers"][pid].get("engine")

def card_widgets(pid):
    app.navigate("Fournisseurs"); settle()
    buttons = [w for w in walk(app.content) if isinstance(w, ctk.CTkButton) and w.cget("text") == "Enregistrer le moteur"]
    idx = list(app.provider_manager.list_providers()).index(pid)
    btn = buttons[idx]; card = btn.master
    chk = [w for w in walk(card) if isinstance(w, ctk.CTkCheckBox) and str(w.cget("text")).startswith("Activer le moteur")][0]
    menus = [w for w in walk(card) if isinstance(w, ctk.CTkOptionMenu) and list(w.cget("values")) == ["python_script", "universal_api"]]
    return btn, chk, (menus[0] if menus else None)

def ui_save_engine(pid, etype, enabled):
    btn, chk, menu = card_widgets(pid)
    if menu is not None: menu.set(etype)
    chk.select() if enabled else chk.deselect()
    dialogs.clear(); btn.invoke(); settle()
    return list(dialogs)

def log_text(): return app._audio_generation_log.get("1.0", "end")
def run_dry(pid, voice_id, level="year2"):
    app.navigate("G\u00e9n\u00e9ration audio"); settle()
    label = next(l for l, p in app._audio_provider_options.items() if p == pid)
    app._audio_provider_menu.set(label); app._on_audio_provider_changed(label)
    vlabel = next((l for l, v in app._audio_voice_options.items() if v == voice_id), None)
    if vlabel: app._audio_voice_menu.set(vlabel)
    dialogs.clear()
    app._start_audio_generation(dry_run=True)
    started = app._audio_task_running
    if started:
        pump(lambda: not app._audio_task_running)
    settle()
    return {"started": started, "log": log_text(), "status": app._audio_generation_status.cget("text"),
            "dry_state": app._audio_generation_dry_button.cget("state"),
            "run_state": app._audio_generation_run_button.cget("state"), "dialogs": list(dialogs)}

# S1 launch / pages
for page in ("Tableau de bord", "Fournisseurs", "G\u00e9n\u00e9ration audio", "Voix"):
    try:
        app.navigate(page); settle(); check("navigate " + page, True)
    except Exception as e:
        check("navigate " + page, False, repr(e))

before = json.loads(settings_path.read_text(encoding="utf-8"))["providers"]
R["data"]["engine_before"] = {k: v.get("engine") for k, v in before.items()}

# S2 python_script engines saved through the real UI keep their exact config
for pid in ("nutq", "sonex"):
    orig = copy.deepcopy(before[pid]["engine"])
    d = ui_save_engine(pid, "python_script", True)
    check(f"save python_script via UI ({pid}) -> engine unchanged", disk_engine(pid) == orig, disk_engine(pid))
    check(f"save python_script via UI ({pid}) -> success dialog", any(x[0] == "showinfo" for x in d), d)

if variant == "patched":
    # S3 universal_api save + re-read
    d = ui_save_engine("elevenlabs_io", "universal_api", True)
    eng = disk_engine("elevenlabs_io")
    check("save universal_api via UI -> stored on disk", eng == {"enabled": True, "type": "universal_api"}, eng)
    from engine.provider_manager import ProviderManager
    check("universal_api re-read by a fresh ProviderManager",
          ProviderManager(settings_path).get_engine_config("elevenlabs_io") == {"enabled": True, "type": "universal_api"})
    btn, chk, menu = card_widgets("elevenlabs_io")
    check("UI shows universal_api after re-read", menu.get() == "universal_api" and chk.get() == 1, (menu.get(), chk.get()))
    # S3b saving again does NOT turn it into python_script
    d = ui_save_engine("elevenlabs_io", "universal_api", True)
    check("second save keeps universal_api (no python_script conversion)", disk_engine("elevenlabs_io")["type"] == "universal_api")
    # S3c disabling keeps the type
    ui_save_engine("elevenlabs_io", "universal_api", False)
    check("disabled universal engine keeps its type", disk_engine("elevenlabs_io") == {"enabled": False, "type": "universal_api"}, disk_engine("elevenlabs_io"))
    ui_save_engine("elevenlabs_io", "universal_api", True)
    # S3d validation: empty endpoint refuses to enable
    pm = app.provider_manager
    prof = pm.get_connection_profile("ondoku"); saved = copy.deepcopy(prof)
    prof["endpoint"] = ""; pm.set_connection_profile("ondoku", prof)
    d = ui_save_engine("ondoku", "universal_api", True)
    check("universal_api refused when connection endpoint is empty", any(x[0] == "showwarning" for x in d) and not (disk_engine("ondoku") or {}).get("type") == "universal_api", (d, disk_engine("ondoku")))
    pm.set_connection_profile("ondoku", saved)
    # unknown extra engine keys are preserved
    e = pm.get_engine_config("elevenlabs_io"); e["verification"] = {"audio": "pending"}; pm.set_engine_config("elevenlabs_io", e)
    ui_save_engine("elevenlabs_io", "universal_api", True)
    check("extra engine metadata preserved on save", disk_engine("elevenlabs_io").get("verification") == {"audio": "pending"})
    e = pm.get_engine_config("elevenlabs_io"); e.pop("verification"); pm.set_engine_config("elevenlabs_io", e)

# S4 Audio Generation page: provider list
app.navigate("G\u00e9n\u00e9ration audio"); settle()
labels = list(app._audio_provider_options)
R["data"]["provider_labels"] = labels
R["data"]["selected_default"] = app._audio_provider_menu.get()
if variant == "patched":
    ready = [l for l in labels if "Sans moteur" not in l]
    check("ready providers listed first, others tagged 'Sans moteur'",
          labels[:len(ready)] == ready and all("Sans moteur" in l for l in labels[len(ready):]), labels)
    check("ElevenLabs (universal_api) listed as ready", any("elevenlabs_io" in l and "Sans moteur" not in l for l in labels), labels)
    check("providers without engine tagged", all("Sans moteur" in l for l in labels if ("ondoku" in l or "chatgpt" in l)), labels)
    check("default selection is a ready provider (sonex)", "sonex" in app._audio_provider_menu.get() and "Sans moteur" not in app._audio_provider_menu.get(), app._audio_provider_menu.get())

    # S5 config for ElevenLabs
    label = next(l for l, p in app._audio_provider_options.items() if p == "elevenlabs_io")
    app._audio_provider_menu.set(label); app._on_audio_provider_changed(label)
    vlabel = next(l for l, v in app._audio_voice_options.items() if v == "qIEmD8sfi4dghtzs0qfd")
    app._audio_voice_menu.set(vlabel)
    cfg = app._get_audio_generation_config()
    check("config: runner is generic_runner.py", Path(cfg["script"]).name == "generic_runner.py", cfg["script"])
    check("config: provider/voice passed", cfg["extra_args"] == ["--provider-id", "elevenlabs_io"] and cfg["voice_arg"] == "--voice-id" and cfg["voice_id"] == "qIEmD8sfi4dghtzs0qfd", cfg)
    check("config: no key material", KEY not in json.dumps(cfg, default=str))

    # S6 dry-run from the UI (ElevenLabs)
    r = run_dry("elevenlabs_io", "qIEmD8sfi4dghtzs0qfd")
    R["data"]["dry_elevenlabs"] = r
    L = r["log"]
    check("UI dry-run ElevenLabs: started and finished OK", r["started"] and "Termin\u00e9 avec succ\u00e8s" in r["status"], r["status"])
    check("command logged with provider and voice ids", "generic_runner.py" in L and "--provider-id elevenlabs_io" in L and "--voice-id qIEmD8sfi4dghtzs0qfd" in L and "--dry-run" in L, L[:500])
    from engine.audio_jobs import build_jobs
    _i, _jobs = build_jobs("year2", "arabic", content_dir=str(app.curriculum_service.content_dir))
    exp_jobs, exp_chars = len(_jobs), sum(len(t) for _, t in _jobs)
    R["data"]["expected_jobs_chars"] = [exp_jobs, exp_chars]
    check("log shows dry-run summary (jobs/chars/output) matching the GUI curriculum",
          f"\u0639\u062f\u062f \u0627\u0644\u0645\u0647\u0627\u0645 \u0627\u0644\u0645\u062d\u062f\u062f\u0629: {exp_jobs} \u0645\u0646 \u0623\u0635\u0644 {exp_jobs}" in L
          and f"\u0625\u062c\u0645\u0627\u0644\u064a \u0627\u0644\u0623\u062d\u0631\u0641: {exp_chars}" in L and "test_output" in L, (exp_jobs, exp_chars, L[-500:]))
    check("no API key in command or log", KEY not in L)
    check("buttons re-enabled after run", r["dry_state"] == "normal" and r["run_state"] == "normal", r)
    check("no output folder created by dry-run", not (root / "engine" / "test_output" / "elevenlabs_io_year2_arabic").exists())

    # S7 dry-run failure path: key missing -> exit code 1 shown properly
    os.environ["GUI_TEST_KEYS"] = ""
    r = run_dry("elevenlabs_io", "qIEmD8sfi4dghtzs0qfd"); os.environ["GUI_TEST_KEYS"] = "elevenlabs_io,ondoku,chatgpt"
    check("UI dry-run with missing key: status shows failure code 1", "code 1" in r["status"], r["status"])
    check("missing-key message visible in log", "\u0645\u0641\u062a\u0627\u062d" in r["log"], r["log"][-300:])
    check("buttons re-enabled after failure", r["dry_state"] == "normal" and r["run_state"] == "normal")

    # S8 provider without engine
    r = run_dry("ondoku", None)
    check("'Sans moteur' provider: error dialog, no process started", (not r["started"]) and any(x[0] == "showerror" for x in r["dialogs"]), r["dialogs"])

    # S9 real generation is guarded by confirmation -> declined -> nothing runs
    label = next(l for l, p in app._audio_provider_options.items() if p == "elevenlabs_io")
    app._audio_provider_menu.set(label); app._on_audio_provider_changed(label)
    app._audio_voice_menu.set(next(l for l, v in app._audio_voice_options.items() if v == "qIEmD8sfi4dghtzs0qfd"))
    dialogs.clear(); app._start_audio_generation(dry_run=False); settle()
    check("real generation asks confirmation; declined -> no process", any(x[0] == "askyesno" for x in dialogs) and not app._audio_task_running)
    check("no audio folder created", not (root / "engine" / "test_output" / "elevenlabs_io_year2_arabic").exists())

# S10 regression: python_script dry-runs from the UI (nutq, sonex)
for pid in ("nutq", "sonex"):
    voice = next((v["voice_id"] for v in app.provider_manager.list_voices(pid) if v.get("is_default")), None)
    r = run_dry(pid, voice)
    R["data"]["dry_" + pid] = r
    check(f"UI dry-run {pid}: finished OK", r["started"] and "Termin\u00e9 avec succ\u00e8s" in r["status"], (r["status"], r["log"][-300:]))
    check(f"{pid}: command has no generic_runner / provider-id", "generic_runner" not in r["log"] and "--provider-id" not in r["log"])

R["data"]["settings_nutq_sonex_after"] = {k: json.loads(settings_path.read_text(encoding="utf-8"))["providers"][k] for k in ("nutq", "sonex")}

# S11 startup: mainloop starts and stops cleanly
app.after(300, app.destroy); app.mainloop()
check("mainloop starts and exits cleanly", True)

json.dump(R, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
print("TOTAL:", len(R["checks"]), "FAILED:", sum(1 for c in R["checks"] if not c["ok"]))
