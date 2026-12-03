"""Toolchange behaviour: carriage checks, dropoff, pickup, failures.

The expected transcripts below are what the macros in the old btc.cfg send,
with these intentional differences:
  * G90 is sent after SAVE_GCODE_STATE so absolute move lists never depend
    on the caller's coordinate mode.
  * The move queue is drained (and the sensor delay waited) before the
    carriage switch is read.
"""
import pytest

import fakes
from fakes import CommandError, make_printer

T1_OPTIONS = {1: {'xoffset': '-0.24', 'yoffset': '-0.26', 'zoffset': '0.15',
                  'shaper_freq_x': '69.4', 'shaper_freq_y': '57.0',
                  'shaper_type_x': 'mzv', 'shaper_type_y': 'ei',
                  'pressure_advance': '0.04'}}

LIMIT = 'SET_VELOCITY_LIMIT ACCEL=3000 SQUARE_CORNER_VELOCITY=5'

ZHOP_UP = ['SAVE_GCODE_STATE NAME=TOOL_ZHOP_STATE', 'G91', 'G0 Z2',
           'RESTORE_GCODE_STATE NAME=TOOL_ZHOP_STATE']
ZHOP_DOWN = ['SAVE_GCODE_STATE NAME=TOOL_ZHOP_STATE', 'G91', 'G0 Z-2',
             'RESTORE_GCODE_STATE NAME=TOOL_ZHOP_STATE']

APPLY_T0 = ['ACTIVATE_EXTRUDER EXTRUDER=extruder',
            'SYNC_EXTRUDER_MOTION EXTRUDER=shared_extruder '
            'MOTION_QUEUE=extruder',
            'SET_PRESSURE_ADVANCE EXTRUDER=shared_extruder ADVANCE=0',
            'SET_GCODE_OFFSET X=0 Y=0 MOVE=1']
APPLY_T1 = ['ACTIVATE_EXTRUDER EXTRUDER=extruder1',
            'SYNC_EXTRUDER_MOTION EXTRUDER=shared_extruder '
            'MOTION_QUEUE=extruder1',
            'SET_PRESSURE_ADVANCE EXTRUDER=shared_extruder ADVANCE=0.04',
            'SET_GCODE_OFFSET X=-0.24 Y=-0.26 MOVE=1',
            'SET_INPUT_SHAPER SHAPER_FREQ_X=69.4 SHAPER_FREQ_Y=57 '
            'SHAPER_TYPE_X=mzv SHAPER_TYPE_Y=ei']

DROPOFF_MOVES = ['G0 X20.06 Y100 F42000', 'DOCKSLIDE_DEPLOY',
                 'G0 Y37.18 F42000', 'G0 X17.06 F12000', 'G0 Y50.18 F6000',
                 'G0 X20.06 F12000', 'G0 Y100 F42000']
PICKUP_MOVES = ['G0 X20.06 Y100 F42000', 'DOCKSLIDE_DEPLOY',
                'G0 Y50.18 F42000', 'G0 X17.06 F12000', 'G0 Y37.18 F12000',
                'G0 X20.06 F12000', 'TOOL_RETRACT', 'G0 Y100 F42000',
                'DOCKSLIDE_PARK']


def sensor_model(printer):
    """Carriage switch follows the sequences: released after a dropoff,
    pressed after a pickup."""
    button = printer.objects['gcode_button carriage_sense']
    printer.gcode.hooks.append((
        'RESTORE_GCODE_STATE NAME=TOOL_DROPOFF_STATE',
        lambda: setattr(button, 'state', 'RELEASED')))
    printer.gcode.hooks.append((
        'RESTORE_GCODE_STATE NAME=TOOL_PICKUP_STATE',
        lambda: setattr(button, 'state', 'PRESSED')))
    return button


def run(printer, line):
    printer.log.clear()
    printer.gcode.run(line)
    return list(printer.log)


def dropoff_script(skip_park, apply_lines):
    return (['SET_GCODE_OFFSET MOVE=1 X=0 Y=0', LIMIT,
             'SAVE_GCODE_STATE NAME=TOOL_DROPOFF_STATE', 'G90']
            + DROPOFF_MOVES + ([] if skip_park else ['DOCKSLIDE_PARK'])
            + ['RESTORE_GCODE_STATE NAME=TOOL_DROPOFF_STATE', LIMIT,
               '<wait_moves>', 'HOTSWAP_LED_EMPTY'])


# ---- carriage check -------------------------------------------------------
def test_check_carriage_empty():
    printer = make_printer(carriage='RELEASED')
    printer.btc.tool_current = 1
    assert run(printer, 'CHECK_CARRIAGE') == ['CHECK_CARRIAGE',
                                              'HOTSWAP_LED_EMPTY']
    assert printer.btc.tool_current == -1


def test_check_carriage_applies_tool_state():
    printer = make_printer(carriage='PRESSED', tool_options=T1_OPTIONS)
    assert run(printer, 'CHECK_CARRIAGE TOOLNUMBER=1') == \
        ['CHECK_CARRIAGE TOOLNUMBER=1'] + APPLY_T1
    assert printer.btc.tool_current == 1
    assert printer.btc.tools[1].active is True
    assert printer.btc.tools[0].active is False
    # SET_PRESSURE_ADVANCE reached Klipper's own handler with EXTRUDER set.
    assert printer.base_set_pa_calls[-1]['EXTRUDER'] == 'shared_extruder'
    assert printer.base_set_pa_calls[-1]['ADVANCE'] == '0.04'


def test_check_carriage_defaults_to_tool_0():
    printer = make_printer(carriage='PRESSED')
    log = run(printer, 'CHECK_CARRIAGE')
    assert log[1:] == APPLY_T0
    assert printer.btc.tool_current == 0


def test_xy_offsets_not_applied_when_not_homed():
    printer = make_printer(carriage='PRESSED', homed='')
    log = run(printer, 'CHECK_CARRIAGE TOOLNUMBER=0')
    assert not any(line.startswith('SET_GCODE_OFFSET') for line in log)


def test_z_offset_applied_when_approach_z_set():
    printer = make_printer(carriage='PRESSED', tool_options=T1_OPTIONS,
                           btc_options={'tool_approachlocation_z': '5',
                                        'z_adjust': '0.02'})
    log = run(printer, 'CHECK_CARRIAGE TOOLNUMBER=1')
    assert 'SET_GCODE_OFFSET MOVE=1 Z=0.15' in log
    assert 'SET_GCODE_OFFSET MOVE=1 Z_ADJUST=0.02' in log


def test_shaper_skipped_without_input_shaper_section():
    printer = make_printer(carriage='PRESSED', tool_options=T1_OPTIONS,
                           input_shaper=False)
    log = run(printer, 'CHECK_CARRIAGE TOOLNUMBER=1')
    assert not any(line.startswith('SET_INPUT_SHAPER') for line in log)


# ---- get states / sanity check -------------------------------------------
def test_get_tool_states():
    printer = make_printer(carriage='PRESSED')
    printer.gcode.run('GET_TOOL_STATES')
    assert printer.gcode.info[0] == 'Carriage Sensor State: PRESSED'


def test_sanity_check_passes_when_consistent():
    printer = make_printer(carriage='RELEASED')
    run(printer, 'SANITY_CHECK_TOOLS')
    assert 'Sanity check passed' in printer.gcode.info[-1]


def test_sanity_check_tool_without_assignment():
    printer = make_printer(carriage='PRESSED')
    with pytest.raises(CommandError, match='no active tool is assigned'):
        run(printer, 'SANITY_CHECK_TOOLS FAILURE=1')
    assert 'HOTSWAP_LED_ERROR' in printer.log


def test_sanity_check_assigned_but_no_tool():
    printer = make_printer(carriage='RELEASED')
    printer.btc.tool_current = 2
    with pytest.raises(CommandError,
                       match='Tool 2 assigned as active, but no tool'):
        run(printer, 'SANITY_CHECK_TOOLS FAILURE=1')


def test_sanity_check_pause_and_emergency_stop():
    printer = make_printer(carriage='PRESSED')
    log = run(printer, 'SANITY_CHECK_TOOLS PAUSE=1')
    assert log[-1] == 'PAUSE'
    printer = make_printer(carriage='PRESSED')
    run(printer, 'SANITY_CHECK_TOOLS')
    assert len(printer.shutdowns) == 1


# ---- dropoff --------------------------------------------------------------
def test_dropoff_transcript():
    printer = make_printer(carriage='PRESSED')
    printer.btc.tool_current = 0
    sensor_model(printer)
    log = run(printer, 'TOOL_DROPOFF TOOLNUMBER=0')
    assert log == (['TOOL_DROPOFF TOOLNUMBER=0'] + APPLY_T0
                   + dropoff_script(False, APPLY_T0))
    assert printer.btc.tool_current == -1
    assert printer.btc.last_dropoff_successful is True
    assert printer.btc.from_pickup is False


def test_dropoff_requires_xy_homed():
    printer = make_printer(carriage='PRESSED', homed='z')
    printer.btc.tool_current = 0
    with pytest.raises(CommandError, match='Must home xy first'):
        run(printer, 'TOOL_DROPOFF TOOLNUMBER=0')


def test_dropoff_of_tool_that_is_not_active_aborts():
    printer = make_printer(carriage='PRESSED')
    printer.btc.tool_current = 0
    with pytest.raises(CommandError, match='Dropoff tool 1 but active tool '
                                           'is 0'):
        run(printer, 'TOOL_DROPOFF TOOLNUMBER=1')


def test_dropoff_when_carriage_already_empty_aborts():
    printer = make_printer(carriage='RELEASED')
    printer.btc.tool_current = 0
    with pytest.raises(CommandError, match='active tool is -1'):
        run(printer, 'TOOL_DROPOFF TOOLNUMBER=0')


def test_dropoff_failure_raises_when_not_printing():
    printer = make_printer(carriage='PRESSED')   # never releases
    printer.btc.tool_current = 0
    with pytest.raises(CommandError, match='failed to release'):
        run(printer, 'TOOL_DROPOFF TOOLNUMBER=0')
    assert printer.btc.last_dropoff_successful is False
    assert printer.btc.tool_current == 0
    assert 'HOTSWAP_LED_ERROR' in printer.log
    # cleanup still ran
    assert printer.log.count('RESTORE_GCODE_STATE NAME=TOOL_DROPOFF_STATE') == 1


def test_dropoff_failure_pauses_when_printing():
    printer = make_printer(carriage='PRESSED', print_state='printing')
    printer.btc.tool_current = 0
    log = run(printer, 'TOOL_DROPOFF TOOLNUMBER=0')
    assert log.count('PAUSE') == 1
    assert printer.btc.tool_current == 0


def test_error_during_moves_still_restores_state_and_limits():
    printer = make_printer(carriage='PRESSED')
    printer.btc.tool_current = 0
    printer.toolhead.status['max_accel'] = 7000.
    printer.gcode.fail_on['G0 X17.06'] = CommandError('Move out of range')
    with pytest.raises(CommandError, match='Move out of range'):
        run(printer, 'TOOL_DROPOFF TOOLNUMBER=0')
    assert printer.log[-2:] == [
        'RESTORE_GCODE_STATE NAME=TOOL_DROPOFF_STATE',
        'SET_VELOCITY_LIMIT ACCEL=7000 SQUARE_CORNER_VELOCITY=5']


def test_cleanup_error_does_not_hide_the_original_error():
    printer = make_printer(carriage='PRESSED')
    printer.btc.tool_current = 0
    printer.gcode.fail_on['G0 X17.06'] = CommandError('original')
    printer.gcode.fail_on['RESTORE_GCODE_STATE'] = CommandError('cleanup')
    with pytest.raises(CommandError, match='original'):
        run(printer, 'TOOL_DROPOFF TOOLNUMBER=0')


def test_sling_mode_zeroes_z_offset_before_dropoff_moves():
    printer = make_printer(carriage='PRESSED',
                           btc_options={'sling_mode': 'True'})
    printer.btc.tool_current = 0
    sensor_model(printer)
    log = run(printer, 'TOOL_DROPOFF TOOLNUMBER=0')
    i = log.index('SAVE_GCODE_STATE NAME=TOOL_DROPOFF_STATE')
    assert log[i + 1:i + 3] == ['G90', 'SET_GCODE_OFFSET MOVE=1 Z=0']


def test_base_accel_limits_are_used_after_ready():
    printer = make_printer(carriage='PRESSED')
    printer.toolhead.status.update(max_accel=2500., square_corner_velocity=4.)
    printer.send_event('klippy:ready')
    printer.toolhead.status.update(max_accel=9000., square_corner_velocity=8.)
    printer.btc.tool_current = 0
    sensor_model(printer)
    log = run(printer, 'TOOL_DROPOFF TOOLNUMBER=0')
    assert log.count('SET_VELOCITY_LIMIT ACCEL=2500 '
                     'SQUARE_CORNER_VELOCITY=4') == 1
    assert log.count('SET_VELOCITY_LIMIT ACCEL=9000 '
                     'SQUARE_CORNER_VELOCITY=8') == 1


# ---- pickup ---------------------------------------------------------------
def test_pickup_from_empty_carriage_transcript():
    printer = make_printer(carriage='RELEASED', tool_options=T1_OPTIONS)
    sensor_model(printer)
    log = run(printer, 'T1')
    expected = (['T1'] + ZHOP_UP
                + ['HOTSWAP_LED_PICKUP',
                   'SET_GCODE_OFFSET MOVE=1 Z=0.15',
                   'SET_GCODE_OFFSET MOVE=1 Z_ADJUST=0', LIMIT,
                   'SAVE_GCODE_STATE NAME=TOOL_PICKUP_STATE', 'G90']
                + PICKUP_MOVES
                + ['RESTORE_GCODE_STATE NAME=TOOL_PICKUP_STATE', LIMIT,
                   '<wait_moves>', '<dwell 0.3>', '<wait_moves>',
                   'HOTSWAP_LED_TOOL'] + APPLY_T1 + ZHOP_DOWN
                + ['ACTIVATE_EXTRUDER EXTRUDER=extruder1'])
    assert log == expected
    assert printer.btc.tool_current == 1
    assert printer.btc.tools[1].active is True


def test_sensor_is_read_only_after_moves_are_drained():
    printer = make_printer(carriage='RELEASED', tool_options=T1_OPTIONS)
    button = sensor_model(printer)
    reads = []
    original = button.get_status

    def spy(eventtime):
        reads.append(len(printer.log))
        return original(eventtime)

    button.get_status = spy
    run(printer, 'T1')
    drained = max(i for i, line in enumerate(printer.log)
                  if line == '<wait_moves>')
    assert reads[-1] > drained - 1


def test_swap_t0_to_t1_transcript():
    printer = make_printer(carriage='PRESSED', tool_options=T1_OPTIONS)
    printer.btc.tool_current = 0
    sensor_model(printer)
    log = run(printer, 'T1')
    expected = (['T1'] + ZHOP_UP
                # dropoff of T0, called from pickup: no carriage re-check,
                # DOCKSLIDE_PARK skipped
                + dropoff_script(True, None)
                + ['HOTSWAP_LED_PICKUP',
                   'SET_GCODE_OFFSET MOVE=1 Z=0.15',
                   'SET_GCODE_OFFSET MOVE=1 Z_ADJUST=0', LIMIT,
                   'SAVE_GCODE_STATE NAME=TOOL_PICKUP_STATE', 'G90']
                + PICKUP_MOVES
                + ['RESTORE_GCODE_STATE NAME=TOOL_PICKUP_STATE', LIMIT,
                   '<wait_moves>', '<dwell 0.3>', '<wait_moves>',
                   'HOTSWAP_LED_TOOL'] + APPLY_T1 + ZHOP_DOWN
                + ['ACTIVATE_EXTRUDER EXTRUDER=extruder1'])
    assert log == expected
    assert printer.btc.tool_current == 1
    assert printer.btc.from_pickup is False


def test_pickup_from_homing_undoes_previous_tool_offsets_first():
    printer = make_printer(carriage='PRESSED',
                           tool_options={0: {'xoffset': '1.5',
                                             'yoffset': '-2'}})
    printer.btc.tool_current = 0
    sensor_model(printer)
    log = run(printer, 'TOOL_PICKUP TOOLNUMBER=1 FROMHOMING=1')
    assert 'SET_GCODE_OFFSET X=-1.5 Y=2 MOVE=1' in log


def test_same_tool_is_a_no_op():
    printer = make_printer(carriage='PRESSED')
    printer.btc.tool_current = 1
    assert run(printer, 'T1') == ['T1',
                                  'ACTIVATE_EXTRUDER EXTRUDER=extruder1']


def test_pickup_requires_xy_homed():
    printer = make_printer(homed='')
    with pytest.raises(CommandError, match='Must home xy first'):
        run(printer, 'T0')


def test_unknown_tool_is_rejected():
    printer = make_printer()
    with pytest.raises(CommandError, match='Tool 5 is not configured'):
        run(printer, 'TOOL_PICKUP TOOLNUMBER=5')


def test_failed_dropoff_aborts_pickup_when_not_printing():
    printer = make_printer(carriage='PRESSED')   # tool 0 never releases
    printer.btc.tool_current = 0
    with pytest.raises(CommandError, match='failed to release'):
        run(printer, 'T1')
    assert 'SAVE_GCODE_STATE NAME=TOOL_PICKUP_STATE' not in printer.log
    assert printer.btc.tool_current == 0


def test_failed_dropoff_pauses_once_and_skips_pickup_when_printing():
    printer = make_printer(carriage='PRESSED', print_state='printing')
    printer.btc.tool_current = 0
    run(printer, 'T1')
    assert printer.log.count('PAUSE') == 1
    assert 'SAVE_GCODE_STATE NAME=TOOL_PICKUP_STATE' not in printer.log
    assert printer.btc.tool_current == 0


def test_pickup_failure_raises_when_not_printing():
    printer = make_printer(carriage='RELEASED')   # never engages
    with pytest.raises(CommandError, match='Tool 0 not detected at carriage'):
        run(printer, 'T0')
    assert 'HOTSWAP_LED_ERROR' in printer.log
    assert printer.btc.tool_current == -1
    # cleanup ran
    assert 'RESTORE_GCODE_STATE NAME=TOOL_PICKUP_STATE' in printer.log


def test_pickup_failure_pauses_when_printing():
    printer = make_printer(carriage='RELEASED', print_state='printing')
    run(printer, 'T0')
    assert printer.log.count('PAUSE') == 1
    assert printer.btc.tool_current == -1


def test_zhop_disabled():
    printer = make_printer(carriage='RELEASED',
                           btc_options={'z_hop': '0'})
    sensor_model(printer)
    log = run(printer, 'T0')
    assert 'G0 Z2' not in log and 'G0 Z-2' not in log


def test_sense_delay_zero_skips_dwell():
    printer = make_printer(carriage='RELEASED',
                           btc_options={'carriage_sense_delay': '0'})
    sensor_model(printer)
    log = run(printer, 'T0')
    assert not any(line.startswith('<dwell') for line in log)


def test_missing_optional_macros_are_skipped():
    printer = make_printer(carriage='RELEASED',
                           macros=('DOCKSLIDE_DEPLOY', 'DOCKSLIDE_PARK',
                                   'TOOL_RETRACT'))
    sensor_model(printer)
    log = run(printer, 'T0')
    assert not any(line.startswith('HOTSWAP_LED') for line in log)
    assert printer.btc.tool_current == 0


# ---- frontend / spoolman --------------------------------------------------
SPOOL_MACROS = fakes.MACRO_COMMANDS + ('SET_ACTIVE_SPOOL',
                                       'CLEAR_ACTIVE_SPOOL')


def test_spoolman_sets_and_clears_active_spool():
    printer = make_printer(carriage='RELEASED', macros=SPOOL_MACROS,
                           btc_options={'enable_spoolman_integration': 'True'})
    printer.btc.tools[1].spool_id = 5
    sensor_model(printer)
    log = run(printer, 'T1')
    assert 'SET_ACTIVE_SPOOL ID=5' in log
    printer.btc.tool_current = 1
    log = run(printer, 'TOOL_DROPOFF TOOLNUMBER=1')
    assert log[-1] == 'CLEAR_ACTIVE_SPOOL'


def test_spoolman_off_sends_nothing():
    printer = make_printer(carriage='RELEASED', macros=SPOOL_MACROS)
    printer.btc.tools[1].spool_id = 5
    sensor_model(printer)
    log = run(printer, 'T1')
    assert not any('SPOOL' in line for line in log)


def test_caselight_macro_called_when_it_exists():
    printer = make_printer(carriage='RELEASED',
                           macros=fakes.MACRO_COMMANDS
                           + ('SET_CASELIGHT_LEDS_ON',))
    run(printer, 'CHECK_CARRIAGE')
    # Klipper upper-cases command names, so either spelling is fine.
    assert any(line.upper() == 'SET_CASELIGHT_LEDS_ON'
               for line in printer.log)


def test_caselight_macro_is_optional():
    printer = make_printer(carriage='RELEASED')
    run(printer, 'CHECK_CARRIAGE')
    assert not any('CASELIGHT' in line.upper() for line in printer.log)
