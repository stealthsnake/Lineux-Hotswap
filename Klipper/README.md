# Overview
Bikin Toolchanger (BTC) is a Klipper Python module (`Klipper/extras/btc.py`, `btc_tool.py`) with a small set of
supporting macros. It started as pure macros using snippets of code from the
[Magswitch](https://github.com/jera-sea/MagSwitch-Toolchanger) project and the
[Klicky Probe](https://github.com/jlas1/Klicky-Probe). The toolchange logic now lives in Python; Dockslide, LEDs,
Spoolman, Tubby, the bash tests and PRINT_START/END are still macros.

# Status
**Untested on hardware.** The module passes its unit tests (fake Klipper objects, plus Klipper's real `gcode.py`),
but no toolchange has been run on a printer yet. Follow the [hardware test list](#hardware-test-list) before
printing with it. The previous macro version is kept in [`legacy/`](legacy) for rollback.

Requires mainline Klipper (uses `SYNC_EXTRUDER_MOTION`).

# Nozzle Offset Calibration Tool
You can use Tubby, Intai, Nudge, Mellow Zero Precision, or any camera calibration or manual calibration.

# Files
| File | Purpose |
|---|---|
| `extras/btc.py`, `extras/btc_tool.py` | The module. Linked into Klipper by `install.sh`. |
| `btc.cfg` | Main file, required. Includes the others and holds `[btc]`. |
| `btc_carriage.cfg` | Carriage hardware (sensor, shared extruder stepper, probe, ...), required |
| `tool_0.cfg` ... `tool_3.cfg` | One per tool: `[btc_tool N]` plus that hotend's `[extruderN]`, required |
| `btc_leds.cfg` | LED macros, required |
| `dockslide.cfg` | Required if using Dockslide |
| `bashed_macros.cfg` | Stress test of the hotend changer, required after set up |
| `btc_tubby.cfg` | Macros for the Tubby tool, needed during nozzle offset calibration |
| `btc_tubby_z.cfg` | Z calibration only, if using a camera for X and Y |
| `btc_extras.cfg` | Sample PRINT_START / PRINT_END / homing override / PAUSE / RESUME |
| `btc_spoolman.cfg` | Required if using Spoolman |
| `legacy/` | The old pure-macro version |

# Install
On the printer (Klipper in `~/klipper`, this repo in `~/Lineux-Hotswap`):

```
cd ~/Lineux-Hotswap
bash install.sh            # links the module into ~/klipper/klippy/extras
```

Options: `-k /path/to/klipper`, `-r` (restart Klipper afterwards), `-u` (uninstall).

Add to `printer.cfg`:
```
[include Lineux-Hotswap/Klipper/btc.cfg]
```
(or copy the `Klipper` folder into your config directory and use `[include btc.cfg]`).

To get updates from Moonraker, add to `moonraker.conf`:
```
[update_manager Lineux-Hotswap]
type: git_repo
path: ~/Lineux-Hotswap
origin: https://github.com/3dfiyMyLife/Lineux-Hotswap.git
primary_branch: main
managed_services: klipper
```
The module files are symlinks into the repo, so an update takes effect after the Klipper restart that Moonraker
performs.

# Configuration
`[btc]` in `btc.cfg` holds the global settings (all optional, see the comments in the file). Each tool has a
`[btc_tool N]` section in `tool_N.cfg`:

| Option | Meaning |
|---|---|
| `pickup_approach`, `dropoff_approach` | `x, y, z, speed`. First move of the sequence. `-128` means "do not move this axis". Speed is mm/s. |
| `pickup_moves`, `dropoff_moves` | One entry per line. `x, y, z, speed` is a move. Anything else is a command or macro name to run at that point (`DOCKSLIDE_DEPLOY`, `TOOL_RETRACT`, ...). |
| `extruder` | Hotend extruder name. Default `extruder` for tool 0, `extruderN` otherwise. |
| `xoffset`, `yoffset`, `zoffset` | Nozzle offsets. Default 0. |
| `shaper_freq_x/y`, `shaper_type_x/y` | Input shaper for this tool. If unset, the input shaper is not changed. |
| `pressure_advance` | Default 0. |

The move lists are checked when Klipper starts. A wrong number of fields, a non-number, a zero speed or an empty
list stops the start with a message naming the section and line.

The `T0`, `T1`, ... commands are registered by the module for each `[btc_tool N]`. Do not also define
`[gcode_macro T0]`: Klipper refuses to start with a duplicate command.

The move generators in `Helper Script/` print blocks in this format.

# Commands
| Command | |
|---|---|
| `T<n>` | Pick up tool n (drops off the current tool first). |
| `TOOL_PICKUP TOOLNUMBER=n [FROMHOMING=1]`, `TOOL_DROPOFF TOOLNUMBER=n` | Same as before. |
| `CHECK_CARRIAGE [TOOLNUMBER=n]`, `CHECK_TOOL`, `GET_TOOL_STATES`, `SANITY_CHECK_TOOLS [FAILURE=1] [PAUSE=1]` | Sensor and state checks. |
| `RECOVER_WITH_TOOL TOOL=n`, `REGISTER_STARTUP_TOOL TOOL=n` | Tell BTC which tool is mounted without moving. |
| `M109`, `M900 K=`, `SET_PRESSURE_ADVANCE` | Overrides, as before. `SET_PRESSURE_ADVANCE` without `EXTRUDER=` applies to the shared extruder. |
| `BTC_SET_TOOL [TOOL=n] [XOFFSET= YOFFSET= ZOFFSET= SHAPER_FREQ_X= SHAPER_FREQ_Y= SHAPER_TYPE_X= SHAPER_TYPE_Y= PRESSURE_ADVANCE=]` | Change a tool's values in memory. Re-applied at once if that tool is mounted. |
| `BTC_SAVE_TOOL [TOOL=n] [WHAT=ALL\|OFFSETS\|SHAPER\|PA]` | Save the tool's values with `SAVE_CONFIG`. |
| `BTC_SET_TOOL_SPOOL TOOL=n [ID=spool]` | Assign a Spoolman spool (no `ID` clears it). |

## Keeping tuned values
`BTC_SET_TOOL` changes values until Klipper restarts. `BTC_SAVE_TOOL` writes them to the `SAVE_CONFIG` block of
`printer.cfg` and **restarts Klipper**, so it refuses to run while printing. M900 only changes memory.

Klipper refuses to save an option that is also defined in an included file (`SAVE_CONFIG ... conflicts with included
value`). Because `tool_N.cfg` is included, the offsets, shaper and pressure advance options are not set there. If you
define them in `tool_N.cfg` they work, but `BTC_SAVE_TOOL` will fail until you delete them from that file.

# Reading BTC state from your own macros
`printer.btc` has: `tool_current` (-1 when empty), `tools` (list of tool numbers), `use_dockslide`, `from_pickup`,
`last_dropoff_successful`, `travel_speed`, `toolchange_speed`, `wipe_speed`, `z_hop`, `temp_allow`,
`enable_spoolman_integration`, `carriage_sense_delay`, `sling_mode`, `tool_approachlocation_z`, `z_adjust`,
`base_limit_accel`, `base_limit_scv`. Each tool is `printer["btc_tool N"]` with `active`, `spool_id`, `extruder`, the
offsets, the shaper values and `pressure_advance`.

# Migrating from the macro version
1. Run `install.sh` and update the repo's `Klipper` files (or copy them over yours).
2. Delete from your config: every `[gcode_macro T<n>]`, `[gcode_macro _VARIABLES_T<n>]`, `[gcode_macro _BTC_VARIABLES]`
   and your own copies of `M109`, `M900`, `SET_PRESSURE_ADVANCE`, `CHECK_TOOL` and the other macros listed under
   Commands. Delete `btc_variables.cfg` from your includes.
3. Move your settings:

   | Old | New |
   |---|---|
   | `variable_btc_travel_speed`, `_toolchange_speed`, `_wipe_speed`, `_z_hop`, `_temp_allow` | `[btc]` `travel_speed`, `toolchange_speed`, `wipe_speed`, `z_hop`, `temp_allow` |
   | `variable_btc_enable_spoolman_integration`, `carriage_sense_delay`, `sling_mode`, `tool_approachlocation_z` | `[btc]` `enable_spoolman_integration`, `carriage_sense_delay`, `sling_mode`, `tool_approachlocation_z` |
   | `variable_gcode_offset_z_adjust` | `[btc]` `z_adjust` |
   | `variable_btc_inc_leds` | removed (was not used) |
   | `variable_pickup_approachlocation: [x,y,z,f]` | `pickup_approach: x, y, z, f` |
   | `variable_pickup_moves: ["DOCKSLIDE_DEPLOY", "-128,50,-128,700", ...]` | `pickup_moves:` with one entry per indented line |
   | `variable_xoffset` / `yoffset` / `zoffset` | `BTC_SET_TOOL` then `BTC_SAVE_TOOL` (see above) |
   | `variable_shaperfreq_x` / `shapertype_x` | `shaper_freq_x` / `shaper_type_x`, saved the same way |
   | `variable_pressure_advance` | `pressure_advance`, saved the same way |
   | `printer["gcode_macro _BTC_VARIABLES"].tool_current_asperbtc` | `printer.btc.tool_current` |
   | `printer["gcode_macro _BTC_VARIABLES"].numoftool` | `printer.btc.tools` |
   | `SET_GCODE_VARIABLE MACRO=T0 VARIABLE=spool_id VALUE=5` | `BTC_SET_TOOL_SPOOL TOOL=0 ID=5` |

4. Restart Klipper and run through the hardware test list.

## Behaviour differences from the macros
* The carriage sensor is read after the queued moves have finished and `carriage_sense_delay` has passed. The macros
  read it while moves were still queued.
* Pickup and dropoff sequences send `G90` after saving the G-code state, so absolute move lists no longer depend on the
  caller's coordinate mode. The state is restored afterwards, also when a move fails.
* `TOOL_DROPOFF TOOLNUMBER=n` refuses when BTC knows another tool is mounted. The macros assumed the sensor was
  reporting tool n and would have driven the wrong tool into dock n.
* Move coordinates are read as decimals. The macros cut later-move coordinates to whole numbers.
* Failures pause the print when printing and raise an error otherwise (the macros called `PAUSE` unconditionally in
  some places).
* The startup carriage check runs `startup_delay` seconds (default 5) after Klipper is ready.

# Rollback
```
bash install.sh -u                  # remove the module links
```
then copy the files from `Klipper/legacy/` over `Klipper/` (or point your include at `legacy/btc.cfg`) and restart
Klipper. Your saved `[btc_tool N]` values in the `SAVE_CONFIG` block are ignored by the old version; delete them
if Klipper complains about unknown sections.

# Tests
```
python -m pytest                    # fakes only, no Klipper needed
KLIPPER_SRC=/path/to/klipper python -m pytest    # also runs against Klipper's real gcode.py
```

# Hardware test list
Do these in order, with a hand near the emergency stop, low speeds, and the bed lowered:
- [ ] `FIRMWARE_RESTART`: `klippy.log` has no errors, `CHECK_TOOL` answers, `QUERY_CARRIAGE` shows the sensor.
- [ ] Start with a tool mounted: the registration prompt appears and `REGISTER_STARTUP_TOOL TOOL=n` works.
- [ ] Dropoff with a tool mounted, then pickup, at reduced speed (edit the move speeds or use the printer speed
      override), watching the first run.
- [ ] Offsets, input shaper and pressure advance are applied per tool (`GET_POSITION`, `SET_INPUT_SHAPER`,
      `SET_PRESSURE_ADVANCE` with no arguments).
- [ ] The carriage sensor reads correctly after a pickup, and a pickup with the dock empty reports the error.
- [ ] Spoolman changes spool on toolchange (if used).
- [ ] Dockslide deploys before and parks after the moves.
- [ ] `PAUSE` during a print on a failed toolchange, then `RECOVER_WITH_TOOL` and `RESUME`.
- [ ] `BTC_SET_TOOL` and `BTC_SAVE_TOOL`: the values survive the restart.
- [ ] 100 or more toolchanges with `BASH_TOOLCHANGE` and `BASH_RANDOM_TOOLCHANGE`.

# Video guide
Made for the macro version; the hardware steps are unchanged.

[![IMAGE ALT TEXT HERE](https://github.com/3dfiyMyLife/Lineux-Hotswap/blob/main/Images/btc_klipper_hotswap.png)](https://youtu.be/aBgHKiLgzWA?si=D5ylQy5s1Cmdv41K)
