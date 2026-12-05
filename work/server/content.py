"""Compile the editable content once and share an immutable catalogue between sessions."""
import json
import os
import re
import sqlite3
import tempfile
from functools import lru_cache
from pathlib import Path
from map_fixture import region_map
from menu_engine import validate_menus

DEFAULT_DATA = Path(__file__).resolve().parents[1] / 'data'
DATA = DEFAULT_DATA
TABLES = 'maps portals npcs dialogue quests chests systems items shops monsters pets mercenaries levels formulas commerce broadcasts shortcuts'.split()
TABLES += ['chapters', 'achievements', 'recipes', 'equipment_sets']


def sj_schema(entry, data_dir):
    path = entry.get('sj_v2_file')
    if path is None:
        return entry.get('sj_v2')
    if 'sj_v2' in entry or not isinstance(path, str) or not path:
        raise ValueError('provide either sj_v2 or a relative sj_v2_file')
    directory = data_dir.resolve()
    target = (directory/path).resolve()
    if Path(path).is_absolute() or not target.is_relative_to(directory):
        raise ValueError('sj_v2_file must resolve within content.DATA')
    return json.loads(target.read_text(encoding='utf-8'))


def load_cutscenes(file, scripts):
    entries = json.loads(file.read_text(encoding='utf-8'))
    if not isinstance(entries, dict) or scripts.keys() & entries.keys():
        raise ValueError(f'Expected unique cutscene keys: {file}')
    scripts.update(entries)


def load_ui_tables(data_dir):
    tables = {}
    for key in ('menus', 'region_maps'):
        path = data_dir / (key + '.json')
        entries = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        if not isinstance(entries, dict):
            raise ValueError(f'Expected a JSON object: {path}')
        tables[key] = entries
    validate_menus(tables['menus'])
    for key, layout in tables['region_maps'].items():
        if not isinstance(layout, dict):
            raise ValueError(f'Invalid region layout: {key}')
        region_map(layout, 65535, layout.get('ref_id', 65535), key,
                   simplified=layout.get('simplified', False), extra=layout.get('extra', ''))
        scenes = [node['scene'] for node in layout['nodes'] if 'scene' in node]
        if any(not isinstance(scene, str) or not re.fullmatch(r'[\w-]+', scene) for scene in scenes):
            raise ValueError(f'Invalid region scene key: {key}')
        if len(scenes) != len(set(scenes)):
            raise ValueError(f'Duplicate region scene key: {key}')
    return tables


def validate_cutscenes(tables):
    from cutscene import KEY, RELOAD, compile_cutscene
    for key, script in tables['cutscenes'].items():
        if not KEY.fullmatch(key) or not isinstance(script, dict) or script.get('scene') not in tables['maps']:
            raise ValueError(f'Invalid cutscene key or scene: {key}')
        for event in compile_cutscene(script, tables['dialogue']):
            if event.startswith('<a>r '):
                destination = RELOAD.fullmatch(event.removeprefix('<a>r storyfx '))[1]
                if destination not in tables['maps']:
                    raise ValueError(f'Unknown cutscene reload scene: {destination}')


def validate_pet_training(tables):
    growth = tables['formulas']['pet_growth']
    rule = tables['formulas']['pet_training']
    assert type(rule['skill_limit']) is int and rule['skill_limit'] >= growth['passive_slots'], rule
    for action in ('wash', 'fusion'):
        spec = rule[action]
        cost = spec['cost']
        assert cost['items'].keys() <= tables['items'].keys(), cost
        assert all(type(qty) is int and qty > 0 for qty in cost['items'].values()), cost
        assert type(cost['silver']) is int and cost['silver'] >= 0, cost
        assert spec['ranges'].keys() == growth['default_qualities'].keys(), spec
        for minimum, maximum in spec['ranges'].values():
            assert type(minimum) is type(maximum) is int and 0 <= minimum <= maximum, spec
    fusion = rule['fusion']
    for key in ('donor_percent', 'inherit_percent'):
        assert type(fusion[key]) is int and 0 <= fusion[key] <= 100, fusion
    minimum, maximum = fusion['variation']
    assert type(minimum) is type(maximum) is int and minimum <= maximum, fusion
    natural = {growth['default_natural_skill'], *(p.get('natural_skill') for p in tables['pets'].values())}
    for code, book in rule['books'].items():
        assert re.fullmatch(r'[a-z0-9_-]+', code), book
        assert book['skill'] in growth['skills'] and book['skill'] not in natural, book
        assert not tables['items'][book['item']]['equipment'], book


def compile_content(data_dir=None):
    if not __debug__:
        raise RuntimeError('Content validation must run without Python optimization')
    data_dir = Path(data_dir or DATA)
    load_ui_tables(data_dir)
    rows = {t: [] for t in TABLES}
    cutscenes = {}
    if (data_dir/'cutscenes.json').is_file():
        load_cutscenes(data_dir/'cutscenes.json', cutscenes)
    src = data_dir/'src'
    strict = []
    chapter_dirs=src/'chapters'
    if chapter_dirs.exists():
        for folder in chapter_dirs.iterdir():
            if folder.is_dir() and not (folder/'manifest.json').is_file():
                raise ValueError(f'Missing manifest: {folder.name}')
    for file in sorted(src.rglob('*.json')):
        rel = file.relative_to(src)
        if file.stem == 'cutscenes':
            load_cutscenes(file, cutscenes)
            continue
        if rel.parts[0] == 'chapters':
            if len(rel.parts) != 3:
                raise ValueError(f'Invalid chapter path: {rel}')
            chapter = rel.parts[1]
            if file.stem == 'manifest':
                manifest = json.loads(file.read_text())
                if manifest['id'] != chapter:
                    raise ValueError(f'Chapter id mismatch: {rel}')
                rows['chapters'].append(manifest)
                continue
            if file.stem not in TABLES or file.stem == 'chapters':
                raise ValueError(f'Unknown chapter table: {rel}')
        else:
            chapter = 'plains' if rel.parts[0] == 'plains' else 'town'
        entries = json.loads(file.read_text())
        if not isinstance(entries, list):
            raise ValueError(f'Expected JSON array: {rel}')
        for entry in entries:
            if file.stem == 'maps' and ('sj_v2' in entry or 'sj_v2_file' in entry):
                schema = sj_schema(entry, data_dir)
                for outer, inner in (('w', 'width'), ('h', 'height')):
                    if entry.setdefault(outer, schema[inner]) != schema[inner]:
                        raise ValueError(f'{outer} disagrees with SJ {inner}')
            if file.stem in ('maps','quests','chests','achievements'):
                entry.setdefault('chapter', chapter)
            if rel.parts[0] == 'chapters':
                strict.append((chapter,file.stem,entry))
            rows[file.stem].append(entry)
    tables = {t: {r['id']: r for r in records} for t, records in rows.items()}
    tables['cutscenes'] = cutscenes
    schemas = {m['id']: sj_schema(m, data_dir) for m in rows['maps']
               if 'sj_v2' in m or 'sj_v2_file' in m}
    for t, records in rows.items():
        if len(tables[t]) != len(records):
            raise ValueError(f'Duplicate id in {t}')
        for r in records:
            if not isinstance(r['id'],str) or not r['id'].strip() or not r['source'].strip():
                raise ValueError(f'Empty id/source {t}: {r}')
    for chapter,t,r in strict:
        if chapter not in tables['chapters']:
            raise ValueError(f'Missing manifest for {chapter}')
        if t in ('maps','quests','chests','achievements') and r['chapter'] != chapter:
            raise ValueError(f'Chapter membership mismatch: {r}')
        required = {'maps':('name','w','h','tileset','buildings'), 'portals':('scene','dest','arrival'),
                    'npcs':('name','scene','pos','sprite'), 'quests':('scene','npc','previous','dialogue','items','kills'),
                    'dialogue':('speaker','text'), 'chests':('dialogue','items','known'),
                    'monsters':('name','sprite','hp','attack','defense','level','drops','xp'),
                    'items':('equipment',), 'achievements':('name','kind')} .get(t,())
        if t == 'maps' and r['id'] in schemas:
            required = ('name', 'w', 'h')
        if any(k not in r or r[k] is None or isinstance(r[k],str) and not r[k].strip() for k in required):
            raise ValueError(f'Missing/empty required field {t}: {r}')
        if t == 'chests' and r['id'] not in tables['npcs']:
            raise ValueError(f'Unknown chest NPC: {r}')
        if t == 'quests' and not r['dialogue']:
            raise ValueError(f'Empty quest dialogue: {r}')
        if t=='chests' and r['known'] and not r['dialogue']:
            raise ValueError(f'Empty known chest dialogue: {r}')
        if t=='quests' and r.get('kills',0)>0 and r.get('kill_monster') not in tables['monsters']:
            raise ValueError(f'Unknown kill target: {r}')
        if t in ('quests', 'npcs', 'portals'):
            assert r['id'] == str(int(r['id'])), r
        if t=='quests':
            assert type(r['previous']) is int and type(r['npc']) is int and type(r['kills']) is int and r['kills']>=0,r
        for field in ('items','requires','spend','drops'):
            if field in r:
                assert isinstance(r[field],dict) and all(type(n) is int and n>0 for n in r[field].values()),r
        if t=='maps':
            assert re.fullmatch(r'[a-zA-Z0-9_-]+',r['id']) and len(r['id'])<=40,r
            if r['id'] in schemas:
                continue
            assert all(type(r[k]) is int for k in ('w', 'h', 'tileset')), r
            assert 3<=r['w']<=255 and 3<=r['h']<=255 and 0<=r['tileset']<=65535, r
            for building in r['buildings']:
                x,y,atlas,w,h=building
                assert all(type(v) is int for v in building), r
                assert 0<=x<x+w<=r['w'] and 0<=y<y+h<=r['h'], r
                assert 0<=atlas<=atlas+(h-1)*8+w-1<=65535, r
        if t=='npcs':
            assert r['scene'] in tables['maps'] and r['pos'] is not None, r
            assert 0<int(r['id'])<=999 and len(r['name'].encode())<=100, r
            assert all(str(n) in tables['dialogue'] for n in r.get('dialogue',[])), r
        if t=='portals':
            assert r.get('min_quest',0)>=0 and r.get('min_level',0)>=0, r
            dest=tables['maps'][r['dest']]
            dx,dy=r['arrival']
            assert all(not (x<=dx<x+w and y<=dy<y+h) for x,y,_,w,h in dest.get('buildings', [])),r
        if t=='monsters':
            assert r['hp']>0 and r['attack']>=0 and r['defense']>=0 and r['xp']>=0,r
        if t=='items' and r.get('replaces'):
            assert r['replaces'] in tables['items'],r
        if t=='shops':
            assert r['item'] in tables['items'],r
    for chapter in rows['chapters']:
        if not chapter.get('name','').strip():
            raise ValueError(f'Empty chapter name: {chapter}')
    def point(scene, xy):
        m = tables['maps'][scene]
        assert len(xy)==2 and all(type(v) is int for v in xy), (scene, xy)
        assert 0 <= xy[0] < m['w'] and 0 <= xy[1] < m['h'], (scene, xy)
    from town_map import compiled_sj, portal_cells
    for p in rows['portals']:
        assert 2000 < int(p['id']) < 4000 and int(p['id']) % 10, p
        cells = portal_cells(p, schemas.get(p['scene']))
        if not cells:
            raise ValueError(f"Portal {p['id']} requires at least one cell")
        m=tables['maps'][p['scene']]
        for px, py in cells:
            point(p['scene'], (px, py))
            assert all(not (x<=px<x+cols and y<=py<y+height) for x,y,_,cols,height in m.get('buildings', [])), p
        point(p['dest'], p['arrival'])
    for key, schema in schemas.items():
        compiled_sj(key, schema, tables['portals'], data_dir)
    for m in rows['maps']:
        for x,y,w,h,_ in m.get('terrain',[]):
            point(m['id'], (x,y))
            point(m['id'], (x+w-1,y+h-1))
        if 'hunt_boss' in m:
            assert m['hunt_boss'] in tables['monsters'], m
            assert m.get('encounters') or m['id'] in tables['formulas']['convenience']['encounter_scenes'], m
        if 'encounters' in m:
            assert m['encounters'] and isinstance(m.get('encounter_steps'),int) and m['encounter_steps']>0, m
            assert all(k in tables['monsters'] for k in m['encounters']), m
    for n in rows['npcs']:
        if n['pos'] is not None:
            point(n['scene'], n['pos'])
    for _, table, m in strict:
        if table != 'maps' or m['id'] in schemas:
            continue
        terrain=m.get('terrain',[])
        for patch in terrain:
            _,_,w,h,sheet=patch
            assert all(type(v) is int for v in patch) and w>0 and h>0 and 0<=sheet<=65535, m
        portals=[p for p in rows['portals'] if p['scene']==m['id']]
        sheets={m['tileset'], *(patch[4] for patch in terrain)}
        tiles=sum(w*h for _,_,_,w,h in m['buildings']) + len(portals)
        exits={xy for p in portals for xy in portal_cells(p)}
        tiles += len(exits) - len(portals)
        layout_size=20 + m['w']*m['h']*4 + len(sheets)*4 + tiles*3 + len(exits)*4
        assert len(sheets)<=255 and tiles<=255 and len(exits)<=255 and layout_size<=65535, m
        walls=[(x,y,w,h) for x,y,_,w,h in m['buildings']]
        walls.extend((x,y,w,h) for x,y,w,h,sheet in terrain if sheet==2)
        occupied={(x,y) for left,top,w,h in walls for x in range(left,left+w) for y in range(top,top+h)}
        assert exits.isdisjoint(occupied), m
        for p in rows['portals']:
            if p['dest']==m['id']:
                assert tuple(p['arrival']) not in occupied, p
        occupied.update(exits)
        occupied.update(tuple(n['pos']) for n in rows['npcs'] if n['scene']==m['id'] and n['pos'] is not None)
        # Native fast travel needs a walkable interior tile for its default landing.
        assert any((x,y) not in occupied for x in range(1,m['w']-1) for y in range(1,m['h']-1)), m
    for q in rows['quests']:
        assert q['previous'] + 1 == int(q['id'])
        assert q['previous'] == -1 or str(q['previous']) in tables['quests'], q
        assert q['scene'] in tables['maps']
        if q['npc']:
            assert tables['npcs'][str(q['npc'])]['scene'] == q['scene']
    for q in rows['quests'] + rows['chests']:
        assert all(str(n) in tables['dialogue'] for n in q['dialogue'])
        assert q['items'].keys() <= tables['items'].keys()
        assert all(str(n) in tables['dialogue'] for n in q.get('after', []))
        for field in ('requires','spend'):
            assert q.get(field,{}).keys() <= tables['items'].keys()
        for field in ('duel','fight'):
            assert field not in q or q[field] in tables['monsters']
    for m in rows['monsters']:
        if 'partner' in m:
            partner = m['partner']
            if not isinstance(partner, dict) or type(partner.get('sprite')) is not int:
                raise ValueError(f"Monster {m['id']}: partner.sprite must be an integer")
            assert partner['name'].strip() and partner['hp']>0 and partner['attack']>=0 and partner['defense']>=0,m
        assert m['drops'].keys() <= tables['items'].keys(), m
        assert m.get('chance_drops',{}).keys() <= tables['items'].keys(), m
        assert not m.get('catchable') or m['catchable'] in tables['pets'], m
    for m in rows['maps']:
        assert m['chapter'] in tables['chapters'], m
    for o in tables['systems'].get('arena_local',{}).get('opponents',[]):
        assert o['monster'] in tables['monsters'] and o['min_level']<=o['max_level'],o
    for reward in tables['systems'].get('arena_local',{}).get('reward_tiers',[]):
        assert reward['items'].keys()<=tables['items'].keys(),reward
    for a in rows['achievements']:
        assert a['kind'] in ('quests','chests','maps'), a
        assert a['chapter'] in tables['chapters'], a
    for merc in rows['mercenaries']:
        assert re.fullmatch(r'[\w-]+', merc['id']) and merc['name'].strip(), merc
        assert type(merc['sprite']) is int and 0 < merc['sprite'] <= 6553, merc
        assert type(merc['silver']) is int and merc['silver'] >= 0, merc
        assert type(merc['starting_level']) is int and merc['starting_level'] > 0, merc
        assert type(merc['xp_per_level']) is int and merc['xp_per_level'] > 0, merc
        assert type(merc['xp_percent']) is int and merc['xp_percent'] > 0, merc
        assert type(merc['turn_mana']) is int and merc['turn_mana'] > 0, merc
        for attr in ('hp', 'attack', 'defense', 'speed', 'mana'):
            assert type(merc['base'][attr]) is int and merc['base'][attr] >= 0, merc
            assert type(merc['growth'][attr]) is int and merc['growth'][attr] >= 0, merc
        assert merc['base']['hp'] > 0 and merc['base']['mana'] >= merc['turn_mana'], merc
    for gear_set in rows['equipment_sets']:
        assert gear_set['name'].strip(), gear_set
        assert len(gear_set['parts']) == len(set(gear_set['parts'])) == 4, gear_set
        assert set(gear_set['bonuses']) <= {'hp', 'attack', 'defense', 'speed', 'mana'}, gear_set
        assert gear_set['bonuses'] and all(type(v) is int and v > 0 for v in gear_set['bonuses'].values()), gear_set
    for item in rows['items']:
        if 'quality_rank' in item:
            assert item['equipment'] and type(item['quality_rank']) is int and item['quality_rank'] > 0, item
        if 'set_id' in item:
            gear_set = tables['equipment_sets'][item['set_id']]
            assert 'quality_rank' in item and item.get('part') in gear_set['parts'], item
    for recipe in rows['recipes']:
        assert re.fullmatch(r'[\w-]+', recipe['id']), recipe
        assert tables['items'][recipe['output']]['equipment'], recipe
        assert recipe['materials'] and all(not tables['items'][item]['equipment'] for item in recipe['materials']), recipe
        assert all(type(qty) is int and qty > 0 for qty in recipe['materials'].values()), recipe
        assert recipe['output'] not in recipe['materials'], recipe
    validate_pet_training(tables)
    validate_cutscenes(tables)
    handle, tmp = tempfile.mkstemp(dir=data_dir, suffix='.building')
    os.close(handle)
    try:
        db = sqlite3.connect(tmp)
        try:
            db.executescript((data_dir/'schema.sql').read_text())
            with db:
                for t in TABLES:
                    db.executemany(f'INSERT INTO {t}(id,source,entry) VALUES(?,?,?)',
                                   [(r['id'], r['source'], json.dumps(r,ensure_ascii=False)) for r in rows[t]])
                if cutscenes:
                    db.execute('CREATE TABLE IF NOT EXISTS cutscenes (id TEXT PRIMARY KEY, entry TEXT NOT NULL)')
                    db.executemany('INSERT INTO cutscenes(id,entry) VALUES(?,?)',
                                   [(key, json.dumps(script, ensure_ascii=False)) for key, script in cutscenes.items()])
        finally:
            db.close()
        os.replace(tmp, data_dir/'content.db')
    finally:
        Path(tmp).unlink(missing_ok=True)
    return sum(map(len,rows.values())) + len(cutscenes)


@lru_cache(maxsize=1)
def catalogue():
    path = DATA/'content.db'
    read_only = DATA == DEFAULT_DATA and os.environ.get('KD_CONTENT_READONLY') == '1'
    if not read_only and (not path.exists() or any(
            p.stat().st_mtime_ns > path.stat().st_mtime_ns for p in [DATA/'schema.sql', *(DATA/'src').rglob('*.json')])):
        compile_content()
    with sqlite3.connect(f'{path.as_uri()}?mode=ro', uri=True) as db:
        has_scripts = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cutscenes'").fetchone()
        tables = {t: {k: json.loads(v) for k,v in db.execute(f'SELECT id,entry FROM {t}')}
                  for t in TABLES + (['cutscenes'] if has_scripts else [])}
    if not has_scripts:
        tables['cutscenes'] = {}
        if (DATA/'cutscenes.json').is_file():
            load_cutscenes(DATA/'cutscenes.json', tables['cutscenes'])
    validate_cutscenes(tables)
    tables.update(load_ui_tables(DATA))
    return tables
