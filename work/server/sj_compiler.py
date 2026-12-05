"""Encode a row-major SJ v2 schema. The encoder itself performs no file I/O."""
import base64
from io import BytesIO
from pathlib import Path
import struct

NEIGHBORS = ((0, -1), (-1, 0), (1, 0), (0, 1), (-1, -1), (1, -1), (-1, 1), (1, 1))
# For each physical direction: dx, dy, target permission, reported move / two slides.
MOVES = ((0, -1, 8, (1, 5, 6)), (0, 1, 1, (2, 8, 9)),
         (-1, 0, 4, (3, 11, 12)), (1, 0, 2, (4, 14, 15)))


def integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{label} must be an integer in {low}..{high}')
    return value


def dimensions(spec):
    return tuple(integer(spec[k], 1, 127, k) for k in ('width', 'height'))


def cell_flags(cell):
    fg = cell.get('foreground', False)
    if type(fg) is not bool:
        raise ValueError('foreground must be boolean')
    return (integer(cell.get('enter', 15), 0, 15, 'enter') |
            integer(cell.get('slide', 0), 0, 3, 'slide') << 4 | int(fg) << 7)


def movement(grid, x, y, report):
    """Accept only the report Heart could emit for this key on this collision grid."""
    def possible(direction):
        dx, dy, permission, _ = direction
        tx, ty = x + dx, y + dy
        if 0 <= ty < len(grid) and 0 <= tx < len(grid[ty]):
            return (tx, ty), bool(grid[ty][tx] & permission)
        return None, False

    if not (0 <= y < len(grid) and 0 <= x < len(grid[y])):
        return None
    for direction in MOVES:
        dx, _, _, codes = direction
        if report not in codes:
            continue
        target, allowed = possible(direction)
        if target is None or allowed:
            return target if report == codes[0] else None
        slides = MOVES[:2] if dx else MOVES[2:]
        for side, alternate in enumerate(slides):
            target, allowed = possible(alternate)
            if grid[y][x] & (16 << side) and allowed:
                return target if report == codes[1 + side] else None
    return None


def read_assets(spec, directory):
    """Resolve path strings relative to the JSON. Embedded base64 needs no paths."""
    refs = list(spec.get('inline_tiles', []))
    refs.extend(g['inline_tij'] for g in spec.get('grounds', []) if isinstance(g, dict))
    refs.extend(o['image'] for o in spec.get('objects', []))
    return {ref: (Path(directory) / ref).read_bytes() for ref in set(r for r in refs if isinstance(r, str))}


def compile_sj(spec, assets=None, *, key='map.sj'):
    from PIL import Image
    if spec.get('version', 2) != 2:
        raise ValueError('expected SJ schema version 2')
    width, height = dimensions(spec)
    rows = spec['cells']
    if len(rows) != height or any(len(row) != width for row in rows):
        raise ValueError('cells must have height rows of width cells')
    cdc = spec.get('cdc', [0, 0, 0])
    if len(cdc) != 3:
        raise ValueError('cdc requires three palette suffixes')
    for suffix in cdc:
        integer(suffix, 0, 2147483647, 'cdc suffix')
    ctc = integer(spec.get('ctc', 0), 0, 2, 'ctc')
    grounds = spec.get('grounds', [])
    inline = spec.get('inline_tiles', [])
    objects, portals = spec.get('objects', []), spec.get('portals', [])
    for table, limit, name in ((grounds, 15, 'grounds'), (objects, 255, 'objects'), (portals, 255, 'portals')):
        integer(len(table), 0, limit, name + ' count')

    def blob(ref):
        if isinstance(ref, str) and assets is not None and ref in assets:
            return assets[ref]
        if isinstance(ref, dict) and isinstance(ref.get('base64'), str):
            return base64.b64decode(ref['base64'], validate=True)
        raise ValueError(f'missing or invalid SJ asset reference: {str(ref)[:70]}')

    def png(raw):
        with Image.open(BytesIO(raw)) as img:
            if img.format != 'PNG':
                raise ValueError('asset must be a PNG')
            return img.convert('RGBA')

    entries = {}
    def decoration(desc):
        if desc is None:
            return 255
        base, anim = (desc, 0) if type(desc) is int else (desc['base_index'], desc.get('anim_param', 0))
        integer(base, 0, 32767, 'base_index')
        integer(anim, -128, 127, 'anim_param')
        last = base + max(anim, 0)
        if last >= (192 if base < 192 else 192 + len(inline)):
            raise ValueError('animation or base_index outside its DAT / inline atlas')
        index = entries.setdefault((anim, base), len(entries))
        return integer(index, 0, 254, 'decoration table index')

    data = bytearray(20)
    data[18:20] = bytes((width, height))
    collision = []
    for y, row in enumerate(rows):
        flags_row = bytearray()
        for x, cell in enumerate(row):
            ground = cell.get('ground', 15)
            if ground == 15:
                edge = decoration(cell.get('first'))
            else:
                integer(ground, 0, len(grounds) - 1, 'ground table index')
                if 'first' in cell:
                    raise ValueError('first requires ground=15')
                group = cell.get('group', ground)
                edge = cell.get('mask')
                if edge is None:
                    edge = 0
                    for bit, (dx, dy) in enumerate(NEIGHBORS):
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < width and 0 <= ny < height:
                            other = rows[ny][nx]
                            adjacent = other.get('ground', 15)
                            if adjacent != 15 and other.get('group', adjacent) == group:
                                edge |= 1 << bit
                integer(edge, 0, 255, 'mask')
            foot = integer(cell.get('foot_height', 0), -3, 11, 'foot_height')
            flags = cell_flags(cell)
            flags_row.append(flags)
            data.extend(((foot if foot >= 0 else foot + 15) << 4 | ground, edge,
                         decoration(cell.get('decoration')), flags))
        collision.append(bytes(flags_row))

    max_base = max((base for _, base in entries), default=0)
    pages = max(0, (max_base - 192) // 16 + 1)
    if pages != (len(inline) + 15) // 16:
        raise ValueError('inline page count differs from maximum decoration base_index')

    def append(raw):
        offset = integer(len(data), 0, 65535, 'SJ U16 offset')
        size = integer(len(raw), 0, 65535, 'SJ U16 section length')
        if offset + size > 65535:
            raise ValueError('SJ payload exceeds U16 offset range')
        data.extend(raw)
        return offset, size

    def table(header, count, stride, tail=0):
        offset, _ = append(bytes(count * stride + tail))
        data[header] = count
        struct.pack_into('<H', data, header + 2, offset)
        return offset

    g = table(2, len(grounds), 4)
    d = table(6, len(entries), 3, 4 * pages)
    o = table(10, len(objects), 12)
    p = table(14, len(portals), 4)
    for i, ground in enumerate(grounds):
        if isinstance(ground, dict):
            raw = blob(ground['inline_tij'])
            if len(raw) < 22:
                raise ValueError('inline TIJ truncated')
            png(raw[2 + 20 * ((raw[0] & 15) + 1):])
            pair = append(raw)
        else:
            pair = 0, integer(ground, 0, 6, 'local TIJ')
        struct.pack_into('<HH', data, g + i * 4, *pair)
    for entry, i in entries.items():
        struct.pack_into('<bH', data, d + i * 3, *entry)
    for page in range(pages):
        tiles = inline[page * 16:page * 16 + 16]
        strip = Image.new('RGBA', (16 * len(tiles), 16))
        for index, ref in enumerate(tiles):
            image = png(blob(ref))
            if image.size != (16, 16):
                raise ValueError('inline PNG tiles must be 16x16')
            strip.paste(image, (16 * index, 0))
        stream = BytesIO()
        strip.save(stream, format='PNG')
        struct.pack_into('<HH', data, d + 3 * len(entries) + 4 * page, *append(stream.getvalue()))
    images = {}
    for i, obj in enumerate(objects):
        raw = blob(obj['image'])
        if raw not in images:
            if len(images) >= 64:
                raise ValueError('native signed byte permits 64 distinct object images')
            png(raw)
            images[raw] = append(raw)
        fields = [integer(obj[k], 0, limit, 'object ' + k) for k, limit in
                  (('x', 65535), ('y', 65535), ('w', 255), ('h', 255), ('visible', 255), ('id', 255))]
        struct.pack_into('<HHHHBBBB', data, o + i * 12, *images[raw], *fields)
    for i, portal in enumerate(portals):
        struct.pack_into('<BBH', data, p + i * 4, integer(portal['x'], 0, width-1, 'portal x'),
                         integer(portal['y'], 0, height-1, 'portal y'), integer(portal['id'], 0, 65535, 'portal id'))
    if not key or '\0' in key or len(data) + 6 + len(key.encode()) > 65534:
        raise ValueError('opcode 127 key or single response payload too large')
    return bytes(data), '<r>cdc ' + ','.join(map(str, cdc)), f'<r>ctc {ctc}', tuple(collision)
