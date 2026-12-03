"""Run the module against Klipper's real klippy/gcode.py.

The fakes in fakes.py only imitate Klipper. This test imports the real
GCodeDispatch / GCodeCommand classes (pure Python, stdlib only) to check the
parts that depend on how Klipper really behaves: command-name validation,
duplicate registration, mux commands, extended-parameter parsing and the
re-parse that happens when SET_PRESSURE_ADVANCE is wrapped.

Set KLIPPER_SRC to a Klipper checkout to run it:
    git clone --depth 1 https://github.com/Klipper3d/klipper.git
    KLIPPER_SRC=/path/to/klipper python -m pytest tests/test_real_gcode.py
"""
import contextlib
import importlib.util
import os

import pytest

import fakes

KLIPPER_SRC = os.environ.get('KLIPPER_SRC')
GCODE_PY = os.path.join(KLIPPER_SRC or '', 'klippy', 'gcode.py')

pytestmark = pytest.mark.skipif(
    not (KLIPPER_SRC and os.path.exists(GCODE_PY)),
    reason='set KLIPPER_SRC to a Klipper checkout to run')


def load_real_gcode_module():
    spec = importlib.util.spec_from_file_location('klipper_gcode', GCODE_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RealPrinter(fakes.FakePrinter):
    def __init__(self, sections):
        super().__init__(sections)
        self.gcode_module = load_real_gcode_module()
        self.command_error = self.gcode_module.CommandError
        self.reactor.mutex = contextlib.nullcontext
        self.get_start_args = lambda: {}
        real = self.gcode_module.GCodeDispatch(self)
        self.objects['gcode'] = real
        self.gcode = real
        self.hooks = []
        self.pa_calls = []
        # The part of the transcript tests care about: every script line.
        original = real.run_script_from_command

        def logged(script):
            for line in script.split('\n'):
                line = line.strip()
                if line:
                    self.log.append(line)
                    for prefix, hook in self.hooks:
                        if line.startswith(prefix):
                            hook()
            original(script)

        real.run_script_from_command = logged


def build(carriage='RELEASED', tools=(0, 1), tool_options=None,
          macros=fakes.MACRO_COMMANDS):
    sections = {'btc': {}}
    for number in tools:
        options = dict(fakes.TOOL_DEFAULTS)
        options.update((tool_options or {}).get(number, {}))
        sections['btc_tool %d' % number] = options
    printer = RealPrinter(sections)
    printer.toolhead.status['homed_axes'] = 'xyz'
    button = fakes.FakeButton(carriage)
    printer.add_object('gcode_button carriage_sense', button)
    printer.add_object('print_stats', fakes.FakePrintStats())
    printer.add_object('configfile', fakes.FakeConfigfile())
    gcode = printer.gcode
    # Klipper's own SET_PRESSURE_ADVANCE is a mux command, one handler per
    # extruder plus a default.
    for name in (None, 'extruder', 'extruder1', 'shared_extruder'):
        gcode.register_mux_command(
            'SET_PRESSURE_ADVANCE', 'EXTRUDER', name,
            lambda gcmd, name=name: printer.pa_calls.append(
                (name, gcmd.get('ADVANCE', None),
                 gcmd.get('SMOOTH_TIME', None))),
            desc='Set pressure advance')
    gcode.register_command('M109', lambda gcmd: printer.log.append(
        '<klipper M109>'))
    for macro in macros:
        gcode.register_command(macro, lambda gcmd: None,
                               desc='G-Code macro')
    printer.hooks.append((
        'RESTORE_GCODE_STATE NAME=TOOL_DROPOFF_STATE',
        lambda: setattr(button, 'state', 'RELEASED')))
    printer.hooks.append((
        'RESTORE_GCODE_STATE NAME=TOOL_PICKUP_STATE',
        lambda: setattr(button, 'state', 'PRESSED')))
    printer.btc = printer.load_object(printer.config('btc'), 'btc')
    printer.send_event('klippy:connect')
    gcode._handle_ready()
    printer.log.clear()
    return printer


def run(printer, line):
    printer.log.clear()
    printer.gcode.run_script_from_command(line)
    return list(printer.log)


def test_every_command_name_is_valid_for_klipper():
    printer = build()
    for name in ('CHECK_TOOL', 'GET_TOOL_STATES', 'CHECK_CARRIAGE',
                 'SANITY_CHECK_TOOLS', 'TOOL_PICKUP', 'TOOL_DROPOFF',
                 'RECOVER_WITH_TOOL', 'REGISTER_STARTUP_TOOL', 'M900',
                 'BTC_SET_TOOL', 'BTC_SAVE_TOOL', 'BTC_SET_TOOL_SPOOL',
                 'T0', 'T1', 'M109', 'SET_PRESSURE_ADVANCE'):
        assert name in printer.gcode.ready_gcode_handlers, name


def test_duplicate_t_macro_is_rejected_by_klipper():
    gcode_module = load_real_gcode_module()
    printer = RealPrinter({'btc': {}, 'btc_tool 0': dict(fakes.TOOL_DEFAULTS)})
    printer.gcode.register_command('T0', lambda gcmd: None)
    with pytest.raises(printer.config_error, match='already registered'):
        printer.load_object(printer.config('btc'), 'btc')


def test_set_pressure_advance_defaults_to_shared_extruder_via_mux():
    printer = build()
    run(printer, 'SET_PRESSURE_ADVANCE ADVANCE=0.03 SMOOTH_TIME=0.02')
    assert printer.pa_calls == [('shared_extruder', '0.03', '0.02')]


def test_set_pressure_advance_explicit_extruder_is_untouched():
    printer = build()
    run(printer, 'SET_PRESSURE_ADVANCE EXTRUDER=extruder1 ADVANCE=0.04')
    assert printer.pa_calls == [('extruder1', '0.04', None)]


def test_set_pressure_advance_with_no_params_still_reports():
    printer = build()
    run(printer, 'SET_PRESSURE_ADVANCE')
    assert printer.pa_calls == [('shared_extruder', None, None)]


def test_m900_goes_through_the_wrapper():
    printer = build(carriage='PRESSED')
    printer.btc.tool_current = 1
    run(printer, 'M900 K0.05')
    assert printer.pa_calls == [('shared_extruder', '0.05', None)]


def test_m109_override_replaces_klipper_handler():
    printer = build()
    log = run(printer, 'M109 S200 T1')
    assert log == ['M109 S200 T1', 'M104 S200 T1',
                   'TEMPERATURE_WAIT SENSOR=extruder1 MINIMUM=196']
    log = run(printer, 'M109 T1')
    assert log == ['M109 T1', '<klipper M109>']


def test_full_toolchange_through_real_dispatch():
    printer = build(carriage='PRESSED')
    printer.btc.tool_current = 0
    log = run(printer, 'T1')
    assert printer.btc.tool_current == 1
    assert printer.btc.last_dropoff_successful is True
    assert log.count('DOCKSLIDE_PARK') == 1      # only after the pickup
    assert log[-1] == 'ACTIVATE_EXTRUDER EXTRUDER=extruder1'
    assert ('shared_extruder', '0', None) in printer.pa_calls


def test_errors_propagate_as_klipper_command_errors():
    printer = build()
    printer.toolhead.status['homed_axes'] = ''
    with pytest.raises(printer.gcode_module.CommandError,
                       match='Must home xy first'):
        run(printer, 'T0')


def test_unknown_tool_number_reports_cleanly():
    printer = build()
    with pytest.raises(printer.gcode_module.CommandError,
                       match='Tool 7 is not configured'):
        run(printer, 'TOOL_PICKUP TOOLNUMBER=7')


def test_extended_parameters_are_parsed_by_klipper():
    printer = build(carriage='PRESSED',
                    tool_options={1: {'xoffset': '0.5'}})
    log = run(printer, 'RECOVER_WITH_TOOL TOOL=1')
    assert printer.btc.tool_current == 1
    assert 'SET_GCODE_OFFSET X=0.5 Y=0 Z=0' in log
