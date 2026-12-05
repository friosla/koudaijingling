"""Offline town progression through original protocol menus, actors and story callbacks."""
import json
import random
import re
import secrets
from collections import deque
import content
from content import catalogue
from cutscene import RELOAD, compile_cutscene
from hot_assets import placeholder_suffix
from map_fixture import MAIN_TABS, actor, lines, main_menu, menu, number, record, region_map
from menu_engine import locked_message, render_tab
from rich_text import dialogue_prompt, load_emoji_map
from battle_wire import bar_percent, hit_bar, person
from rules import stats, battle_round
from pets import Pets
from pet_follow import PetFollow
from growth import Growth
from midgame import Midgame
from welfare import Welfare, today
from convenience import Convenience
from runes import Runes
from town_map import blocks, landing, map_npcs, map_packet, move_target, portal_cells, visible_npcs
from platform_local import PlatformLocal
from time import monotonic

ACK=lines('<cnt>')
MERCENARY_ACTOR = 5
CHEST_PROGRESS = re.compile(r'本地区总共有\s*\d+\s*个宝箱[，,]\s*你已经找到了其中的\s*\d+\s*个')
STORY_END = lines('<smg>剧情结束，恢复自由操作')


class Town(Welfare, Convenience, Runes, Pets, Growth, PlatformLocal, Midgame, PetFollow):
    def __init__(self,game):
        super().__init__()
        self.game=game
        self.data=catalogue()
        self.rng=random.Random()
        self.native_session = secrets.token_hex(16)
        self.combat=None
        self.mercenary_confirmation = None
        self.hunt_scene = self.hunt_due = None
        self.broadcast_due=None
        self.broadcast_index=0
        self.last_request=monotonic()
        self.cutscene_moves = deque()
        self.cached_menu_tabs = {}

    @property
    def key(self):
        return self.game.user,self.game.slot

    def state(self,db):
        db.execute('INSERT OR IGNORE INTO town_state(user,slot) VALUES(?,?)',self.key)
        return db.execute('SELECT * FROM town_state WHERE user=? AND slot=?',self.key).fetchone()

    def inventory(self,db):
        return db.execute('SELECT * FROM inventory WHERE user=? AND slot=? AND qty>0 ORDER BY item',self.key).fetchall()

    def grant(self, db, items, *, bound=False, log=True):
        if items.get('跳跳猪'):
            db.execute('INSERT OR IGNORE INTO pet_state(user,slot) VALUES(?,?)', self.key)
        for item, qty in items.items():
            db.execute("""INSERT INTO inventory(user,slot,item,qty,bound_qty) VALUES(?,?,?,?,?)
                          ON CONFLICT(user,slot,item) DO UPDATE SET
                          qty=qty+excluded.qty,bound_qty=bound_qty+excluded.bound_qty""",
                       (*self.key, item, qty, qty if bound else 0))
            if log:
                self.log_event(db,f'获得 {item} ×{qty}')

    def consume(self, db, item, qty=1):
        return db.execute("""UPDATE inventory SET qty=qty-?,bound_qty=max(0,bound_qty-?)
                             WHERE user=? AND slot=? AND item=? AND qty>=?""",
                          (qty, qty, *self.key, item, qty)).rowcount == 1

    def is_weapon(self,item):
        return item=='三品.闪光剑' or self.data['items'].get(item,{}).get('weapon',False)

    def equip(self, db, item):
        equipped = db.execute('UPDATE inventory SET equipped=1 WHERE user=? AND slot=? AND item=? AND damaged=0 AND qty>0',
                              (*self.key, item)).rowcount
        part = self.data['items'][item].get('part')
        if equipped and part:
            db.executemany('UPDATE inventory SET equipped=0 WHERE user=? AND slot=? AND item=?', [
                (*self.key, row['item']) for row in self.inventory(db)
                if row['equipped'] and row['item'] != item and (
                    self.data['items'].get(row['item'], {}).get('part') == part or
                    self.is_weapon(item) and self.is_weapon(row['item']))
            ])

    def award(self,db,spec, *, pet=None):
        self.grant(db,spec['items'])
        for item in spec['items']:
            info=self.data['items'][item]
            if info.get('replaces'):
                db.execute('UPDATE inventory SET equipped=0 WHERE user=? AND slot=? AND item=?',(*self.key,info['replaces']))
            if info['equipment']:
                self.equip(db, item)
        db.execute('UPDATE roles SET xp=xp+? WHERE user=? AND slot=?',(spec.get('xp',0),*self.key))
        db.execute('UPDATE town_state SET silver=silver+? WHERE user=? AND slot=?',(spec.get('silver',0),*self.key))
        if spec.get('pet_xp'):
            companion = self.active_pet(db) if pet is None else self.owned_pet(db, pet) if pet >= 0 else None
            if companion:
                self.pet_update(db, companion, xp=companion['xp'] + spec['pet_xp'])

    def lesson(self,db):
        found=db.execute('SELECT stage FROM forge_lesson WHERE user=? AND slot=?',self.key).fetchone()
        return found[0] if found else -1

    def attributes(self,db):
        role=self.game.role(db)
        items=self.inventory(db)
        usable = [r for r in items if r['equipped'] and not r['damaged']]
        weapon = next((r for r in usable if self.is_weapon(r['item'])), None)
        result = stats(role['xp'], [r['item'] for r in usable], weapon['upgrade'] if weapon else 0,
                       sum(r['rune'] for r in usable), self.state(db)['mounted'])
        if weapon:
            for name, amount in self.rune_attributes(db, weapon).items():
                result[name] = result.get(name, 0) + amount
        self.apply_growth(db, result)
        self.apply_midgame_growth(db, result, usable)
        return result

    def scene(self,db, *, reset_palette=False):
        pet=self.active_pet(db)
        role=self.game.role(db)
        db.execute('INSERT OR IGNORE INTO visited VALUES(?,?,?)',(*self.key,role['scene']))
        if role['quest']>=13 and self.lesson(db)<0 and role['xp']>=self.data['levels']['9']['threshold']:
            db.execute('INSERT INTO forge_lesson VALUES(?,?,0)',self.key)
            self.grant(db,{'锻皇的笔记':1})
        maximum=min((r['threshold'] for r in self.data['levels'].values() if r['threshold']>role['xp']),
                    default=max(r['threshold'] for r in self.data['levels'].values()))
        state=dict(self.state(db),forge=self.lesson(db))
        schema = content.sj_schema(self.data['maps'][role['scene']], content.DATA)
        reset = lines('<r>ctc 0') if schema is None and (reset_palette or getattr(self, '_scene_ctc', 0)) else b''
        packet = (reset + map_packet(role,state,pet) +
                  lines(f"<r>exp {min(role['xp'],maximum)},{maximum}"))
        if len(packet) > 65534:
            raise ValueError('complete scene response exceeds HTTP payload limit')
        self._scene_ctc = schema.get('ctc', 0) if schema else 0
        self.reset_pet_follow((role['x'], role['y']) if pet else None)
        return packet

    def current(self,db):
        return self.data['quests'].get(str(self.game.role(db)['quest']))

    def chapter_progress(self, db, chapter):
        role = self.game.role(db)
        quests = [q for q in self.data['quests'].values() if q['chapter']==chapter]
        opened = set(self.state(db)['chests'].split(','))
        chests = [k for k,c in self.data['chests'].items() if c['chapter']==chapter]
        visited = {r[0] for r in db.execute('SELECT scene FROM visited WHERE user=? AND slot=?',self.key)}
        maps = [m['id'] for m in self.data['maps'].values() if m['chapter']==chapter]
        return {'quests':(sum(int(q['id'])<role['quest'] for q in quests),len(quests)),
                'chests':(sum(k in opened for k in chests),len(chests)),
                'maps':(sum(k in visited for k in maps),len(maps))}

    def item_label(self, row, db=None):
        label = row['item'] + ' ×' + str(row['qty'])
        if row['bound_qty'] and not row['item'].endswith('(绑定)'):
            label += f" (绑定×{row['bound_qty']})"
        if row['item'] == '新手工资卡' and db is not None:
            left = self.welfare(db)['salary_left']
            label += f" (剩余 {self.daily_rules['salary']['uses'] if left is None else left} 次)"
        if row['upgrade']:
            label += f" +{row['upgrade']}"
        return label + (' ★' if row['equipped'] else '') + (' 已损坏' if row['damaged'] else '')

    def page(self,db,key,*, native_tabs=True):
        tabs = self.data.get('menus', {}).get('tabs', {})
        if native_tabs and key in tabs:
            role = self.game.role(db)
            flags = dict(role) | dict(self.state(db))
            return render_tab(key, tabs[key], stats(role['xp'])['level'], role['quest'], flags)

        def render(title, choices):
            if native_tabs and key in MAIN_TABS:
                return main_menu(key, title, choices)
            return menu(title, choices)

        if key=='1':
            q=self.current(db)
            chapter=self.data['chapters'][q['chapter']] if q else {}
            title='主线已完成' if not q else chapter.get('quest_title',chapter['name'])
            if q and 'part' in q:
                title+=f" {q['part']}/{chapter.get('quest_units',1)}"
            first=('town tools','道具')
            return render(title,[first,('town character','人物属性'),('town pets','宠物指令'),
                               ('town guide','当前任务'),('town equipment','装备'),
                               ('town mercenary','佣兵指令'),('town region','区域地图'),
                               ('town dragon','龙魂系统'),('town arena','离线竞技场'),
                               ('town qi','仙气修炼')])
        if key=='3':
            return render('辅助',[('town convenience','随手小卖部'),('town production','生产装备'),
                                ('town heal','快速补血'),
                                ('town achievements','查看成就') if not self.current(db) or self.current(db)['chapter'] not in ('town','plains') else ('town rune','符文'),
                                ('town auto','原地挂机'),
                                ('town bag','背包'),('town powder','灵魂粉末'),('town upgrade','装备强化')])
        if key in ('bag','f3'):
            choices=[('town item '+r['item'],self.item_label(r, db)) for r in self.inventory(db)]
            if choices:
                return menu('行囊', choices)
            if key == 'f3':
                return menu('行囊为空', [('town bag', '查看行囊')])
            return '<pmg>行囊为空'
        if key=='7':
            return self.chat_menu(db, render=render)
        if key=='f7':
            return menu('宠物',[('town pets','查看宠物'),('capture 3','使用精灵球捕捉')])
        if key=='9':
            return render('活动',[('town tasks','查看任务'),('town region','区域地图'),('town mall','商城'),('town daily','每日活动')])
        if key=='0':
            return render('系统',[('town wallet','元宝与VIP'),('town recharge','充值'),('town mall','商城'),('town salary','工资卡'),('town warehouse','仓库'),('town broadcast','系统广播')])
        if key in ('f1','f0'):
            a=self.attributes(db)
            return menu(f"等级 {a['level']} 生命 {int(a['hp'])} 攻击 {int(a['attack'])}",
                        [('escape','逃跑'),('pete','宠物逃跑')])
        return render('选项',[('town guide','任务指引'),('town wallet','元宝与VIP'),('town recharge','充值'),('town mall','商城'),('town shop','杂货'),('town upgrade','强化闪光剑'),('town rune','镶嵌攻击符文')])

    def caches(self,db):
        pages = {key: self.page(db, key) for key in MAIN_TABS}
        self.cached_menu_tabs = {key: pages[key] for key in self.data.get('menus', {}).get('tabs', {})}
        return lines(*(f'<cache>{key}:{page}' for key, page in pages.items()))

    def refresh_configured_menus(self, db):
        if not self.cached_menu_tabs or not self.game.role(db):
            return b''
        refreshed = []
        for key, previous in self.cached_menu_tabs.items():
            page = self.page(db, key)
            if page != previous:
                self.cached_menu_tabs[key] = page
                refreshed.append(f'<cache>{key}:{page}')
        return lines(*refreshed)

    def enter(self,db):
        self.state(db)
        self.schedule_broadcast(db)
        self.record_login(db, today().isoformat())
        pending=self.state(db)['pending']
        if pending.startswith('pmg:'):
            _, token, page = pending.split(':', 2)
            return self.caches(db)+self.scene(db)+self.dialogue_page(db, token, int(page))
        if pending.startswith('dsl:'):
            _, token, key = pending.split(':', 2)
            script = self.data.get('cutscenes', {}).get(key)
            if script:
                if script['scene'] != self.game.role(db)['scene']:
                    self.set_story_scene(db, script['scene'])
                return self.caches(db) + self.scene(db) + self.begin_cutscene(db, token, key, script)
            db.execute("UPDATE town_state SET pending='' WHERE user=? AND slot=?", self.key)
            pending = token
        if pending:
            dialogue=self.pending_dialogue(pending)
            if dialogue is not None:
                return self.caches(db)+self.scene(db)+self.begin(db,pending,dialogue)
        return self.caches(db)+self.scene(db)+self.trigger(db)

    def trigger(self,db):
        q=self.current(db)
        if q and not q['npc'] and q['scene']==self.game.role(db)['scene']:
            remaining=self.quest_kill_prompt(db,q)
            if remaining:
                return remaining
            if not self.has_items(db,q.get('requires',{})|q.get('spend',{})):
                return lines('<pmg>任务条件尚未满足')
            return self.start_quest(db,q)
        return b''

    def quest_kill_prompt(self,db,q):
        if not q['kills']:
            return b''
        monster=q.get('kill_monster')
        if monster:
            row=db.execute('SELECT qty FROM monster_kills WHERE user=? AND slot=? AND monster=?',(*self.key,monster)).fetchone()
            kills=row[0] if row else 0
            label=self.data['monsters'][monster]['name']
        else:
            kills=self.state(db)['kills']
            label='螳螂'
        return lines(f'<pmg>{label} {kills}/{q["kills"]}') if kills<q['kills'] else b''

    def start_quest(self,db,q):
        if 'fight' in q:
            return self.start_battle(db,q['fight'],q['id'])
        return self.begin(db,('p' if 'duel' in q else 'q')+q['id'],q['dialogue'])

    def pending_dialogue(self,token):
        if token.startswith('ch'):
            spec=self.data['chests'].get(token[2:])
        elif token in ('forge0','forge1','forge2'):
            lo,hi={'forge0':(49,57),'forge1':(58,65),'forge2':(66,68)}[token]
            return range(1000+lo,1001+hi)
        else:
            spec=self.data['quests'].get(token.lstrip('qwp'))
        if spec:
            return spec.get('after',spec['dialogue']) if token.startswith('w') else spec['dialogue']

    def prompt(self, role, speaker, text, *, confirm=None, actors=None):
        if speaker in ('李白100', role['name']):
            sprite = role['sprite']
        else:
            sprite = (actors or {}).get(speaker)
            if sprite is None:
                sprite = next((n['sprite'] for n in map_npcs(role)
                               if speaker in (n['name'], n['name'].rsplit('.', 1)[-1])), None)
        return dialogue_prompt(speaker, text, name=role['name'], sprite=sprite, confirm=confirm,
                               emoji=load_emoji_map(content.DATA/'emoji_map.json'))

    def dialogue_page(self, db, token, page):
        entries = [self.data['dialogue'][str(i)] for i in self.pending_dialogue(token)]
        if token.startswith('ch'):
            entries = [d for d in entries if not CHEST_PROGRESS.fullmatch(d['text'])]
        if page == len(entries):
            return self.settle_progression(db, token)
        entry = entries[page]
        db.execute('UPDATE town_state SET pending=? WHERE user=? AND slot=?',
                   (f'pmg:{token}:{page}', *self.key))
        return lines(self.prompt(self.game.role(db), entry['speaker'], entry['text'],
                                 confirm=f'town dialogue {token} {page}'))

    def begin(self,db,token,dialogue):
        if self.combat:
            return ACK
        spec=self.data['quests'].get(token[1:],{}) if token.startswith('q') else {}
        scripts = self.data.get('cutscenes', {})
        key = token if token in scripts else spec.get('cutscene')
        script = scripts.get(key)
        if script and script['scene'] == self.game.role(db)['scene']:
            return self.begin_cutscene(db, token, key, script)
        if not key:
            return self.dialogue_page(db, token, 0)
        db.execute('UPDATE town_state SET pending=? WHERE user=? AND slot=?',(token,*self.key))
        events=['<a>n '+token]
        intro=b''
        film=spec.get('cutscene')
        if film=='invasion':
            intro=actor('海牛'+placeholder_suffix(119),119,3101,6,5)+actor('海牛'+placeholder_suffix(119),119,3102,7,5)+actor('海神.苏菲',2016,3103,5,7)
        elif film=='memory':
            intro=actor('苏菲',2016,3101,6,4)+actor('菲尔德',2017,3102,4,4)+actor('混沌精灵.兜兜'+placeholder_suffix('114a'),'114a',3103,6,6)
        for i in dialogue:
            d=self.data['dialogue'][str(i)]
            events.append('<a>s 36000 '+self.prompt(self.game.role(db), d['speaker'], d['text']))
            if film=='invasion' and i==1276:
                events.extend(['<a>k 6','<a>m 3101 4444','<a>m 3102 4444'])
            if film=='memory' and i==1390:
                events.append('<a>m 3102 3333')
            events.extend(spec.get('events',{}).get(str(i),[]))
        return intro+lines(*events,'<a>w 1')

    @staticmethod
    def hide_cutscene_npcs(role, script, after=None):
        steps = iter(script['steps'])
        if after:
            for step in steps:
                if step['op'] == 'callback' and step['cmd'] == after:
                    break
        names = set()
        for step in steps:
            if step['op'] == 'callback':
                break
            if step['op'] == 'spawn':
                names.add(step['name'])
        return b''.join(record(6, number(1000+int(n['id']))) for n in map_npcs(role) if n['name'] in names)

    def begin_cutscene(self, db, token, key, script):
        role = self.game.role(db)
        actors = {step['name']: step['sprite'] for step in script['steps'] if step['op'] == 'spawn'}
        events = compile_cutscene(script, self.data['dialogue'],
                                  lambda speaker, text: self.prompt(role, speaker, text, actors=actors))
        pending = f'dsl:{token}:{key}'
        db.execute('UPDATE town_state SET pending=? WHERE user=? AND slot=?', (pending, *self.key))
        self.cutscene_moves = deque(int(digit) for event in events if event.startswith('<a>p ')
                                    for digit in event[5:] if digit in '1234')
        return self.hide_cutscene_npcs(role, script)+lines(*events)

    def complete(self,db,token):
        pending = self.state(db)['pending']
        if pending.startswith('dsl:'):
            _, progression, key = pending.split(':', 2)
            if self.data.get('cutscenes', {}).get(key, {}).get('token') != token:
                return ACK
            token = progression
            self.cutscene_moves.clear()
        elif pending != token or not token or pending.startswith('pmg:'):
            return ACK
        return self.settle_progression(db, token, story_end=STORY_END)

    def settle_progression(self, db, token, *, story_end=b''):
        db.execute("UPDATE town_state SET pending='' WHERE user=? AND slot=?",self.key)
        progress = b''
        if token.startswith('forge'):
            stage=int(token[-1])
            if self.lesson(db)!=stage:
                return ACK
            if stage==0 and not self.consume(db,'锻皇的笔记'):
                return ACK
            db.execute('UPDATE forge_lesson SET stage=stage+1 WHERE user=? AND slot=?',self.key)
            if stage==2:
                self.award(db,dict(items={'1.5倍经验卡':1},xp=1100,silver=800))
        elif token.startswith(('q','p','w')):
            q=self.current(db)
            if not q or token[1:]!=q['id']:
                return ACK
            if token.startswith('p'):
                return self.start_battle(db,q['duel'],q['id'])
            costs=q.get('spend',{})
            if not self.has_items(db,costs):
                return ACK
            for item,qty in costs.items():
                self.consume(db,item,qty)
            self.award(db,q)
            self.log_event(db,'任务完成 '+q['id'])
            db.execute('UPDATE roles SET quest=quest+1 WHERE user=? AND slot=?',self.key)
            if q['id']=='9':
                db.execute("UPDATE roles SET scene='mayor',x=7,y=16 WHERE user=? AND slot=?",self.key)
            if q['id']=='10':
                db.execute('UPDATE town_state SET mounted=1 WHERE user=? AND slot=?',self.key)
        elif token.startswith('ch'):
            n=token[2:]
            spec=self.data['chests'][n]
            if n not in self.state(db)['chests'].split(','):
                self.award(db,spec)
                db.execute("UPDATE town_state SET chests=chests||? WHERE user=? AND slot=?",(','+n,*self.key))
                opened, total = self.chapter_progress(db, spec['chapter'])['chests']
                text = f'本地区总共有 {total} 个宝箱，\x1a你已经找到了其中的 {opened} 个'
                progress = lines(self.prompt(self.game.role(db), '系统提示', text))
        return self.caches(db)+self.scene(db)+story_end+progress+self.trigger(db)+ACK

    def has_items(self,db,required):
        inventory={r['item']:r['qty'] for r in self.inventory(db)}
        return all(inventory.get(item,0)>=qty for item,qty in required.items())

    def nearby(self, db, role):
        actors = sorted((n for n in visible_npcs(role) if n['id'] not in self.data['chests']),
                        key=lambda n: (self.npc_distance(role, n), int(n['id'])))
        if not actors:
            return lines('<pmg>周围没有可交互对象')
        return lines(menu('周围人物', [(f"town nearby {1000 + int(n['id'])}", n['name']) for n in actors]))

    @staticmethod
    def npc_distance(role, npc):
        return max(abs(role['x']-npc['pos'][0]), abs(role['y']-npc['pos'][1]))

    def interact(self,db,identity,*, from_nearby=False):
        n=self.data['npcs'].get(str(identity-1000))
        role=self.game.role(db)
        if self.combat or self.state(db)['pending'] or n not in visible_npcs(role):
            return lines('<pmg>当前无法交互') if from_nearby else ACK
        if self.npc_distance(role,n)>3:
            return lines('<pmg>距离太远，请靠近后交互') if from_nearby else ACK
        q=self.current(db)
        if q and q['npc']==int(n['id']):
            remaining=self.quest_kill_prompt(db,q)
            if remaining:
                return remaining
            required=q.get('requires',{}) | q.get('spend',{})
            if not self.has_items(db,required):
                return lines('<pmg>任务需要 '+ '、'.join(f'{k} ×{v}' for k,v in required.items()))
            return self.start_quest(db,q)
        if n['id']=='7' and self.lesson(db) in (1,2):
            stage=self.lesson(db)
            if stage==2 and not any(self.is_weapon(r['item']) and r['equipped'] and r['upgrade']>=3 for r in self.inventory(db)):
                return lines('<pmg>请装备一件强化至 +3 的武器')
            token='forge'+str(stage)
            return self.begin(db,token,self.pending_dialogue(token))
        chest=self.data['chests'].get(n['id'])
        if chest and chest['known'] and n['id'] not in self.state(db)['chests'].split(','):
            return self.begin(db,'ch'+n['id'],chest['dialogue'])
        if n['scene']=='mayor' and '罗克萨斯' in n['name']:
            return lines(menu(n['name'], [('town signin','新兵报到'), ('town warehouse','仓库')]))
        if n['id']=='5':
            return lines(menu(n['name'],[('town shop','杂货'),('town upgrade','装备强化'),('town rune','符文')]))
        if n.get('dialogue'):
            entries = (self.data['dialogue'][str(i)] for i in n['dialogue'])
            return lines(*(self.prompt(role, d['speaker'], d['text']) for d in entries))
        return lines(self.prompt(role, '', n['name']+('【待核】' if chest and not chest['known'] else '')))

    def transfer(self,db,identity):
        role=self.game.role(db)
        p=self.data['portals'].get(str(identity))
        if not p or p['scene']!=role['scene']:
            return ACK
        schema = content.sj_schema(self.data['maps'][role['scene']], content.DATA)
        if (role['x'],role['y']) not in portal_cells(p, schema):
            return ACK
        if self.combat or self.state(db)['pending']:
            return ACK
        dest=p['dest']
        if role['quest']<p.get('min_quest',0) or self.attributes(db)['level']<p.get('min_level',0):
            return lines('<pmg>尚未满足传送条件')
        if dest=='admin' and (role['quest']<46 or self.attributes(db)['level']<10):
            return lines('<pmg>完成闪光平原主线并达到10级后开放')
        if dest=='east' and role['quest']>=10:
            dest='ruins'
        if dest in ('ruins','road','plaza','business') and role['quest']<10:
            return ACK
        db.execute('UPDATE roles SET scene=?,x=?,y=? WHERE user=? AND slot=?',(dest,*p['arrival'],*self.key))
        return self.changed_scene(db)+ACK

    def changed_scene(self, db):
        stopped = self.stop_hunt_on_move(self.game.role(db)['scene'])
        return self.scene(db) + self.trigger(db) + stopped

    def move(self,db,n):
        role=self.game.role(db)
        pending = self.state(db)['pending']
        scripted = pending.startswith('dsl:') and self.cutscene_moves and self.cutscene_moves[0] == n
        if self.combat or (pending and not scripted) or n in (7,10,13,16):
            return b''
        previous = (role['x'], role['y'])
        target = move_target(role['scene'], *previous, n)
        if target is not None:
            x, y = target
            db.execute('UPDATE roles SET x=?,y=? WHERE user=? AND slot=?',(x,y,*self.key))
            if scripted:
                self.cutscene_moves.popleft()
            follow = self.follow_step(previous) if self.active_pet(db) else b''
            if not pending and self.encounter_config(role['scene']) and self.hunt_scene is None:
                db.execute('UPDATE town_state SET steps=steps+1 WHERE user=? AND slot=?',self.key)
                steps=self.state(db)['steps']
                interval=self.encounter_steps(role['scene'])
                if steps%interval==0:
                    return follow + self.start_battle(db,self.wild_monster(db))
            return follow
        return b''

    def wild_monster(self,db):
        scene=self.game.role(db)['scene']
        config=self.encounter_config(scene)
        return config['pool'][(self.state(db)['steps']//config['steps'])%len(config['pool'])] if config else 'mantis'

    def start_battle(self,db,species='mantis',quest=None):
        if self.combat:
            return ACK
        self.clear_pet_pending(db)
        monster=self.data['monsters'][species]
        foes=[dict(monster)]
        if 'partner' in monster:
            foes.append(dict(monster['partner']))
        pet=self.active_pet(db)
        pet_stats=self.pet_attributes(pet) if pet else {}
        maxima, spent = self.vitals(db, pet)
        hp, energy, pet_hp, pet_energy = (max(0, x-y) for x,y in zip(maxima, spent))
        hp = max(1, hp)
        merc = self.active_mercenary(db)
        merc_stats = self.mercenary_stats(merc) if merc else None
        if merc:
            merc_spec = self.data['mercenaries'][merc['kind']]
            merc_stats.update(id=merc['id'], max_hp=merc_stats['hp'], max_mana=merc_stats['mana'],
                              hp=max(0, merc_stats['hp']-merc['hp_spent']),
                              mana=max(0, merc_stats['mana']-merc['mana_spent']),
                              turn_mana=merc_spec['turn_mana'], xp_percent=merc_spec['xp_percent'])
        self.combat=dict(hp=hp,foes=foes,foe_maxima=tuple(m['hp'] for m in foes),
                         species=species,quest=quest,automatic=False,maxima=maxima,
                         energy=energy,pet_hp=pet_hp,pet_energy=pet_energy,pet=pet_stats.get('attack',0),
                         pet_id=pet['id'] if pet else -1, pet_stats=pet_stats, conditions={},
                         auto_skill=pet['auto_skill'] if pet else None, mercenary=merc_stats)
        role=self.game.role(db)
        out = ['<r>combat 1', person(0, role['name'], role['sprite'], 1,
                                    hp, maxima[0], energy, maxima[1], 5, 12)]
        if pet:
            spec=self.data['pets'][pet['species']]
            out.extend((person(0, pet['name'], spec['sprite'], 2,
                               pet_hp, maxima[2], pet_energy, maxima[3], 4, 15), '<r>ownpet2'))
        if merc:
            out.append(person(0, merc_spec['name'], merc_spec['sprite'], MERCENARY_ACTOR,
                              merc_stats['hp'], merc_stats['max_hp'], merc_stats['mana'], merc_stats['max_mana'], 3, 8))
        for i,m in enumerate(foes,3):
            label=m['name']+placeholder_suffix(m['sprite'])
            out.append(person(1, label, m['sprite'], i, m['hp'], m['hp'], 0, 0,
                              15 - (i - 3) * 3, 8 + (i - 3) * 4))
        if monster.get('catchable'):
            pet_spec=self.data['pets'][monster['catchable']]
            self.combat['resistance']=self.rng.choice(pet_spec['resistance'])
        out.extend(('<r>skill '+menu('技能',[('cast','剑气.闪耀')]), *self.battle_menus(db), '<r>fight'))
        if monster.get('catchable'):
            out.append(f"<pmg>可捕捉的宠物出现　{monster['name']}　抵抗度 {self.combat['resistance']}")
        return lines(*out)

    def battle_balls(self):
        battle = self.combat
        if battle.get('arena'):
            return ()
        if 'resistance' in battle:
            monster = self.data['monsters'][battle['species']]
            return tuple(self.data['pets'][monster['catchable']]['balls'])
        return ('高级精灵球',) if battle['species'] == 'mantis' else ()

    def battle_menus(self, db):
        balls = self.battle_balls()
        items = [(f'capture item {row["item"]}', self.item_label(row))
                 for row in self.inventory(db) if row['item'] in balls]
        pets = [('pete', '撤回宠物')] if self.combat['pet'] else []
        return ('<r>item ' + menu('战斗道具', items or [('battle back', '暂无可用道具 · 返回')]),
                '<r>pets ' + menu('宠物行动', pets or [('battle back', '暂无出战宠物 · 返回')]))

    def end_battle(self,db,victory=False):
        b=self.combat
        self.combat=None
        if b['hp'] <= 0:
            self.restore_vitals(db, b['pet_id'])
        else:
            self.settle_vitals(db, b)
        if merc := b['mercenary']:
            self.settle_mercenary(db, b, merc, victory)
        if self.hunt_scene:
            self.schedule_hunt()
        if b.get('arena'):
            return lines('<r>auto 0','<r>endfight','<r>walk 1')+self.scene(db)+self.settle_arena(db,victory)+lines('<a>n battleclose','<a>s 1 <msg>战斗结束','<a>w 1')+ACK
        self.log_event(db,'战斗'+('胜利' if victory else '结束'))
        current=self.current(db)
        if b['quest'] and (not current or current['id']!=b['quest'] or self.state(db)['pending']):
            return lines('<r>auto 0','<r>endfight')+self.enter(db)
        if victory:
            m=self.data['monsters'][b['species']]
            bonus=1+self.data['formulas']['town']['vip_bonus']*self.state(db)['vip']
            drops=m['drops'].copy()
            for item,chance in m.get('chance_drops',{}).items():
                if self.rng.random()<chance:
                    drops[item]=1
            collection={'bee':('五彩郁金香',3,'21'),'mud':('鹅黄草',4,'35')}.get(b['species'])
            if collection:
                item,qty,quest=collection
                if not current or current['id']!=quest or self.has_items(db,{item:qty}):
                    drops.pop(item,None)
            wild = not b['quest'] and self.encounter_config(self.game.role(db)['scene'])
            if wild:
                for item, chance in self.convenience['bonus_loot'].items():
                    if self.rng.random() < chance:
                        drops[item] = 1
                self.add_activity(db, 'wild_win', today().isoformat())
            self.award(db,dict(xp=round(m['xp']*bonus),items=drops,pet_xp=m.get('pet_xp',m['xp'])), pet=b['pet_id'])
            db.execute('INSERT INTO monster_kills VALUES(?,?,?,1) ON CONFLICT(user,slot,monster) DO UPDATE SET qty=qty+1',(*self.key,b['species']))
            if b['species']=='mantis':
                db.execute('UPDATE town_state SET kills=kills+1 WHERE user=? AND slot=?',self.key)
        out=lines('<r>auto 0','<r>endfight','<r>walk 1')+self.scene(db)
        if victory and b['quest'] and self.current(db)['id']==b['quest']:
            token='w'+b['quest']
            return out+self.begin(db,token,self.pending_dialogue(token))
        return out+lines('<a>n battleclose','<a>s 1 <msg>战斗结束','<a>w 1')+ACK

    def fight(self,db,cmd):
        b=self.combat
        if not b:
            return ACK
        if cmd == 'battle back':
            return lines('<r>cnt', '<r>fight')
        ball_choice = cmd.removeprefix('capture item ') if cmd.startswith('capture item ') else None
        if ball_choice is not None:
            cmd = 'capture 3'
        if cmd=='cast':
            return lines('<r>cnt','<r>select1 skill')
        live=[i for i,m in enumerate(b['foes']) if m['hp']>0]
        if not live or b['hp']<=0:
            return self.end_battle(db,not live and b['hp']>0)
        if cmd.startswith('eft') and not b['automatic']:
            return lines('<r>fight')
        if cmd=='pete':
            b['pet']=0
            return lines('<r>ownpet0', *self.battle_menus(db), '<r>fight', '<cnt>')
        if cmd=='escape' and self.rng.random()<self.data['formulas']['town']['escape']:
            return self.end_battle(db)
        if cmd=='capture 3':
            if b.get('arena'):
                return lines('<pmg>竞技场对手无法捕捉','<r>fight')
            if ball_choice is not None and ball_choice not in self.battle_balls():
                return lines(*self.battle_menus(db), '<pmg>本场无法使用该道具', '<r>fight')
            if 'resistance' in b:
                spec=self.data['pets'][self.data['monsters'][b['species']]['catchable']]
                candidates = (ball_choice,) if ball_choice else spec['balls']
                ball=next((k for k in candidates if self.consume(db,k)),None)
                if not ball:
                    return lines(*self.battle_menus(db), '<pmg>精灵球不足','<r>fight')
                b['resistance']-=spec['balls'][ball]
                if b['resistance']>0:
                    return lines(*self.battle_menus(db), f"<pmg>剩余抵抗度 {b['resistance']}",'<r>fight')
                qualities={k:self.rng.randint(*spec['quality_range']) for k in spec['qualities']}
                db.execute('INSERT INTO captured_pets(user,slot,species,qualities,skills) VALUES(?,?,?,?,?)',
                           (*self.key,spec['id'],json.dumps(qualities,ensure_ascii=False),json.dumps(spec['skills'],ensure_ascii=False)))
                return self.end_battle(db,True)+lines('<pmg>已捕获 '+spec['name'])
            if b['species']!='mantis':
                return lines('<pmg>本场对手无法捕捉','<r>fight')
            if not self.consume(db,'高级精灵球'):
                return lines(*self.battle_menus(db), '<pmg>高级精灵球不足','<r>fight')
            if self.rng.random()<self.data['formulas']['town']['capture']:
                self.grant(db,{'螳螂':1})
                db.execute("INSERT INTO captured_pets(user,slot,species,qualities,skills) VALUES(?,?,'mantis','{}','[]')", self.key)
                return self.end_battle(db)
        if cmd=='f9':
            b['automatic']=not b['automatic']
            if not b['automatic']:
                return lines('<r>auto 0','<r>fight')
        target=int(cmd[-1])-3 if cmd.endswith((' 3',' 4')) else live[0]
        if target not in live:
            target=live[0]
        factor=self.data['formulas']['town']['skill_factor'] if cmd.startswith('skill ') else 1
        if cmd in ('escape','capture 3'):
            factor=0
        rule = self.convenience
        paralyzed = b['conditions'].get('paralysis', 0)
        max_hp, max_energy, max_pet_hp, max_pet_energy = b['maxima']
        hp_before, energy_before = b['hp'], b['energy']
        pet_hp_before, pet_energy_before = b['pet_hp'], b['pet_energy']
        merc = b['mercenary']
        if merc:
            merc_hp_before, merc_mana_before = merc['hp'], merc['mana']
        if cmd.startswith('skill ') and not paralyzed:
            if b['energy'] < rule['skill_energy']:
                return lines('<pmg>精力不足', '<r>fight')
            b['energy'] -= rule['skill_energy']
        companion = b['pet'] if b['pet_hp'] and b['pet_energy'] and not paralyzed else 0
        skill = self.pet_rules['skills'].get(b['auto_skill'], {}) if b['automatic'] else {}
        extra_energy = skill.get('extra_energy', 0)
        if companion and factor and b['pet_energy'] >= rule['pet_turn_energy'] + extra_energy:
            companion *= skill.get('attack_factor', 1)
        else:
            extra_energy = 0
        events = []
        hit,hurt=battle_round(self.attributes(db),b['hp'],b['foes'],target,factor,companion,self.rng,
                              physical=not cmd.startswith('skill '), conditions=b['conditions'],
                              mercenary=merc, events=events)
        b['hp']-=hurt
        pet_event = []
        if b['pet'] and b['pet_hp']:
            pet_hurt = min(b['pet_hp'], max(0, int(hurt*rule['pet_hurt_factor'] - b['pet_stats']['defense'])))
            dodge = min(self.pet_rules['max_speed_dodge'], b['pet_stats']['speed'] * self.pet_rules['speed_dodge_per_point'])
            if pet_hurt and dodge and self.rng.random() < dodge:
                pet_hurt = 0
            b['pet_hp'] -= pet_hurt
            if companion and factor:
                b['pet_energy'] = max(0,b['pet_energy']-rule['pet_turn_energy']-extra_energy)
            if pet_hurt:
                pet_event.append(hit_bar(0, 2, pet_hurt, b['pet_hp'], max_pet_hp))
        out=lines('<r>auto 1') if cmd=='f9' else b''
        if cmd == 'capture 3':
            out += lines(*self.battle_menus(db))
        mana_updates = [(1, hp_before, max_hp, energy_before, b['energy'], max_energy),
                        (2, pet_hp_before, max_pet_hp, pet_energy_before, b['pet_energy'], max_pet_energy)]
        if merc:
            mana_updates.append((MERCENARY_ACTOR, merc_hp_before, merc['max_hp'],
                                 merc_mana_before, merc['mana'], merc['max_mana']))
        # lm applies immediately. Leave HP at its pre-hit value for the queued acty animations.
        for actor_id, hp, maximum, previous, mana, mana_maximum in mana_updates:
            percent = bar_percent(mana, mana_maximum)
            if percent != bar_percent(previous, mana_maximum):
                out += lines(f'<r>lm {actor_id},{bar_percent(hp, maximum)},{percent}')
        foe_maxima = b['foe_maxima']
        extra = []
        for kind, index, amount, hp_left in events:
            if kind == 'mercenary_hurt':
                extra.append(hit_bar(6, MERCENARY_ACTOR, amount, hp_left, merc['max_hp']))
            else:
                actor_id = MERCENARY_ACTOR if kind == 'mercenary' else 1
                extra.extend((f'<r>act1 0,{actor_id},{index+3}', hit_bar(6, index + 3, amount, hp_left, foe_maxima[index])))
        target_hp = next((hp_left+amount for kind,index,amount,hp_left in events
                          if kind != 'mercenary_hurt' and index == target), b['foes'][target]['hp'])
        return out + lines(hit_bar(0, target + 3, hit, target_hp, foe_maxima[target]),
                           hit_bar(0, 1, hurt, b['hp'], max_hp), *pet_event, *extra, '<r>act9 10')

    def native_region(self, role, key):
        layout = self.data.get('region_maps', {}).get(key)
        if layout is None:
            return lines('<pmg>没有此区域的节点图')
        current_id = next((node['id'] for node in layout['nodes'] if node.get('scene') == role['scene']), 65535)
        # OO0O.java:357–363 and OO0000O.java:224–230,266–279 dispatch the selected node.
        pilot = '<pilot>menu:' + menu('节点操作', [('\x1bmap move', '飞行至此')])
        return lines(pilot, region_map(layout, current_id, layout.get('ref_id', current_id), key,
                                       simplified=layout.get('simplified', False), extra=layout.get('extra', '')))

    def region_travel(self, db, key, identity):
        layout = self.data.get('region_maps', {}).get(key, {})
        node = next((node for node in layout.get('nodes', ()) if node['id'] == identity), {})
        scene = node.get('scene')
        if not scene or node.get('flags') == 5 or scene not in self.data['maps']:
            return lines('<pmg>此节点不可传送')
        return self.action(db, 'travel ' + scene, close_region=True)

    def action(self,db,cmd,*,close_region=False):
        if not cmd.startswith(('pet confirm ', 'pet cancel ', 'pet replace ', 'pet allocate ')):
            self.clear_pet_pending(db)
        state=self.state(db)
        role=self.game.role(db)
        if cmd == 'locked' or cmd.startswith('locked '):
            return lines('<pmg>' + locked_message(self.data.get('menus', {}).get('tabs', {}), cmd[7:]))
        if cmd == 'notice' or cmd.startswith('notice '):
            return lines('<pmg>' + (cmd[7:] or '此功能暂不可用'))
        if re.fullmatch(r'nearby [0-9]{1,6}', cmd):
            return self.interact(db, int(cmd[7:]), from_nearby=True)
        platform=self.platform_action(db,cmd)
        if platform is not None:
            return platform
        welfare = self.welfare_action(db, cmd)
        if welfare is not None:
            return welfare
        if cmd == 'mercenary' or cmd.startswith('mercenary '):
            return self.mercenary_action(db, cmd)
        if cmd == 'production' or cmd.startswith('production ') or cmd == 'use '+self.data['formulas']['production']['memory_item']:
            return self.production_action(db, cmd)
        if cmd == 'talent' or cmd.startswith('talent '):
            return self.talent_action(db, cmd)
        if cmd == 'sets':
            return self.soul_menu(db)
        if cmd=='tools':
            return lines(menu('物品行囊', [
                ('town equipment','武器防具'), ('town auxiliary','辅助物品'), ('town upgrade','装备强化'),
                ('town inventory quests','任务物品'), ('town inventory materials','材料物品'),
                ('town sell','快速出售'), ('town mountinfo','坐骑指令'), ('town inventory bound','绑定物品'),
                ('town rune','武器符文')]))
        if cmd=='equipment' or cmd.startswith('inventory '):
            mode = cmd.removeprefix('inventory ')
            filters = {'equipment': lambda r,s: s.get('equipment'), 'quests': lambda r,s: s.get('quest'),
                       'materials': lambda r,s: bool(s.get('sale')) or bool(s.get('material')),
                       'bound': lambda r,s: r['bound_qty'] > 0}
            if mode not in filters:
                return ACK
            rows = [r for r in self.inventory(db) if filters[mode](r,self.data['items'].get(r['item'],{}))]
            if not rows:
                return lines('<pmg>没有此类物品')
            return lines(menu('行囊', [('town item '+r['item'], self.item_label(r, db)) for r in rows]))
        if cmd=='mountinfo':
            return lines('<pmg>已骑乘小马' if state['mounted'] else '<pmg>当前未骑乘')
        if cmd=='rune' or cmd.startswith(('rune ', 'draw', 'powder', 'socket ', 'runeop ', 'repair ', 'upgrade', 'forge ')):
            return self.rune_action(db, cmd)
        if cmd=='auxiliary':
            items = [r for r in self.inventory(db) if not self.data['items'].get(r['item'], {}).get('equipment')]
            if not items:
                return lines('<pmg>没有辅助物品')
            order = {'锻皇的笔记':0, '新手工资卡':1}
            items.sort(key=lambda r: order.get(r['item'], 2))
            return lines(menu('辅助物品', [('town item '+r['item'], self.item_label(r, db)) for r in items]))
        if cmd=='tasks':
            return lines(menu('查看任务', [('town boxes','礼物 新手礼盒'), ('town guide','当前任务'),
                                           ('town signin','新兵报到'), ('town salary','新手工资卡')]))
        regions = self.data.get('region_maps', {})
        if cmd=='region' or cmd.startswith('region '):
            maps = self.data['maps']
            here = role['scene']
            visited = [scene for scene, in db.execute(
                'SELECT scene FROM visited WHERE user=? AND slot=? AND scene!=? ORDER BY scene',
                (*self.key, here)) if scene in maps]
            if cmd=='region':
                chapter = maps[here]['chapter']
                key = next((key for key, layout in regions.items()
                            if any(node.get('scene') == here for node in layout['nodes'])), chapter)
                groups = {maps[scene]['chapter'] for scene in visited}
                if key in regions:
                    covered = {node.get('scene') for node in regions[key]['nodes']}
                    if covered.issuperset(visited):
                        return self.native_region(role, key)
                    groups.add(chapter)
                choices = [(f'town region {key if c == chapter else c}', self.data['chapters'][c]['name'])
                           for c in sorted(groups)]
            else:
                key = cmd[7:]
                layout = regions.get(key)
                chapter = maps[here]['chapter'] if layout and key not in self.data['chapters'] else key
                covered = {node.get('scene') for node in layout['nodes']} if layout else set()
                choices = [('town travel '+scene, maps[scene]['name']) for scene in visited
                           if maps[scene]['chapter']==chapter and scene not in covered]
                if layout:
                    if not choices:
                        return self.native_region(role, key)
                    choices.insert(0, ('town region_map '+key, layout['title']))
            return lines(menu('区域地图 · 飞行之羽 ×1', choices)) if choices else lines('<pmg>没有可传送的区域')
        if cmd == 'region_map' or cmd.startswith('region_map '):
            return self.native_region(role, cmd[11:])
        if cmd.startswith('travel '):
            scene=cmd[7:]
            if close_region and scene==role['scene']:
                return lines('<pmg>当前位置就是此节点')
            if self.combat or state['pending'] or scene==role['scene'] or scene not in self.data['maps']:
                return ACK
            if not db.execute('SELECT 1 FROM visited WHERE user=? AND slot=? AND scene=?',(*self.key,scene)).fetchone():
                return lines('<pmg>尚未探索此地')
            if not self.consume(db,'飞行之羽'):
                return lines('<pmg>飞行之羽不足')
            db.execute('UPDATE roles SET scene=?,x=?,y=? WHERE user=? AND slot=?',(scene,*landing(role,scene),*self.key))
            return (lines('<pilot>delete') if close_region else b'') + self.changed_scene(db)
        if cmd=='achievements':
            if role['quest']<self.data['formulas']['chapter_routing']['legacy_achievement_unlock']:
                return lines('<pmg>完成闪光平原主线后开放')
            summaries=[]
            for chapter, spec in self.data['chapters'].items():
                if role['quest']<spec.get('unlock_quest',0):
                    continue
                progress=self.chapter_progress(db,chapter)
                done,total=progress['quests']
                if spec.get('legacy_part'):
                    done,total=spec['quest_units'],spec['quest_units']
                opened,total_chests=progress['chests']
                summary=f"{spec['name']} 主线{done}/{total} 宝箱{opened}/{total_chests}"
                if spec.get('forge'):
                    summary+=f' 锻造{int(self.lesson(db)==3)}/1'
                summaries.append(summary)
                for a in self.data['achievements'].values():
                    if a['chapter']==chapter:
                        count,maximum=progress[a['kind']]
                        summaries.append(f"{a['name']} {count}/{maximum}")
            return lines('<pmg>'+'　'.join(summaries))
        if cmd=='guide':
            q=self.current(db)
            if not q:
                return lines('<pmg>当前主线已完成')
            dest=q['scene']
            n=self.data['npcs'].get(str(q['npc']))
            info=(n['name']+' '+str(n['pos'])) if n else '进入地图触发剧情'
            required=q.get('requires',{}) | q.get('spend',{})
            if required and not self.has_items(db,required):
                if '五彩郁金香' in required or '鹅黄草' in required:
                    dest='lake' if '五彩郁金香' in required else 'swamp'
                    info='野外遇敌'
                info+=' '+ '、'.join(k+' ×'+str(v) for k,v in required.items())
            target=self.data['maps'][dest]['name']
            if dest!=role['scene'] and (q.get('part') or q['chapter'] not in ('town','plains')):
                queue=deque([(role['scene'],None)])
                seen={role['scene']}
                while queue:
                    scene,first=queue.popleft()
                    if scene==dest:
                        info+='　下一出口 '+self.data['maps'][first['dest']]['name']+f" ({first['x']},{first['y']})"
                        break
                    for p in self.data['portals'].values():
                        if p['scene']==scene and p['dest'] not in seen:
                            queue.append((p['dest'],first or p))
                            seen.add(p['dest'])
            return lines(menu(target+' '+info,[('town fly '+dest,'飞行之羽前往'),('town salary','工资卡')]))
        if cmd.startswith('fly '):
            scene=cmd[4:]
            q=self.current(db)
            if q and ('part' in q or q['chapter'] not in ('town','plains')):
                return self.action(db,'travel '+scene)
            if not q or scene!=q['scene'] or not self.consume(db,'飞行之羽'):
                return lines('<pmg>飞行之羽不足')
            db.execute('UPDATE roles SET scene=?,x=6,y=10 WHERE user=? AND slot=?',(scene,*self.key))
            return self.changed_scene(db)
        if cmd=='bag':
            return lines(self.page(db,'bag'))
        if cmd=='auto':
            return self.toggle_hunt(db)
        if cmd.startswith('hunt '):
            scene, _, choice = cmd[5:].partition(' ')
            return self.select_hunt(db, scene, choice)
        if cmd=='heal':
            return ACK if self.combat else self.heal(db)
        if cmd=='convenience':
            return lines(menu('随手小卖部', [('town quickbuy','购买常用物品'), ('town sell','一键卖杂物')]))
        if cmd=='quickbuy':
            return lines(menu('购买常用物品', [('town buy '+k, v['item']+' '+str(v['price'])+'银币')
                         for k,v in self.data['shops'].items() if v['name']=='随手小卖部']))
        if cmd=='sell' or cmd.startswith('sell '):
            return self.sale(db, cmd[5:])
        if cmd=='sell_native':
            return self.native_sale(db)
        if cmd=='sell_batch' or cmd.startswith('sell_batch '):
            return self.batch_sale(db, cmd[11:])
        if cmd=='pets' or cmd.startswith('pet '):
            return self.pet_action(db, cmd)
        if cmd=='dragon' or cmd.startswith('dragon '):
            return self.dragon_action(db, cmd)
        if cmd=='character':
            return self.character_growth_menu(db)
        if cmd=='character stats':
            return self.character_stats(db)
        if cmd=='character resist':
            return self.character_resists(db)
        if cmd=='qi' or cmd.startswith('qi '):
            return self.qi_action(db, cmd)
        if cmd=='warehouse':
            return self.warehouse_menu(db)
        if cmd in ('warehouse deposit', 'warehouse withdraw') or cmd.startswith(('warehouse deposit ', 'warehouse withdraw ')):
            return self.warehouse_move(db, cmd[10:])
        if cmd.startswith('warehouse expand ') or cmd=='use '+self.warehouse_rules['item']:
            return self.expand_warehouse(db, cmd)
        if cmd=='rename':
            return lines('<input(x:town petname )(t:宠物命名)>宠物名字')
        if cmd.startswith('petname '):
            name=cmd[8:]
            if not 1<=len(name)<=8 or any(not c.isprintable() or c in '<>|[]{}:' for c in name):
                return lines('<pmg>名字格式不正确')
            pet=db.execute('SELECT * FROM pet_state WHERE user=? AND slot=?',self.key).fetchone()
            if pet and self.consume(db,'宠物命名卡'):
                db.execute('UPDATE pet_state SET name=? WHERE user=? AND slot=?',(name,*self.key))
                return self.scene(db)+lines('<pmg>宠物命名完成')
            return lines('<pmg>宠物命名卡不足')
        if cmd=='wallet':
            return lines(menu(f"银币 {state['silver']} / 赠送银 {state['gift_silver']} / 元宝 {state['yuan']} / 充值 {state['paid']} / VIP {state['vip']}",
                              [('town recharge','充值'),('town mall','商城')]))
        if cmd=='recharge':
            return lines(menu('本地模拟充值【平衡】', [('town order '+k,str(v['credit'])+'元宝') for k,v in self.data['commerce'].items()]))
        if cmd.startswith('order '):
            tier=self.data['commerce'].get(cmd[6:])
            if not tier:
                return ACK
            nonce=secrets.token_hex(16)
            db.execute('INSERT INTO recharge(nonce,user,slot,credit,bonus) VALUES(?,?,?,?,?)',(nonce,*self.key,tier['credit'],tier['bonus']))
            return lines(menu('确认本地充值 '+str(tier['credit'])+' 元宝',[('town pay '+nonce,'确认领取')]))
        if cmd.startswith('pay '):
            order=db.execute("SELECT * FROM recharge WHERE nonce=? AND user=? AND slot=? AND status='pending'",(cmd[4:],*self.key)).fetchone()
            return lines('<wapcz>http://127.0.0.1:15926/local/recharge?order='+order['nonce']) if order else ACK
        if cmd in ('shop','mall'):
            currency='元宝' if cmd=='mall' else '银币'
            choices=[('town buy '+k,v['item']+' '+str(v['price'])+currency) for k,v in self.data['shops'].items()
                     if v['currency']==currency and v['name'] not in ('随手小卖部','仓库')]
            return lines(menu('商城' if cmd=='mall' else '杂货',choices))
        if cmd.startswith('buy '):
            item=self.data['shops'].get(cmd[4:])
            if not item:
                return ACK
            if cmd=='buy warehouse-expansion' and self.warehouse_capacity(db)>=self.warehouse_rules['cap']:
                return self.warehouse_menu(db)
            if item['currency']=='元宝':
                paid = db.execute('UPDATE town_state SET yuan=yuan-? WHERE user=? AND slot=? AND yuan>=?',
                                  (item['price'], *self.key, item['price'])).rowcount
                if not paid:
                    return lines('<pmg>余额不足')
                bound = False
            else:
                paid = self.spend_silver(db, item['price'])
                if paid is None:
                    return lines('<pmg>余额不足')
                bound = paid[0] > 0
            self.grant(db, {item['item']:1}, bound=bound)
            return self.caches(db)+lines('<pmg>获得 '+item['item']+(' (绑定)' if bound else ''))
        if cmd.startswith(('item ', 'drop ')):
            item = cmd[5:]
            row = next((r for r in self.inventory(db) if r['item'] == item), None)
            if row is None:
                return ACK
            if cmd.startswith('drop '):
                if item==self.data['pets']['pig']['name']:
                    return lines('<pmg>请在宠物指令中放生')
                if row['qty']==row['bound_qty']:
                    return lines('<pmg>绑定物品不可交易或丢弃')
                if row['equipped']:
                    return lines('<pmg>请先卸下装备')
                if self.rune_rows(db, item):
                    return lines('<pmg>请先卸除装备上的符文')
                db.execute('UPDATE inventory SET qty=qty-1 WHERE user=? AND slot=? AND item=?', (*self.key,item))
                db.execute('DELETE FROM inventory WHERE user=? AND slot=? AND item=? AND qty=0', (*self.key,item))
                return lines('<pmg>已丢弃 '+item)
            choices = [('town use '+item,'使用 / 装备'), ('town drop '+item,'丢弃')]
            if self.equipment_row(db, item):
                choices.append(('town upgrade '+item,'强化装备'))
            return lines(menu(self.item_label(row, db), choices))
        if cmd.startswith('use '):
            item=cmd[4:]
            spec=self.data['items'].get(item,{})
            if item=='新手工资卡':
                return self.salary(db, today().isoformat())
            if item=='锻皇的笔记' and self.lesson(db)==0 and self.has_items(db,{item:1}) and not state['pending']:
                return self.begin(db,'forge0',self.pending_dialogue('forge0'))
            if item in ('修复宝石','修复宝石(绑定)'):
                return self.repair(db, item, '')
            if item in self.rune_rules['socket_items']:
                return self.rune_targets(db, item)
            if item in self.rune_rules['charge']:
                op = 'charge' if item == '符文充能石' else 'charge-advanced'
                choices = [
                    (f"town runeop {op} main {r['item']}", self.item_label(r))
                    for r in self.weapon_rows(db) if 'main' in self.rune_rows(db, r['item'])]
                return lines(menu('选择要充能的武器', choices)) if choices else lines('<pmg>没有可充能的武器')
            if not spec.get('equipment'):
                return lines('<pmg>【待核】此物品的使用流程')
            gear = self.equipment_row(db, item)
            if gear is None:
                return ACK
            if gear['damaged']:
                return lines('<pmg>装备已损坏，无法装备')
            if self.attributes(db)['level'] < spec.get('level', 0):
                return lines(f"<pmg>等级不足，需要 Lv.{spec['level']}")
            if not gear['equipped']:
                related = self.weapon_rows(db) if self.is_weapon(item) else [
                    r for r in self.inventory(db) if r['item'] in self.convenience['orb_capacity']
                ] if item in self.convenience['orb_capacity'] else []
                for row in related:
                    if row['equipped']:
                        db.execute('UPDATE inventory SET equipped=0 WHERE user=? AND slot=? AND item=?',
                                   (*self.key,row['item']))
                self.equip(db, item)
            else:
                db.execute('UPDATE inventory SET equipped=0 WHERE user=? AND slot=? AND item=?', (*self.key,item))
            return self.caches(db)+lines('<pmg>已使用 '+item)
        return ACK

    def set_story_scene(self, db, scene, position=None):
        role = self.game.role(db)
        spec = self.data['maps'][scene]
        schema = content.sj_schema(spec, content.DATA)
        w, h = (schema['width'], schema['height']) if schema else (spec['w'], spec['h'])
        candidate = position if position is not None else (role['x'], role['y'])
        x, y = candidate
        if not (0 <= x < w and 0 <= y < h) or candidate in blocks(scene):
            if position is not None:
                return False
            try:
                x, y = landing(role, scene)
            except ValueError:
                return False
        db.execute('UPDATE roles SET scene=?,x=?,y=? WHERE user=? AND slot=?', (scene, x, y, *self.key))
        return True

    def story_effect(self,db,effect):
        reload = RELOAD.fullmatch(effect)
        if reload:
            scene, x, y = reload.groups()
            if self.combat or scene not in self.data['maps']:
                return ACK
            if not self.set_story_scene(db, scene, (int(x), int(y)) if x is not None else None):
                return ACK
            # OO00OO.java:1141–1165 mutates cells; 1030–1058 and 1563–1587 rebuild the map.
            pending = self.state(db)['pending']
            script = self.data.get('cutscenes', {}).get(pending.split(':', 2)[2]) if pending.startswith('dsl:') else None
            hidden = self.hide_cutscene_npcs(self.game.role(db), script, 'storyfx '+effect) if script else b''
            packet = self.scene(db, reset_palette=True) + hidden + self.stop_hunt_on_move(scene) + ACK
            if len(packet) > 65534:
                raise ValueError('complete story reload response exceeds HTTP payload limit')
            return packet
        pending=self.state(db)['pending']
        if pending=='q0' and effect=='fire':
            return actor('凤凰神炎',1004,3001,8,7)+ACK
        if pending=='q0' and effect=='clearfire':
            return record(6,number(3001))+ACK
        if pending=='q9' and effect=='bear':
            return actor('机械熊'+placeholder_suffix(2022),2022,1024,11,7)+ACK
        if pending=='q9' and effect=='rubble':
            # Remove the intact house. Exact rubble art is in the redraw inventory.
            return b''.join(record(23,b''.join(number(v) for v in (x,y,0,255)))+
                            record(25,b''.join(number(v) for v in (x,y,0,15)))
                            for y in range(1,5) for x in range(9,14))+ACK
        return ACK

    def dispatch(self,db,cmd,sample):
        role=self.game.role(db)
        if not role or role['scene'] not in self.data['maps']:
            return None
        if cmd == 'cl':
            return self.cancel_pet_allocation(db)
        if not cmd.startswith(('town ', '#ch ', '#chs ', '#map')):
            if cmd == '?':
                db.execute("DELETE FROM pet_pending WHERE user=? AND slot=? AND kind!='allocate'", self.key)
            else:
                self.clear_pet_pending(db)
        self.state(db)
        if cmd.startswith('storyfx '):
            return self.story_effect(db,cmd[8:])
        if cmd.startswith('#chs '):
            return ACK
        if cmd.startswith('#map '):
            return self.scene(db)
        if re.fullmatch(r'#(1[0-6]|[1-9])',cmd):
            return self.move(db,int(cmd[1:]))
        if cmd.startswith('t l '):
            return self.transfer(db,int(cmd[4:]))
        if cmd.startswith('o 1 '):
            return self.interact(db,int(cmd[4:]))
        if cmd.startswith('storyend '):
            return self.complete(db,cmd[9:])
        if match := re.fullmatch(r'town dialogue ([a-z]+[0-9]+) ([0-9]{1,4})', cmd):
            token, page = match.groups()
            if self.state(db)['pending'] != f'pmg:{token}:{page}':
                return ACK
            return self.dialogue_page(db, token, int(page)+1)
        if cmd in ('update menu','re_cache'):
            return self.caches(db)+ACK
        if cmd.startswith('cache '):
            key = cmd[6:]
            page = self.page(db, key)
            return lines('<cache>'+key+':'+page, page) if page.startswith('<menu') else lines(page)
        if cmd=='5':
            # Map key 5 does not initialize the client's active tab.
            if self.data.get('menus', {}).get('key5_mode') == 'nearby':
                return self.nearby(db, role)
            return lines(self.page(db,'r',native_tabs=False))
        if match := re.fullmatch(r'map move ([\w-]+) ([0-9]{1,5})', cmd):
            return self.region_travel(db, match[1], int(match[2]))
        if cmd.startswith('town '):
            return self.action(db,cmd[5:])
        if cmd=='battle':
            return self.start_battle(db,self.wild_monster(db)) if self.encounter_config(role['scene']) else ACK
        if cmd in ('cast','attack 3','attack 4','skill 3','skill 4','peta 3','peta 4','f9','pete','escape','capture 3','battle back') or cmd.startswith(('eft ', 'capture item ')):
            return self.fight(db,cmd)
        return None
