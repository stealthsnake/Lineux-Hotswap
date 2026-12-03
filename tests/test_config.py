import py_compile
import os

import pytest

import fakes
from fakes import ConfigError, make_printer

KLIPPER = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), 'Klipper', 'extras')


@pytest.mark.parametrize('name', ['btc.py', 'btc_tool.py'])
def test_py_compile(name):
    py_compile.compile(os.path.join(KLIPPER, name), doraise=True)


# ---- [btc] ----------------------------------------------------------------
def test_btc_defaults_and_status():
    printer = make_printer()
    status = printer.btc.get_status()
    assert status['tool_current'] == -1
    assert status['tools'] == [0, 1]
    assert status['travel_speed'] == 100.
    assert status['z_hop'] == 2.
    assert status['temp_allow'] == 4.
    assert status['carriage_sense_delay'] == 0.3
    assert status['use_dockslide'] is False
    assert status['tool_approachlocation_z'] == 0.
    for key in ('from_pickup', 'last_dropoff_successful', 'sling_mode',
                'enable_spoolman_integration', 'base_limit_accel',
                'base_limit_scv', 'wipe_speed', 'toolchange_speed',
                'z_adjust'):
        assert key in status


@pytest.mark.parametrize('option,value', [
    ('travel_speed', '0'), ('travel_speed', '-5'), ('wipe_speed', '0'),
    ('z_hop', '-1'), ('temp_allow', '-1'), ('carriage_sense_delay', '-0.1'),
    ('z_adjust', 'abc'), ('sling_mode', 'maybe')])
def test_btc_bad_values_are_rejected(option, value):
    with pytest.raises(ConfigError):
        make_printer(btc_options={option: value})


def test_btc_requires_a_tool():
    with pytest.raises(ConfigError, match='at least one'):
        make_printer(tools=())


def test_check_tool_reports_none_then_tool():
    printer = make_printer()
    printer.gcode.run('CHECK_TOOL')
    assert printer.gcode.info[-1] == 'Current BTC Active Tool: None'
    printer.btc.tool_current = 1
    printer.gcode.run('CHECK_TOOL')
    assert printer.gcode.info[-1] == 'Current BTC Active Tool: 1'


# ---- [btc_tool N] ---------------------------------------------------------
def test_tools_are_discovered_from_sections():
    printer = make_printer(tools=(0, 1, 2, 3))
    assert printer.btc.get_status()['tools'] == [0, 1, 2, 3]
    for n in range(4):
        assert 'T%d' % n in printer.gcode.handlers


def test_tool_defaults():
    printer = make_printer()
    t1 = printer.btc.tools[1]
    assert t1.extruder_name == 'extruder1'
    assert printer.btc.tools[0].extruder_name == 'extruder'
    assert (t1.xoffset, t1.yoffset, t1.zoffset) == (0., 0., 0.)
    assert t1.pressure_advance == 0.
    assert t1.shaper_script() is None
    assert t1.spool_id is None and t1.active is False


def test_tool_values_are_read():
    printer = make_printer(tool_options={1: {
        'extruder': 'hotend_b', 'xoffset': '-0.24', 'yoffset': '-0.26',
        'zoffset': '0.15', 'shaper_freq_x': '69.4', 'shaper_freq_y': '57.0',
        'shaper_type_x': '"mzv"', 'shaper_type_y': 'EI',
        'pressure_advance': '0.04'}})
    t1 = printer.btc.tools[1]
    assert t1.extruder_name == 'hotend_b'
    assert (t1.xoffset, t1.yoffset, t1.zoffset) == (-0.24, -0.26, 0.15)
    assert t1.shaper_type_x == 'mzv' and t1.shaper_type_y == 'ei'
    assert t1.shaper_script() == (
        'SET_INPUT_SHAPER SHAPER_FREQ_X=69.4 SHAPER_FREQ_Y=57 '
        'SHAPER_TYPE_X=mzv SHAPER_TYPE_Y=ei')
    assert t1.get_status()['pressure_advance'] == 0.04


def test_old_t_macro_conflicts_with_python_command():
    printer = make_printer(load=False)
    printer.gcode.register_command('T0', lambda gcmd: None)  # old macro
    with pytest.raises(ConfigError, match='already registered'):
        printer.load_object(printer.config('btc'), 'btc')


@pytest.mark.parametrize('bad_section', ['btc_tool x', 'btc_tool -1',
                                         'btc_tool 1 2'])
def test_bad_tool_section_names(bad_section):
    printer = fakes.FakePrinter({
        'btc': {}, bad_section: dict(fakes.TOOL_DEFAULTS)})
    with pytest.raises(ConfigError, match='N'):
        printer.load_object(printer.config('btc'), 'btc')


# ---- move list parser -----------------------------------------------------
def test_move_list_parsing():
    from extras import btc_tool as bt
    moves = bt.parse_move_list(
        'DOCKSLIDE_DEPLOY\n-128, 50.18, -128, 700\n\n17.06,-128,-128,200\n'
        'TOOL_RETRACT', 'x')
    assert moves[0] == bt.Command('DOCKSLIDE_DEPLOY')
    assert moves[1] == bt.Move(-128., 50.18, -128., 700.)
    assert moves[1].gcode() == 'G0 Y50.18 F42000'
    assert moves[2].gcode() == 'G0 X17.06 F12000'
    assert moves[3] == bt.Command('TOOL_RETRACT')


def test_move_uses_float_not_int_truncation():
    from extras import btc_tool as bt
    # The macros truncated later-move coordinates to int; Python must not.
    assert bt.parse_move('20.5, 100.25, 3.5, 100', 'x').gcode() == \
        'G0 X20.5 Y100.25 Z3.5 F6000'


@pytest.mark.parametrize('text', [
    '1,2,3', '1,2,3,4,5', 'a,2,3,4', '1,2,3,0', '1,2,3,-5',
    '-128,-128,-128,100'])
def test_malformed_moves_rejected(text):
    from extras import btc_tool as bt
    with pytest.raises(ValueError):
        bt.parse_move(text, 'label')


def test_empty_move_list_rejected():
    from extras import btc_tool as bt
    with pytest.raises(ValueError, match='empty'):
        bt.parse_move_list('  \n\n', 'label')


@pytest.mark.parametrize('option,value', [
    ('pickup_approach', '1,2,3'), ('dropoff_approach', 'DOCKSLIDE_DEPLOY'),
    ('pickup_moves', '1,2,3'), ('dropoff_moves', ''),
    ('shaper_freq_x', '-1'), ('pressure_advance', '-0.1')])
def test_bad_tool_options_rejected_at_startup(option, value):
    with pytest.raises(ConfigError):
        make_printer(tool_options={0: {option: value}})


def test_missing_required_tool_option_rejected():
    printer = fakes.FakePrinter({'btc': {}, 'btc_tool 0': {}})
    with pytest.raises(ConfigError, match='must be specified'):
        printer.load_object(printer.config('btc'), 'btc')
