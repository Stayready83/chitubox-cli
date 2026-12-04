# Changelog

Every change here was tested against a running CHITUBOX before it was pushed.

## 0.2.0 (2026-12-03)

- Support presets: `supports`, `support-info`, `support-set`, `support-copy`, `support-activate`. A preset created this way appears selected in CHITUBOX's Auto Support panel and is used by auto support.
- Results: `slice-info` (layers, print time, resin ml/g/cost, exposure) and `slice-issues` (resin traps, islands) through UVtools. `slice` and `job` include the summary.
- `version --check` and `self-update`.

## 0.1.0 (2026-12-03)

- Resin/printer profiles: list, read, validated write with `.bak`, copy, activate, delete, diff, export.
- GUI by UI Automation + keyboard, verified through CHITUBOX's task log, with no screenshots needed: `open`, `tool ... --apply` (orient, layout, hollow, auto-support, raft...), `slice --out`, `save-project`, `clear`, `scene`.
- `job`: launch, skip login, model-prep (exact scale/rotate), clear, open, orient, hollow, supports, slice and save in one call.
- `ready` / `launch` / `quit --save`: startup and close prompts handled.
- Safety: printer-facing controls refused without `--allow-machine`; input only goes to a foreground CHITUBOX; clicks on covered points refused.
