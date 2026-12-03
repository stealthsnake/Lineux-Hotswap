# Lineux Hotswap - BTC (Bikin Toolchanger) as a Klipper extra
#
# Python replacement for the BTC Jinja macros (btc.cfg, btc_variables.cfg).
# Owns tool state, pickup/dropoff sequencing, carriage sensing, per-tool
# offsets / input shaper / pressure advance, extruder sync, startup
# registration, recovery, and the M109 / M900 / SET_PRESSURE_ADVANCE
# overrides.
#
# Per-tool settings live in [btc_tool N] sections (btc_tool.py).
# Dockslide, LEDs, Spoolman, Tubby, bash macros and PRINT_START/END stay as
# macros.  They read this module through printer.btc.* (see get_status()).
#
# Install: symlink btc.py and btc_tool.py into klippy/extras/ (see install.sh).
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import logging

from .btc_tool import fmt, Move

STARTUP_PROMPT_TITLE = "BTC Startup: Tool Detected!"


class BTC:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        # ---- user options ------------------------------------------------
        self.travel_speed = config.getfloat('travel_speed', 100., above=0.)
        self.toolchange_speed = config.getfloat('toolchange_speed', 100.,
                                                above=0.)
        self.wipe_speed = config.getfloat('wipe_speed', 100., above=0.)
        self.z_hop = config.getfloat('z_hop', 2., minval=0.)
        self.temp_allow = config.getfloat('temp_allow', 4., minval=0.)
        self.enable_spoolman_integration = config.getboolean(
            'enable_spoolman_integration', False)
        self.carriage_sense_delay = config.getfloat('carriage_sense_delay',
                                                    0.3, minval=0.)
        self.carriage_sense_name = config.get('carriage_sense',
                                              'carriage_sense')
        self.shared_extruder = config.get('shared_extruder',
                                          'shared_extruder')
        self.sling_mode = config.getboolean('sling_mode', False)
        self.tool_approachlocation_z = config.getfloat(
            'tool_approachlocation_z', 0., minval=0.)
        self.z_adjust = config.getfloat('z_adjust', 0.)
        self.startup_delay = config.getfloat('startup_delay', 5., minval=0.)
        # ---- tools -------------------------------------------------------
        self.tools = {}
        for section in config.get_prefix_sections('btc_tool '):
            tool = self.printer.load_object(config, section.get_name())
            self.tools[tool.number] = tool
        if not self.tools:
            raise config.error("[btc] needs at least one [btc_tool N] section")
        # ---- runtime state (read by macros through printer.btc) ----------
        self.tool_current = -1
        self.use_dockslide = False
        self.from_pickup = False
        self.last_dropoff_successful = False
        self.base_limit_accel = 0.
        self.base_limit_scv = 0.
        self._prev_m109 = None
        self._prev_set_pa = None
        # ---- events and commands -----------------------------------------
        self.printer.register_event_handler('klippy:connect',
                                            self._handle_connect)
        self.printer.register_event_handler('klippy:ready',
                                            self._handle_ready)
        for name, func, desc in [
            ('CHECK_TOOL', self.cmd_CHECK_TOOL,
             "Report the tool BTC believes is on the carriage"),
            ('GET_TOOL_STATES', self.cmd_GET_TOOL_STATES,
             "Report the carriage sensor state"),
            ('CHECK_CARRIAGE', self.cmd_CHECK_CARRIAGE,
             "Verify the carriage sensor and apply the tool state"),
            ('SANITY_CHECK_TOOLS', self.cmd_SANITY_CHECK_TOOLS,
             "Check that BTC state matches the carriage sensor"),
            ('TOOL_PICKUP', self.cmd_TOOL_PICKUP, "Pick up a tool"),
            ('TOOL_DROPOFF', self.cmd_TOOL_DROPOFF, "Drop off a tool"),
            ('RECOVER_WITH_TOOL', self.cmd_RECOVER_WITH_TOOL,
             "Tell BTC which tool is mounted, without moving"),
            ('REGISTER_STARTUP_TOOL', self.cmd_REGISTER_STARTUP_TOOL,
             "Register the tool mounted at startup"),
            ('M900', self.cmd_M900,
             "Set pressure advance (Marlin linear advance K)"),
            ('BTC_SET_TOOL', self.cmd_BTC_SET_TOOL,
             "Change a tool's offsets, shaper or pressure advance in memory"),
            ('BTC_SAVE_TOOL', self.cmd_BTC_SAVE_TOOL,
             "Save a tool's offsets, shaper and pressure advance with "
             "SAVE_CONFIG"),
            ('BTC_SET_TOOL_SPOOL', self.cmd_BTC_SET_TOOL_SPOOL,
             "Assign a Spoolman spool to a tool"),
        ]:
            self.gcode.register_command(name, func, desc=desc)

    # ======================================================================
    # Small helpers
    # ======================================================================
    def _run(self, script):
        self.gcode.run_script_from_command(script)

    def _respond(self, msg):
        self.gcode.respond_info("BTC: " + msg)

    def _error(self, msg):
        return self.printer.command_error("BTC: " + msg)

    def _command_exists(self, name):
        return name.upper() in self.gcode.get_command_help()

    def _run_if_exists(self, name):
        if self._command_exists(name):
            self._run(name)

    def _led(self, name):
        self._run_if_exists(name)

    def _toolhead(self):
        return self.printer.lookup_object('toolhead')

    def _toolhead_status(self):
        return self._toolhead().get_status(self.reactor.monotonic())

    def _xy_homed(self):
        homed = self._toolhead_status()['homed_axes']
        return 'x' in homed and 'y' in homed

    def _is_printing(self):
        stats = self.printer.lookup_object('print_stats', None)
        if stats is None:
            return False
        state = stats.get_status(self.reactor.monotonic())['state']
        return state == 'printing'

    def _carriage_pressed(self):
        button = self.printer.lookup_object(
            'gcode_button ' + self.carriage_sense_name, None)
        if button is None:
            raise self._error("[gcode_button %s] not found; set the "
                              "'carriage_sense' option in [btc]"
                              % (self.carriage_sense_name,))
        state = button.get_status(self.reactor.monotonic())['state']
        return state == 'PRESSED'

    def _get_tool(self, number):
        tool = self.tools.get(number)
        if tool is None:
            raise self._error("Tool %d is not configured (have: %s)"
                              % (number, ', '.join(
                                  str(n) for n in sorted(self.tools))))
        return tool

    def _fail(self, msg, pause_if_printing=True):
        """Report a toolchange failure: pause when printing, else raise."""
        self._led('HOTSWAP_LED_ERROR')
        if pause_if_printing and self._is_printing():
            self._respond(msg + " Pausing print...")
            self._run('PAUSE')
            return
        raise self._error(msg)

    def _wait_for_sensor(self):
        """Let the move queue finish and the carriage switch settle before
        it is read.  The macros read the switch while moves were still
        queued ahead of the printer."""
        toolhead = self._toolhead()
        toolhead.wait_moves()
        if self.carriage_sense_delay > 0.:
            toolhead.dwell(self.carriage_sense_delay)
            toolhead.wait_moves()

    def _z_hop(self, up):
        if self.z_hop == 0.:
            return
        self._run('SAVE_GCODE_STATE NAME=TOOL_ZHOP_STATE')
        try:
            self._run('G91')
            self._run('G0 Z%s%s' % ('' if up else '-', fmt(self.z_hop)))
        finally:
            self._run('RESTORE_GCODE_STATE NAME=TOOL_ZHOP_STATE')

    # ======================================================================
    # Status
    # ======================================================================
    def get_status(self, eventtime=None):
        return {
            'tool_current': self.tool_current,
            'tools': sorted(self.tools),
            'use_dockslide': self.use_dockslide,
            'from_pickup': self.from_pickup,
            'last_dropoff_successful': self.last_dropoff_successful,
            'travel_speed': self.travel_speed,
            'toolchange_speed': self.toolchange_speed,
            'wipe_speed': self.wipe_speed,
            'z_hop': self.z_hop,
            'temp_allow': self.temp_allow,
            'enable_spoolman_integration': self.enable_spoolman_integration,
            'carriage_sense_delay': self.carriage_sense_delay,
            'sling_mode': self.sling_mode,
            'tool_approachlocation_z': self.tool_approachlocation_z,
            'z_adjust': self.z_adjust,
            'base_limit_accel': self.base_limit_accel,
            'base_limit_scv': self.base_limit_scv,
        }

    # ======================================================================
    # Klipper events
    # ======================================================================
    def _handle_connect(self):
        # Wrap commands that Klipper registers when the extruders load.
        self._prev_m109 = self.gcode.register_command('M109', None)
        self.gcode.register_command(
            'M109', self.cmd_M109,
            desc="Set hotend temperature and wait (BTC)")
        self._prev_set_pa = self.gcode.register_command(
            'SET_PRESSURE_ADVANCE', None)
        if self._prev_set_pa is not None:
            self.gcode.register_command(
                'SET_PRESSURE_ADVANCE', self.cmd_SET_PRESSURE_ADVANCE,
                desc="Set pressure advance (defaults to the shared extruder)")

    def _handle_ready(self):
        self.use_dockslide = self._command_exists('DOCKSLIDE_HOME')
        status = self._toolhead_status()
        self.base_limit_accel = status['max_accel']
        self.base_limit_scv = status['square_corner_velocity']
        self._restore_spools()
        self.reactor.register_timer(self._startup_timer,
                                    self.reactor.monotonic()
                                    + self.startup_delay)

    # ======================================================================
    # Simple commands
    # ======================================================================
    def cmd_CHECK_TOOL(self, gcmd):
        if self.tool_current < 0:
            gcmd.respond_info("Current BTC Active Tool: None")
        else:
            gcmd.respond_info("Current BTC Active Tool: %d"
                              % (self.tool_current,))

    def cmd_GET_TOOL_STATES(self, gcmd):
        state = 'PRESSED' if self._carriage_pressed() else 'RELEASED'
        gcmd.respond_info("Carriage Sensor State: %s" % (state,))
        gcmd.respond_info("Dock Sensing: Disabled (Single Carriage Switch "
                          "Setup)")

    def cmd_SANITY_CHECK_TOOLS(self, gcmd):
        failure = gcmd.get_int('FAILURE', 0)
        pause = gcmd.get_int('PAUSE', 0)
        engaged = self._carriage_pressed()
        if engaged and self.tool_current == -1:
            self._sanity_error(failure, pause,
                               "Tool detected on carriage, but no active "
                               "tool is assigned in BTC!")
        elif not engaged and self.tool_current != -1:
            self._sanity_error(failure, pause,
                               "Tool %d assigned as active, but no tool "
                               "detected on carriage sensor!"
                               % (self.tool_current,))
        else:
            gcmd.respond_info("Sanity check passed: Tool state matches "
                              "carriage sensor.")

    def _sanity_error(self, failure, pause, msg):
        self._led('HOTSWAP_LED_ERROR')
        if failure:
            raise self._error(msg)
        if pause:
            self._respond(msg)
            self._run('PAUSE')
            return
        self.printer.invoke_shutdown("BTC: " + msg)

    # ======================================================================
    # Carriage check and applying a tool's state
    # ======================================================================
    def cmd_CHECK_CARRIAGE(self, gcmd):
        target = gcmd.get_int('TOOLNUMBER', self.tool_current)
        if target < 0:
            target = 0
        self._respond("Check carriage start.")
        if not self._carriage_pressed():
            self._respond("Carriage empty (sensor RELEASED)")
            self.tool_current = -1
            self._led('HOTSWAP_LED_EMPTY')
        else:
            self._respond("Carriage engaged. Verifying T%d" % (target,))
            self._check_carriage_second(target, frompickup=False)
        self._update_frontend()

    def _apply_tool(self, tool):
        """Apply a tool's extruder, pressure advance, offsets and shaper."""
        self._run('ACTIVATE_EXTRUDER EXTRUDER=%s' % (tool.extruder_name,))
        self._run('SYNC_EXTRUDER_MOTION EXTRUDER=%s MOTION_QUEUE=%s'
                  % (self.shared_extruder, tool.extruder_name))
        self._run('SET_PRESSURE_ADVANCE EXTRUDER=%s ADVANCE=%s'
                  % (self.shared_extruder, fmt(tool.pressure_advance)))
        if self._xy_homed():
            self._run('SET_GCODE_OFFSET X=%s Y=%s MOVE=1'
                      % (fmt(tool.xoffset), fmt(tool.yoffset)))
            if self.tool_approachlocation_z > 0:
                self._run('SET_GCODE_OFFSET MOVE=1 Z=%s' % (fmt(tool.zoffset),))
                self._run('SET_GCODE_OFFSET MOVE=1 Z_ADJUST=%s'
                          % (fmt(self.z_adjust),))
                self._respond("Z offset now %s (adjusted by %s)"
                              % (fmt(tool.zoffset), fmt(self.z_adjust)))
        script = tool.shaper_script()
        if script is not None:
            if self.printer.lookup_object('input_shaper', None) is None:
                self._respond("T%d has input shaper values but there is no "
                              "[input_shaper] section; skipping."
                              % (tool.number,))
            else:
                self._run(script)

    def _check_carriage_second(self, number, frompickup):
        tool = self._get_tool(number)
        if self._carriage_pressed():
            self._respond("T%d at carriage" % (number,))
            self.tool_current = number
            if frompickup:
                self._led('HOTSWAP_LED_TOOL')
            self._apply_tool(tool)
            if frompickup:
                self._z_hop(up=False)
            return True
        self._respond("T%d not at carriage" % (number,))
        self.tool_current = -1
        if frompickup:
            self._fail("Tool %d not detected at carriage!!" % (number,))
        else:
            self._led('HOTSWAP_LED_EMPTY')
        return False

    def _update_frontend(self):
        for number, tool in sorted(self.tools.items()):
            tool.active = (number == self.tool_current)
        self._run_if_exists('set_caselight_leds_on')
        if not self.enable_spoolman_integration:
            return
        if self.tool_current == -1:
            self._respond("No tool is active; clearing active spool")
            self._run_if_exists('CLEAR_ACTIVE_SPOOL')
            return
        tool = self.tools.get(self.tool_current)
        if tool is not None and tool.spool_id is not None:
            self._respond("Tool %d is active. Active spool is now %s"
                          % (tool.number, tool.spool_id))
            if self._command_exists('SET_ACTIVE_SPOOL'):
                self._run('SET_ACTIVE_SPOOL ID=%s' % (tool.spool_id,))
        elif tool is not None:
            # Active tool has no spool assigned.
            self._run_if_exists('CLEAR_ACTIVE_SPOOL')

    # ======================================================================
    # Move runner shared by pickup and dropoff
    # ======================================================================
    def _run_sequence(self, state_name, approach, moves, label,
                      skip_park=False, before=None):
        """Run approach + move list with base accel limits, restoring the
        gcode state and velocity limits even if a move fails."""
        status = self._toolhead_status()
        last_accel = status['max_accel']
        last_scv = status['square_corner_velocity']
        base_accel = self.base_limit_accel or last_accel
        base_scv = self.base_limit_scv or last_scv
        self._run('SET_VELOCITY_LIMIT ACCEL=%s SQUARE_CORNER_VELOCITY=%s'
                  % (fmt(base_accel), fmt(base_scv)))
        failed = True
        try:
            self._run('SAVE_GCODE_STATE NAME=%s' % (state_name,))
            try:
                self._run('G90')
                if before is not None:
                    before()
                self._respond("Move to approach location %s"
                              % (approach.describe(),))
                self._run(approach.gcode())
                for index, entry in enumerate(moves):
                    if isinstance(entry, Move):
                        self._respond("Move to position %d %s"
                                      % (index, entry.describe()))
                        self._run(entry.gcode())
                    elif skip_park and entry.text == 'DOCKSLIDE_PARK':
                        continue
                    else:
                        self._respond("Running %s" % (entry.text,))
                        self._run(entry.text)
                failed = False
            finally:
                self._safe_restore(
                    'RESTORE_GCODE_STATE NAME=%s' % (state_name,), failed)
        finally:
            self._safe_restore(
                'SET_VELOCITY_LIMIT ACCEL=%s SQUARE_CORNER_VELOCITY=%s'
                % (fmt(last_accel), fmt(last_scv)), failed)

    def _safe_restore(self, script, already_failing):
        try:
            self._run(script)
        except Exception:
            if not already_failing:
                raise
            logging.exception("BTC: cleanup '%s' failed", script)

    # ======================================================================
    # Dropoff
    # ======================================================================
    def cmd_TOOL_DROPOFF(self, gcmd):
        number = gcmd.get_int('TOOLNUMBER', 0)
        self.tool_dropoff(number, frompickup=False)

    def tool_dropoff(self, number, frompickup):
        self.last_dropoff_successful = False
        if not self._xy_homed():
            raise self._error("Must home xy first!")
        self._get_tool(number)
        if not frompickup:
            if not self._carriage_pressed():
                self._respond("Carriage empty (sensor RELEASED)")
                self.tool_current = -1
                self._led('HOTSWAP_LED_EMPTY')
            elif self.tool_current not in (-1, number):
                # The macros assumed the requested tool was the mounted
                # one, which would drive the wrong tool into this dock.
                self._led('HOTSWAP_LED_ERROR')
                raise self._error("Dropoff tool %d but active tool is %d, "
                                  "aborting" % (number, self.tool_current))
            else:
                self._respond("Carriage engaged. Verifying T%d" % (number,))
                self._check_carriage_second(number, frompickup=False)
        self._dropoff_second(number, frompickup)
        self._update_frontend()

    def _dropoff_second(self, number, frompickup):
        if number != self.tool_current:
            self._led('HOTSWAP_LED_ERROR')
            raise self._error("Dropoff tool %d but active tool is %d, "
                              "aborting" % (number, self.tool_current))
        tool = self.tools[number]
        self._respond("Dropoff tool %d, active tool is %d - Proceeding "
                      "dropoff" % (number, self.tool_current))
        # XY offsets to zero so docking is not misaligned.
        self._run('SET_GCODE_OFFSET MOVE=1 X=0 Y=0')

        def before():
            if self.sling_mode:
                self._run('SET_GCODE_OFFSET MOVE=1 Z=0')

        self._run_sequence('TOOL_DROPOFF_STATE', tool.dropoff_approach,
                           tool.dropoff_moves, 'dropoff',
                           skip_park=frompickup, before=before)
        self._toolhead().wait_moves()
        self._verify_dropoff(number, fromdropoff=True)

    def _verify_dropoff(self, number, fromdropoff):
        if not self._carriage_pressed():
            self._respond("T%d dropped off successfully (carriage sensor "
                          "cleared)" % (number,))
            self.tool_current = -1
            self._led('HOTSWAP_LED_EMPTY')
            if fromdropoff:
                self.last_dropoff_successful = True
                self.from_pickup = False
            return
        self._respond("T%d dropoff failed! Tool still detected on carriage."
                      % (number,))
        self._led('HOTSWAP_LED_ERROR')
        if fromdropoff:
            self._fail("Tool %d failed to release from carriage!!" % (number,))

    # ======================================================================
    # Pickup
    # ======================================================================
    def cmd_TOOL_PICKUP(self, gcmd):
        number = gcmd.get_int('TOOLNUMBER', 0)
        fromhoming = gcmd.get_int('FROMHOMING', 0)
        self.tool_pickup(number, bool(fromhoming))

    def tool_pickup(self, number, fromhoming=False):
        """Pick up a tool, dropping the current one first.  Returns True if
        a pickup was performed."""
        if not self._xy_homed():
            raise self._error("Must home xy first!")
        tool = self._get_tool(number)
        if self.tool_current == number:
            self._respond("Tool %d is already on carriage." % (number,))
            return False
        self._z_hop(up=True)
        performed_dropoff = False
        current = self.tool_current
        if current > -1:
            self._respond("Pickup tool %d, active tool is %d. Now dropping "
                          "off active tool" % (number, current))
            self.from_pickup = True
            if fromhoming:
                old = self.tools[current]
                self._run('SET_GCODE_OFFSET X=%s Y=%s MOVE=1'
                          % (fmt(-old.xoffset), fmt(-old.yoffset)))
            self.tool_dropoff(current, frompickup=True)
            performed_dropoff = True
        if performed_dropoff and not self.last_dropoff_successful:
            # The dropoff already reported the failure (raised, or paused the
            # print). Do not move on to the pickup.
            self._respond("ERROR tool dropoff failed. Please check "
                          "manually, and run T%d before continuing"
                          % (number,))
            return False
        self._pickup_moves(tool)
        return True

    def _pickup_moves(self, tool):
        self._led('HOTSWAP_LED_PICKUP')
        self._respond("Pickup tool %d" % (tool.number,))
        if not self.sling_mode:
            self._run('SET_GCODE_OFFSET MOVE=1 Z=%s' % (fmt(tool.zoffset),))
            self._run('SET_GCODE_OFFSET MOVE=1 Z_ADJUST=%s'
                      % (fmt(self.z_adjust),))
        else:
            self._run('SET_GCODE_OFFSET MOVE=1 Z=0')
            self._run('SET_GCODE_OFFSET MOVE=1 Z_ADJUST=0')
        self._respond("Z offset now %s (adjusted by %s)"
                      % (fmt(tool.zoffset), fmt(self.z_adjust)))
        self._run_sequence('TOOL_PICKUP_STATE', tool.pickup_approach,
                           tool.pickup_moves, 'pickup')
        self._wait_for_sensor()
        self._check_carriage_second(tool.number, frompickup=True)
        self._update_frontend()

    # ======================================================================
    # T<n>
    # ======================================================================
    def select_tool(self, number):
        tool = self._get_tool(number)
        performed = self.tool_pickup(number)
        if self.tool_current == number:
            self._run('ACTIVATE_EXTRUDER EXTRUDER=%s' % (tool.extruder_name,))
            if not performed:
                self._update_frontend()

    # ======================================================================
    # Recovery and startup registration
    # ======================================================================
    def cmd_RECOVER_WITH_TOOL(self, gcmd):
        number = gcmd.get_int('TOOL', -1)
        if number == -1:
            self._led('HOTSWAP_LED_ERROR')
            raise gcmd.error("BTC Recovery: You must specify a tool number! "
                             "Example: RECOVER_WITH_TOOL TOOL=1")
        tool = self._get_tool(number)
        self._respond("Recovery: Updating active states for Tool %d"
                      % (number,))
        self.tool_current = number
        self.last_dropoff_successful = True
        self.from_pickup = False
        self._check_carriage_second(number, frompickup=False)
        if self.tool_current == number:
            self._run('SET_GCODE_OFFSET X=%s Y=%s Z=%s'
                      % (fmt(tool.xoffset), fmt(tool.yoffset),
                         fmt(tool.zoffset)))
            self._run('SET_GCODE_OFFSET Z_ADJUST=%s' % (fmt(self.z_adjust),))
        else:
            self._respond("Recovery: no tool detected on the carriage, "
                          "offsets not applied.")
        self._update_frontend()
        self._respond("Recovery: Tool registers updated. Click RESUME to let "
                      "the toolhead return.")

    def cmd_REGISTER_STARTUP_TOOL(self, gcmd):
        self.gcode.respond_raw("// action:prompt_end")
        self.cmd_RECOVER_WITH_TOOL(gcmd)
        self._led('_BTC_LED_SUCCESS')

    def _startup_timer(self, eventtime):
        try:
            with self.gcode.get_mutex():
                self._startup_check()
        except Exception:
            logging.exception("BTC: startup carriage check failed")
        return self.reactor.NEVER

    def _startup_check(self):
        if self._carriage_pressed():
            self._respond("Tool detected on carriage at startup! Prompting "
                          "user for registration.")
            if self.printer.lookup_object(
                    'delayed_gcode _BTC_LED_BLINK_LOOP', None) is not None:
                self._run('UPDATE_DELAYED_GCODE ID=_BTC_LED_BLINK_LOOP '
                          'DURATION=0.1')
            self._prompt_startup_tool()
            self._respond("------------------------------------")
            self._respond("ACTION REQUIRED: Tool mounted on carriage.")
            self._respond("Run 'REGISTER_STARTUP_TOOL TOOL=N' (e.g. "
                          "REGISTER_STARTUP_TOOL TOOL=0)")
            self._respond("------------------------------------")
        else:
            self._respond("Carriage empty on startup. Proceeding normally.")
            self.tool_current = -1
            self._update_frontend()
            self._led('_BTC_LED_EMPTY')

    def _prompt_startup_tool(self):
        raw = self.gcode.respond_raw
        raw("// action:prompt_end")
        raw("// action:prompt_begin %s" % (STARTUP_PROMPT_TITLE,))
        raw("// action:prompt_text Select the tool currently mounted on the "
            "carriage:")
        raw("// action:prompt_button_group_start")
        for number in sorted(self.tools):
            raw("// action:prompt_button T%d|REGISTER_STARTUP_TOOL TOOL=%d"
                "|primary" % (number, number))
        raw("// action:prompt_button_group_end")
        raw("// action:prompt_show")

    # ======================================================================
    # Temperature and pressure advance overrides
    # ======================================================================
    def _extruder_for_tool(self, number):
        tool = self.tools.get(number)
        if tool is not None:
            return tool.extruder_name
        return 'extruder' if number == 0 else 'extruder%d' % (number,)

    def cmd_M109(self, gcmd):
        s = gcmd.get_float('S', None)
        if s is None:
            if self._prev_m109 is not None:
                self._prev_m109(gcmd)
                return
            raise gcmd.error("M109 requires S")
        t = gcmd.get_int('T', None, minval=0)
        if t is not None:
            self._run('M104 S%s T%d' % (fmt(s), t))
            sensor = self._extruder_for_tool(t)
        else:
            self._run('M104 S%s' % (fmt(s),))
            sensor = self._toolhead_status()['extruder']
        if s != 0.:
            self._run('TEMPERATURE_WAIT SENSOR=%s MINIMUM=%s'
                      % (sensor, fmt(s - self.temp_allow)))

    def cmd_M900(self, gcmd):
        pa = gcmd.get_float('K', minval=0.)
        if self.tool_current < 0:
            raise gcmd.error("Cannot set pressure advance: no tool selected")
        self._run('SET_PRESSURE_ADVANCE EXTRUDER=%s ADVANCE=%s'
                  % (self.shared_extruder, fmt(pa)))
        self.tools[self.tool_current].pressure_advance = pa

    def cmd_SET_PRESSURE_ADVANCE(self, gcmd):
        if gcmd.get('EXTRUDER', None) is None:
            raw = gcmd.get_raw_command_parameters()
            line = 'SET_PRESSURE_ADVANCE EXTRUDER=%s %s' % (
                self.shared_extruder, raw)
            params = dict(gcmd.get_command_parameters())
            params['EXTRUDER'] = self.shared_extruder
            gcmd = self.gcode.create_gcode_command(
                'SET_PRESSURE_ADVANCE', line.strip(), params)
        self._prev_set_pa(gcmd)

    # ======================================================================
    # Changing and saving per-tool values
    # ======================================================================
    def cmd_BTC_SET_TOOL(self, gcmd):
        number = gcmd.get_int('TOOL', self.tool_current)
        tool = self._get_tool(number)
        for param, attr in (('XOFFSET', 'xoffset'), ('YOFFSET', 'yoffset'),
                            ('ZOFFSET', 'zoffset')):
            value = gcmd.get_float(param, None)
            if value is not None:
                setattr(tool, attr, value)
        for param, attr in (('SHAPER_FREQ_X', 'shaper_freq_x'),
                            ('SHAPER_FREQ_Y', 'shaper_freq_y')):
            value = gcmd.get_float(param, None, minval=0.)
            if value is not None:
                setattr(tool, attr, value)
        for param, attr in (('SHAPER_TYPE_X', 'shaper_type_x'),
                            ('SHAPER_TYPE_Y', 'shaper_type_y')):
            value = gcmd.get(param, None)
            if value is not None:
                setattr(tool, attr, value.strip().lower())
        pa = gcmd.get_float('PRESSURE_ADVANCE', None, minval=0.)
        if pa is not None:
            tool.pressure_advance = pa
        if number == self.tool_current and self._carriage_pressed():
            self._apply_tool(tool)
        gcmd.respond_info("BTC: T%d values changed in memory. Use "
                          "BTC_SAVE_TOOL TOOL=%d to keep them."
                          % (number, number))

    def cmd_BTC_SAVE_TOOL(self, gcmd):
        number = gcmd.get_int('TOOL', self.tool_current)
        tool = self._get_tool(number)
        if self._is_printing():
            raise gcmd.error("BTC: SAVE_CONFIG restarts Klipper; "
                             "BTC_SAVE_TOOL cannot run while printing.")
        options = tool.persisted_options(gcmd.get('WHAT', 'ALL'))
        if not options:
            raise gcmd.error("BTC: T%d has nothing to save" % (number,))
        configfile = self.printer.lookup_object('configfile')
        section = 'btc_tool %d' % (number,)
        for option, value in options.items():
            configfile.set(section, option,
                           fmt(value) if isinstance(value, float) else value)
        gcmd.respond_info("BTC: Saving %s for T%d with SAVE_CONFIG. Klipper "
                          "will restart." % (', '.join(options), number))
        try:
            self._run('SAVE_CONFIG')
        except self.printer.command_error as e:
            raise self._error(
                "%s\nIf this mentions a conflict with an included value, "
                "remove these options from the included tool_N.cfg: %s. "
                "Their values must only live in the SAVE_CONFIG block."
                % (e, ', '.join(options)))

    # ======================================================================
    # Spoolman
    # ======================================================================
    def cmd_BTC_SET_TOOL_SPOOL(self, gcmd):
        number = gcmd.get_int('TOOL', self.tool_current)
        tool = self._get_tool(number)
        spool = gcmd.get_int('ID', -1)
        tool.spool_id = spool if spool > 0 else None
        if self.printer.lookup_object('save_variables', None) is not None:
            self._run('SAVE_VARIABLE VARIABLE=t%d__spool_id VALUE=%s'
                      % (number, tool.spool_id))
        if number == self.tool_current:
            self._update_frontend()

    def _restore_spools(self):
        if not self.enable_spoolman_integration:
            return
        saved = self.printer.lookup_object('save_variables', None)
        if saved is None:
            return
        variables = saved.get_status(self.reactor.monotonic())['variables']
        for number, tool in self.tools.items():
            key = 't%d__spool_id' % (number,)
            if variables.get(key) is not None:
                tool.spool_id = variables[key]


def load_config(config):
    return BTC(config)
