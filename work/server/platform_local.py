"""Synthetic offline arena, bounded role log and nonmodal local reminders."""
from time import monotonic
import re

from map_fixture import lines, menu
from welfare import today


def week_key():
    year, week, _ = today().isocalendar()
    return f'{year}-W{week:02d}'


class PlatformLocal:
    @property
    def arena_rules(self):
        return self.data['systems']['arena_local']

    @property
    def log_rules(self):
        return self.data['systems']['local_log']

    def arena_state(self, db):
        db.execute('INSERT OR IGNORE INTO arena_local(user,slot,points) VALUES(?,?,?)',
                   (*self.key,self.arena_rules['initial_points']))
        return db.execute('SELECT * FROM arena_local WHERE user=? AND slot=?',self.key).fetchone()

    def arena_opponents(self,db):
        level=self.attributes(db)['level']
        return [o for o in self.arena_rules['opponents'] if o['min_level']<=level<=o['max_level']]

    def arena_rank(self,db):
        points=self.arena_state(db)['points']
        return 1+sum(o['points']>=points for o in self.arena_opponents(db))

    def platform_action(self,db,cmd):
        if cmd == 'arena':
            state=self.arena_state(db)
            week=week_key()
            claimed=db.execute('SELECT 1 FROM arena_weekly WHERE user=? AND slot=? AND week=?',(*self.key,week)).fetchone()
            return lines(menu(f"离线竞技场 积分{state['points']}",[
                ('town arena rank',f'查看排名 第{self.arena_rank(db)}名'),
                ('town arena pool','挑战AI'),
                ('town arena reward '+week,'本周奖励'+('（已领）' if claimed else ''))]))
        if cmd == 'arena rank':
            state=self.arena_state(db)
            choices=[('town arena',f"{self.data['monsters'][o['monster']]['name']} {o['points']}分") for o in self.arena_opponents(db)]
            choices.append(('town arena',f"本人 {state['points']}分"))
            # Stable ties rank against the player.
            choices.sort(key=lambda r:int(re.search(r'(\d+)分$',r[1])[1]),reverse=True)
            return lines(menu(f'本地排名 第{self.arena_rank(db)}名',choices))
        if cmd == 'arena pool':
            choices=[('town arena fight '+o['monster'],self.data['monsters'][o['monster']]['name']) for o in self.arena_opponents(db)]
            return lines(menu('选择离线对手',choices))
        if cmd.startswith('arena fight '):
            opponent=next((o for o in self.arena_opponents(db) if o['monster']==cmd[12:]),None)
            if not opponent or self.combat or self.state(db)['pending']:
                return lines('<pmg>当前无法挑战')
            self.hunt_scene=self.hunt_due=None
            self.arena_state(db)
            packet=self.start_battle(db,opponent['monster'])
            self.combat['arena']=True
            return packet+lines('<msg(chnl:local)>'+opponent['greeting'])
        if cmd.startswith('arena reward '):
            week=week_key()
            if cmd[13:]!=week:
                return lines('<pmg>自然周已变更，请重新打开竞技场')
            if self.combat or self.state(db)['pending']:
                return lines('<pmg>当前无法领取')
            rank=self.arena_rank(db)
            count=db.execute('INSERT OR IGNORE INTO arena_weekly VALUES(?,?,?,?)',(*self.key,week,rank)).rowcount
            if not count:
                return lines('<pmg>本周奖励已领取')
            reward=next(r for r in self.arena_rules['reward_tiers'] if rank<=r['max_rank'])
            self.grant(db,reward['items'],bound=True)
            db.execute('UPDATE town_state SET silver=silver+? WHERE user=? AND slot=?',(reward['silver'],*self.key))
            return lines(f'<pmg>本周排名奖励已领取 第{rank}名')
        if cmd=='broadcast':
            enabled=self.broadcast_enabled(db)
            return lines(menu('系统广播 '+('开' if enabled else '关'), [('town broadcast toggle','切换开关')]))
        if cmd=='broadcast toggle':
            enabled=not self.broadcast_enabled(db)
            db.execute('UPDATE local_preferences SET broadcast=? WHERE user=? AND slot=?',(int(enabled),*self.key))
            self.broadcast_due=monotonic()+self.log_rules['interval_seconds'] if enabled else None
            return lines('<pmg>系统广播已'+('开启' if enabled else '关闭'))
        if cmd.startswith('chat '):
            channel=cmd[5:]
            if channel not in self.log_rules['channels']:
                return lines('<pmg>未知频道')
            recent=db.execute('SELECT text FROM local_log WHERE user=? AND slot=? AND (?=\'all\' OR channel=?) ORDER BY id DESC LIMIT ?',(*self.key,channel,channel,self.log_rules['display_limit'])).fetchall()
            return lines(*(f'<msg(chnl:local)>{r[0]}' for r in reversed(recent)),self.chat_menu(db,channel))
        if cmd.startswith('log '):
            row=db.execute('SELECT text FROM local_log WHERE user=? AND slot=? AND id=?',(*self.key,cmd[4:])).fetchone()
            return lines('<pmg>'+row[0]) if row else lines('<pmg>记录已过期')

    def settle_arena(self,db,victory):
        rule=self.arena_rules
        delta=rule['win_points'] if victory else -rule['loss_points']
        db.execute('UPDATE arena_local SET points=max(0,points+?),wins=wins+?,losses=losses+? WHERE user=? AND slot=?',
                   (delta,int(victory),int(not victory),*self.key))
        state=self.arena_state(db)
        text=f"竞技场{'胜利' if victory else '失败'} 积分{state['points']} 第{self.arena_rank(db)}名"
        return lines('<msg(chnl:local)>'+text)

    def log_event(self,db,text,channel='local'):
        # Native markup/delimiters must never become menu syntax.
        text=str(text).translate(str.maketrans({'<':'＜','>':'＞','|':'｜','[':'［',']':'］'}))
        text=''.join(c if c.isprintable() else ' ' for c in text).strip()
        maximum=self.log_rules['message_chars']
        if len(text)>maximum:
            text=text[:maximum-1]+'…'
        if not text:
            return
        db.execute('INSERT INTO local_log(user,slot,channel,text) VALUES(?,?,?,?)',(*self.key,channel,text))
        db.execute('DELETE FROM local_log WHERE user=? AND slot=? AND id NOT IN (SELECT id FROM local_log WHERE user=? AND slot=? ORDER BY id DESC LIMIT ?)',(*self.key,*self.key,self.log_rules['limit']))

    def chat_menu(self,db,channel='all',*,render=menu):
        choices=[('town chat '+k,v+'频道') for k,v in self.log_rules['channels'].items()]
        rows=db.execute('SELECT id,text FROM local_log WHERE user=? AND slot=? AND (?=\'all\' OR channel=?) ORDER BY id DESC LIMIT ?',(*self.key,channel,channel,self.log_rules['display_limit']))
        choices.extend((f'town log {r[0]}',r[1][:13]+('…' if len(r[1])>13 else '')) for r in rows)
        return render('本地日志 '+self.log_rules['channels'][channel],choices)

    def broadcast_enabled(self,db):
        db.execute('INSERT OR IGNORE INTO local_preferences VALUES(?,?,?)',(*self.key,int(self.log_rules['broadcast_default'])))
        return bool(db.execute('SELECT broadcast FROM local_preferences WHERE user=? AND slot=?',self.key).fetchone()[0])

    def schedule_broadcast(self,db):
        self.broadcast_due=monotonic()+self.log_rules['interval_seconds'] if self.broadcast_enabled(db) else None

    def broadcast_tick(self,db):
        if self.broadcast_due is None or monotonic()<self.broadcast_due:
            return b''
        if not self.game.role(db) or not self.broadcast_enabled(db):
            self.broadcast_due=None
            return b''
        self.schedule_broadcast(db)
        if self.combat or self.state(db)['pending'] or self.hunt_scene or monotonic()-self.last_request<self.log_rules['idle_seconds']:
            return b''
        templates=[r['text'] for r in self.data['broadcasts'].values() if r.get('local')]
        if not templates:
            return b''
        text=templates[self.broadcast_index%len(templates)]
        self.broadcast_index+=1
        self.log_event(db,text)
        return lines('<msg(chnl:local)>'+text)
