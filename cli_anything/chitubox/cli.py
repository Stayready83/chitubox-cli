"""chitubox-cli: control CHITUBOX from the command line so any AI agent can drive it.

Methods, in order of preference:
  1. Profile files (.cfgx JSON): read/write every resin + printer setting, no GUI.
  2. UI Automation by element name + CHITUBOX's log for verification (no screenshots).
  3. Keyboard shortcuts.
  4. Window-anchored clicks for the few panels UIA cannot see.

All output is JSON (one object per command). Exit code 0 = ok, 1 = error.
Safety: anything that reaches a physical printer is refused without --allow-machine.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import sys
import time
from pathlib import Path

from . import applog, cfgx

ui = None  # imported lazily; profile commands work without pywinauto


def _ui():
    global ui
    if ui is None:
        from . import ui as _u
        _u.dpi_aware()
        ui = _u
    return ui


def out(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=None if os.environ.get("CHITU_COMPACT") else 2, default=str))


def parse_assign(items):
    d = {}
    for it in items or []:
        if "=" not in it:
            raise ValueError(f"Expected KEY=VALUE, got '{it}'")
        k, v = it.split("=", 1)
        d[k.strip()] = v
    return d


def require_closed(force: bool):
    if force:
        return
    try:
        if _ui().running():
            raise RuntimeError("CHITUBOX is running and may overwrite profile files when it saves/exits. "
                               "Close it first (command: quit) or pass --force.")
    except ImportError:
        pass


# --------------------------------------------------------------------------- profile commands

def cmd_printers(a):
    return dict(printers=[cfgx.printer_summary(f) for f in cfgx.profile_files()])


def cmd_profiles(a):
    path = cfgx.find_printer(a.printer)
    d = cfgx.load(path)
    mat = cfgx._material(d)
    cur = mat.get("current_slice", 0)
    names = [dict(index=i, name=s["name"], active=(i == cur),
                  layer_height=s["print"]["layerheight"]["currentvalue"],
                  exposure=s["print"]["normalexposuretime"]["currentvalue"])
             for i, s in enumerate(mat["slice"])]
    if a.grep:
        names = [n for n in names if a.grep.lower() in n["name"].lower()]
    for n in names:
        n["layer_height"] = round(n["layer_height"], 3)
        n["exposure"] = round(n["exposure"], 3)
    return dict(printer=cfgx.printer_summary(path, d)["machine"], profiles=names)


def cmd_profile_info(a):
    path = cfgx.find_printer(a.printer)
    d = cfgx.load(path)
    i, s = cfgx.find_slice(d, a.profile)
    keys = None if a.all or a.grep else cfgx.SUMMARY_KEYS
    rows = cfgx.setting_rows(s, keys)
    if a.grep:
        g = a.grep.lower()
        rows = [r for r in rows if g in r["key"].lower() or g in (r["name"] or "").lower()]
    if a.values:
        rows = {r["key"]: r["value"] for r in rows}
    return dict(printer=cfgx.printer_summary(path, d)["machine"], profile=s["name"], index=i, settings=rows)


def cmd_profile_set(a):
    require_closed(a.force)
    path = cfgx.find_printer(a.printer)
    d = cfgx.load(path)
    i, s = cfgx.find_slice(d, a.profile)
    changes = cfgx.apply_settings(s, parse_assign(a.assign))
    if a.activate:
        cfgx.set_active(d, i)
    if a.dry_run:
        return dict(dry_run=True, profile=s["name"], changes=changes)
    bak = cfgx.save(path, d, backup=not a.no_backup)
    # read back to verify
    s2 = cfgx.find_slice(cfgx.load(path), i)[1]
    verify = {c["key"]: cfgx.setting_rows(s2, [c["key"]])[0]["value"] for c in changes}
    return dict(profile=s["name"], index=i, changes=changes, verified=verify, backup=str(bak) if bak else None)


def cmd_profile_copy(a):
    require_closed(a.force)
    path = cfgx.find_printer(a.printer)
    d = cfgx.load(path)
    i, s = cfgx.find_slice(d, a.source)
    j = cfgx.duplicate_slice(d, i, a.name)
    changes = cfgx.apply_settings(cfgx._material(d)["slice"][j], parse_assign(a.set))
    if a.activate:
        cfgx.set_active(d, j)
    bak = cfgx.save(path, d)
    return dict(created=a.name, index=j, from_profile=s["name"], changes=changes, active=a.activate,
                backup=str(bak))


def cmd_profile_activate(a):
    require_closed(a.force)
    path = cfgx.find_printer(a.printer)
    d = cfgx.load(path)
    i, s = cfgx.find_slice(d, a.profile)
    cfgx.set_active(d, i)
    bak = cfgx.save(path, d)
    return dict(active=s["name"], index=i, backup=str(bak))


def cmd_profile_delete(a):
    require_closed(a.force)
    if not a.yes:
        raise RuntimeError("profile-delete needs --yes")
    path = cfgx.find_printer(a.printer)
    d = cfgx.load(path)
    i, _ = cfgx.find_slice(d, a.profile)
    name = cfgx.delete_slice(d, i)
    bak = cfgx.save(path, d)
    return dict(deleted=name, backup=str(bak))


def cmd_profile_diff(a):
    path = cfgx.find_printer(a.printer)
    d = cfgx.load(path)
    _, s1 = cfgx.find_slice(d, a.a)
    _, s2 = cfgx.find_slice(d, a.b)
    r1 = {r["key"]: r for r in cfgx.setting_rows(s1)}
    r2 = {r["key"]: r for r in cfgx.setting_rows(s2)}
    diff = [dict(key=k, name=r1[k]["name"], a=r1[k]["value"], b=r2.get(k, {}).get("value"))
            for k in r1 if r1[k]["value"] != r2.get(k, {}).get("value")]
    return dict(a=s1["name"], b=s2["name"], differences=diff)


def cmd_profile_export(a):
    path = cfgx.find_printer(a.printer)
    d = cfgx.load(path)
    _, s = cfgx.find_slice(d, a.profile)
    Path(a.out).write_text(json.dumps(s, indent=4, ensure_ascii=False), encoding="utf-8")
    return dict(exported=s["name"], path=a.out)


def cmd_supports(a):
    path = cfgx.find_printer(a.printer)
    d = cfgx.load(path)
    cur = d.get("current_support", 0)
    out = []
    for i, sp in enumerate(d["support"]):
        r = {x["alias"]: x["value"] for x in cfgx.support_rows(sp)}
        out.append(dict(index=i, name=sp["name"], active=(i == cur), **r))
    return dict(printer=cfgx.printer_summary(path, d)["machine"], presets=out)


def cmd_support_info(a):
    path = cfgx.find_printer(a.printer)
    d = cfgx.load(path)
    i, sp = cfgx.find_support(d, a.preset)
    return dict(preset=sp["name"], index=i, settings=cfgx.support_rows(sp, all_keys=a.all))


def cmd_support_set(a):
    require_closed(a.force)
    path = cfgx.find_printer(a.printer)
    d = cfgx.load(path)
    i, sp = cfgx.find_support(d, a.preset)
    ch = cfgx.apply_support(sp, parse_assign(a.assign))
    if a.activate:
        cfgx.set_active_support(d, i)
    bak = cfgx.save(path, d)
    return dict(preset=sp["name"], changes=ch, active=a.activate, backup=str(bak))


def cmd_support_copy(a):
    require_closed(a.force)
    path = cfgx.find_printer(a.printer)
    d = cfgx.load(path)
    i, sp = cfgx.find_support(d, a.source)
    j = cfgx.duplicate_support(d, i, a.name)
    ch = cfgx.apply_support(d["support"][j], parse_assign(a.set))
    if a.activate:
        cfgx.set_active_support(d, j)
    bak = cfgx.save(path, d)
    return dict(created=a.name, index=j, from_preset=sp["name"], changes=ch, active=a.activate, backup=str(bak))


def cmd_support_activate(a):
    require_closed(a.force)
    path = cfgx.find_printer(a.printer)
    d = cfgx.load(path)
    i, sp = cfgx.find_support(d, a.preset)
    cfgx.set_active_support(d, i)
    bak = cfgx.save(path, d)
    return dict(active=sp["name"], index=i, backup=str(bak))


def cmd_version(a):
    """Installed version; with --check, compare against the latest GitHub release."""
    from . import __version__, REPO
    res = dict(version=__version__, repo=f"https://github.com/{REPO}")
    if a.check:
        import urllib.request
        try:
            req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                                         headers={"User-Agent": "chitubox-cli"})
            with urllib.request.urlopen(req, timeout=10) as r:
                latest = json.load(r)["tag_name"].lstrip("v")
            res.update(latest=latest, update_available=_vtuple(latest) > _vtuple(__version__))
        except Exception as e:
            res["check_error"] = f"{type(e).__name__}: {e}"
    return res


def _vtuple(v):
    return tuple(int(x) for x in v.split(".") if x.isdigit())


def cmd_self_update(a):
    """Update to the latest code: `git pull` for a git checkout (editable install), otherwise
    pip install --upgrade from GitHub."""
    import subprocess
    from . import REPO
    root = Path(__file__).resolve().parents[2]
    if (root / ".git").exists():
        r = subprocess.run(["git", "-C", str(root), "pull", "--ff-only"], capture_output=True, text=True)
        how = "git pull"
    else:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade",
                            f"git+https://github.com/{REPO}.git"], capture_output=True, text=True)
        how = "pip install --upgrade"
    if r.returncode != 0:
        raise RuntimeError(f"{how} failed: {(r.stderr or r.stdout).strip()[-500:]}")
    return dict(method=how, output=(r.stdout or "").strip()[-500:])


def cmd_aliases(a):
    return dict(profile=cfgx.ALIASES, support=cfgx.SUPPORT_ALIASES)


# --------------------------------------------------------------------------- app / GUI commands

def cmd_status(a):
    u = _ui()
    st = dict(running=u.running())
    if st["running"]:
        w = u.main_window()
        r = w.rectangle()
        st.update(title=w.window_text(), rect=[r.left, r.top, r.right, r.bottom])
        st["visible_text"] = u.texts(u.snapshot())
    try:
        st["log"] = str(applog.current_log())
    except FileNotFoundError:
        pass
    return st


# Startup / modal screens and how to get past them without logging in or changing anything.
def _skip_login(u, els):
    # unnamed close button at the top-right of the login page (QML CusNormalButton)
    cands = [e for e in els if e["type"] == "Button" and not e["name"] and "CusNormalButton_" in e["id"]]
    if not cands:
        return False
    u.click(max(cands, key=lambda e: e["rect"][0]))
    return True


MODALS = [  # (text that identifies the screen, button to press, note)
    ("Would you like to save the current project before closing", None, "close prompt - handled by quit"),
    ("open the folder", "No", "post-save prompt"),
    ("New version of CHITUBOX detected", "Cancel", "update prompt (never auto-update)"),
    ("Back to Project", "Back to Project", "home page"),
]


def ready(u, timeout: float = 60) -> list[str]:
    """Bring CHITUBOX to the workspace: skip login, cancel update prompt, leave home page,
    dismiss post-save prompts. Returns what was done."""
    done, t0 = [], time.time()
    while time.time() - t0 < timeout:
        els = u.snapshot()
        names = " | ".join(e["name"] for e in els)
        if "Welcome Back" in names and "Log in" in names:
            if _skip_login(u, els):
                done.append("skipped login")
                time.sleep(2)
                continue
        acted = False
        for marker, button, note in MODALS:
            if marker.lower() in names.lower() and button:
                try:
                    u.click(u.match(els, button, exact=True, type_="Button"))
                    done.append(note)
                    acted = True
                    time.sleep(1.5)
                except LookupError:
                    pass
                break
        if acted:
            continue
        if any(e["name"] == "Prepare" and e["type"] == "Button" for e in els):
            return done
        time.sleep(1)
    raise TimeoutError(f"CHITUBOX did not reach the workspace; steps so far: {done}")


def cmd_ready(a):
    u = _ui()
    return dict(workspace=True, steps=ready(u, a.timeout))


def cmd_launch(a):
    u = _ui()
    if u.running():
        return dict(already_running=True, steps=ready(u, a.timeout))
    u.launch(a.exe)
    time.sleep(3)
    return dict(launched=True, steps=ready(u, a.timeout))


def cmd_quit(a):
    """Close CHITUBOX. --save no|yes answers 'save the current project?' (default: refuse to guess)."""
    u = _ui()
    if not u.running():
        return dict(running=False)
    u.main_window().close()
    t0, answered = time.time(), None
    while u.running() and time.time() - t0 < a.timeout:
        time.sleep(0.5)
        try:
            els = u.snapshot()
        except Exception:
            continue
        if any("save the current project before closing" in e["name"] for e in els):
            if a.save is None:
                raise RuntimeError("CHITUBOX asks to save the current project. Re-run with --save no or --save yes "
                                   "(yes: use save-project first to pick the path)")
            u.click(u.match(els, "Yes" if a.save == "yes" else "No", exact=True, type_="Button"))
            answered = a.save
    return dict(closed=not u.running(), answered_save_prompt=answered)


def cmd_texts(a):
    u = _ui()
    return dict(texts=u.texts(u.snapshot()))


def cmd_tree(a):
    u = _ui()
    els = u.snapshot(include_offscreen=a.offscreen)
    rows = []
    for e in els:
        if a.named and not e["name"].strip():
            continue
        if a.type and e["type"].lower() != a.type.lower():
            continue
        if a.grep and a.grep.lower() not in (e["name"] + " " + e["id"]).lower():
            continue
        rows.append(dict(i=e["i"], type=e["type"], name=e["name"], id=u.short_id(e["id"]), rect=e["rect"],
                         enabled=e["enabled"]))
    return dict(count=len(rows), elements=rows)


def _find(a):
    u = _ui()
    return u.match(u.snapshot(), text=a.text, id_re=getattr(a, "id", None), type_=getattr(a, "type", None),
                   exact=getattr(a, "exact", False), index=getattr(a, "index", 0))


def cmd_click(a):
    u = _ui()
    el = _find(a)
    mark = applog.Mark()
    how = u.click(el, allow_machine=a.allow_machine, allow_account=a.allow_account, mouse_only=a.mouse,
                  double=a.double, button="right" if a.right else "left")
    res = dict(clicked=el["name"], type=el["type"], rect=el["rect"], via=how)
    if a.wait_task is not None:
        res["log"] = mark.wait_task(a.wait_task or None, timeout=a.timeout)
    return res


def cmd_set(a):
    u = _ui()
    el = _find(a)
    how = u.set_value(el, a.value, enter=not a.no_enter)
    time.sleep(0.2)
    return dict(element=el["name"] or u.short_id(el["id"]), via=how, value=u.get_value(el))


def cmd_keys(a):
    u = _ui()
    u.focus()
    time.sleep(0.15)
    mark = applog.Mark()
    u.keys(a.spec)
    res = dict(sent=a.spec)
    if a.wait_task is not None:
        res["log"] = mark.wait_task(a.wait_task or None, timeout=a.timeout)
    return res


def cmd_wait(a):
    u = _ui()
    t0 = time.time()
    while time.time() - t0 < a.timeout:
        present = any(a.text.lower() in t.lower() for t in u.texts(u.snapshot()))
        if present != a.gone:
            return dict(ok=True, text=a.text, gone=a.gone, seconds=round(time.time() - t0, 2))
        time.sleep(0.3)
    raise TimeoutError(f"'{a.text}' {'still present' if a.gone else 'did not appear'} after {a.timeout}s")


def cmd_screenshot(a):
    crop = tuple(int(v) for v in a.crop.split(",")) if a.crop else None
    return _ui().screenshot(a.path, crop=crop)


def cmd_open(a):
    """Ctrl+O -> Windows Open dialog -> path -> wait for the 'Open Model' task in the log."""
    u = _ui()
    p = str(Path(a.path).resolve())
    if not Path(p).exists():
        raise FileNotFoundError(p)
    u.focus()
    time.sleep(0.2)
    u.keys("^o")
    mark = applog.Mark()
    u.fill_file_dialog(p)
    res = mark.wait_task("Open", timeout=a.timeout)
    if not res["ok"]:
        raise TimeoutError(f"No finished Open task in the log after {a.timeout}s: {res['tasks']}")
    return dict(opened=p, log=res)


def _goto_slice_panel(u):
    """Export tab -> toolbar 'Slice' opens the right panel whose buttons are Enter / Ctrl+Enter."""
    u.focus()
    els = u.snapshot()
    u.click(u.match(els, "Export", exact=True, type_="Button"))
    time.sleep(0.6)
    u.click(u.match(u.snapshot(), "Slice", exact=True, id_re="ZoomButtonPlus"))
    time.sleep(0.6)
    u.focus()


def _dismiss_open_folder(u, timeout: float = 5) -> bool:
    """After saving, CHITUBOX asks 'Write successfully, open the folder?'. Answer No so the
    window is not left blocked by a modal."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        els = u.snapshot()
        if any("open the folder" in e["name"].lower() for e in els):
            u.click(u.match(els, "No", exact=True, type_="Button"))
            return True
        time.sleep(0.3)
    return False


def _wait_file(path: Path, timeout: float = 60):
    t0, last = time.time(), -1
    while time.time() - t0 < timeout:
        if path.exists():
            size = path.stat().st_size
            if size > 0 and size == last:
                return size
            last = size
        time.sleep(0.4)
    raise TimeoutError(f"{path} was not written")


def cmd_slice(a):
    """Slice the current platform; with OUT also save the sliced file (Ctrl+Enter = Slice and Save)."""
    u = _ui()
    _goto_slice_panel(u)
    mark = applog.Mark()
    t0 = time.time()
    if not a.out:
        u.keys("{ENTER}")
        r = mark.wait_task("Slice", timeout=a.timeout)
        if not r["ok"]:
            raise TimeoutError(f"Slice did not finish: {r['tasks']}")
        return dict(sliced=True, seconds=round(time.time() - t0, 2), log=r)
    out_path = Path(a.out).resolve()
    if out_path.exists() and not a.overwrite:
        raise FileExistsError(f"{out_path} exists; pass --overwrite")
    u.keys("^{ENTER}")
    dlg = u.fill_file_dialog(str(out_path), timeout=a.timeout, overwrite=a.overwrite)
    r = mark.wait_task("Save Slice", timeout=a.timeout)
    if not r["ok"]:
        raise TimeoutError(f"Save Slice did not finish: {r['tasks']}")
    size = _wait_file(out_path, timeout=a.timeout)
    dismissed = _dismiss_open_folder(u)
    return dict(saved=str(out_path), bytes=size, suggested_name=dlg["suggested"], dismissed_prompt=dismissed,
                info=_info_or_note(out_path),
                seconds=round(time.time() - t0, 2), tasks=r["tasks"])


def cmd_save_project(a):
    """Ctrl+S -> Save dialog -> .chitubox project."""
    u = _ui()
    u.focus()
    time.sleep(0.2)
    out_path = Path(a.out).resolve()
    mark = applog.Mark()
    u.keys("^s")
    dlg = u.fill_file_dialog(str(out_path), timeout=a.timeout)
    r = mark.wait_task("Save Project", timeout=a.timeout)
    return dict(saved=str(out_path), ok_log=r["ok"], suggested=dlg["suggested"], tasks=r["tasks"])


TOOLS = {  # verb -> (tab, toolbar button text, expected task name substring or None)
    "orient": ("Prepare", "Auto Orient", "orient"),
    "layout": ("Prepare", "Auto Layout", "layout"),
    "hollow": ("Prepare", "Hollow", None),
    "drill": ("Prepare", "Drill Holes", None),
    "copy": ("Prepare", "Copy", None),
    "mirror": ("Prepare", "Mirror", None),
    "cut": ("Prepare", "Cut", None),
    "align": ("Prepare", "Align", None),
    "auto-support": ("Support", "Auto Support", None),
    "raft": ("Support", "Raft", None),
    "repair": ("Repair", None, None),
}


def cmd_tool(a):
    """Switch to the right tab and press a toolbar tool by name. Tools that open a settings
    panel (auto-support, hollow, drill, raft...) show 'Apply (Enter)' / 'Cancel (Esc)':
    --apply presses Enter and waits for the resulting task in the log."""
    u = _ui()
    tab, btn, task = TOOLS[a.name]
    u.focus()
    u.click(u.match(u.snapshot(), tab, exact=True, type_="Button"))
    time.sleep(0.5)
    if btn is None:
        return dict(tab=tab)
    mark = applog.Mark()
    u.click(u.match(u.snapshot(), btn, exact=True, id_re="ZoomButtonPlus"))
    res = dict(tab=tab, tool=btn)
    if task:
        res["log"] = mark.wait_task(task, timeout=a.timeout)
    else:
        time.sleep(0.8)
        res["opened_tasks"] = mark.tasks()
    if a.apply:
        u.focus()
        time.sleep(0.2)
        m2 = applog.Mark()
        u.keys("{ENTER}")
        r = m2.wait_task(None, timeout=a.timeout)
        res["applied"] = r
        if not r["ok"]:
            raise TimeoutError(f"{btn}: no task finished after Enter ({r['tasks']})")
    if a.close:
        u.keys("{ESC}")
    return res


def _project_models(path: Path) -> list[str]:
    """Model names stored in a .chitubox project. The file is binary; each model name is a
    printable run like '?cube20.stl' or ';cube_rot.stl #2' (first byte = length/flag)."""
    import re
    ext = r"\.(?:stl|obj|3mf|ply|step|stp|amf|ctb|chitubox)(?: #\d+)?$"
    out = []
    for run in re.findall(rb"[\x20-\x7e]{4,}", path.read_bytes()):
        t = run.decode("ascii")
        if re.search(ext, t, re.I):
            t = re.sub(r" #\d+$", "", t)
            out.append(t[1:] if not (t[0].isalnum() or t[0] in "_-(") else t)
    return out  # count is exact; a name may carry 1-2 stray leading bytes (preceded by float data)


def scene_models(u, timeout: float = 30) -> dict:
    """Save the scene to a temp project (Save As dialog via Ctrl+S on an untitled scene, or the
    path CHITUBOX logs) and list the models in it."""
    import tempfile
    u.focus()
    tmp = Path(tempfile.gettempdir()) / "chitubox-cli-scene.chitubox"
    mark = applog.Mark()
    u.keys("^s")
    try:
        u.fill_file_dialog(str(tmp), timeout=3, overwrite=True)
    except TimeoutError:
        pass  # already-saved project: Ctrl+S saved in place
    r = mark.wait_task("Save Project", timeout=timeout)
    saves = mark.saves()
    path = Path(saves[-1]) if saves else tmp
    if not r["ok"] or not path.exists():
        return dict(ok=False, models=None, note="no Save Project task (an empty plate may not save)", tasks=r["tasks"])
    names = _project_models(path)
    return dict(ok=True, models=names, count=len(names), project=str(path))


def cmd_scene(a):
    return scene_models(_ui())


def cmd_clear(a):
    """Select all models and delete them (Ctrl+A, Delete). CHITUBOX logs no task for this."""
    u = _ui()
    u.focus()
    u.click(u.match(u.snapshot(), "Prepare", exact=True, type_="Button"))
    time.sleep(0.4)
    u.focus()
    u.keys("{ESC}")
    time.sleep(0.2)
    u.keys("^a")
    time.sleep(0.4)
    u.keys("{DELETE}")
    time.sleep(0.8)
    return dict(cleared=True, note="verify with: scene")


def cmd_new(a):
    """New project (Ctrl+N). Answers a save prompt only if --save yes|no is given."""
    u = _ui()
    u.focus()
    mark = applog.Mark()
    u.keys("^n")
    time.sleep(1.0)
    els = u.snapshot()
    if any("save" in e["name"].lower() and "project" in e["name"].lower() for e in els):
        if a.save is None:
            raise RuntimeError("CHITUBOX asks whether to save the current project; pass --save yes|no")
        u.click(u.match(els, "Yes" if a.save == "yes" else "No", exact=True, type_="Button"))
    time.sleep(1.0)
    return dict(tasks=mark.tasks(), workspace=ready(u, 20))


def cmd_model_info(a):
    from . import mesh
    return dict(path=a.path, **mesh.info(mesh.read_stl(a.path)))


def cmd_model_prep(a):
    """Write a transformed STL copy: --scale, --rotate X,Y,Z deg, --move X,Y,Z mm, --size target mm."""
    from . import mesh
    tris = mesh.read_stl(a.path)
    before = mesh.info(tris)
    sc = [float(v) for v in a.scale.split(",")] if a.scale else [1.0]
    sc = sc * 3 if len(sc) == 1 else sc
    if a.size:  # uniform scale so the largest dimension = size
        f = a.size / max(before["size_mm"])
        sc = [f, f, f]
    rot = [float(v) for v in a.rotate.split(",")] if a.rotate else [0, 0, 0]
    mv = [float(v) for v in a.move.split(",")] if a.move else [0, 0, 0]
    out = mesh.transform(tris, scale=sc, rotate=rot, move=mv, center=not a.keep_xy, drop=not a.no_drop)
    dst = a.out or str(Path(a.path).with_name(Path(a.path).stem + "_prep.stl"))
    mesh.write_stl(dst, out)
    return dict(source=a.path, out=dst, before=before, after=mesh.info(out))


def cmd_job(a):
    """One call for agents: [model-prep] -> clear -> open -> [orient] -> [auto-support] -> slice+save."""
    u = _ui()
    steps = []

    def step(name, fn):
        t0 = time.time()
        r = fn()
        steps.append(dict(step=name, seconds=round(time.time() - t0, 2), result=r))
        return r

    if not u.running():
        step("launch", lambda: dict(launched=True, steps=(u.launch(), time.sleep(3), ready(u, 90))[2]))
    else:
        step("ready", lambda: ready(u, 30))
    model = a.model
    if a.scale or a.size or a.rotate:
        ns = argparse.Namespace(path=model, out=None, scale=a.scale, size=a.size, rotate=a.rotate, move=None,
                                keep_xy=False, no_drop=False)
        model = step("model-prep", lambda: cmd_model_prep(ns))["out"]
    if not a.keep_plate:
        step("clear", lambda: cmd_clear(a))
    step("open", lambda: cmd_open(argparse.Namespace(path=model, timeout=a.timeout)))
    if a.orient:
        step("orient", lambda: cmd_tool(argparse.Namespace(name="orient", timeout=a.timeout, apply=False, close=False)))
    if a.hollow:
        step("hollow", lambda: cmd_tool(argparse.Namespace(name="hollow", timeout=a.timeout, apply=True, close=False)))
    if a.supports:
        step("auto-support", lambda: cmd_tool(argparse.Namespace(name="auto-support", timeout=a.timeout,
                                                                 apply=True, close=False)))
    res = step("slice", lambda: cmd_slice(argparse.Namespace(out=a.out, overwrite=a.overwrite, timeout=a.timeout)))
    prof = cfgx.printer_summary(cfgx.find_printer(None))
    return dict(out=res.get("saved"), bytes=res.get("bytes"), printer=prof["machine"],
                profile=prof["active_profile"], info=res.get("info"), steps=steps)


def _info_or_note(path):
    try:
        from . import uvtools
        return uvtools.summary(path)
    except Exception as e:
        return dict(unavailable=f"{type(e).__name__}: {e}")


def cmd_slice_info(a):
    from . import uvtools
    return uvtools.summary(a.path)


def cmd_slice_issues(a):
    from . import uvtools
    return uvtools.issues(a.path, timeout=a.timeout)


def cmd_log(a):
    return dict(log=str(applog.current_log()), lines=applog.tail(a.lines, tasks_only=a.tasks))


# --------------------------------------------------------------------------- batch

def cmd_run(a):
    src = a.script
    if src.startswith("@"):
        src = Path(src[1:]).read_text(encoding="utf-8")
    parts = [p.strip() for chunk in src.split(";;") for p in chunk.splitlines()]
    results = []
    for line in parts:
        if not line or line.startswith("#"):
            continue
        t0 = time.time()
        try:
            r = dispatch(shlex.split(line.replace("\\", "\\\\"), posix=True))  # keep Windows backslashes
            results.append(dict(cmd=line, ok=True, result=r, seconds=round(time.time() - t0, 2)))
        except Exception as e:
            results.append(dict(cmd=line, ok=False, error=f"{type(e).__name__}: {e}"))
            if not a.keep_going:
                break
    return dict(ok=all(r["ok"] for r in results), steps=results)


# --------------------------------------------------------------------------- parser

def build_parser():
    p = argparse.ArgumentParser(prog="chitubox-cli", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    c = p.add_subparsers(dest="cmd", required=True)

    def printer_arg(s):
        s.add_argument("--printer", help="printer name/vendor substring or .cfgx path (default: most recently used)")

    s = c.add_parser("printers", help="List printers you have added (one .cfgx each)")
    s.set_defaults(fn=cmd_printers)
    s = c.add_parser("profiles", help="List resin profiles of a printer")
    printer_arg(s); s.add_argument("--grep"); s.set_defaults(fn=cmd_profiles)
    s = c.add_parser("profile-info", help="Show a resin profile's settings (default: the active one)")
    printer_arg(s); s.add_argument("--profile", help="name, substring or index (default: active)")
    s.add_argument("--all", action="store_true", help="every key, not just the common ones")
    s.add_argument("--grep", help="filter keys/names")
    s.add_argument("--values", action="store_true", help="compact {key: value} output")
    s.set_defaults(fn=cmd_profile_info)
    s = c.add_parser("profile-set", help="Change settings: KEY=VALUE ... (alias or section.key). Keeps .bak")
    printer_arg(s); s.add_argument("--profile"); s.add_argument("assign", nargs="+")
    s.add_argument("--activate", action="store_true", help="also make this the active profile")
    s.add_argument("--dry-run", action="store_true"); s.add_argument("--no-backup", action="store_true")
    s.add_argument("--force", action="store_true", help="write even if CHITUBOX is running")
    s.set_defaults(fn=cmd_profile_set)
    s = c.add_parser("profile-copy", help="Duplicate a profile under a new name, optionally changing values")
    printer_arg(s); s.add_argument("source"); s.add_argument("name")
    s.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE")
    s.add_argument("--activate", action="store_true"); s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_profile_copy)
    s = c.add_parser("profile-activate", help="Make a profile the active one")
    printer_arg(s); s.add_argument("profile"); s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_profile_activate)
    s = c.add_parser("profile-delete", help="Delete a profile (needs --yes; .bak kept)")
    printer_arg(s); s.add_argument("profile"); s.add_argument("--yes", action="store_true")
    s.add_argument("--force", action="store_true"); s.set_defaults(fn=cmd_profile_delete)
    s = c.add_parser("profile-diff", help="Show settings that differ between two profiles")
    printer_arg(s); s.add_argument("a"); s.add_argument("b"); s.set_defaults(fn=cmd_profile_diff)
    s = c.add_parser("profile-export", help="Write one profile's raw JSON to a file")
    printer_arg(s); s.add_argument("out"); s.add_argument("--profile"); s.set_defaults(fn=cmd_profile_export)
    s = c.add_parser("supports", help="Support presets (Light/Middle/Heavy/...) with key sizes; shows the active one")
    printer_arg(s); s.set_defaults(fn=cmd_supports)
    s = c.add_parser("support-info", help="Settings of a support preset (default: active)")
    printer_arg(s); s.add_argument("--preset"); s.add_argument("--all", action="store_true")
    s.set_defaults(fn=cmd_support_info)
    s = c.add_parser("support-set", help="Change support preset values: tip-diameter=0.3 column=0.7 ...")
    printer_arg(s); s.add_argument("--preset"); s.add_argument("assign", nargs="+")
    s.add_argument("--activate", action="store_true"); s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_support_set)
    s = c.add_parser("support-copy", help="Duplicate a support preset under a new name with changes")
    printer_arg(s); s.add_argument("source"); s.add_argument("name")
    s.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE")
    s.add_argument("--activate", action="store_true"); s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_support_copy)
    s = c.add_parser("support-activate", help="Make a support preset the active one")
    printer_arg(s); s.add_argument("preset"); s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_support_activate)
    s = c.add_parser("version", help="Installed version (--check compares with the latest GitHub release)")
    s.add_argument("--check", action="store_true"); s.set_defaults(fn=cmd_version)
    s = c.add_parser("self-update", help="Get the latest Chitubox CLI (git pull or pip upgrade from GitHub)")
    s.set_defaults(fn=cmd_self_update)
    s = c.add_parser("aliases", help="Friendly setting names usable in profile-set")
    s.set_defaults(fn=cmd_aliases)

    s = c.add_parser("status", help="Is CHITUBOX running, window rect, visible text")
    s.set_defaults(fn=cmd_status)
    s = c.add_parser("launch", help="Start CHITUBOX and wait for its window")
    s.add_argument("--exe", default=r"C:\Program Files\CHITUBOX\CHITUBOX.exe")
    s.add_argument("--timeout", type=float, default=90); s.set_defaults(fn=cmd_launch)
    s = c.add_parser("ready", help="Get to the workspace: skip login, cancel update prompt, leave home page")
    s.add_argument("--timeout", type=float, default=60); s.set_defaults(fn=cmd_ready)
    s = c.add_parser("quit", help="Close CHITUBOX")
    s.add_argument("--save", choices=["yes", "no"], help="answer to 'save the current project?'")
    s.add_argument("--timeout", type=float, default=20); s.set_defaults(fn=cmd_quit)
    s = c.add_parser("texts", help="All visible text CHITUBOX exposes (UIA, no OCR)")
    s.set_defaults(fn=cmd_texts)
    s = c.add_parser("tree", help="UIA elements with type/name/id/rect")
    s.add_argument("--grep"); s.add_argument("--type"); s.add_argument("--named", action="store_true")
    s.add_argument("--offscreen", action="store_true"); s.set_defaults(fn=cmd_tree)

    def target(s):
        s.add_argument("text", nargs="?", help="visible text (substring unless --exact)")
        s.add_argument("--id", help="regex on the QML automation id")
        s.add_argument("--type", help="Button, Edit, CheckBox, ...")
        s.add_argument("--exact", action="store_true"); s.add_argument("--index", type=int, default=0)

    s = c.add_parser("click", help="Click an element by its text (UIA Invoke, mouse fallback)")
    target(s)
    s.add_argument("--mouse", action="store_true"); s.add_argument("--double", action="store_true")
    s.add_argument("--right", action="store_true")
    s.add_argument("--wait-task", nargs="?", const="", default=None,
                   help="wait for a task (name substring) to finish in CHITUBOX's log")
    s.add_argument("--timeout", type=float, default=30)
    s.add_argument("--allow-machine", action="store_true", help="permit printer-facing buttons (owner OK only)")
    s.add_argument("--allow-account", action="store_true")
    s.set_defaults(fn=cmd_click)
    s = c.add_parser("set", help="Set an Edit field found by text/id to VALUE")
    target(s); s.add_argument("--value", required=True); s.add_argument("--no-enter", action="store_true")
    s.set_defaults(fn=cmd_set)
    s = c.add_parser("keys", help="Send keys (pywinauto spec: ^o, +h, {ESC}, ...)")
    s.add_argument("spec")
    s.add_argument("--wait-task", nargs="?", const="", default=None); s.add_argument("--timeout", type=float, default=30)
    s.set_defaults(fn=cmd_keys)
    s = c.add_parser("wait", help="Wait for text to appear (or --gone)")
    s.add_argument("text"); s.add_argument("--gone", action="store_true")
    s.add_argument("--timeout", type=float, default=20); s.set_defaults(fn=cmd_wait)
    s = c.add_parser("screenshot", help="Window PNG, only for unknown screens")
    s.add_argument("path"); s.add_argument("--crop", help="x,y,w,h window pixels"); s.set_defaults(fn=cmd_screenshot)
    s = c.add_parser("open", help="Open a model/project via Ctrl+O and verify in the log")
    s.add_argument("path"); s.add_argument("--timeout", type=float, default=120); s.set_defaults(fn=cmd_open)
    s = c.add_parser("slice", help="Slice the current platform; --out FILE.ctb also saves it (Ctrl+Enter)")
    s.add_argument("--out", help="sliced file path (extension per printer, e.g. .ctb)")
    s.add_argument("--overwrite", action="store_true"); s.add_argument("--timeout", type=float, default=600)
    s.set_defaults(fn=cmd_slice)
    s = c.add_parser("save-project", help="Save the scene as a .chitubox project (Ctrl+S)")
    s.add_argument("out"); s.add_argument("--timeout", type=float, default=60); s.set_defaults(fn=cmd_save_project)
    s = c.add_parser("tool", help="Press a toolbar tool: " + ", ".join(TOOLS))
    s.add_argument("name", choices=list(TOOLS)); s.add_argument("--timeout", type=float, default=120)
    s.add_argument("--apply", action="store_true", help="press the panel's Apply (Enter) and wait for the task")
    s.add_argument("--close", action="store_true", help="press Esc afterwards to close the panel")
    s.set_defaults(fn=cmd_tool)
    s = c.add_parser("scene", help="List models on the plate (saves a temp project and reads it)")
    s.set_defaults(fn=cmd_scene)
    s = c.add_parser("clear", help="Delete every model on the plate (Ctrl+A, Delete)")
    s.set_defaults(fn=cmd_clear)
    s = c.add_parser("new", help="New project (Ctrl+N)")
    s.add_argument("--save", choices=["yes", "no"]); s.set_defaults(fn=cmd_new)
    s = c.add_parser("model-info", help="Size, bounds, triangle count, volume (ml) of an STL")
    s.add_argument("path"); s.set_defaults(fn=cmd_model_info)
    s = c.add_parser("model-prep", help="Exact scale/rotate/move: writes a transformed STL copy to open")
    s.add_argument("path"); s.add_argument("--out")
    s.add_argument("--scale", help="factor or fx,fy,fz (1 = 100%%)"); s.add_argument("--size", type=float,
                   help="uniform scale so the largest side = SIZE mm")
    s.add_argument("--rotate", help="X,Y,Z degrees (applied X, then Y, then Z)")
    s.add_argument("--move", help="X,Y,Z mm offset after centring on the plate")
    s.add_argument("--keep-xy", action="store_true", help="don't centre on X/Y")
    s.add_argument("--no-drop", action="store_true", help="don't drop to Z=0")
    s.set_defaults(fn=cmd_model_prep)
    s = c.add_parser("job", help="Whole pipeline in one call: open MODEL, orient, supports, slice to --out")
    s.add_argument("model"); s.add_argument("--out", required=True)
    s.add_argument("--orient", action="store_true"); s.add_argument("--supports", action="store_true")
    s.add_argument("--hollow", action="store_true")
    s.add_argument("--scale"); s.add_argument("--size", type=float); s.add_argument("--rotate")
    s.add_argument("--keep-plate", action="store_true", help="don't clear existing models first")
    s.add_argument("--overwrite", action="store_true"); s.add_argument("--timeout", type=float, default=600)
    s.set_defaults(fn=cmd_job)
    s = c.add_parser("slice-info", help="Layers, print time, resin ml/g/cost, exposure... of a sliced file (UVtools)")
    s.add_argument("path"); s.set_defaults(fn=cmd_slice_info)
    s = c.add_parser("slice-issues", help="Islands, overhangs, resin traps in a sliced file (UVtools, slower)")
    s.add_argument("path"); s.add_argument("--timeout", type=float, default=600); s.set_defaults(fn=cmd_slice_issues)
    s = c.add_parser("log", help="Tail CHITUBOX's log (--tasks = task begin/end + save paths only)")
    s.add_argument("--lines", type=int, default=40); s.add_argument("--tasks", action="store_true")
    s.set_defaults(fn=cmd_log)
    s = c.add_parser("run", help="Several commands in one process: ';;'-separated or @file")
    s.add_argument("script"); s.add_argument("--keep-going", action="store_true"); s.set_defaults(fn=cmd_run)
    return p


def dispatch(argv):
    a = build_parser().parse_args(argv)
    return a.fn(a)


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        res = {"ok": True, **(dispatch(argv if argv is not None else sys.argv[1:]) or {})}
        out(res)
        return 0 if res["ok"] else 1
    except SystemExit:
        raise
    except Exception as e:
        out(dict(ok=False, error=f"{type(e).__name__}: {e}"))
        return 1


if __name__ == "__main__":
    sys.exit(main())
