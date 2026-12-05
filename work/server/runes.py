"""Weapon rune sockets and repair in the same transaction as their consumables."""
import os
import secrets
from time import monotonic, time

from map_fixture import lines, menu
from rules import stats
from welfare import today

ACK = lines('<cnt>')
REPAIR_STONES = ('修复宝石(绑定)', '修复宝石')


def forge_seconds():
    try:
        return max(1, min(30, int(os.environ.get('KD_WAIT_SECONDS', 2))))
    except ValueError:
        return 2


class Runes:
    @property
    def rune_rules(self):
        return self.data['formulas']['runes']

    def equipment_row(self, db, name):
        return next((r for r in self.inventory(db) if r['item'] == name and
                     self.data['items'].get(name, {}).get('equipment')), None)

    def weapon_rows(self, db):
        return [r for r in self.inventory(db) if self.is_weapon(r['item'])]

    def rune_rows(self, db, weapon):
        return {r['socket']:r for r in db.execute(
            'SELECT * FROM weapon_runes WHERE user=? AND slot=? AND weapon=?', (*self.key, weapon))}

    def rune_attributes(self, db, weapon):
        sockets = self.rune_rows(db, weapon['item'])
        rune = sockets.get('main')
        if rune is None:
            return {}
        rule = self.rune_rules
        auxiliary = sockets.get('aux')
        value = rune['base'] * (1 + rule['level_factor'] * rune['level'] + rule['forge_factor'] * weapon['upgrade'])
        if auxiliary:
            value *= 1 + rule['aux_factor'] * (1 + auxiliary['level'])
        if rune['item'] == '符文(伤害)':
            return {'rune_damage': round(value * rule['damage_factor'])}
        return {'attack': round(value * rule['attack_factor'])}

    def rune_draw(self, db, accept):
        day = today().isoformat()
        attempts = self.activity(db, day)['draws']
        ticket = f'{day} {attempts}'
        spec = self.rune_rules
        prices = spec['draw_prices']
        price = prices[min(attempts, len(prices) - 1)]
        if not accept:
            return lines(menu(f'本次抽取需要灵魂粉末 {price}', [(f'town draw {ticket}','开始抽奖')]))
        if accept != ticket:
            return lines('<pmg>抽取价格已更新，请重新打开菜单')
        if not self.consume(db, '灵魂粉末', price):
            return lines(f'<pmg>灵魂粉末不足，需要 {price}')
        pool = spec['draw_pool']
        item = self.rng.choices(list(pool), weights=list(pool.values()), k=1)[0]
        self.grant(db, {item:1})
        db.execute('UPDATE daily_activity SET draws=draws+1 WHERE user=? AND slot=? AND day=?', (*self.key, day))
        return lines(f'<pmg>消耗灵魂粉末 {price}　获得 {item}')

    def powder(self, db, tier):
        tiers = self.rune_rules['free_powder']
        if not tier:
            return lines(menu('领取灵魂粉末', [(f'town powder {k}', f'领取 {v} 个（{k} 小时）')
                                               for k,v in tiers.items()]))
        if tier not in tiers:
            return ACK
        now = int(time())
        row = db.execute('SELECT next_at FROM powder_claims WHERE user=? AND slot=? AND tier=?',
                         (*self.key, tier)).fetchone()
        if row and row[0] > now:
            return lines(f'<pmg>灵魂粉末还需等待 {row[0]-now} 秒')
        db.execute('''INSERT INTO powder_claims VALUES(?,?,?,?)
                      ON CONFLICT(user,slot,tier) DO UPDATE SET next_at=excluded.next_at''',
                   (*self.key, tier, now + int(tier)*3600))
        self.grant(db, {'灵魂粉末':tiers[tier]})
        return lines(f'<pmg>获得灵魂粉末 ×{tiers[tier]}')

    def socket_menu(self, db, weapon, action):
        current = self.rune_rows(db, weapon)
        selected = self.equipment_row(db, weapon)
        grade = self.data['items'][weapon].get('grade') or weapon.split('.',1)[0]
        sockets = ['main','aux'] if grade in self.rune_rules['double_slot_grades'] else ['main']
        if action == 'socket':
            return lines(menu(self.item_label(selected), [
                (f'town socket {kind} {weapon}', ('主要符文' if kind=='main' else '辅助符文') + '：' +
                 (current[kind]['item'] if kind in current else '无')) for kind in sockets]))
        if action not in sockets:
            return ACK
        rune = current.get(action)
        if rune:
            actions = [('view','查看符文'),('strengthen','强化符文'),('unmount','卸除符文')]
            if action == 'main':
                actions.extend([('charge','充能'),('charge-advanced','高级充能')])
            return lines(menu(rune['item'], [(f'town runeop {op} {action} {weapon}', label) for op,label in actions]))
        runes = self.rune_rules['socket_items']
        choices = [
            (f"town runeop mount:{row['item']} {action} {weapon}", self.item_label(row))
            for row in self.inventory(db) if runes.get(row['item']) == action]
        return lines(menu('选择要镶嵌的符文', choices)) if choices else lines('<pmg>当前没有可用于该槽位的符文')

    def rune_operation(self, db, op, slot, weapon):
        gear = self.equipment_row(db, weapon)
        if gear is None or not self.is_weapon(weapon):
            return ACK
        grade = self.data['items'][weapon].get('grade') or weapon.split('.',1)[0]
        if slot != 'main' and (slot != 'aux' or grade not in self.rune_rules['double_slot_grades']):
            return lines('<pmg>此武器只能使用主要符文')
        current = self.rune_rows(db, weapon).get(slot)
        if op == 'view' and current:
            return lines(f"<pmg>{current['item']} (绑定)　等级 +{current['level']}　基础值 {current['base']}")
        if gear['equipped']:
            return lines('<pmg>穿在身上的装备不能镶嵌或调整符文，请先卸除该装备！')
        if gear['damaged']:
            return lines('<pmg>装备已损坏，请先使用修复宝石')
        key = (*self.key, weapon, slot)
        rule = self.rune_rules
        if op.startswith('mount:'):
            item = op.removeprefix('mount:')
            if current or rule['socket_items'].get(item) != slot or not self.consume(db, item):
                return lines('<pmg>此槽位已有符文或背包没有可用符文')
            previous = db.execute('SELECT id,base,level FROM loose_runes WHERE user=? AND slot=? AND item=? ORDER BY id LIMIT 1',
                                  (*self.key, item)).fetchone()
            base, level = rule['default_value'], 0
            if previous:
                base, level = previous['base'], previous['level']
                db.execute('DELETE FROM loose_runes WHERE id=?', (previous['id'],))
            db.execute('INSERT INTO weapon_runes(user,slot,weapon,socket,item,base,level) VALUES(?,?,?,?,?,?,?)',
                       (*key, item, base, level))
            return lines(f'<pmg>镶嵌成功　{item} (绑定)')
        if current is None:
            return lines('<pmg>此槽位未镶嵌符文')
        if op == 'unmount':
            db.execute('DELETE FROM weapon_runes WHERE user=? AND slot=? AND weapon=? AND socket=?', key)
            # Store the actual rune and its progress for a later remount.
            db.execute('INSERT INTO loose_runes(user,slot,item,base,level) VALUES(?,?,?,?,?)',
                       (*self.key, current['item'], current['base'], current['level']))
            self.grant(db, {current['item']:1}, bound=True)
            return lines('<pmg>已卸除符文')
        if op == 'strengthen':
            if not self.consume(db, '符文强化石', rule['strengthen_cost']):
                return lines('<pmg>符文强化石不足')
            db.execute('UPDATE weapon_runes SET level=level+1 WHERE user=? AND slot=? AND weapon=? AND socket=?', key)
            return lines(f"<pmg>符文强化成功　等级 +{current['level']+1}")
        if op in ('charge','charge-advanced') and slot == 'main':
            stone = '高级符文充能石' if op == 'charge-advanced' else '符文充能石'
            if not self.consume(db, stone):
                return lines('<pmg>'+stone+'不足')
            value = self.rng.randint(*rule['charge'][stone])
            db.execute('UPDATE weapon_runes SET base=? WHERE user=? AND slot=? AND weapon=? AND socket=?', (value,*key))
            return lines(f'<pmg>符文充能完成　基础值 {value}')
        return ACK

    def rune_targets(self, db, item):
        slots = self.rune_rules['socket_items']
        if item not in slots or not self.has_items(db, {item:1}):
            return lines('<pmg>没有可用的符文')
        slot = slots[item]
        choices = []
        for row in self.weapon_rows(db):
            name = row['item']
            grade = self.data['items'][name].get('grade') or name.split('.',1)[0]
            if slot != 'main' and grade not in self.rune_rules['double_slot_grades']:
                continue
            choices.append((f'town runeop mount:{item} {slot} {name}', self.item_label(row)))
        return lines(menu('选择要镶嵌的武器', choices)) if choices else lines('<pmg>没有适用的武器')

    def rune_action(self, db, cmd):
        action, _, value = cmd.partition(' ')
        if action == 'rune':
            if value == 'gear':
                choices = [(f"town socket socket {r['item']}", self.item_label(r)) for r in self.weapon_rows(db)]
                return lines(menu('装备中的符文', choices)) if choices else lines('<pmg>没有可查看的武器')
            if value == 'inventory':
                choices = [(f"town rune select {r['item']}", self.item_label(r))
                           for r in self.inventory(db) if r['item'] in self.rune_rules['socket_items']]
                return lines(menu('未镶嵌的符文', choices)) if choices else lines('<pmg>没有未镶嵌的符文')
            if value.startswith('select '):
                return self.rune_targets(db, value[7:])
            if value == 'help':
                return lines('<pmg>普通武器仅可用主要符文。圣品和绝世可额外使用辅助符文。符文强化不会失败。')
            return lines(menu('武器符文', [('town draw','抽取符文'), ('town rune gear','装备中的符文'),
                                          ('town rune inventory','未镶嵌的符文'), ('town rune help','武器符文说明')]))
        if action == 'draw':
            return self.rune_draw(db, value)
        if action == 'powder':
            return self.powder(db, value)
        if action == 'upgrade':
            gear, _, _, error = self.forge_target(db, value)
            return error if error else self.forge_wait(db, 'upgrade', gear)
        if action == 'forge':
            phase, _, token = value.partition(' ')
            return self.forge_callback(db, phase, token)
        if action == 'socket':
            slot, _, weapon = value.partition(' ')
            if self.is_weapon(weapon) and self.equipment_row(db, weapon):
                return self.socket_menu(db, weapon, slot)
        if action == 'runeop':
            parts = value.split(' ',2)
            if len(parts) == 3:
                return self.rune_operation(db, *parts)
        if action == 'repair':
            stone, _, name = value.partition(' ')
            return self.repair(db, stone, name)
        return ACK

    def forge_target(self, db, name):
        choices = self.weapon_rows(db)
        gear = (self.equipment_row(db, name) if name else
                next((r for r in choices if r['equipped']), choices[0] if choices else None))
        if gear is None:
            return None, None, None, lines('<pmg>没有可强化的装备')
        if gear['damaged']:
            return None, None, None, lines('<pmg>装备已损坏，请先使用修复宝石')
        initial, extra = (self.data['formulas'][k] for k in ('town','forge_extra'))
        rank = gear['upgrade']
        split = len(initial['upgrade_chance'])
        chances = initial['upgrade_chance'] + extra['chances']
        stage = (initial['upgrade_item'], initial['upgrade_cost']) if rank < split else (extra['item'], extra['cost'])
        if rank >= len(chances) or not self.has_items(db, {stage[0]: stage[1]}):
            return None, None, None, lines('<pmg>强化材料不足或已达本篇上限')
        return gear, stage, chances[rank], None

    def forge_token(self, db, phase, gear, stone='', ready=0):
        token = secrets.token_hex(16)
        db.execute('''INSERT INTO forge_pending(user,slot,token,session,phase,item,rank,stone,ready)
                      VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(user,slot) DO UPDATE SET
                      token=excluded.token, session=excluded.session, phase=excluded.phase,
                      item=excluded.item, rank=excluded.rank, stone=excluded.stone, ready=excluded.ready''',
                   (*self.key, token, self.native_session, phase, gear['item'], gear['upgrade'], stone, ready))
        return token

    def forge_wait(self, db, phase, gear, stone=''):
        if self.combat:
            return lines('<pmg>战斗中无法强化或修复装备')
        seconds = forge_seconds()
        token = self.forge_token(db, phase, gear, stone, monotonic() + seconds)
        label = '强化' if phase == 'upgrade' else '修复'
        return lines(f'<r>wait {seconds},town forge finish {token},{label}中　剩余 * 秒')

    def forge_callback(self, db, command, token):
        pending = db.execute('SELECT * FROM forge_pending WHERE user=? AND slot=? AND token=? AND session=?',
                             (*self.key, token, self.native_session)).fetchone()
        if not pending:
            return ACK
        confirm = pending['phase'] == 'confirm'
        if (command not in ('repair', 'cancel') if confirm else command != 'finish'):
            return ACK
        if not confirm and monotonic() < pending['ready']:
            return ACK
        db.execute('DELETE FROM forge_pending WHERE user=? AND slot=?', self.key)
        if command == 'cancel':
            return ACK
        gear = self.equipment_row(db, pending['item'])
        if self.combat or not gear or gear['upgrade'] != pending['rank'] or bool(gear['damaged']) != (pending['phase'] != 'upgrade'):
            return lines('<pmg>装备状态已变化，请重试')
        if confirm:
            stone = next((stone for stone in REPAIR_STONES if self.has_items(db, {stone: 1})), REPAIR_STONES[-1])
            return self.repair(db, stone, gear['item'])
        if pending['phase'] == 'repair':
            if not self.consume(db, pending['stone']):
                return lines('<pmg>修复宝石不足')
            db.execute('UPDATE inventory SET damaged=0 WHERE user=? AND slot=? AND item=?', (*self.key, gear['item']))
            return lines(f'<pmg>{gear["item"]} 修复完成')
        return self.forge_equipment(db, gear['item'])

    def forge_equipment(self, db, name):
        gear, stage, chance, error = self.forge_target(db, name)
        if error:
            return error
        if not self.consume(db, *stage):
            return lines('<pmg>强化材料不足或已达本篇上限')
        rank = gear['upgrade']
        if chance >= 1 or self.rng.random() < chance:
            db.execute('UPDATE inventory SET upgrade=upgrade+1 WHERE user=? AND slot=? AND item=?',
                       (*self.key, gear['item']))
            xp = self.game.role(db)['xp']
            base = stats(xp)['attack']
            before, after = [stats(xp, (gear['item'],), value if self.is_weapon(name) else 0)['attack'] - base
                             for value in (rank, rank + 1)]
            return lines(f'<pmg(t:l)>强化成功\x1d{name}\x1a星级 +{rank} → +{rank + 1}'
                         f'\x1a装备攻击 {before:g} → {after:g}')
        db.execute('UPDATE inventory SET damaged=1,equipped=0 WHERE user=? AND slot=? AND item=?',
                   (*self.key, gear['item']))
        token = self.forge_token(db, 'confirm', gear)
        return lines(f'<pmg(t:l)(c:[~town forge repair {token}]修复|[~town forge cancel {token}]取消)>'
                     f'强化失败　装备已损坏\x1d{name}\x1a星级 +{rank}\x1a是否使用修复宝石？')

    def repair(self, db, stone, name):
        if stone not in REPAIR_STONES or not self.has_items(db,{stone:1}):
            return lines('<pmg>修复宝石不足')
        if not name:
            damaged = [(f"town repair {stone} {r['item']}", self.item_label(r))
                       for r in self.inventory(db) if r['damaged']]
            return lines(menu('选择要修复的装备', damaged)) if damaged else lines('<pmg>没有需要修复的装备')
        gear = self.equipment_row(db, name)
        if not gear or not gear['damaged']:
            return lines('<pmg>该装备无需修复')
        return self.forge_wait(db, 'repair', gear, stone)
