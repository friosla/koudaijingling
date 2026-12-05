"""SJ layouts and actors for the native map renderer. Reconstructed grid positions are labelled in JSON."""
from functools import lru_cache
from hashlib import sha256
import json
import struct
import content
from sj_compiler import compile_sj, movement, read_assets
from content import catalogue
from hot_assets import placeholder_suffix
from map_fixture import lines,record,field,actor,quest_indicator
from pet_follow import PET_ACTOR


def portal_cells(portal, schema=None):
    cells = []
    if 'x' in portal or 'y' in portal:
        cells.append((portal['x'], portal['y']))
    cells.extend(tuple(cell) for cell in portal.get('cells', []))
    cells.extend((p['x'], p['y']) for p in (schema or {}).get('portals', [])
                 if str(p['id']) == str(portal['id']))
    return tuple(dict.fromkeys(cells))


@lru_cache(maxsize=64)
def _compile_sj(key, schema_hash, encoded, assets):
    return compile_sj(json.loads(encoded), dict(assets), key=key)


def compiled_sj(scene, schema, portals, data_dir):
    # OO00OO.java:211–229 and OO0O0O.java:335–341 read each exit cell from SJ.
    exits = {(p['x'], p['y']): p['id'] for p in schema.get('portals', [])}
    for portal in portals.values():
        if portal['scene'] != scene:
            continue
        identity = int(portal['id'])
        for xy in portal_cells(portal, schema):
            if exits.setdefault(xy, identity) != identity:
                raise ValueError(f'conflicting SJ exits at {scene}:{xy}')
    schema = dict(schema, portals=[dict(x=x, y=y, id=identity) for (x,y), identity in exits.items()])
    encoded = json.dumps(schema, sort_keys=True, separators=(',', ':')).encode()
    assets = tuple(sorted(read_assets(schema, data_dir).items()))
    fingerprint = sha256(encoded)
    for name, raw in assets:
        fingerprint.update(name.encode() + b'\0' + sha256(raw).digest())
    return _compile_sj(scene + '.sj', fingerprint.digest(), encoded, assets)


def blocks(scene):
    data = catalogue()
    m = data['maps'][scene]
    schema = content.sj_schema(m, content.DATA)
    if schema is not None:
        _, _, _, grid = compiled_sj(scene, schema, data['portals'], content.DATA)
        return {(x, y) for y, row in enumerate(grid) for x, flags in enumerate(row) if not flags & 15}
    walls=[(x,y,w,h) for x,y,_,w,h in m['buildings']]
    walls.extend((x,y,w,h) for x,y,w,h,sheet in m.get('terrain',[]) if sheet==2)
    return {(x,y) for left,top,cols,rows in walls
            for y in range(top,top+rows) for x in range(left,left+cols)}

def move_target(scene, x, y, report):
    data = catalogue()
    spec = data['maps'][scene]
    schema = content.sj_schema(spec, content.DATA)
    if schema is not None:
        _, _, _, grid = compiled_sj(scene, schema, data['portals'], content.DATA)
        return movement(grid, x, y, report)
    tx = x + int(report in (4, 6, 9)) - int(report in (3, 5, 8))
    ty = y + int(report in (2, 12, 15)) - int(report in (1, 11, 14))
    if 0 <= tx < spec['w'] and 0 <= ty < spec['h'] and (tx, ty) not in blocks(scene):
        return tx, ty
    return None


def visible_npcs(role):
    data=catalogue()
    scene=role['scene']
    q=data['quests'].get(str(role['quest']),{})
    for n in data['npcs'].values():
        if n['scene']!=scene or n['pos'] is None:
            continue
        if scene=='plaza' and (int(n['id'])>=200)!=(role['quest']>=13):
            continue
        if n.get('round') and n['round']!=q.get('round'):
            continue
        yield n


def map_npcs(role):
    yield from visible_npcs(role)
    if role['scene'] in ('north', 'school') and role['quest'] in (5, 8):
        yield dict(catalogue()['npcs']['2'], pos=[7, 7])


def landing(role, scene):
    data = catalogue()
    m = data['maps'][scene]
    schema = content.sj_schema(m, content.DATA)
    occupied=blocks(scene) | {tuple(n['pos']) for n in visible_npcs(dict(scene=scene,quest=role['quest']))}
    occupied.update(xy for p in data['portals'].values() if p['scene']==scene for xy in portal_cells(p, schema))
    w, h = (schema['width'], schema['height']) if schema else (m['w'], m['h'])
    tiles=((x,y) for y in range(1,h-1) for x in range(1,w-1) if (x,y) not in occupied)
    return min(tiles,key=lambda xy:abs(xy[0]-w//2)+abs(xy[1]-h//2))

def _legacy_layout(role, spec, data):
    scene=role['scene']
    width,height=spec['w'],spec['h']
    header=bytearray(20)
    header[18:20]=bytes((width,height))
    cells=bytearray((0,0,255,15))*(width*height)
    sheets=[spec['tileset']]
    for x,y,w,h,sheet in spec.get('terrain',[]):
        if sheet not in sheets:
            sheets.append(sheet)
        for py in range(y,y+h):
            for px in range(x,x+w):
                cells[4*(py*width+px)]=sheets.index(sheet)
                if sheet==2:
                    cells[4*(py*width+px)+3]=0
    header[2]=len(sheets)
    tiles=[]
    for left,top,atlas,cols,rows in spec['buildings']:
        for y in range(rows):
            for x in range(cols):
                px,py=left+x,top+y
                tiles.append((px,py,atlas+y*8+x))
    for i,(x,y,tile) in enumerate(tiles):
        offset=(y*width+x)*4
        cells[offset+2:offset+4]=bytes((i,128))
    portals=[(x, y, int(p['id'])) for p in data['portals'].values() if p['scene']==scene
             for x, y in portal_cells(p)]
    if role['quest']>=13:
        for x,y,_ in portals:
            arrow=182 if x==0 else 183 if x==width-1 else 190 if y<=1 else 191
            offset=(y*width+x)*4
            cells[offset+2]=len(tiles)
            tiles.append((x,y,arrow))
    header[6],header[14]=len(tiles),len(portals)
    offset=20+len(cells)
    struct.pack_into('<H',header,4,offset)
    struct.pack_into('<H',header,8,offset+4*len(sheets))
    struct.pack_into('<H',header,16,offset+4*len(sheets)+len(tiles)*3)
    layout=header+cells+b''.join(struct.pack('<HH',0,sheet) for sheet in sheets)
    layout+=b''.join(struct.pack('<BH',0,tile) for _,_,tile in tiles)
    layout+=b''.join(struct.pack('<BBH',*portal) for portal in portals)
    return layout


def map_packet(role, state, pet):
    data = catalogue()
    scene = role['scene']
    spec = data['maps'][scene]
    key = scene + '.sj'
    schema = content.sj_schema(spec, content.DATA)
    if schema is not None:
        layout, cdc, ctc, _ = compiled_sj(scene, schema, data['portals'], content.DATA)
        packet = lines(cdc, ctc)
    else:
        layout = _legacy_layout(role, spec, data)
        packet = lines('<r>cdc 0,0,0')
    # OOO0O0.java:620, 714–727 and OO00OO.java:1030–1058, 1957–1969.
    packet+=b'\0\0\x7f'+key.encode()+b'\0'+struct.pack('<H',len(layout))+layout
    packet+=record(1,field(key))
    packet+=actor(role['name'],role['sprite'],1,role['x'],role['y'])
    active=data['quests'].get(str(role['quest']))
    opened=state['chests'].split(',')
    for n in map_npcs(role):
        identity=1000+int(n['id'])
        suffix=placeholder_suffix(n['sprite'])
        packet+=actor(n['name']+suffix,n['sprite'],identity,*n['pos'])
        packet+=lines(f'<r>npc {identity}:!')
        actionable=((active and str(active['npc'])==n['id']) or
                    (n['id'] in data['chests'] and n['id'] not in opened) or
                    (n['id']=='7' and 'forge' in state and state['forge'] in (1,2)))
        if actionable:
            packet+=quest_indicator(identity)
    if pet:
        packet+=actor(pet['name'],data['pets'][pet['species']]['sprite'],PET_ACTOR,role['x'],role['y'])
    packet += lines('<title>'+spec['name'],'<r>walk 1','<r>noenter')
    if len(packet) > 65534:
        raise ValueError('complete map response exceeds HTTP payload limit')
    return packet
