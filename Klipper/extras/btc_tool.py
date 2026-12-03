# Lineux Hotswap - BTC per-tool configuration
#
# Provides the [btc_tool N] config sections.  Each section describes one
# hotend: which extruder it uses, where its dock is (pickup/dropoff move
# lists), its XYZ offsets, input shaper values and pressure advance.
#
# The [btc] module (btc.py) owns the toolchange logic.  This module only holds
# per-tool data, validates it at startup, and registers the T<n> command.
#
# Install: symlink this file and btc.py into klippy/extras/ (see install.sh).
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import collections

# Value used in move lists to mean "leave this axis where it is".
NO_MOVE = -128.0

SHAPER_TYPES_HINT = "zv, mzv, zvd, ei, 2hump_ei, 3hump_ei"


def fmt(value):
    """Format a number for G-code: no trailing zeros, no '-0'."""
    text = ('%.5f' % float(value)).rstrip('0').rstrip('.')
    if text in ('', '-0'):
        return '0'
    return text


class Move(collections.namedtuple('Move', 'x y z speed')):
    """Absolute move. Axis value NO_MOVE means the axis is not moved.
    speed is in mm/s (G-code F is speed * 60)."""
    __slots__ = ()

    def gcode(self):
        parts = ['G0']
        for letter, value in (('X', self.x), ('Y', self.y), ('Z', self.z)):
            if value != NO_MOVE:
                parts.append('%s%s' % (letter, fmt(value)))
        parts.append('F%s' % fmt(self.speed * 60.))
        return ' '.join(parts)

    def describe(self):
        return self.gcode()[3:]


class Command(collections.namedtuple('Command', 'text')):
    """A G-code command or macro name run in the middle of a move list."""
    __slots__ = ()


def parse_move(text, label):
    """Parse 'x,y,z,speed'. Raises ValueError with a readable message."""
    parts = [p.strip() for p in text.split(',')]
    if len(parts) != 4:
        raise ValueError("%s: '%s' must have exactly 4 fields "
                         "(x,y,z,speed)" % (label, text))
    try:
        x, y, z, speed = [float(p) for p in parts]
    except ValueError:
        raise ValueError("%s: '%s' contains a value that is not a number"
                         % (label, text))
    if speed <= 0.:
        raise ValueError("%s: '%s' speed must be above 0" % (label, text))
    if x == NO_MOVE and y == NO_MOVE and z == NO_MOVE:
        raise ValueError("%s: '%s' does not move any axis" % (label, text))
    return Move(x, y, z, speed)


def parse_approach(text, label):
    return parse_move(text, label)


def parse_move_list(text, label):
    """Parse a multi-line move list.  A line with a comma is a move
    ('x,y,z,speed').  Any other line is a command/macro to run."""
    entries = []
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        if ',' in line:
            entries.append(parse_move(line, "%s line %d" % (label, number)))
        else:
            entries.append(Command(line))
    if not entries:
        raise ValueError("%s: move list is empty" % (label,))
    return entries


class BtcTool:
    # Options written by BTC_SAVE_TOOL, grouped by the WHAT= selector.
    PERSIST_GROUPS = collections.OrderedDict([
        ('OFFSETS', ('xoffset', 'yoffset', 'zoffset')),
        ('SHAPER', ('shaper_freq_x', 'shaper_freq_y',
                    'shaper_type_x', 'shaper_type_y')),
        ('PA', ('pressure_advance',)),
    ])

    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.name = config.get_name()
        parts = self.name.split()
        if len(parts) != 2 or not parts[1].isdigit():
            raise config.error(
                "Section '%s': name must be [btc_tool N] with N a "
                "non-negative whole number" % (self.name,))
        self.number = int(parts[1])
        default_extruder = 'extruder'
        if self.number > 0:
            default_extruder = 'extruder%d' % (self.number,)
        self.extruder_name = config.get('extruder', default_extruder)
        self.pickup_approach = self._approach(config, 'pickup_approach')
        self.pickup_moves = self._moves(config, 'pickup_moves')
        self.dropoff_approach = self._approach(config, 'dropoff_approach')
        self.dropoff_moves = self._moves(config, 'dropoff_moves')
        # Values below are the ones BTC_SAVE_TOOL persists with SAVE_CONFIG.
        # They have defaults so they can live only in the SAVE_CONFIG block.
        self.xoffset = config.getfloat('xoffset', 0.)
        self.yoffset = config.getfloat('yoffset', 0.)
        self.zoffset = config.getfloat('zoffset', 0.)
        self.shaper_freq_x = config.getfloat('shaper_freq_x', None, minval=0.)
        self.shaper_freq_y = config.getfloat('shaper_freq_y', None, minval=0.)
        self.shaper_type_x = self._shaper_type(config, 'shaper_type_x')
        self.shaper_type_y = self._shaper_type(config, 'shaper_type_y')
        self.pressure_advance = config.getfloat('pressure_advance', 0.,
                                                minval=0.)
        # Runtime state
        self.active = False
        self.spool_id = None
        self.gcode.register_command(
            'T%d' % (self.number,), self.cmd_T,
            desc="Select tool %d (pick up its hotend)" % (self.number,))

    # -- config helpers ----------------------------------------------------
    def _approach(self, config, option):
        text = config.get(option)
        try:
            return parse_approach(text, "[%s] %s" % (self.name, option))
        except ValueError as e:
            raise config.error(str(e))

    def _moves(self, config, option):
        text = config.get(option)
        try:
            return parse_move_list(text, "[%s] %s" % (self.name, option))
        except ValueError as e:
            raise config.error(str(e))

    def _shaper_type(self, config, option):
        value = config.get(option, None)
        if value is None:
            return None
        value = value.strip().lower().strip('"\'')
        if not value:
            raise config.error("[%s] %s: expected one of: %s"
                               % (self.name, option, SHAPER_TYPES_HINT))
        return value

    # -- state -------------------------------------------------------------
    def shaper_script(self):
        """SET_INPUT_SHAPER command for this tool, or None if the tool does
        not define any shaper value."""
        args = []
        for key, value in (('SHAPER_FREQ_X', self.shaper_freq_x),
                           ('SHAPER_FREQ_Y', self.shaper_freq_y),
                           ('SHAPER_TYPE_X', self.shaper_type_x),
                           ('SHAPER_TYPE_Y', self.shaper_type_y)):
            if value is None:
                continue
            if isinstance(value, float):
                value = fmt(value)
            args.append('%s=%s' % (key, value))
        if not args:
            return None
        return 'SET_INPUT_SHAPER ' + ' '.join(args)

    def persisted_options(self, what='ALL'):
        """Return {option: value} for the options BTC_SAVE_TOOL writes."""
        what = what.upper()
        if what == 'ALL':
            groups = list(self.PERSIST_GROUPS)
        elif what in self.PERSIST_GROUPS:
            groups = [what]
        else:
            raise self.printer.command_error(
                "WHAT must be one of ALL, %s"
                % (', '.join(self.PERSIST_GROUPS),))
        result = collections.OrderedDict()
        for group in groups:
            for option in self.PERSIST_GROUPS[group]:
                value = getattr(self, option)
                if value is not None:
                    result[option] = value
        return result

    def get_status(self, eventtime=None):
        return {
            'number': self.number,
            'extruder': self.extruder_name,
            'active': self.active,
            'spool_id': self.spool_id,
            'xoffset': self.xoffset,
            'yoffset': self.yoffset,
            'zoffset': self.zoffset,
            'shaper_freq_x': self.shaper_freq_x,
            'shaper_freq_y': self.shaper_freq_y,
            'shaper_type_x': self.shaper_type_x,
            'shaper_type_y': self.shaper_type_y,
            'pressure_advance': self.pressure_advance,
        }

    def cmd_T(self, gcmd):
        btc = self.printer.lookup_object('btc', None)
        if btc is None:
            raise gcmd.error("T%d: [btc] section is not configured"
                             % (self.number,))
        btc.select_tool(self.number)


def load_config_prefix(config):
    return BtcTool(config)
