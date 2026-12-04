# Chitubox CLI

Command-line control of **CHITUBOX** (tested on v1.4.1, Windows 11) so any AI agent, script or person can drive the slicer. It follows the CLI-Anything pattern, and every command prints one JSON object.

No screenshots or OCR are needed for the normal workflow:

| Layer | What it controls | How it verifies |
|---|---|---|
| Profile files (`.cfgx` JSON) | every resin/printer setting: exposure, bottom layers, lift/retract, rest times, PWM, anti-aliasing, shrink compensation, resin cost | read-back, min/max from the profile itself |
| UI Automation | tabs, all Prepare/Support/Export toolbar tools, popups, native Open/Save dialogs | element names |
| Keyboard | Slice = Enter, Slice and Save = Ctrl+Enter, Ctrl+O, Ctrl+S, 80+ shortcuts | CHITUBOX log |
| CHITUBOX log | every action is a named task (`begin/end exec task. name:Open Model`) | `applog.Mark().wait_task()` |

Not exposed to UIA: the left panel (printer/resin dropdowns, estimates, object list), the right-side settings panels and the bottom process bar. To change printer or resin settings, edit the profile files with `profile-set` instead.

## Install

```bash
winget install PTRTECH.UVtools        # optional: reads encrypted .ctb results (slice-info / slice-issues)
pip install git+https://github.com/Stayready83/chitubox-cli.git
chitubox-cli --help
```

## Update

Every tested improvement is pushed here and listed in [CHANGELOG.md](CHANGELOG.md).

```bash
chitubox-cli version --check   # installed vs latest release
chitubox-cli self-update       # git pull (clone) or pip upgrade (pip install)
```

Your CHITUBOX profiles and support presets live in CHITUBOX's own folder, so updating or reinstalling the CLI never touches them.

## Typical agent workflow

```bash
# 1. settings: CHITUBOX must be closed while profile files are written
chitubox-cli quit
chitubox-cli profiles --grep 0.05
chitubox-cli profile-set --profile "0.05-A01" exposure=2.4 bottom-layers=6 --activate
chitubox-cli profile-copy "0.05-A01" "A01 test 2.8s" --set exposure=2.8
chitubox-cli support-copy Light "Easy Remove" --activate --set tip-diameter=0.3 tip-depth=0.15 column=0.7 density=60

# 2. job: one call; launches CHITUBOX if needed, skips login, ~1 min
chitubox-cli job D:/models/part.stl --orient --supports --out D:/out/part.ctb
chitubox-cli job D:/models/part.stl --size 40 --rotate 30,0,0 --hollow --supports --out D:/out/part.ctb

# or step by step
chitubox-cli run "clear;;open D:/models/part.stl;;tool orient;;tool auto-support --apply;;scene;;slice --out D:/out/part.ctb"
```

## Commands

| Command | Purpose |
|---|---|
| `printers` | printers you have added, with each one's active resin profile and output format |
| `profiles [--grep]` | resin profiles of a printer (`--printer` picks one; default = most recently used) |
| `profile-info [--profile] [--all] [--grep] [--values]` | settings with names, units, min/max |
| `profile-set KEY=VALUE... [--profile] [--activate] [--dry-run]` | validated write, `.bak` kept. Keys: aliases (`aliases`) or `section.key` |
| `profile-copy SRC NAME [--set K=V...]`, `profile-activate`, `profile-delete --yes`, `profile-diff A B`, `profile-export` | profile management |
| `job MODEL --out X.ctb [--orient --supports --hollow --size --scale --rotate]` | whole pipeline in one call |
| `supports`, `support-info [--preset]`, `support-set K=V... [--preset] [--activate]`, `support-copy SRC NAME --set K=V...`, `support-activate` | support presets (tip-diameter, tip-depth, column, small-pillar, density, angle, brace...). See `aliases` |
| `status`, `launch`, `ready`, `quit --save no\|yes` | app lifecycle. `ready` skips login, cancels update prompts, leaves the home page |
| `scene` | models on the plate (saves a temp project and reads it; count is exact) |
| `clear`, `new` | empty the plate / new project |
| `model-info STL`, `model-prep STL [--size --scale --rotate --move]` | exact transforms: writes a transformed STL to open (the transform panel isn't reachable by UIA) |
| `texts`, `tree [--grep --type --named]` | what is on screen, via UIA |
| `click TEXT [--exact --type --id --wait-task NAME]` | press by name; optionally wait for the task in the log |
| `set TEXT --value V`, `keys SPEC [--wait-task]`, `wait TEXT [--gone]` | input |
| `open FILE` | Ctrl+O, dialog, waits for `Open Model` in the log |
| `tool NAME [--apply] [--close]` | toolbar tools: orient, layout, hollow, drill, copy, mirror, cut, align, auto-support, raft, repair. `--apply` = the panel's Apply (Enter), waits for the logged task |
| `slice [--out FILE.ctb] [--overwrite]` | Slice (Enter) or Slice and Save (Ctrl+Enter); also dismisses the "open the folder?" prompt |
| `slice-info FILE.ctb` | layers, print time, resin ml/g/cost, exposure, lifts, resin profile (UVtools, ~0.5 s). `slice` and `job` include it automatically |
| `slice-issues FILE.ctb` | islands, resin traps, overhangs by type and layer (UVtools, ~10 s) |
| `save-project FILE.chitubox` | Ctrl+S |
| `log [--tasks]` | CHITUBOX's own log |
| `screenshot PATH [--crop x,y,w,h]` | only for unknown screens |
| `run "cmd;;cmd"` or `run @file` | batch in one process |

## Safety

`safety.json` lists printer-facing controls (send/upload/print/start, ChituManager, remote print). Clicking any of them is refused unless you pass `--allow-machine`. Agents should use that flag only with the owner's explicit OK for that job. Account and subscription buttons need `--allow-account`.

## Verified (CHITUBOX v1.4.1, 2026-12-03)

`job` from a closed app: launch → skip login → model-prep → clear → open → auto orient → auto support → slice and save `.ctb`, in 56 s, with no screenshots. Profile edits made with `profile-set` are used by the next slice: CHITUBOX's suggested filename includes the layer height and exposure.

## Limits

- CHITUBOX rewrites every `.cfgx` when it exits, so profile commands refuse to run while it is open (`--force` overrides).
- Hollow panel parameters aren't automated yet; support presets are (`support-*`).
- Drill holes needs clicks on the model; it's manual.
- Input safety: keys and clicks are sent only when CHITUBOX is the foreground window, and a click is refused if another window covers that point.

## Notes

- Profiles: `%LOCALAPPDATA%\Chitubox_2025\default_account\<account>\interaction\saved_machine_config\*.cfgx`
- Log: `%LOCALAPPDATA%\Temp\Chitubox_2025\log\<date>\*.log`
- Qt's UIA `FindAll` loops through duplicate subtrees (14 s), so `ui.snapshot()` walks the tree itself instead, and finds CHITUBOX's windows through Win32 rather than UIA's desktop scan (~0.05 s per snapshot).
- CHITUBOX's Open/Save dialogs are native but parented inside the main window, so they don't appear as top-level windows.
