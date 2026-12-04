"""Read and write CHITUBOX printer/resin profiles (.cfgx JSON) without the GUI.

CHITUBOX stores each printer you added as one JSON file:
    %LOCALAPPDATA%/Chitubox_2025/default_account/<account>/interaction/saved_machine_config/<id>.cfgx

Layout (only the parts this module touches):
    printerinfo.{vendor, machinename, resolutionx, ..., output_slice_suffixs}
    current_material                      index into material[]
    material[i].current_slice             index into material[i].slice[]  (the active resin profile)
    material[i].slice[j].name             resin profile name, e.g. "GK3 Ultra-0.05-A01/A02/A03/A04/A06"
    material[i].slice[j].{resin, print, gcode, advanced}.<key> = {currentvalue, minvalue, maxvalue, showname, unit, type, ...}

Every setting is a dict with `currentvalue` plus metadata, so writes are validated
against the profile's own min/max.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
from pathlib import Path

SECTIONS = ("resin", "print", "gcode", "advanced")

# Friendly names -> section.key. Use `profile-info` to see every key.
ALIASES = {
    "layer-height": "print.layerheight",
    "exposure": "print.normalexposuretime",
    "bottom-exposure": "print.bottomlayerexposuretime",
    "bottom-layers": "print.bottomlayercount",
    "transition-layers": "print.transitionlayercount",
    "light-off": "print.lightofftime",
    "bottom-light-off": "print.bottomlightofftime",
    "lift": "print.normallayerliftheight",
    "bottom-lift": "print.bottomlayerliftheight",
    "lift-speed": "print.normallayerliftspeed",
    "bottom-lift-speed": "print.bottomlayerliftspeed",
    "retract-speed": "print.normallayerdropspeed",
    "bottom-retract-speed": "print.bottomlayerdropspeed",
    "rest-before-lift": "print.normalresttimebeforelift",
    "rest-after-lift": "print.normalresttimeafterlift",
    "rest-after-retract": "print.normalresttimeafterretract",
    "pwm": "advanced.normallightintensitypwm",
    "bottom-pwm": "advanced.bottomlightintensitypwm",
    "anti-aliasing": "advanced.bantialiasing",
    "aa-level": "advanced.antialiaslevel",
    "resin-density": "resin.resindensity",
    "resin-cost": "resin.resincost",
    "resin-name": "resin.name",
    "shrink-x": "advanced.compensation_x",
    "shrink-y": "advanced.compensation_y",
    "shrink-z": "advanced.compensation_z",
    "shrink-enable": "advanced.enable_scale_compensation",
}

# Shown by `profile-info` without --all
SUMMARY_KEYS = [
    "print.layerheight", "print.bottomlayercount", "print.normalexposuretime",
    "print.bottomlayerexposuretime", "print.transitionlayercount", "print.lightofftime",
    "print.bottomlightofftime", "print.normallayerliftheight", "print.bottomlayerliftheight",
    "print.normallayerliftspeed", "print.bottomlayerliftspeed", "print.normallayerdropspeed",
    "print.bottomlayerdropspeed", "print.normalresttimebeforelift", "print.normalresttimeafterlift",
    "print.normalresttimeafterretract", "advanced.normallightintensitypwm",
    "advanced.bottomlightintensitypwm", "advanced.bantialiasing", "advanced.antialiaslevel",
    "resin.name", "resin.resindensity", "resin.resincost",
]


# --------------------------------------------------------------------------- locations

def data_root() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Chitubox_2025" / "default_account"


def account_dirs() -> list[Path]:
    root = data_root()
    if not root.is_dir():
        return []
    dirs = [d for d in root.iterdir() if d.is_dir() and (d / "interaction" / "saved_machine_config").is_dir()]
    return sorted(dirs, key=lambda d: (d / "interaction" / "saved_machine_config").stat().st_mtime, reverse=True)


def profile_files() -> list[Path]:
    out = []
    for acc in account_dirs():
        out += sorted((acc / "interaction" / "saved_machine_config").glob("*.cfgx"),
                      key=lambda p: p.stat().st_mtime, reverse=True)
    return out


# --------------------------------------------------------------------------- load / save

def load(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path: Path, data: dict, backup: bool = True) -> Path | None:
    path = Path(path)
    bak = None
    if backup:
        bak = path.with_suffix(path.suffix + ".bak")
        shutil.copy2(path, bak)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=4, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return bak


def _cv(node):
    return node.get("currentvalue") if isinstance(node, dict) else node


def printer_summary(path: Path, data: dict | None = None) -> dict:
    d = data or load(path)
    pi = d.get("printerinfo", {})
    mi = d.get("current_material", 0)
    mats = d.get("material", [])
    mat = mats[mi] if 0 <= mi < len(mats) else (mats[0] if mats else {})
    slices = mat.get("slice", [])
    cur = mat.get("current_slice", 0)
    return dict(
        file=str(path),
        id=Path(path).stem,
        vendor=pi.get("vendor"),
        machine=_cv(pi.get("machinename")),
        resolution=[_cv(pi.get("resolutionx")), _cv(pi.get("resolutiony"))],
        size_mm=[round(_cv(pi.get(k)) or 0, 2) for k in ("machinewidth", "machinedepth", "machineheight")],
        output_format=pi.get("output_slice_suffixs"),
        active_profile=slices[cur]["name"] if 0 <= cur < len(slices) else None,
        active_index=cur,
        profiles=len(slices),
    )


# --------------------------------------------------------------------------- selection

def find_printer(query: str | None) -> Path:
    files = profile_files()
    if not files:
        raise FileNotFoundError(f"No CHITUBOX printer profiles under {data_root()}")
    if query is None:
        return files[0]  # most recently modified = the one in use
    q = query.lower()
    p = Path(query)
    if p.suffix == ".cfgx" and p.exists():
        return p
    hits = []
    for f in files:
        s = printer_summary(f)
        hay = f"{s['vendor']} {s['machine']} {s['id']}".lower()
        if q in hay:
            hits.append(f)
    if not hits:
        raise LookupError(f"No printer matches '{query}'. Try: printers")
    if len(hits) > 1:
        exact = [f for f in hits if (printer_summary(f)["machine"] or "").lower() == q]
        if len(exact) == 1:
            return exact[0]
        raise LookupError(f"'{query}' matches {len(hits)} printers; be more specific")
    return hits[0]


def _material(d: dict) -> dict:
    mats = d["material"]
    mi = d.get("current_material", 0)
    return mats[mi] if 0 <= mi < len(mats) else mats[0]


def find_slice(d: dict, query: str | int | None) -> tuple[int, dict]:
    mat = _material(d)
    slices = mat["slice"]
    if query is None or query == "active":
        i = mat.get("current_slice", 0)
        return i, slices[i]
    if isinstance(query, int) or str(query).lstrip("-").isdigit():
        i = int(query)
        return i, slices[i]
    q = str(query).lower()
    exact = [(i, s) for i, s in enumerate(slices) if s["name"].lower() == q]
    if exact:
        return exact[0]
    hits = [(i, s) for i, s in enumerate(slices) if q in s["name"].lower()]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise LookupError(f"No resin profile matches '{query}'. Try: profiles")
    names = ", ".join(s["name"] for _, s in hits[:8])
    raise LookupError(f"'{query}' matches {len(hits)} profiles ({names}...); be more specific or use the index")


def resolve_key(key: str) -> tuple[str, str]:
    key = ALIASES.get(key, key)
    if "." not in key:
        raise KeyError(f"Unknown setting '{key}'. Use section.key (e.g. print.normalexposuretime) or an alias: "
                       + ", ".join(sorted(ALIASES)))
    sec, k = key.split(".", 1)
    if sec not in SECTIONS:
        raise KeyError(f"Section must be one of {SECTIONS}")
    return sec, k


# --------------------------------------------------------------------------- read

def setting_rows(slice_: dict, keys: list[str] | None = None) -> list[dict]:
    rows = []
    wanted = set(keys) if keys else None
    for sec in SECTIONS:
        for k, node in slice_.get(sec, {}).items():
            full = f"{sec}.{k}"
            if wanted is not None and full not in wanted:
                continue
            if not isinstance(node, dict) or "currentvalue" not in node:
                continue
            v = node["currentvalue"]
            if isinstance(v, float):
                v = round(v, max(int(node.get("decimal", 3) or 3), 2))
            rows.append(dict(key=full, value=v, name=node.get("showname", ""), unit=node.get("unit", ""),
                             min=node.get("minvalue"), max=node.get("maxvalue"), type=node.get("type")))
    if keys:
        order = {k: i for i, k in enumerate(keys)}
        rows.sort(key=lambda r: order.get(r["key"], 999))
    return rows


# --------------------------------------------------------------------------- write

def coerce(node: dict, raw):
    t = node.get("type")
    cur = node.get("currentvalue")
    if t == "bool" or isinstance(cur, bool):
        if isinstance(raw, bool):
            return raw
        s = str(raw).strip().lower()
        if s in ("1", "true", "on", "yes"):
            return True
        if s in ("0", "false", "off", "no"):
            return False
        raise ValueError(f"expected true/false, got {raw!r}")
    if t in ("int", "combobox") or (isinstance(cur, int) and not isinstance(cur, bool)):
        f = float(raw)
        if f != int(f):
            raise ValueError(f"expected an integer, got {raw!r}")
        v = int(f)
    elif t == "float" or isinstance(cur, float):
        v = float(raw)
    else:
        return str(raw).replace("\\n", "\n")
    lo, hi = node.get("minvalue"), node.get("maxvalue")
    if lo is not None and v < lo - 1e-9:
        raise ValueError(f"{v} is below the minimum {lo}")
    if hi is not None and v > hi + 1e-9:
        raise ValueError(f"{v} is above the maximum {hi}")
    return v


def apply_settings(slice_: dict, assignments: dict) -> list[dict]:
    changes = []
    for key, raw in assignments.items():
        sec, k = resolve_key(key)
        node = slice_.get(sec, {}).get(k)
        if not isinstance(node, dict) or "currentvalue" not in node:
            raise KeyError(f"'{sec}.{k}' does not exist in this profile")
        try:
            new = coerce(node, raw)
        except ValueError as e:
            raise ValueError(f"{sec}.{k} ({node.get('showname', '')}): {e}") from None
        old = node["currentvalue"]
        node["currentvalue"] = new
        changes.append(dict(key=f"{sec}.{k}", name=node.get("showname", ""), old=old, new=new))
    return changes


def set_active(d: dict, index: int):
    _material(d)["current_slice"] = index


def duplicate_slice(d: dict, src_index: int, new_name: str) -> int:
    mat = _material(d)
    if any(s["name"] == new_name for s in mat["slice"]):
        raise ValueError(f"A profile named '{new_name}' already exists")
    clone = copy.deepcopy(mat["slice"][src_index])
    clone["name"] = new_name
    clone["id"] = ""
    mat["slice"].append(clone)
    return len(mat["slice"]) - 1


def delete_slice(d: dict, index: int) -> str:
    mat = _material(d)
    if len(mat["slice"]) <= 1:
        raise ValueError("Refusing to delete the only profile")
    name = mat["slice"].pop(index)["name"]
    cur = mat.get("current_slice", 0)
    if cur == index:
        mat["current_slice"] = 0
    elif cur > index:
        mat["current_slice"] = cur - 1
    return name


# --------------------------------------------------------------------------- support presets
# d["support"] = [ {name, support_profile_id, top_support{..}, middle_support{..}, bottom_support{..},
#                   raft_support{..}, support_general_para{..}} ]; active index = d["current_support"]
# (mirrored in material.current_support).
SUPPORT_SECTIONS = ("top_support", "middle_support", "bottom_support", "raft_support", "support_general_para")

SUPPORT_ALIASES = {
    "tip-diameter": "top_support.supporttouchtipdiameter",      # contact point on the model
    "tip-depth": "top_support.supporttiptouchdepth",             # how far the tip sinks into the model
    "tip-upper": "top_support.supporttipupdiameter",
    "tip-lower": "top_support.supporttipdowndiameter",
    "tip-length": "top_support.supporttiplength",
    "column": "middle_support.supportmiddlediameter",
    "column-bottom": "middle_support.supportmiddlediameter2",
    "small-pillar": "middle_support.supportmiddlesmallpillardiameter",
    "small-pillar-tip": "middle_support.supportmiddlesmallpillartouchdiameter",
    "density": "support_general_para.supportdensity",
    "angle": "support_general_para.autosupportangle",
    "lift": "support_general_para.zliftheightinsupportmode",
    "brace": "support_general_para.supportcrossdiameter",
    "base-diameter": "bottom_support.supportbottomdiameter",
}


def find_support(d: dict, query=None) -> tuple[int, dict]:
    sup = d["support"]
    if query is None or query == "active":
        i = d.get("current_support", 0)
        return i, sup[i]
    if str(query).isdigit():
        return int(query), sup[int(query)]
    for i, s in enumerate(sup):
        if s["name"].lower() == str(query).lower():
            return i, s
    hits = [(i, s) for i, s in enumerate(sup) if str(query).lower() in s["name"].lower()]
    if len(hits) == 1:
        return hits[0]
    raise LookupError(f"No single support preset matches '{query}': {[s['name'] for s in sup]}")


def support_rows(preset: dict, all_keys: bool = False) -> list[dict]:
    wanted = None if all_keys else set(SUPPORT_ALIASES.values())
    rows = []
    for sec in SUPPORT_SECTIONS:
        for k, node in preset.get(sec, {}).items():
            full = f"{sec}.{k}"
            if wanted is not None and full not in wanted:
                continue
            if isinstance(node, dict) and "currentvalue" in node:
                v = node["currentvalue"]
                rows.append(dict(key=full, value=round(v, 3) if isinstance(v, float) else v,
                                 alias=next((a for a, f in SUPPORT_ALIASES.items() if f == full), None)))
    return rows


def apply_support(preset: dict, assignments: dict) -> list[dict]:
    changes = []
    for key, raw in assignments.items():
        full = SUPPORT_ALIASES.get(key, key)
        sec, k = full.split(".", 1)
        node = preset.get(sec, {}).get(k)
        if not isinstance(node, dict) or "currentvalue" not in node:
            raise KeyError(f"Unknown support setting '{key}'. Aliases: {', '.join(SUPPORT_ALIASES)}")
        new = coerce(node, raw)
        changes.append(dict(key=full, old=node["currentvalue"], new=new))
        node["currentvalue"] = new
    return changes


def duplicate_support(d: dict, src: int, name: str) -> int:
    sup = d["support"]
    if any(s["name"] == name for s in sup):
        raise ValueError(f"A support preset named '{name}' already exists")
    clone = copy.deepcopy(sup[src])
    clone["name"] = name
    clone["id"] = ""
    clone["support_profile_id"] = max(int(s.get("support_profile_id") or 0) for s in sup) + 1
    sup.append(clone)
    return len(sup) - 1


def set_active_support(d: dict, index: int):
    d["current_support"] = index
    _material(d)["current_support"] = index
