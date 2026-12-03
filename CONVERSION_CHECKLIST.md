# BTC Macro to Python Conversion Checklist

Goal: move the Hotswap toolchange logic from Jinja macros (`Klipper/*.cfg`) into a Klipper Python extra.
Hardware sections (steppers, heaters, buttons, LEDs) stay in cfg.

Legend: `[ ]` not started, `[~]` in progress, `[x]` done, `[-]` decided to keep as macro

Status: **Planning only. No files have been changed yet.**

Environment: development folder only. Klipper is not installed on this machine, so code can be written and unit-tested here but not run in Klipper (see section 7). This folder is also not a git repository, so the change log in this file is the only record of changes.

---

## 0. Decisions to make before coding

- [ ] Module name and location (proposal: `Klipper/btc.py`, symlinked into `klippy/extras/` on the printer)
- [ ] Config section name (proposal: `[btc]`)
- [ ] Per-tool settings: keep `_VARIABLES_Tn` macros (Python reads `.variables`) or add `[btc_tool n]` sections. Proposal: keep macros for now.
- [ ] Keep the old macro version available (copy `Klipper/` to `Klipper_macros/`, or put the folder under git first)
- [ ] How the module is installed on the printer (symlink script, Moonraker update manager entry)
- [ ] Decide which G-code to run from Python (`run_script_from_command`) and which to call as Klipper objects directly
- [ ] Minimum supported Klipper version (no local Klipper to check against; take it from the user's printer or the upstream repo)
- [ ] Where unit tests live (proposal: `tests/` at repo root, with a small fake-Klipper helper)

## 1. Files not yet reviewed

Needed before moves can be finalized.

- [ ] `Klipper/dockslide.cfg` (15 macros, called from pickup/dropoff move lists)
- [ ] `Klipper/btc_leds.cfg` (called by state checks)
- [ ] `Klipper/btc_carriage.cfg` (`carriage_sense`, `shared_extruder`)
- [ ] `Klipper/btc_extras.cfg` (PRINT_START, PRINT_END, PAUSE, RESUME)
- [ ] `Klipper/btc_spoolman.cfg`
- [ ] `Klipper/btc_tubby.cfg`, `btc_tubby_z.cfg`
- [ ] `Klipper/bashed_macros.cfg`
- [ ] `Klipper/tool_1.cfg` to `tool_3.cfg` (check they match the `tool_0.cfg` pattern)

## 2. Phase 1: Core state and carriage checks

Source: `Klipper/btc.cfg`, `Klipper/btc_variables.cfg`

| Status | Macro | Target in Python | Notes |
|---|---|---|---|
| [ ] | `_BTC_VARIABLES` (runtime vars) | attributes on the BTC object | |
| [ ] | `_BTC_VARIABLES` (user settings) | `config.getfloat(...)` options | Needs validation and defaults |
| [ ] | `CHECK_TOOL` | `cmd_CHECK_TOOL` | |
| [ ] | `GET_TOOL_STATES` | `cmd_GET_TOOL_STATES` | |
| [ ] | `CHECK_CARRIAGE` | `cmd_CHECK_CARRIAGE` | |
| [ ] | `_CHECKASPERBTC` | internal | Check if still used anywhere |
| [ ] | `_CHECK_CARRIAGE_SECOND` | `_apply_tool_state()` | Offsets, shaper, PA, ACTIVATE_EXTRUDER, SYNC_EXTRUDER_MOTION |
| [ ] | `_CHECK_DOCK_THIRD` | `_verify_dropoff()` | |
| [ ] | `_UPDATE_FRONTEND` | `_update_frontend()` | Spoolman hooks, `set_caselight_leds_on` call |
| [ ] | `RECOVER_WITH_TOOL` | `cmd_RECOVER_WITH_TOOL` | |
| [ ] | `SANITY_CHECK_TOOLS` | `cmd_SANITY_CHECK_TOOLS` | |
| [ ] | `_SANITY_CHECK_TOOLS_ERROR` | internal | Pause vs error vs emergency stop |

## 3. Phase 2: Pickup and dropoff

Source: `Klipper/btc.cfg`, `Klipper/tool_n.cfg`

| Status | Macro | Target in Python | Notes |
|---|---|---|---|
| [ ] | Move-list parser (`"x,y,z,f"`, `-128` sentinel, macro names) | `_parse_moves()` | Validate at startup, not at toolchange time |
| [ ] | Shared approach/move runner | `_run_moves()` | Replaces duplicated code in pickup and dropoff |
| [ ] | `TOOL_PICKUP` | `cmd_TOOL_PICKUP` | Requires XY homed |
| [ ] | `_TOOL_PICKUP_SECOND` | merged into pickup | Z hop, drop active tool first |
| [ ] | `_TOOL_PICKUP_THIRD` | merged into pickup | Offsets, velocity limits, sling mode, carriage_sense_delay |
| [ ] | `TOOL_DROPOFF` | `cmd_TOOL_DROPOFF` | |
| [ ] | `_TOOL_DROPOFF_SECOND` | merged into dropoff | `DOCKSLIDE_PARK` skipped when called from pickup |
| [ ] | `T0` to `T3` | `register_command('T<n>')` | Includes spool handling and ACTIVATE_EXTRUDER |
| [ ] | `TOOL_RETRACT` | `cmd_TOOL_RETRACT` or keep as macro | Referenced by name in `pickup_moves` |
| [ ] | `WIPE_NOZZLE` | decide | |
| [ ] | Save/restore state and velocity limits | helper with try/finally | Make sure limits are restored on error |

## 4. Phase 3: Command overrides

| Status | Macro | Target in Python | Notes |
|---|---|---|---|
| [ ] | `M109` (rename_existing) | wrap existing handler | Uses `btc_temp_allow` and TEMPERATURE_WAIT |
| [ ] | `M900` | `cmd_M900` | Marlin linear advance to PA |
| [ ] | `SET_PRESSURE_ADVANCE` (rename_existing) | wrap existing handler | Defaults EXTRUDER to `shared_extruder` |
| [ ] | `_SET_SHARED_PRESSURE_ADVANCE` | internal | |

## 5. Phase 4: Startup flow

| Status | Macro | Target in Python | Notes |
|---|---|---|---|
| [ ] | `start_check_carriage` (delayed_gcode) | `klippy:ready` handler | |
| [ ] | `_start_check_second_delayed` | merged | |
| [ ] | `_STARTUP_CHECK_CARRIAGE_ACTION` | `_startup_check()` | |
| [ ] | `_START_POPULATE_TOOLS` | `_discover_tools()` | |
| [ ] | `_PROMPT_STARTUP_TOOL` | `respond_raw("// action:prompt_...")` | |
| [ ] | `REGISTER_STARTUP_TOOL` | `cmd_REGISTER_STARTUP_TOOL` | |
| [ ] | Dockslide detection (`use_dockslide`) | `lookup_object` check | |

## 6. Candidates to keep as macros (decide after reviewing files)

- [ ] `Klipper/btc_leds.cfg` (neopixel, blink loops use delayed_gcode)
- [ ] `Klipper/dockslide.cfg` (manual_stepper control, `M84` override, `_BTC_LAYER_CHANGE`)
- [ ] `Klipper/btc_tubby*.cfg` (calibration, rarely used)
- [ ] `Klipper/bashed_macros.cfg` (stress test)
- [ ] `Klipper/btc_extras.cfg` (sample start/end macros)
- [ ] `Klipper/btc_spoolman.cfg`
- [ ] `QUERY_*` button helpers in `btc.cfg`

## 6b. Nice to have (v2)

Not part of the first release. Start these only after sections 2 to 5 and 7 are done.

- [ ] Native config sections: `[lineux_changer]` plus `[lineux_tool N]`, loaded with `load_config_prefix`. Klipper validates values at startup, and one tool object replaces each `_VARIABLES_Tn` macro and `T<n>` macro. Needs a migration path, because every user has to convert their `tool_n.cfg`. For v1, keep `_VARIABLES_Tn` and read it from Python.
  - Use `printer.load_object(config, 'lineux_changer')` inside `load_config_prefix`, so tool sections can load before the main section.
  - The old `[gcode_macro T<n>]` sections must be removed first, or the duplicate command registration fails.
  - Decide the final module and section name (`btc` vs `lineux_changer`).
- [ ] One tool class per tool, replacing the numbered `T0`–`T3` macros. Each tool object holds its number, extruder name, offsets, input shaper, pressure advance, spool id, active flag and move lists, and registers its own `T<n>` command.
  - v1 already needs a small internal tool record built from `_VARIABLES_Tn` and registers `T<n>` from Python (section 3). v2 makes that record a full class that owns its own config section, so it depends on the native config sections item above.
  - Check what depends on `[gcode_macro T<n>]` variables today: `variable_spool_id` and `variable_active` are set with `SET_GCODE_VARIABLE MACRO=T<n>` in `btc.cfg` and `btc_spoolman.cfg`. Moonraker or the frontend may do the same. These need an equivalent command or status entry on the tool object.
  - A tool count taken from config replaces the `range(6)` probe in `start_check_carriage`.

## 7. Verification

### 7a. On this machine (no Klipper)

- [ ] Python syntax check (`python -m py_compile`)
- [ ] Unit tests with fake `printer`, `gcode`, `toolhead`, `gcode_button` and `configfile` objects. The tests record the G-code strings the module sends and compare them with the G-code the macros produce today.
- [ ] Move-list parser tests (`-128` sentinel, macro names, malformed entries)
- [ ] State tests: pickup, dropoff, failed pickup, failed dropoff, startup with and without a tool on the carriage, recovery
- [ ] Config validation tests (missing or bad options)
- [ ] Optional: review against a Klipper source checkout to confirm the internal APIs used (`register_command`, `toolhead`, `gcode_move`, `pause_resume`) exist in the target version

### 7b. On the printer (needs Klipper)

- [ ] Module loads on `FIRMWARE_RESTART`, `klippy.log` is clean
- [ ] Dry run: pickup and dropoff with the tool absent, low speed, hand near the emergency stop
- [ ] Offsets, input shaper and PA applied per tool
- [ ] Carriage sensor timing (`carriage_sense_delay`) behaves as it does with macros
- [ ] Spoolman integration unchanged
- [ ] Dockslide deploy/park order unchanged
- [ ] Pause during a print and recovery after an error
- [ ] Soak test: 100+ toolchanges (existing bashed macros)

Section 7b is the release gate. Mark all phases "untested on hardware" until it is done.

## 8. Docs and release

- [ ] Update `Klipper/README.md` (install steps, file list, status)
- [ ] Migration notes for existing users
- [ ] Rollback instructions

---

## Change log

Add one line per change: date, file, what changed, status.

| Date | File | Change | Status |
|---|---|---|---|
| | `CONVERSION_CHECKLIST.md` | Checklist created. No code changes yet. | Done |
| | `CONVERSION_CHECKLIST.md` | Added section 6b "Nice to have (v2)" with native `[lineux_tool N]` config sections. | Done |
| | `CONVERSION_CHECKLIST.md` | Added "one tool class per tool" to section 6b. | Done |
