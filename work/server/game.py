"""Dispatch each LF-delimited command inside one game frame."""
import re
import os
import secrets
import random
from time import monotonic

from map_fixture import fixture, lines, map_events, number, quest_indicator, record
from battle_wire import hit_bar, person
from hot_assets import download

LIST = '<menu(g:a)(b)(sr:1)(line:3)>选择服务器:|[1p210#6]本地测试服'
ACK = lines('<cnt>')
HANDLERS = []


def handles(pattern):
    def register(fn):
        HANDLERS.append((re.compile(pattern), fn))
        return fn
    return register


def menu(key):
    title = fixture('menus')['keys'][key] + '【占位】'
    items = f'<menu(s)>{title}|[~detail {key}]查看详情'
    if key == 'r':
        items += '|[~re_cache]刷新菜单'
    return items


def caches(keys='13790'):
    return lines(*(f'<cache>{key}:{menu(key)}' for key in keys))


class Game:
    def __init__(self, store, captures, route, *, transport='tcp'):
        self.store, self.captures, self.route = store, captures, route
        self.transport = transport
        self.user = self.slot = self.hp = None
        self.guest = False
        self.automatic = False
        from town import Town
        self.town = Town(self)
        self.slots = []
        self.epoch = None

    def dispatch(self, commands, sample):
        if not commands:
            return b''
        output = bytearray()
        if any(c and c!='?' and not c.startswith('#maps') for c in commands.split('\n')):
            self.town.last_request=monotonic()
        with self.store.transaction() as db:
            for cmd in commands.split('\n'):
                if not cmd:
                    continue
                packet = self.town.dispatch(db,cmd,sample)
                town_packet = packet is not None
                if not town_packet:
                    for pattern, handler in HANDLERS:
                        match = pattern.fullmatch(cmd)
                        if match:
                            packet = handler(self, db, match, sample)
                            break
                    else:
                        self.captures.unhandled(cmd, sample)
                        packet = ACK
                # Town entry can fall through the generic login/select handlers.
                if (town_packet or b'<a>n ' in packet) and self.role(db) and not cmd.startswith(
                        ('cache ', 'town chat ', 'town log ', '#map ', '#ch ')):
                    patterns = [rb'<(?:pmg|msg)(?:\([^>\n]*\))?>([^\n]+)']
                    if cmd.startswith(('town upgrade','town rune','town dragon','town qi','town pet','town warehouse')):
                        patterns.append(rb'<menu(?:\([^>\n]*\))?>([^|\n]+)\|\[')
                    for pattern in patterns:
                        for match in re.finditer(pattern, packet):
                            try:
                                self.town.log_event(db, match[1].decode('utf-8'))
                            except UnicodeDecodeError:
                                pass
                output.extend(packet)
            output.extend(self.town.refresh_configured_menus(db))
        return bytes(output)

    def role(self, db):
        role=db.execute('SELECT * FROM roles WHERE user=? AND slot=?',(self.user,self.slot)).fetchone()
        if role and self.epoch and self.epoch!=role['epoch']:
            return None
        return role

    @handles(r'#ch 60 (.*)')
    def download_character(self, db, match, sample):
        return download(match[1], self.captures, sample, transport=self.transport)

    def enter(self, db):
        self.town.combat=None
        self.town.mercenary_confirmation=None
        self.town.hunt_scene = self.town.hunt_due = None
        self.town.broadcast_due=None
        role = self.role(db)
        if not role:
            return self.charset(db)
        self.town.clear_pet_pending(db)
        db.execute('DELETE FROM forge_pending WHERE user=? AND slot=?', self.town.key)
        header = lines('<channel>综合,all|本地,local', '<log_suc>')
        if role['scene'] in self.town.data['maps']:
            return header + self.town.enter(db)
        packet = header + caches() + map_events(role)
        if os.environ.get('KD_FIXTURES') != '1':
            packet += lines('<cache>0:<menu(s)>系统|[~town start]进入闪光镇篇')
        return packet

    def charset(self, db):
        slots = db.execute('SELECT * FROM roles WHERE user=? ORDER BY slot', (self.user,))
        slots = list(slots)
        self.slots = [r['slot'] for r in slots]
        words = [f"[{r['slot']}]{r['sprite']}:{r['name']}" for r in slots]
        return lines(('<r>charset ' + '|'.join(words)).rstrip())

    @handles(r'new [012]')
    def new(self, db, m, sample):
        self.user = self.slot = self.epoch = None
        self.guest = True
        return b''

    @handles(r'([^\x1f]+)\x1f([^\x1e]+)\x1eds')
    def login(self, db, m, sample):
        self.user = self.slot = self.epoch = None
        self.guest = False
        if db.execute('SELECT 1 FROM accounts WHERE user=? AND password=?', m.groups()).fetchone():
            self.user = m[1]
        return b''

    @handles(r'[^\x1d]+\x1d[^\x1d]*\x1d.*|#maps(?: .*)?')
    def metadata(self, db, m, sample):
        return b''

    @handles(r'#chs')
    def ready(self, db, m, sample):
        if self.route == 'ps0f':
            return lines('<cache>borough:' + LIST, '<cache>')
        if not self.user and not self.guest:
            return lines('<pmg>本地账号未匹配')
        return self.charset(db)

    @handles(r'<create>(53|54):(.+)')
    def create(self, db, m, sample):
        sprite, name = m.groups()
        if (not self.guest and not self.user or len(name.encode()) > 48 or
            any(not c.isprintable() or c in '<>|[]{}:' for c in name)):
            return lines('<r>create')
        credentials = b''
        if not self.user:
            self.user, password = secrets.token_hex(6), secrets.token_hex(8)
            db.execute('INSERT INTO accounts VALUES (?,?)', (self.user, password))
            credentials = lines(f'<newacc>{self.user}:{password}')
        existing = db.execute('SELECT slot FROM roles WHERE user=? AND name=?', (self.user, name)).fetchone()
        if existing:
            self.slot = existing[0]
        else:
            used = {r[0] for r in db.execute('SELECT slot FROM roles WHERE user=?',(self.user,))}
            slot = next((i for i in range(1,4) if i not in used),4)
            if slot > 3:
                return self.charset(db)
            db.execute('INSERT INTO roles(user,slot,name,sprite) VALUES(?,?,?,?)', (self.user, slot, name, sprite))
            self.slot = slot
            if os.environ.get('KD_FIXTURES') != '1':
                db.execute("UPDATE roles SET scene='hut',x=7,y=8 WHERE user=? AND slot=?",(self.user,slot))
        db.execute("UPDATE roles SET epoch=lower(hex(randomblob(16))) WHERE user=? AND slot=? AND epoch IS NULL",(self.user,self.slot))
        self.epoch=db.execute('SELECT epoch FROM roles WHERE user=? AND slot=?',(self.user,self.slot)).fetchone()[0]
        return credentials + self.enter(db)

    @handles(r'sel +([123])')
    def select(self, db, m, sample):
        slots = [r[0] for r in db.execute('SELECT slot FROM roles WHERE user=? ORDER BY slot',(self.user,))]
        self.slot = slots[int(m[1])-1] if int(m[1])<=len(slots) else None
        selected=db.execute('SELECT epoch FROM roles WHERE user=? AND slot=?',(self.user,self.slot)).fetchone()
        self.epoch=selected[0] if selected else None
        return self.enter(db)

    @handles(r'town start')
    def start_town(self,db,m,sample):
        role=self.role(db)
        if not role or role['scene'] not in fixture('maps'):
            return ACK
        db.execute('INSERT OR IGNORE INTO legacy_progress VALUES(?,?,?,?,?,?)',
                   (self.user,self.slot,role['scene'],role['x'],role['y'],role['quest']))
        db.execute("UPDATE roles SET scene='hut',x=7,y=8,quest=0 WHERE user=? AND slot=?",(self.user,self.slot))
        return self.enter(db)

    @handles(r'del ([123])')
    def delete(self,db,m,sample):
        slots=[r[0] for r in db.execute('SELECT slot FROM roles WHERE user=? ORDER BY slot',(self.user,))]
        ordinal=int(m[1])-1
        if ordinal<len(slots):
            db.execute('DELETE FROM roles WHERE user=? AND slot=?',(self.user,slots[ordinal]))
            if self.slot==slots[ordinal]:
                self.slot=None
                self.town.combat=None
        return self.charset(db)

    @handles(r'#map .*')
    def reload_map(self, db, m, sample):
        role = self.role(db)
        return map_events(role) if role else ACK

    @handles(r'#(1[0-6]|[1-9])')
    def move(self, db, m, sample):
        n = int(m[1])
        role = self.role(db)
        if not role or n in (7, 10, 13, 16):
            return b''
        dx = int(n in (4, 6, 9)) - int(n in (3, 5, 8))
        dy = int(n in (2, 12, 15)) - int(n in (1, 11, 14))
        x, y = role['x'] + dx, role['y'] + dy
        spec = fixture('maps')[role['scene']]
        w, h = spec['size']
        if 0 <= x < w and 0 <= y < h and [x,y] not in spec['blocks']:
            db.execute('UPDATE roles SET x=?,y=? WHERE user=? AND slot=?', (x,y,self.user,self.slot))
        return b''

    @handles(r't l (\d+)')
    def transfer(self, db, m, sample):
        role = self.role(db)
        if not role:
            return ACK
        spec = fixture('maps')[role['scene']]
        if spec['portal'] != [role['x'], role['y'], int(m[1])]:
            return ACK
        db.execute('UPDATE roles SET scene=?,x=?,y=? WHERE user=? AND slot=?',
                   (spec['destination'], *spec['arrival'], self.user, self.slot))
        return ACK + map_events(self.role(db))

    @handles(r'update menu|re_cache')
    def refresh(self, db, m, sample):
        return caches(fixture('menus')['keys'] if m[0] == 're_cache' else '13790') + ACK

    @handles(r'cache ([13790r])')
    def open_menu(self, db, m, sample):
        return caches(m[1]) + lines(menu(m[1]))

    @handles(r'detail ([13790r])')
    def detail(self, db, m, sample):
        key = m[1]
        action = fixture('menus')['actions'][key]
        label = {'story':'观看演出','battle':'开始战斗','input':'填写记录','count':'开始倒计时'}[action]
        return lines(f"<menu(s)>【占位】{fixture('menus')['keys'][key]}详情|[~{action}]{label}")

    @handles(r'input|submit .+|count|5|\?')
    def ui(self, db, m, sample):
        return {'input':lines('<input(x:submit )(t:【占位】记录)>请输入文字'),
                'count':lines('<title>【占位】巡查', '<countdown>15', '<cnt>'),
                '5':lines(menu('r'))}.get(m[0], ACK)

    @handles(r'o 1 1001|quest (accept|finish)')
    def quest(self, db, m, sample):
        role = self.role(db)
        if not role or role['scene'] != 'field':
            return ACK
        stage = role['quest']
        if m[0].startswith('o '):
            if stage == 2:
                return lines('<pmg>【占位】巡查已完成')
            cmd, label = [('accept','接受巡查'), ('finish','交付巡查')][stage]
            return lines('<msg>【占位】向导：请检查脚边的石砖。', f'<menu(s)>【占位】巡查|[~quest {cmd}]{label}')
        if (stage, m[1]) not in ((0,'accept'), (1,'finish')):
            return ACK
        stage += 1
        xp = fixture('quest')['reward'] if stage == 2 else 0
        db.execute('UPDATE roles SET quest=?, xp=? WHERE user=? AND slot=?', (stage,xp,self.user,self.slot))
        return (quest_indicator(fixture('quest')['id'], stage < 2) +
                lines(f"<mission(t:{stage})(name:{fixture('quest')['name']})>", f"<r>exp {xp},{fixture('quest')['maximum']}", '<cnt>'))

    @handles(r'story|storyend patrol')
    def story(self, db, m, sample):
        if m[0] == 'story':
            return lines(*fixture('story')['events'])
        return b''.join(record(op, b''.join(map(number, args))) for op, *args in fixture('story')['tiles']) + ACK

    @handles(r'battle')
    def battle(self, db, m, sample):
        role = self.role(db)
        if not role:
            return ACK
        self.hp = fixture('battle')['hp']
        self.automatic = False
        return lines('<r>combat 1',
                     person(0, role['name'], role['sprite'], 1, 40, 40, 0, 0, 5, 12),
                     person(0, fixture('battle')['pet'], fixture('battle')['pet_sprite'], 2, 25, 25, 0, 0, 4, 15),
                     person(1, fixture('battle')['foe'], fixture('battle')['foe_sprite'], 3, self.hp, fixture('battle')['hp'], 0, 0, 15, 8),
                     '<r>ownpet2', '<r>skill <menu(s)>【占位】技能|[~cast]星火', '<r>fight')

    @handles(r'attack 3|peta 3|cast|skill 3|f9|eft .*|escape')
    def fight(self, db, m, sample):
        if self.hp is None:
            return ACK
        if m[0] == 'escape':
            if random.random()<self.town.data['formulas']['town']['escape']:
                self.hp = None
                return lines('<r>auto 0','<r>endfight','<r>walk 1') + map_events(self.role(db))
            return lines('<r>fight')
        if m[0] == 'cast':
            return lines('<r>cnt', '<r>select1 skill')
        if m[0].startswith('eft'):
            if self.hp == 0:
                self.hp = None
                return lines('<r>auto 0','<r>endfight','<r>walk 1') + map_events(self.role(db)) + lines('<a>n battleclose','<a>s 1 <msg>战斗结束','<a>w 1')
            if not self.automatic:
                return lines('<r>fight')
        if m[0] == 'f9':
            self.automatic = not self.automatic
            if not self.automatic:
                return lines('<r>auto 0', '<r>fight')
        action = 'auto' if self.automatic else {'skill 3':'skill','peta 3':'pet'}.get(m[0], 'attack')
        damage = min(self.hp, fixture('battle')['damage'][action])
        self.hp -= damage
        output = lines('<r>auto 1') if m[0] == 'f9' else b''
        return output + lines(hit_bar(0, 3, damage, self.hp, fixture('battle')['hp']), '<r>act9 10')

    @handles(r'cache (f[1370])')
    def battle_menu(self,db,m,sample):
        return lines('<cache>'+m[1]+':'+menu('3' if m[1]=='f3' else '7'),menu('3' if m[1]=='f3' else '7'))

    @handles(r'pete|storyend battleclose')
    def battle_misc(self,db,m,sample):
        return lines('<r>ownpet0','<r>fight') if m[0]=='pete' else ACK

    @handles(r'crash(?: .*)?')
    def crash(self, db, m, sample):
        self.captures.crash(m[0], sample)
        return ACK
