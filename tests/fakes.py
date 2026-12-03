"""Minimal fake Klipper objects for unit-testing Klipper/extras/btc*.py.

The fakes follow the behaviour of Klipper's real classes where the module
depends on it (see klippy/gcode.py, klippy/configfile.py):

* gcode.register_command rejects duplicates and, with func=None, removes and
  returns the old handler.
* Every script line sent through run_script_from_command is recorded in
  printer.log, then dispatched to a registered handler if there is one.
* toolhead.wait_moves() / dwell() are recorded in the same log, so tests can
  check ordering between moves and sensor reads.
"""
import contextlib
import importlib
import os
import sys

EXTRAS_PARENT = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), 'Klipper')
if EXTRAS_PARENT not in sys.path:
    sys.path.insert(0, EXTRAS_PARENT)

SENTINEL = object()


class CommandError(Exception):
    pass


class ConfigError(Exception):
    pass


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
class FakeConfig:
    error = ConfigError

    def __init__(self, printer, sections, name):
        self._printer = printer
        self._sections = sections
        self._name = name

    def get_printer(self):
        return self._printer

    def get_name(self):
        return self._name

    def getsection(self, name):
        return FakeConfig(self._printer, self._sections, name)

    def get_prefix_sections(self, prefix):
        return [self.getsection(n) for n in self._sections
                if n.startswith(prefix)]

    def _raw(self, option, default):
        options = self._sections.get(self._name, {})
        if option not in options:
            if default is SENTINEL:
                raise ConfigError("Option '%s' in section '%s' must be "
                                  "specified" % (option, self._name))
            return default
        return options[option]

    def get(self, option, default=SENTINEL):
        value = self._raw(option, default)
        return value if value is default else str(value)

    def _number(self, option, default, parser, minval, maxval, above, below):
        if option not in self._sections.get(self._name, {}):
            if default is SENTINEL:
                raise ConfigError("Option '%s' in section '%s' must be "
                                  "specified" % (option, self._name))
            return default
        value = self._raw(option, default)
        try:
            value = parser(value)
        except (TypeError, ValueError):
            raise ConfigError("Unable to parse option '%s' in section '%s'"
                              % (option, self._name))
        if minval is not None and value < minval:
            raise ConfigError("Option '%s' in section '%s' must have minimum "
                              "of %s" % (option, self._name, minval))
        if maxval is not None and value > maxval:
            raise ConfigError("Option '%s' in section '%s' must have maximum "
                              "of %s" % (option, self._name, maxval))
        if above is not None and value <= above:
            raise ConfigError("Option '%s' in section '%s' must be above %s"
                              % (option, self._name, above))
        if below is not None and value >= below:
            raise ConfigError("Option '%s' in section '%s' must be below %s"
                              % (option, self._name, below))
        return value

    def getfloat(self, option, default=SENTINEL, minval=None, maxval=None,
                 above=None, below=None):
        return self._number(option, default, float, minval, maxval, above,
                            below)

    def getint(self, option, default=SENTINEL, minval=None, maxval=None):
        return self._number(option, default, int, minval, maxval, None, None)

    def getboolean(self, option, default=SENTINEL):
        value = self._raw(option, default)
        if isinstance(value, bool) or value is default:
            return value
        text = str(value).strip().lower()
        if text in ('1', 'true', 'yes', 'on'):
            return True
        if text in ('0', 'false', 'no', 'off'):
            return False
        raise ConfigError("Unable to parse option '%s' in section '%s'"
                          % (option, self._name))


# ---------------------------------------------------------------------------
# G-code
# ---------------------------------------------------------------------------
class FakeGCmd:
    error = CommandError

    def __init__(self, gcode, command, commandline, params):
        self._command = command
        self._commandline = commandline
        self._params = params
        self.respond_info = gcode.respond_info
        self.respond_raw = gcode.respond_raw

    def get_command(self):
        return self._command

    def get_commandline(self):
        return self._commandline

    def get_command_parameters(self):
        return self._params

    def get_raw_command_parameters(self):
        return self._commandline[len(self._command):].strip()

    def get(self, name, default=SENTINEL, parser=str, minval=None,
            maxval=None, above=None, below=None):
        value = self._params.get(name)
        if value is None:
            if default is SENTINEL:
                raise CommandError("Error on '%s': missing %s"
                                   % (self._commandline, name))
            return default
        try:
            value = parser(value)
        except Exception:
            raise CommandError("Error on '%s': unable to parse %s"
                               % (self._commandline, value))
        if minval is not None and value < minval:
            raise CommandError("Error on '%s': %s must have minimum of %s"
                               % (self._commandline, name, minval))
        if maxval is not None and value > maxval:
            raise CommandError("Error on '%s': %s must have maximum of %s"
                               % (self._commandline, name, maxval))
        return value

    def get_int(self, name, default=SENTINEL, minval=None, maxval=None):
        return self.get(name, default, int, minval, maxval)

    def get_float(self, name, default=SENTINEL, minval=None, maxval=None,
                  above=None, below=None):
        return self.get(name, default, float, minval, maxval, above, below)


class FakeGCode:
    def __init__(self, printer):
        self.printer = printer
        self.handlers = {}
        self.help = {}
        self.info = []      # respond_info messages
        self.raw = []       # respond_raw messages
        self.fail_on = {}   # script line prefix -> exception to raise
        self.hooks = []     # (script line prefix, callable) run after logging

    def register_command(self, cmd, func, when_not_ready=False, desc=None):
        if func is None:
            return self.handlers.pop(cmd, None)
        if cmd in self.handlers:
            raise ConfigError("gcode command %s already registered" % (cmd,))
        self.handlers[cmd] = func
        if desc is not None:
            self.help[cmd] = desc

    def get_command_help(self):
        return dict(self.help)

    def get_mutex(self):
        return contextlib.nullcontext()

    def create_gcode_command(self, command, commandline, params):
        return FakeGCmd(self, command, commandline, params)

    def respond_info(self, msg, log=True):
        self.info.append(msg)

    def respond_raw(self, msg):
        self.raw.append(msg)

    def parse(self, line):
        """Split 'CMD KEY=VALUE' or 'G0 X1 Y2' into (cmd, params)."""
        first, _, rest = line.strip().partition(' ')
        params = {}
        for token in rest.split():
            if '=' in token:
                key, value = token.split('=', 1)
                params[key.upper()] = value
            else:
                params[token[0].upper()] = token[1:]
        return first.upper(), params

    def run_script_from_command(self, script):
        for line in script.split('\n'):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            self.printer.log.append(line)
            for prefix, exc in self.fail_on.items():
                if line.startswith(prefix):
                    raise exc
            for prefix, hook in self.hooks:
                if line.startswith(prefix):
                    hook()
            cmd, params = self.parse(line)
            handler = self.handlers.get(cmd)
            if handler is not None:
                handler(FakeGCmd(self, cmd, line, params))

    run_script = run_script_from_command

    def run(self, line):
        """Run one command as if sent by the user (not logged as nested)."""
        self.run_script_from_command(line)


# ---------------------------------------------------------------------------
# Other printer objects
# ---------------------------------------------------------------------------
class FakeToolhead:
    def __init__(self, printer):
        self.printer = printer
        self.status = {'homed_axes': 'xyz', 'max_accel': 3000.,
                       'square_corner_velocity': 5., 'extruder': 'extruder'}

    def get_status(self, eventtime):
        return dict(self.status)

    def wait_moves(self):
        self.printer.log.append('<wait_moves>')

    def dwell(self, delay):
        self.printer.log.append('<dwell %s>' % (delay,))


class FakeButton:
    def __init__(self, state='RELEASED'):
        self.state = state

    def get_status(self, eventtime):
        return {'state': self.state}


class FakePrintStats:
    def __init__(self, state='standby'):
        self.state = state

    def get_status(self, eventtime):
        return {'state': self.state}


class FakeConfigfile:
    def __init__(self):
        self.set_calls = []

    def set(self, section, option, value):
        self.set_calls.append((section, option, value))


class FakeSaveVariables:
    def __init__(self, variables=None):
        self.variables = variables or {}

    def get_status(self, eventtime):
        return {'variables': self.variables}


class FakeReactor:
    NEVER = 9999999999999999.

    def __init__(self):
        self.now = 100.
        self.timers = []

    def monotonic(self):
        return self.now

    def register_timer(self, callback, waketime):
        self.timers.append((callback, waketime))
        return len(self.timers)


class FakePrinter:
    command_error = CommandError
    config_error = ConfigError

    def __init__(self, sections):
        self.sections = sections
        self.objects = {}
        self.log = []
        self.events = {}
        self.shutdowns = []
        self.reactor = FakeReactor()
        self.gcode = FakeGCode(self)
        self.objects['gcode'] = self.gcode
        self.toolhead = FakeToolhead(self)
        self.objects['toolhead'] = self.toolhead

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=SENTINEL):
        if name in self.objects:
            return self.objects[name]
        if default is SENTINEL:
            raise ConfigError("Unknown config object '%s'" % (name,))
        return default

    def add_object(self, name, obj):
        self.objects[name] = obj

    def register_event_handler(self, event, callback):
        self.events.setdefault(event, []).append(callback)

    def send_event(self, event, *params):
        return [cb(*params) for cb in self.events.get(event, [])]

    def invoke_shutdown(self, msg, details=None):
        self.shutdowns.append(msg)

    def load_object(self, config, section, default=SENTINEL):
        if section in self.objects:
            return self.objects[section]
        module_name = section.split()[0]
        module = importlib.import_module('extras.' + module_name)
        if ' ' in section:
            obj = module.load_config_prefix(config.getsection(section))
        else:
            obj = module.load_config(config.getsection(section))
        self.objects[section] = obj
        return obj

    def config(self, name):
        return FakeConfig(self, self.sections, name)


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------
TOOL_DEFAULTS = {
    'pickup_approach': '20.06, 100.00, -128, 700',
    'pickup_moves': ('DOCKSLIDE_DEPLOY\n'
                     '-128, 50.18, -128, 700\n'
                     '17.06, -128, -128, 200\n'
                     '-128, 37.18, -128, 200\n'
                     '20.06, -128, -128, 200\n'
                     'TOOL_RETRACT\n'
                     '-128, 100.00, -128, 700\n'
                     'DOCKSLIDE_PARK'),
    'dropoff_approach': '20.06, 100.00, -128, 700',
    'dropoff_moves': ('DOCKSLIDE_DEPLOY\n'
                      '-128, 37.18, -128, 700\n'
                      '17.06, -128, -128, 200\n'
                      '-128, 50.18, -128, 100\n'
                      '20.06, -128, -128, 200\n'
                      '-128, 100.00, -128, 700\n'
                      'DOCKSLIDE_PARK'),
}

MACRO_COMMANDS = ('DOCKSLIDE_HOME', 'DOCKSLIDE_DEPLOY', 'DOCKSLIDE_PARK',
                  'TOOL_RETRACT', 'HOTSWAP_LED_EMPTY', 'HOTSWAP_LED_TOOL',
                  'HOTSWAP_LED_PICKUP', 'HOTSWAP_LED_ERROR', '_BTC_LED_EMPTY',
                  '_BTC_LED_SUCCESS', 'PAUSE')


def make_printer(tools=(0, 1), btc_options=None, tool_options=None,
                 carriage='RELEASED', homed='xyz', print_state='standby',
                 macros=MACRO_COMMANDS, input_shaper=True, load=True):
    """Build a fake printer with [btc] and [btc_tool N] sections loaded."""
    sections = {'btc': dict(btc_options or {})}
    for number in tools:
        options = dict(TOOL_DEFAULTS)
        options.update((tool_options or {}).get(number, {}))
        sections['btc_tool %d' % number] = options
    printer = FakePrinter(sections)
    printer.toolhead.status['homed_axes'] = homed
    printer.add_object('gcode_button carriage_sense', FakeButton(carriage))
    printer.add_object('print_stats', FakePrintStats(print_state))
    printer.add_object('configfile', FakeConfigfile())
    if input_shaper:
        printer.add_object('input_shaper', object())
    for name in macros:
        printer.gcode.help[name] = 'G-Code macro'
    # Klipper's own handlers that BTC wraps.
    printer.base_set_pa_calls = []
    printer.base_m109_calls = []
    printer.gcode.register_command(
        'SET_PRESSURE_ADVANCE',
        lambda gcmd: printer.base_set_pa_calls.append(
            dict(gcmd.get_command_parameters())))
    printer.gcode.register_command(
        'M109', lambda gcmd: printer.base_m109_calls.append(
            dict(gcmd.get_command_parameters())))
    if load:
        printer.btc = printer.load_object(printer.config('btc'), 'btc')
        printer.send_event('klippy:connect')
    return printer
