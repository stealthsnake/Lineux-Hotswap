"""Overrides (M109, M900, SET_PRESSURE_ADVANCE), startup, recovery, saving."""
import pytest

import fakes
from fakes import CommandError, make_printer
from test_toolchange import T1_OPTIONS, run

SPOOL_MACROS = fakes.MACRO_COMMANDS + ('SET_ACTIVE_SPOOL',
                                       'CLEAR_ACTIVE_SPOOL')


# ---- overrides ------------------------------------------------------------
def test_wrapping_happens_on_connect_and_replaces_handlers():
    printer = make_printer(load=False)
    base_m109 = printer.gcode.handlers['M109']
    base_pa = printer.gcode.handlers['SET_PRESSURE_ADVANCE']
    printer.btc = printer.load_object(printer.config('btc'), 'btc')
    # Nothing is wrapped until klippy:connect (extruders may load later).
    assert printer.gcode.handlers['M109'] is base_m109
    printer.send_event('klippy:connect')
    assert printer.gcode.handlers['M109'] == printer.btc.cmd_M109
    assert printer.gcode.handlers['SET_PRESSURE_ADVANCE'] == \
        printer.btc.cmd_SET_PRESSURE_ADVANCE
    assert printer.btc._prev_m109 is base_m109
    assert printer.btc._prev_set_pa is base_pa


def test_set_pressure_advance_not_wrapped_when_no_extruder_handler():
    printer = make_printer(load=False)
    printer.gcode.register_command('SET_PRESSURE_ADVANCE', None)
    printer.btc = printer.load_object(printer.config('btc'), 'btc')
    printer.send_event('klippy:connect')
    assert 'SET_PRESSURE_ADVANCE' not in printer.gcode.handlers


@pytest.mark.parametrize('line,expected', [
    ('M109 S200 T1', ['M104 S200 T1',
                      'TEMPERATURE_WAIT SENSOR=extruder1 MINIMUM=196']),
    ('M109 S200 T0', ['M104 S200 T0',
                      'TEMPERATURE_WAIT SENSOR=extruder MINIMUM=196']),
    ('M109 S200', ['M104 S200',
                   'TEMPERATURE_WAIT SENSOR=extruder MINIMUM=196']),
    ('M109 S0 T1', ['M104 S0 T1']),
    ('M109 S0', ['M104 S0']),
    ('M109 S200.5 T1', ['M104 S200.5 T1',
                        'TEMPERATURE_WAIT SENSOR=extruder1 MINIMUM=196.5']),
])
def test_m109(line, expected):
    printer = make_printer()
    assert run(printer, line)[1:] == expected


def test_m109_uses_configured_extruder_name_and_allowance():
    printer = make_printer(tool_options={1: {'extruder': 'hotend_b'}},
                           btc_options={'temp_allow': '10'})
    assert run(printer, 'M109 S200 T1')[-1] == \
        'TEMPERATURE_WAIT SENSOR=hotend_b MINIMUM=190'


def test_m109_without_s_falls_back_to_klipper():
    printer = make_printer()
    run(printer, 'M109 T1')
    assert printer.base_m109_calls == [{'T': '1'}]


def test_m900_sets_shared_extruder_and_remembers_value():
    printer = make_printer()
    printer.btc.tool_current = 1
    log = run(printer, 'M900 K0.05')
    assert log[1] == ('SET_PRESSURE_ADVANCE EXTRUDER=shared_extruder '
                      'ADVANCE=0.05')
    assert printer.btc.tools[1].pressure_advance == 0.05
    assert printer.btc.tools[0].pressure_advance == 0.


def test_m900_without_tool_is_an_error():
    printer = make_printer()
    with pytest.raises(CommandError, match='no tool selected'):
        run(printer, 'M900 K0.05')


def test_m900_requires_k():
    printer = make_printer()
    printer.btc.tool_current = 0
    with pytest.raises(CommandError, match='missing K'):
        run(printer, 'M900')


def test_set_pressure_advance_defaults_to_shared_extruder():
    printer = make_printer()
    run(printer, 'SET_PRESSURE_ADVANCE ADVANCE=0.03')
    assert printer.base_set_pa_calls[-1]['EXTRUDER'] == 'shared_extruder'
    assert printer.base_set_pa_calls[-1]['ADVANCE'] == '0.03'


def test_set_pressure_advance_keeps_explicit_extruder():
    printer = make_printer()
    run(printer, 'SET_PRESSURE_ADVANCE EXTRUDER=extruder1 ADVANCE=0.03')
    assert printer.base_set_pa_calls[-1]['EXTRUDER'] == 'extruder1'


def test_set_pressure_advance_rebuilds_command_line_for_klipper():
    """Klipper re-parses the raw command line for extended commands, so the
    rebuilt command must carry EXTRUDER in the text, not only in params."""
    printer = make_printer()
    seen = []
    printer.btc._prev_set_pa = lambda gcmd: seen.append(
        gcmd.get_commandline())
    run(printer, 'SET_PRESSURE_ADVANCE ADVANCE=0.03 SMOOTH_TIME=0.02')
    assert seen == ['SET_PRESSURE_ADVANCE EXTRUDER=shared_extruder '
                    'ADVANCE=0.03 SMOOTH_TIME=0.02']


# ---- startup --------------------------------------------------------------
def ready(printer):
    printer.send_event('klippy:ready')
    callback, waketime = printer.reactor.timers[-1]
    return callback, waketime


def test_ready_detects_dockslide_and_records_limits():
    printer = make_printer()
    printer.toolhead.status.update(max_accel=2500., square_corner_velocity=4.)
    callback, waketime = ready(printer)
    assert printer.btc.use_dockslide is True
    assert printer.btc.base_limit_accel == 2500.
    assert printer.btc.base_limit_scv == 4.
    assert waketime == printer.reactor.monotonic() + 5.


def test_dockslide_not_detected_without_macro():
    printer = make_printer(macros=('HOTSWAP_LED_EMPTY',))
    ready(printer)
    assert printer.btc.use_dockslide is False


def test_startup_with_empty_carriage():
    printer = make_printer(carriage='RELEASED')
    printer.btc.tool_current = 3
    callback, _ = ready(printer)
    printer.log.clear()
    assert callback(0.) == printer.reactor.NEVER
    assert printer.btc.tool_current == -1
    assert printer.log == ['_BTC_LED_EMPTY']
    assert printer.gcode.raw == []


def test_startup_with_tool_on_carriage_prompts_user():
    printer = make_printer(carriage='PRESSED', tools=(0, 1, 2, 3))
    printer.add_object('delayed_gcode _BTC_LED_BLINK_LOOP', object())
    callback, _ = ready(printer)
    printer.log.clear()
    callback(0.)
    assert printer.log == ['UPDATE_DELAYED_GCODE ID=_BTC_LED_BLINK_LOOP '
                           'DURATION=0.1']
    assert printer.gcode.raw[0] == '// action:prompt_end'
    assert printer.gcode.raw[1] == \
        '// action:prompt_begin BTC Startup: Tool Detected!'
    assert '// action:prompt_button_group_start' in printer.gcode.raw
    for n in range(4):
        assert ('// action:prompt_button T%d|REGISTER_STARTUP_TOOL TOOL=%d|'
                'primary' % (n, n)) in printer.gcode.raw
    assert printer.gcode.raw[-1] == '// action:prompt_show'
    assert any('ACTION REQUIRED' in m for m in printer.gcode.info)
    assert printer.btc.tool_current == -1   # waits for the user


def test_startup_blink_skipped_without_led_loop():
    printer = make_printer(carriage='PRESSED')
    callback, _ = ready(printer)
    printer.log.clear()
    callback(0.)
    assert printer.log == []


def test_startup_error_does_not_escape_the_timer():
    printer = make_printer(carriage='PRESSED')
    callback, _ = ready(printer)
    del printer.objects['gcode_button carriage_sense']
    assert callback(0.) == printer.reactor.NEVER


# ---- recovery / registration ---------------------------------------------
def test_recover_with_tool():
    printer = make_printer(carriage='PRESSED', tool_options=T1_OPTIONS)
    log = run(printer, 'RECOVER_WITH_TOOL TOOL=1')
    assert log[0] == 'RECOVER_WITH_TOOL TOOL=1'
    assert log[-2:] == ['SET_GCODE_OFFSET X=-0.24 Y=-0.26 Z=0.15',
                        'SET_GCODE_OFFSET Z_ADJUST=0']
    assert printer.btc.tool_current == 1
    assert printer.btc.last_dropoff_successful is True
    assert printer.btc.from_pickup is False
    assert 'Click RESUME' in printer.gcode.info[-1]


def test_recover_requires_tool_number():
    printer = make_printer(carriage='PRESSED')
    with pytest.raises(CommandError, match='must specify a tool number'):
        run(printer, 'RECOVER_WITH_TOOL')
    assert 'HOTSWAP_LED_ERROR' in printer.log


def test_recover_unknown_tool():
    printer = make_printer(carriage='PRESSED')
    with pytest.raises(CommandError, match='Tool 9 is not configured'):
        run(printer, 'RECOVER_WITH_TOOL TOOL=9')


def test_recover_with_empty_carriage_does_not_apply_offsets():
    printer = make_printer(carriage='RELEASED', tool_options=T1_OPTIONS)
    log = run(printer, 'RECOVER_WITH_TOOL TOOL=1')
    assert not any(line.startswith('SET_GCODE_OFFSET') for line in log)
    assert printer.btc.tool_current == -1


def test_register_startup_tool():
    printer = make_printer(carriage='PRESSED', tool_options=T1_OPTIONS)
    log = run(printer, 'REGISTER_STARTUP_TOOL TOOL=1')
    assert printer.gcode.raw[0] == '// action:prompt_end'
    assert printer.btc.tool_current == 1
    assert log[-1] == '_BTC_LED_SUCCESS'


# ---- BTC_SET_TOOL / BTC_SAVE_TOOL ----------------------------------------
def test_set_tool_changes_values_in_memory_and_reapplies():
    printer = make_printer(carriage='PRESSED')
    printer.btc.tool_current = 1
    log = run(printer, 'BTC_SET_TOOL XOFFSET=0.5 YOFFSET=-0.5 ZOFFSET=0.1 '
                       'SHAPER_FREQ_X=60 SHAPER_TYPE_X=EI '
                       'PRESSURE_ADVANCE=0.06')
    tool = printer.btc.tools[1]
    assert (tool.xoffset, tool.yoffset, tool.zoffset) == (0.5, -0.5, 0.1)
    assert tool.shaper_freq_x == 60. and tool.shaper_type_x == 'ei'
    assert 'SET_GCODE_OFFSET X=0.5 Y=-0.5 MOVE=1' in log
    assert 'SET_INPUT_SHAPER SHAPER_FREQ_X=60 SHAPER_TYPE_X=ei' in log
    # BTC_SET_TOOL never touches the config file; BTC_SAVE_TOOL does.
    assert printer.objects['configfile'].set_calls == []


def test_save_tool_writes_config_then_save_config():
    printer = make_printer(carriage='RELEASED', tool_options=T1_OPTIONS)
    log = run(printer, 'BTC_SAVE_TOOL TOOL=1')
    assert printer.objects['configfile'].set_calls == [
        ('btc_tool 1', 'xoffset', '-0.24'),
        ('btc_tool 1', 'yoffset', '-0.26'),
        ('btc_tool 1', 'zoffset', '0.15'),
        ('btc_tool 1', 'shaper_freq_x', '69.4'),
        ('btc_tool 1', 'shaper_freq_y', '57'),
        ('btc_tool 1', 'shaper_type_x', 'mzv'),
        ('btc_tool 1', 'shaper_type_y', 'ei'),
        ('btc_tool 1', 'pressure_advance', '0.04')]
    assert log[-1] == 'SAVE_CONFIG'


def test_save_tool_what_selects_a_group():
    printer = make_printer(tool_options=T1_OPTIONS)
    run(printer, 'BTC_SAVE_TOOL TOOL=1 WHAT=PA')
    assert printer.objects['configfile'].set_calls == [
        ('btc_tool 1', 'pressure_advance', '0.04')]


def test_save_tool_with_nothing_to_save_is_an_error():
    printer = make_printer()
    with pytest.raises(CommandError, match='nothing to save'):
        run(printer, 'BTC_SAVE_TOOL TOOL=0 WHAT=SHAPER')
    assert 'SAVE_CONFIG' not in printer.log


def test_save_tool_bad_what():
    printer = make_printer()
    with pytest.raises(CommandError, match='WHAT must be one of'):
        run(printer, 'BTC_SAVE_TOOL TOOL=0 WHAT=EVERYTHING')


def test_save_tool_refused_while_printing():
    printer = make_printer(print_state='printing')
    with pytest.raises(CommandError, match='cannot run while printing'):
        run(printer, 'BTC_SAVE_TOOL TOOL=0')
    assert printer.objects['configfile'].set_calls == []
    assert 'SAVE_CONFIG' not in printer.log


def test_save_tool_defaults_to_current_tool():
    printer = make_printer(tool_options=T1_OPTIONS)
    printer.btc.tool_current = 1
    run(printer, 'BTC_SAVE_TOOL WHAT=PA')
    assert printer.objects['configfile'].set_calls[0][0] == 'btc_tool 1'


def test_save_tool_explains_include_conflicts():
    printer = make_printer(tool_options=T1_OPTIONS)
    printer.gcode.fail_on['SAVE_CONFIG'] = CommandError(
        "SAVE_CONFIG section 'btc_tool 1' option 'xoffset' conflicts with "
        "included value")
    with pytest.raises(CommandError) as exc:
        run(printer, 'BTC_SAVE_TOOL TOOL=1 WHAT=OFFSETS')
    message = str(exc.value)
    assert 'conflicts with included value' in message
    assert 'tool_N.cfg' in message
    assert 'xoffset, yoffset, zoffset' in message


# ---- spools ---------------------------------------------------------------
def test_set_tool_spool_saves_variable_and_updates_active_spool():
    printer = make_printer(macros=SPOOL_MACROS,
                           btc_options={'enable_spoolman_integration': 'True'})
    printer.add_object('save_variables', fakes.FakeSaveVariables())
    printer.btc.tool_current = 1
    log = run(printer, 'BTC_SET_TOOL_SPOOL TOOL=1 ID=7')
    assert printer.btc.tools[1].spool_id == 7
    assert 'SAVE_VARIABLE VARIABLE=t1__spool_id VALUE=7' in log
    assert 'SET_ACTIVE_SPOOL ID=7' in log


def test_set_tool_spool_can_clear():
    printer = make_printer()
    printer.btc.tools[1].spool_id = 7
    run(printer, 'BTC_SET_TOOL_SPOOL TOOL=1')
    assert printer.btc.tools[1].spool_id is None


def test_spools_are_restored_from_save_variables_on_ready():
    printer = make_printer(btc_options={'enable_spoolman_integration': 'True'})
    printer.add_object('save_variables', fakes.FakeSaveVariables(
        {'t0__spool_id': 3, 't1__spool_id': None}))
    ready(printer)
    assert printer.btc.tools[0].spool_id == 3
    assert printer.btc.tools[1].spool_id is None


def test_spools_not_restored_when_spoolman_disabled():
    printer = make_printer()
    printer.add_object('save_variables', fakes.FakeSaveVariables(
        {'t0__spool_id': 3}))
    ready(printer)
    assert printer.btc.tools[0].spool_id is None
