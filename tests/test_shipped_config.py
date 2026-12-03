"""Checks on the cfg files shipped in Klipper/ (not the legacy/ copies)."""
import configparser
import glob
import os
import re

import pytest

import fakes
from fakes import make_printer  # noqa: F401  (ensures sys.path is set up)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KLIPPER = os.path.join(ROOT, 'Klipper')
CFG_FILES = sorted(glob.glob(os.path.join(KLIPPER, '*.cfg')))


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def parse_cfg(path):
    """Parse the sections we need (btc, btc_tool N) out of a cfg file."""
    parser = configparser.RawConfigParser(
        strict=False, interpolation=None, comment_prefixes=('#', ';'),
        inline_comment_prefixes=(' #',), delimiters=(':', '='))
    parser.optionxform = str
    # Include lines are not key/value pairs; drop them before parsing.
    text = '\n'.join(line for line in read(path).split('\n')
                     if not line.startswith('[include'))
    parser.read_string(text)
    return parser


def shipped_sections():
    sections = {}
    for path in CFG_FILES:
        parser = parse_cfg(path)
        for name in parser.sections():
            if name == 'btc' or name.startswith('btc_tool '):
                sections[name] = dict(parser.items(name))
    return sections


def test_shipped_config_loads_in_the_module():
    sections = shipped_sections()
    assert sorted(n for n in sections if n.startswith('btc_tool ')) == \
        ['btc_tool 0', 'btc_tool 1', 'btc_tool 2', 'btc_tool 3']
    printer = fakes.FakePrinter(sections)
    printer.add_object('gcode_button carriage_sense', fakes.FakeButton())
    btc = printer.load_object(printer.config('btc'), 'btc')
    assert sorted(btc.tools) == [0, 1, 2, 3]
    assert btc.travel_speed == 100.
    # Tool 1 move list from the shipped file survives parsing intact.
    tool1 = btc.tools[1]
    assert tool1.pickup_approach.gcode() == 'G0 X76.44 Y100 F42000'
    assert [type(m).__name__ for m in tool1.pickup_moves] == [
        'Command', 'Move', 'Move', 'Move', 'Move', 'Command', 'Move',
        'Command']
    assert tool1.pickup_moves[0].text == 'DOCKSLIDE_DEPLOY'
    assert tool1.pickup_moves[-1].text == 'DOCKSLIDE_PARK'
    assert tool1.dropoff_moves[3].gcode() == 'G0 Y49.75 F6000'
    # Persisted values are deliberately not defined in included files.
    for tool in btc.tools.values():
        assert tool.xoffset == 0. and tool.shaper_freq_x is None
        assert tool.pressure_advance == 0.


def test_shipped_tool_files_do_not_define_persisted_options():
    persisted = ('xoffset', 'yoffset', 'zoffset', 'shaper_freq_x',
                 'shaper_freq_y', 'shaper_type_x', 'shaper_type_y',
                 'pressure_advance')
    for name, options in shipped_sections().items():
        for option in persisted:
            assert option not in options, (name, option)


def test_no_references_to_the_old_macro_state():
    stale = re.compile(r'_BTC_VARIABLES|tool_current_asperbtc|'
                       r'_VARIABLES_T\d|\[gcode_macro T\d\]|'
                       r'btc_variables\.cfg')
    for path in CFG_FILES:
        for number, line in enumerate(read(path).split('\n'), 1):
            if stale.search(line) and not line.lstrip().startswith('#'):
                pytest.fail('%s:%d still references the old macros: %s'
                            % (os.path.basename(path), number, line.strip()))


def defined_macros():
    names = set()
    for path in CFG_FILES:
        for match in re.finditer(r'^\[(?:gcode_macro|delayed_gcode)\s+'
                                 r'([^\]\s]+)\]', read(path), re.M):
            names.add(match.group(1).upper())
    return names


# Provided by Klipper itself, or by the user's own config.
EXEMPT = {'PAUSE', 'SET_CASELIGHT_LEDS_ON'}


def test_every_macro_the_module_calls_exists():
    source = read(os.path.join(KLIPPER, 'extras', 'btc.py'))
    called = set()
    for pattern in (r"_led\('([^']+)'\)", r"_run_if_exists\('([^']+)'\)",
                    r"_command_exists\('([^']+)'\)"):
        called.update(m.upper() for m in re.findall(pattern, source))
    called.update(m.upper() for m in re.findall(
        r"_run\('([A-Z_]+)'\)", source))
    sections = shipped_sections()
    printer = fakes.FakePrinter(sections)
    printer.add_object('gcode_button carriage_sense', fakes.FakeButton())
    btc = printer.load_object(printer.config('btc'), 'btc')
    from extras import btc_tool
    for tool in btc.tools.values():
        for entry in tool.pickup_moves + tool.dropoff_moves:
            if isinstance(entry, btc_tool.Command):
                called.add(entry.text.split()[0].upper())
    # Commands that are Klipper built-ins, not macros.
    builtin = {'SAVE_CONFIG', 'G90', 'G91'}
    missing = sorted(called - defined_macros() - EXEMPT - builtin)
    assert missing == [], 'macros called by the module but not defined: %s' \
        % (missing,)
    assert 'DOCKSLIDE_HOME' in called and 'HOTSWAP_LED_ERROR' in called


def test_blink_loop_delayed_gcode_exists():
    assert '_BTC_LED_BLINK_LOOP' in defined_macros()


def test_satellites_read_the_module_status():
    text = read(os.path.join(KLIPPER, 'dockslide.cfg'))
    assert 'printer.btc.tool_approachlocation_z' in text
    text = read(os.path.join(KLIPPER, 'btc_extras.cfg'))
    assert 'printer.btc.tool_current' in text
    assert 'printer.btc.use_dockslide' in text
    assert 'printer.btc.tools' in text


def test_status_keys_used_by_macros_exist():
    keys = set()
    for path in CFG_FILES:
        keys.update(re.findall(r'printer\.btc\.([a-z_]+)', read(path)))
    printer = make_printer()
    status = printer.btc.get_status()
    assert keys, 'no macro reads printer.btc'
    assert keys <= set(status), sorted(keys - set(status))
