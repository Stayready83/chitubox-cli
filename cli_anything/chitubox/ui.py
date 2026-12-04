"""Drive the running CHITUBOX window through UI Automation.

CHITUBOX (2025 / "CHITUBOX One") is a Qt6 Quick app. Unlike many Qt apps it
exposes its QML items to UIA: buttons, labels and edits carry a Name (the
visible text) and an AutomationId (the QML object path). Two quirks:

* FindAll(TreeScope_Descendants) loops through repeated subtrees (18k hits for
  ~1.5k real items, 14 s). A ControlView TreeWalker with a cache request is
  ~10x faster, so `snapshot()` walks the tree itself and de-duplicates.
* Many items report no Invoke pattern; `click()` falls back to a real mouse
  click on the element centre.

Safety: elements whose text matches safety.json "machine_patterns" (send to
printer, start printing, ...) are refused unless allow_machine=True.
"""
from __future__ import annotations

import ctypes
import json
import re
import time
from pathlib import Path

import psutil

SAFETY_FILE = Path(__file__).with_name("safety.json")
EXE_NAMES = ("chitubox.exe",)
DEFAULT_EXE = r"C:\Program Files\CHITUBOX\CHITUBOX.exe"


def dpi_aware():
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass


def load_safety() -> dict:
    if SAFETY_FILE.exists():
        return json.loads(SAFETY_FILE.read_text(encoding="utf-8"))
    return {"machine_patterns": [], "account_patterns": []}


def guard(text: str, allow_machine: bool = False, allow_account: bool = False):
    s = load_safety()
    for pat in s.get("machine_patterns", []):
        if re.search(pat, text or "", re.I) and not allow_machine:
            raise PermissionError(f"'{text}' talks to a physical printer (matches /{pat}/). Refused; "
                                  "pass --allow-machine only with the owner's OK for this job")
    for pat in s.get("account_patterns", []):
        if re.search(pat, text or "", re.I) and not allow_account:
            raise PermissionError(f"'{text}' changes the CHITUBOX account/subscription (matches /{pat}/). "
                                  "Refused; pass --allow-account if the owner asked for it")


# --------------------------------------------------------------------------- process / window

def pids() -> list[int]:
    out = []
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() in EXE_NAMES:
            out.append(p.pid)
    return out


def running() -> bool:
    return bool(pids())


def launch(exe: str = DEFAULT_EXE, args: list[str] | None = None, wait: float = 60):
    import subprocess
    subprocess.Popen([exe] + list(args or []), close_fds=True)
    t0 = time.time()
    while time.time() - t0 < wait:
        try:
            return main_window()
        except LookupError:
            time.sleep(1)
    raise TimeoutError("CHITUBOX window did not appear")


def _top_hwnds() -> list[int]:
    """Visible top-level windows of CHITUBOX via Win32 (instant; UIA Desktop().windows() costs ~1.2 s)."""
    import win32gui
    import win32process
    ps = set(pids())
    out = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h) and win32process.GetWindowThreadProcessId(h)[1] in ps:
            out.append(h)
        return True

    win32gui.EnumWindows(cb, None)
    return out


def _wrap(h):
    from pywinauto.controls.uiawrapper import UIAWrapper
    from pywinauto.uia_element_info import UIAElementInfo
    return UIAWrapper(UIAElementInfo(h))


def windows():
    return [_wrap(h) for h in _top_hwnds()]


def main_window():
    import win32gui
    hs = _top_hwnds()
    if not hs:
        raise LookupError("CHITUBOX is not running (start it with: launch)")

    def area(h):
        l, t, r, b = win32gui.GetWindowRect(h)
        return (r - l) * (b - t)
    return _wrap(max(hs, key=area))


def is_foreground() -> bool:
    import win32gui
    import win32process
    h = win32gui.GetForegroundWindow()
    return bool(h) and win32process.GetWindowThreadProcessId(h)[1] in set(pids())


def focus(win=None, timeout: float = 3.0):
    """Bring CHITUBOX to the foreground and VERIFY it. Windows blocks SetForegroundWindow from
    background processes, so tap Alt first (the documented workaround) and retry."""
    import win32con
    import win32gui
    win = win or main_window()
    h = win.handle
    t0 = time.time()
    while True:
        if is_foreground():
            return win
        try:
            if win32gui.IsIconic(h):
                win32gui.ShowWindow(h, win32con.SW_RESTORE)
            ctypes.windll.user32.keybd_event(0x12, 0, 0, 0)        # Alt down
            ctypes.windll.user32.keybd_event(0x12, 0, 2, 0)        # Alt up
            win32gui.BringWindowToTop(h)
            win32gui.SetForegroundWindow(h)
        except Exception:
            pass
        time.sleep(0.15)
        if time.time() - t0 > timeout:
            if is_foreground():
                return win
            raise RuntimeError("Could not bring CHITUBOX to the foreground; refusing to send input to another window")


def _require_foreground():
    if not is_foreground():
        focus()


# --------------------------------------------------------------------------- tree snapshot

_CT = {50000: "Button", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit", 50005: "Hyperlink",
       50006: "Image", 50007: "ListItem", 50008: "List", 50009: "Menu", 50011: "MenuItem",
       50012: "ProgressBar", 50013: "RadioButton", 50015: "Slider", 50016: "Spinner",
       50018: "Tab", 50019: "TabItem", 50020: "Text", 50021: "ToolBar", 50025: "Custom",
       50026: "Group", 50030: "Document", 50032: "Window", 50033: "Pane", 50036: "Table"}


class El(dict):
    """A snapshot row; keeps the live IUIAutomationElement in .raw."""
    raw = None

    @property
    def center(self):
        l, t, r, b = self["rect"]
        return (l + r) // 2, (t + b) // 2


def _uia():
    from pywinauto.uia_defines import IUIA
    u = IUIA()
    return u, u.UIA_dll, u.iuia


def snapshot(win=None, all_windows: bool = True, include_offscreen: bool = False, max_depth: int = 60) -> list[El]:
    """Walk the CHITUBOX UIA tree(s) and return de-duplicated, on-screen elements."""
    u, U, I = _uia()
    req = I.CreateCacheRequest()
    for p in (U.UIA_NamePropertyId, U.UIA_AutomationIdPropertyId, U.UIA_ControlTypePropertyId,
              U.UIA_BoundingRectanglePropertyId, U.UIA_IsOffscreenPropertyId, U.UIA_IsEnabledPropertyId,
              U.UIA_HelpTextPropertyId):
        req.AddProperty(p)
    walker = I.ControlViewWalker
    roots = windows() if all_windows else [win or main_window()]
    out, seen = [], set()

    def visit(e, depth, path_ids):
        r = e.CachedBoundingRectangle
        rect = (r.left, r.top, r.right, r.bottom)
        aid = e.CachedAutomationId or ""
        key = (aid, rect, e.CachedName)
        if key in seen:
            return
        seen.add(key)
        off = bool(e.CachedIsOffscreen) or r.right <= r.left or r.bottom <= r.top
        if include_offscreen or not off:
            el = El(type=_CT.get(e.CachedControlType, str(e.CachedControlType)), name=e.CachedName or "",
                    id=aid, rect=list(rect), enabled=bool(e.CachedIsEnabled), help=e.CachedHelpText or "",
                    depth=depth)
            el.raw = e
            out.append(el)
        if depth >= max_depth:
            return
        c = walker.GetFirstChildElementBuildCache(e, req)
        while c:
            visit(c, depth + 1, path_ids)
            c = walker.GetNextSiblingElementBuildCache(c, req)

    for w in roots:
        root = w.element_info.element.BuildUpdatedCache(req)
        visit(root, 0, ())
    for i, e in enumerate(out):
        e["i"] = i
    return out


def short_id(aid: str) -> str:
    """'QApplication.rootMainWindow01.BrimButton_QMLTYPE_50.CusLabel_QMLTYPE_22' -> 'BrimButton.CusLabel'"""
    parts = [re.sub(r"_QMLTYPE_\d+$|_QML_\d+$", "", p) for p in aid.split(".")]
    parts = [p for p in parts if p and p not in ("QApplication", "rootMainWindow01")]
    return ".".join(parts)


def texts(els: list[El]) -> list[str]:
    seen, out = set(), []
    for e in sorted(els, key=lambda e: (e["rect"][1] // 8, e["rect"][0])):
        n = e["name"].strip()
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out


def match(els: list[El], text: str | None = None, id_re: str | None = None, type_: str | None = None,
          exact: bool = False, index: int = 0) -> El:
    cands = []
    for e in els:
        if type_ and e["type"].lower() != type_.lower():
            continue
        if id_re and not re.search(id_re, e["id"]):
            continue
        if text is not None:
            n = e["name"].strip()
            if exact and n != text:
                continue
            if not exact and text.lower() not in n.lower():
                continue
        cands.append(e)
    if not cands:
        raise LookupError(f"No on-screen element matches text={text!r} id={id_re!r} type={type_!r}")
    # prefer exact text, then actionable types, then smallest area
    def rank(e):
        n = e["name"].strip()
        exactness = 0 if (text is None or n.lower() == text.lower()) else 1
        actionable = 0 if e["type"] in ("Button", "CheckBox", "RadioButton", "Edit", "ComboBox", "MenuItem",
                                        "TabItem", "ListItem", "Hyperlink") else 1
        l, t, r, b = e["rect"]
        return (exactness, actionable, (r - l) * (b - t))
    cands.sort(key=rank)
    if index >= len(cands):
        raise LookupError(f"Only {len(cands)} matches")
    return cands[index]


# --------------------------------------------------------------------------- actions

def point_is_chitubox(x: int, y: int) -> bool:
    import win32gui
    import win32process
    h = win32gui.WindowFromPoint((x, y))
    return bool(h) and win32process.GetWindowThreadProcessId(h)[1] in set(pids())


def mouse_click(x: int, y: int, button: str = "left", double: bool = False):
    from pywinauto import mouse
    _require_foreground()
    if not point_is_chitubox(x, y):
        raise RuntimeError(f"Point ({x},{y}) is covered by another window; refusing to click it. "
                           "Move the covering window or maximize CHITUBOX.")
    if double:
        mouse.double_click(button=button, coords=(x, y))
    else:
        mouse.click(button=button, coords=(x, y))


def click(el: El, allow_machine=False, allow_account=False, mouse_only=False, double=False, button="left"):
    guard(el["name"] + " " + el.get("help", ""), allow_machine, allow_account)
    if not mouse_only and not double and button == "left" and el.raw is not None:
        _, U, _ = _uia()
        try:
            pat = el.raw.GetCurrentPattern(U.UIA_InvokePatternId)
            if pat:
                pat.QueryInterface(U.IUIAutomationInvokePattern).Invoke()
                return "invoke"
        except Exception:
            pass
    x, y = el.center
    mouse_click(x, y, button=button, double=double)
    return "mouse"


def set_value(el: El, value: str, enter: bool = True):
    """Set an Edit: try ValuePattern, else click + select-all + type."""
    _, U, _ = _uia()
    try:
        pat = el.raw.GetCurrentPattern(U.UIA_ValuePatternId)
        if pat:
            vp = pat.QueryInterface(U.IUIAutomationValuePattern)
            if not vp.CurrentIsReadOnly:
                vp.SetValue(str(value))
                if enter:
                    from pywinauto import keyboard
                    keyboard.send_keys("{ENTER}")
                return "value"
    except Exception:
        pass
    from pywinauto import keyboard
    x, y = el.center
    mouse_click(x, y, double=True)
    time.sleep(0.05)
    keyboard.send_keys("^a")
    keyboard.send_keys(escape_keys(str(value)), with_spaces=True)
    if enter:
        keyboard.send_keys("{ENTER}")
    return "typed"


def get_value(el: El):
    _, U, _ = _uia()
    try:
        pat = el.raw.GetCurrentPattern(U.UIA_ValuePatternId)
        if pat:
            return pat.QueryInterface(U.IUIAutomationValuePattern).CurrentValue
    except Exception:
        pass
    return el["name"]


def escape_keys(s: str) -> str:
    return "".join("{%s}" % ch if ch in "{}+^%~()" else ch for ch in s)


def keys(spec: str):
    from pywinauto import keyboard
    _require_foreground()
    keyboard.send_keys(spec, with_spaces=True)


def screenshot(path: str, win=None, crop=None):
    from PIL import ImageGrab
    win = win or main_window()
    r = win.rectangle()
    box = (r.left, r.top, r.right, r.bottom)
    if crop:
        x, y, w, h = crop
        box = (r.left + x, r.top + y, r.left + x + w, r.top + y + h)
    img = ImageGrab.grab(bbox=box, all_screens=True)
    img.save(path)
    return dict(path=path, size=img.size, origin=[box[0], box[1]])


# --------------------------------------------------------------------------- native file dialogs

def _dialog_hwnds() -> list[int]:
    """Native #32770 dialogs of CHITUBOX: top-level ones and ones parented inside the main window."""
    import win32gui
    found = [h for h in _top_hwnds() if win32gui.GetClassName(h) == "#32770"]
    for top in _top_hwnds():
        def cb(h, _):
            if win32gui.GetClassName(h) == "#32770" and win32gui.IsWindowVisible(h):
                found.append(h)
            return True
        try:
            win32gui.EnumChildWindows(top, cb, None)
        except Exception:
            pass
    return found


def find_file_dialog(timeout: float = 15):
    """CHITUBOX's Open/Save dialogs are native (#32770) but parented INSIDE the main window."""
    from pywinauto import Desktop
    t0 = time.time()
    while True:
        hs = _dialog_hwnds()
        if hs:
            return Desktop(backend="uia").window(handle=hs[0])
        if time.time() - t0 > timeout:
            raise TimeoutError("No file dialog appeared")
        time.sleep(0.15)


def fill_file_dialog(path: str, timeout: float = 15, overwrite: bool = True) -> dict:
    """Type PATH into the Open (edit 1148) / Save (edit 1001) dialog and confirm."""
    dlg = find_file_dialog(timeout)
    title = dlg.window_text()
    edit = None
    for aid in ("1148", "1001"):
        c = dlg.child_window(auto_id=aid, control_type="Edit")
        if c.exists(timeout=0.3):
            edit = c
            break
    if edit is None:
        raise LookupError(f"No filename box in dialog '{title}'")
    suggested = edit.get_value()
    edit.set_edit_text(path)
    time.sleep(0.1)
    ok_btn = dlg.child_window(auto_id="1", top_level_only=False)
    try:
        ok_btn.wrapper_object().invoke()      # Save dialog: plain Button
    except Exception:
        edit.type_keys("{ENTER}")             # Open dialog: SplitButton -> Enter is reliable
    replaced = False
    if overwrite:  # "already exists. Do you want to replace it?"
        time.sleep(0.6)
        try:
            confirm = find_file_dialog(timeout=0.5)
            words = " ".join(d.window_text() for d in confirm.descendants()).lower()
            if "replace" in words or "already exists" in words:
                confirm.child_window(title_re="(?i)^yes", control_type="Button").invoke()
                replaced = True
        except TimeoutError:
            pass
    return dict(dialog=title, suggested=suggested, path=path, replaced=replaced)
