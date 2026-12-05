"""Synthetic layouts consumed by the unmodified Heart renderer."""
import json
import re
import struct
from functools import lru_cache
from itertools import islice
from pathlib import Path
from hot_assets import appearance_code

FIXTURES = Path(__file__).resolve().parents[1] / 'data' / 'fixtures'


@lru_cache(maxsize=None)
def fixture(name):
    return json.loads((FIXTURES / (name + '.json')).read_text(encoding='utf-8'))


def lines(*items):
    return ''.join(item + '\n' for item in items).encode()


def record(kind, body):
    return struct.pack('>HB', len(body) + 1, kind) + body


def number(value):
    if -128 <= value < 127:
        return struct.pack('b', value)
    return b'\x7f' + struct.pack('<H', value)


def quest_indicator(identity, visible=True):
    body = number(identity)
    if visible:
        # c/19 has one action group, so its marker must use action 0 at every facing.
        body += bytes((19, 0, 0))
    return record(31, body)


def field(value):
    data = value.encode()
    if len(data) > 126:
        raise ValueError('label too long')
    return bytes((129 + len(data),)) + data + b'\0'


def marker(stage):
    return fixture('quest')['npc']


def actor(name, sprite, identity, x, y):
    code = appearance_code(sprite)
    if code > 65500:
        raise ValueError(f'Map appearance uses a reserved or out-of-range code: {sprite!r}')
    return record(4, field(name) + b''.join(map(number, (code, 0, identity, x, y))))


def map_events(role):
    scene = role['scene']
    spec = fixture('maps')[scene]
    width, height = spec['size']
    header = bytearray(20)
    header[2], header[14] = 1, 1
    header[18:20] = bytes((width, height))
    cells = bytearray((0, 0, 255, 15)) * (width * height)
    for x, y in spec['blocks']:
        cells[(y * width + x) * 4 + 3] = 0
    decorations = bytearray()
    building = spec['building']
    left, top = building['origin']
    tiles = list(spec['decor'])
    for row in range(building['rows']):
        for column in range(building['columns']):
            tiles.append((left + column, top + row, building['atlas'] * 64 + row * 8 + column))
    for index, (x, y, tile) in enumerate(tiles):
        decorations.extend(struct.pack('<BH', 0, tile))
        offset = (y * width + x) * 4
        cells[offset + 2] = index
        cells[offset + 3] |= 128
    header[6] = len(tiles)
    offset = len(header) + len(cells)
    for pos, address in ((4, offset), (8, offset + 4), (16, offset + 4 + len(decorations))):
        struct.pack_into('<H', header, pos, address)
    layout = header + cells + struct.pack('<HH', 0, spec['tileset']) + decorations
    layout += struct.pack('<BBH', *spec['portal'])
    key = scene + '.sj'
    packet = lines('<r>cdc ' + ','.join(map(str, spec['palette'])))
    packet += record(127, key.encode() + b'\0' + struct.pack('<H', len(layout)) + layout)
    packet += record(1, field(key))
    packet += actor(role['name'] + '【占位】', role['sprite'], 1, role['x'], role['y'])
    if scene == 'field':
        packet += actor(marker(role['quest']), fixture('quest')['sprite'], fixture('quest')['id'], *fixture('quest')['position'])
        if role['quest']<2:
            packet += quest_indicator(fixture('quest')['id'])
        packet += lines(f"<r>npc {fixture('quest')['id']}:!")
    return packet + lines('<title>' + spec['name'], '<r>walk 1', '<r>noenter', f"<r>exp {role['xp']},{fixture('quest')['maximum']}")


MAIN_TABS = ('1', '3', '7', '9', '0', 'r')


def main_menu(tab, title, choices, *, details=()):
    index = MAIN_TABS.index(tab)
    left = MAIN_TABS[index - 1]
    right = MAIN_TABS[(index + 1) % len(MAIN_TABS)]
    # The client uses the character after the cache control byte as the active tab.
    return menu(title, choices, details=details, style=f'(u)(l:\x1c{left})(r:\x1c{right})')


def menu(title, choices, *, details=(), style='(s)'):
    # OOO0OO.java:885–909,686–692 reads and forwards the command in brackets.
    # O0O0O.java:919–947 consumes local/cache prefixes and strips the server marker.
    options = ''.join('|[' + (cmd if cmd.startswith(('\x1b', '\x1c', '~', '`')) else '~' + cmd)
                      + ']' + label for cmd, label in choices)
    if not options:
        return '<pmg>' + title
    # The native renderer separates the heading from its wrapped body with 0x1D.
    body = '\x1d' + '\x1a'.join(details) if details else ''
    return '<menu' + style + '>' + title + body + options


SELL_LIMIT = 40


def sell_panel(title, items, prefix='town sell_batch '):
    # OO0O.java:341–349 and OO0O00.java:84–111,137–175 parse numeric rows and the submit prefix.
    entries = list(islice(items, SELL_LIMIT + 1))
    if not entries:
        return '<pmg>没有可出售的非绑定物品'
    if len(entries) > SELL_LIMIT:
        title += '（前40项）'
    return (f'<sell(x:{prefix})(tou:5)>{title}'
            + ''.join(f'|[{identity}]{label}' for identity, label in entries[:SELL_LIMIT]))


def region_text(value, separators=''):
    return (isinstance(value, str) and bool(value.strip()) and
            all(c.isprintable() and c not in '|<>' + separators for c in value))


def region_map(layout_spec, current_id, ref_id, region_key, *, simplified=False, extra='', cache=None):
    # OO0O.java:621–623 and OO0000O.java:35–189,366–408 define the native graph fields.
    # The six-byte write offset is a Java byte. A 21-node limit avoids offset wrap.
    title, nodes = layout_spec.get('title'), layout_spec.get('nodes')
    if not region_text(title) or not isinstance(nodes, list) or not 1 <= len(nodes) <= 21:
        raise ValueError('region map needs a title and 1–21 nodes')
    records, points, icons = [], {}, []
    for node in nodes:
        if not isinstance(node, dict):
            raise ValueError('invalid region map node')
        identity = node.get('id')
        x, y = node.get('x'), node.get('y')
        color, flags = node.get('color', 0), node.get('flags', 0)
        name, detail, icon = node.get('name'), node.get('detail', ''), node.get('icon', '-')
        if (type(identity) is not int or not 0 <= identity < 65535 or identity in points or
                any(type(v) is not int or not 0 <= v <= maximum
                    for v, maximum in ((x, 15), (y, 15), (color, 6), (flags, 15))) or
                (x, y) in points.values() or not region_text(name, ',$') or
                (detail != '' and not region_text(detail, ',$')) or
                not isinstance(icon, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', icon)):
            raise ValueError('invalid region map node')
        points[identity] = (x, y)
        records.append(f'{x:x}{y:x}{color:x}{flags:x}{identity:04x}{name}' + (f'${detail}' if detail else ''))
        icons.append(icon)
    links = []
    seen = set()
    edges = layout_spec.get('edges', [])
    if not isinstance(edges, list):
        raise ValueError('region map edges must be an array')
    for edge in edges:
        if (not isinstance(edge, (list, tuple)) or len(edge) != 2 or
                any(type(v) is not int or v not in points for v in edge) or
                edge[0] == edge[1] or (key := tuple(sorted(edge))) in seen):
            raise ValueError('invalid or duplicate region map edge')
        seen.add(key)
        links.append(''.join(f'{coordinate:x}' for identity in edge for coordinate in points[identity]))
    if (not isinstance(region_key, str) or not re.fullmatch(r'[\w-]+', region_key) or
            any(type(v) is not int or v not in points and v != 65535 for v in (ref_id, current_id)) or
            type(simplified) is not bool or not isinstance(extra, str) or
            (extra and not re.fullmatch(rf'[0-9?n]{{{2*len(nodes)}}}', extra)) or
            cache not in (None, 'store', 'reuse')):
        raise ValueError('invalid region map state')
    layout = f'{title}|{len(nodes):x},' + ','.join(records) + '|' + ''.join(links) + '|' + '&'.join(icons)
    # OO0000O.java:41–87 uses inline 0x15, key + 0x17 + layout, or the stored key.
    if cache == 'store':
        layout = region_key + '\x17' + layout
    elif cache == 'reuse':
        layout = region_key
    else:
        layout = '\x15' + layout
    return f"<mp>{layout}\x16{ref_id}|{current_id}|{region_key}|{'s' if simplified else ''}|{extra}"


def add_points(command, remaining, title, description, rows, *, points_label='自由点 '):
    # Values in brackets are displayed totals. Heart submits its separate delta counters.
    options = ''.join(f'|[{value}]{label}' + (f'${hint}' if hint else '')
                      + ('' if editable else '\x1f') for value, label, hint, editable in rows)
    return (f'<addp(x:{command})(p:{remaining})(b:{points_label})(t:l)(tou:5)>'
            + title + '\x1d' + description + '\x1e' + options)
