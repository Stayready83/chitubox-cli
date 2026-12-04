"""Read sliced files (.ctb etc.) through UVtoolsCmd (https://github.com/sn4k3/UVtools).

CHITUBOX writes encrypted CTB (magic 0x12FD0107). UVtoolsCmd decodes it and prints
"Key: value" lines; `print-properties --partial-mode` takes ~1 s and needs no layer data.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

CANDIDATES = [
    r"C:\Program Files\UVtools\UVtoolsCmd.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\UVtools\UVtoolsCmd.exe"),
]


def exe() -> str:
    for c in CANDIDATES:
        if Path(c).exists():
            return c
    found = shutil.which("UVtoolsCmd")
    if found:
        return found
    raise FileNotFoundError("UVtoolsCmd not found. Install UVtools: winget install PTRTECH.UVtools")


def _num(v: str):
    try:
        f = float(v)
        return int(f) if f.is_integer() and "." not in v else f
    except ValueError:
        return v


def properties(path: str, timeout: float = 120) -> dict:
    r = subprocess.run([exe(), "--no-progress", "print-properties", str(path), "--partial-mode"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"UVtoolsCmd failed: {(r.stderr or r.stdout).strip()[:400]}")
    top, settings = {}, {}
    for line in r.stdout.splitlines():
        m = re.match(r"^(\w+): (.*)$", line)
        if not m:
            continue
        k, v = m.groups()
        if k in ("Settings", "ResinParametersSettings"):
            for kk, vv in re.findall(r"(\w+): ([^,]+?)(?=, \w+: |$)", v):
                settings.setdefault(kk, _num(vv.strip()))
        elif not v.startswith(("System.", "UVtools.")):
            top[k] = _num(v.strip())
    return dict(top=top, settings=settings)


def summary(path: str) -> dict:
    p = properties(path)
    t, s = p["top"], p["settings"]
    secs = float(t.get("PrintTime") or s.get("PrintTime") or 0)
    ml = t.get("MaterialMilliliters") or s.get("MaterialMilliliters") or 0
    h, rem = divmod(int(round(secs)), 3600)
    return dict(
        file=str(path),
        machine=t.get("MachineName"),
        resin_profile=s.get("MachineName") if s.get("MachineName") != t.get("MachineName") else None,
        resin=t.get("MaterialName"),
        layers=t.get("LayerCount"),
        layer_height_mm=t.get("LayerHeight"),
        print_height_mm=t.get("PrintHeight"),
        print_time_s=round(secs),
        print_time=f"{h}h{rem // 60:02d}m",
        resin_ml=round(float(ml), 2),
        resin_g=round(float(t.get("MaterialGrams") or 0), 2),
        resin_cost=t.get("MaterialCost"),
        exposure_s=t.get("ExposureTime"),
        bottom_exposure_s=t.get("BottomExposureTime"),
        bottom_layers=t.get("BottomLayerCount"),
        transition_layers=t.get("TransitionLayerCount"),
        lift_mm=t.get("LiftHeight"), lift_speed=t.get("LiftSpeed"), retract_speed=t.get("RetractSpeed"),
        anti_aliasing=t.get("AntiAliasing"),
        resolution=[t.get("ResolutionX"), t.get("ResolutionY")],
        format_version=t.get("Version"),
    )


def issues(path: str, timeout: float = 600) -> dict:
    """Islands, overhangs, resin traps, etc. (full decode; slower)."""
    r = subprocess.run([exe(), "--no-progress", "print-issues", str(path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    total, items, counts = None, [], {}
    for l in r.stdout.splitlines():
        m = re.match(r"^Issues:\s*(\d+)", l)
        if m:
            total = int(m.group(1))
            continue
        # "ResinTrap, 6, 4px2, {...}" or a layer range "ResinTrap, 44-45  (2), 20px3, {...}"
        m = re.match(r"^(\w+), (\d+)(?:-(\d+))?(?:\s+\(\d+\))?, (\d+)px", l)
        if m:
            kind, first, last, area = m.group(1), int(m.group(2)), m.group(3), int(m.group(4))
            counts[kind] = counts.get(kind, 0) + 1
            if len(items) < 100:
                items.append(dict(type=kind, layers=[first, int(last)] if last else [first], area_px=area))
    return dict(ok=r.returncode == 0, total=total, by_type=counts, first=items)
