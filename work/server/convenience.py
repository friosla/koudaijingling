"""Local encounters, healing and quick sales."""
from math import ceil
import re
from time import monotonic

from map_fixture import SELL_LIMIT, lines, menu, sell_panel

VITALS = ('hp_spent', 'energy_spent', 'pet_hp_spent', 'pet_energy_spent')


class Convenience:
    @property
    def convenience(self):
        return self.data['formulas']['convenience']

    def encounter_config(self, scene):
        m = self.data['maps'][scene]
        if m.get('encounters'):
            return {'pool':m['encounters'], 'steps':m['encounter_steps']}
        return self.data['formulas']['chapter_routing']['encounters'].get(scene)

    def toggle_hunt(self, db):
        if self.hunt_scene is not None:
            self.hunt_scene = self.hunt_due = None
            return lines('<pmg>挂机功能已关闭~')
        scene = self.game.role(db)['scene']
        if not self.encounter_config(scene):
            return lines('<pmg>请在野外怪区开启原地挂机')
        boss = self.data['maps'][scene].get('hunt_boss')
        if boss:
            return lines(menu('选择对手', [
                (f'town hunt {scene} wild', '与野怪战斗'),
                (f'town hunt {scene} boss', '挑战' + self.data['monsters'][boss]['name']),
            ]))
        return self.begin_hunt(scene)

    def begin_hunt(self, scene):
        self.hunt_scene = scene
        self.schedule_hunt()
        return lines('<pmg>原地挂机已开启')

    def select_hunt(self, db, scene, choice):
        if (scene != self.game.role(db)['scene'] or not self.encounter_config(scene)
                or self.hunt_scene is not None or self.combat or self.state(db)['pending']):
            return lines('<cnt>')
        boss = self.data['maps'][scene].get('hunt_boss')
        if boss and choice == 'wild':
            return self.begin_hunt(scene)
        if boss and choice == 'boss':
            return self.start_battle(db, boss)
        return lines('<cnt>')

    def schedule_hunt(self):
        self.hunt_due = monotonic() + self.convenience['autohunt_seconds']

    def stop_hunt_on_move(self, scene):
        if self.hunt_scene is None or self.hunt_scene == scene:
            return b''
        self.hunt_scene = self.hunt_due = None
        return lines('<pmg>由于您切换了地图，挂机功能停止，需要的时候您可以按3 5重新开启挂机功能')

    def hunt_tick(self, db):
        role = self.game.role(db)
        if not role:
            self.hunt_scene = self.hunt_due = None
            return b''
        stopped = self.stop_hunt_on_move(role['scene'])
        if stopped or not self.hunt_scene or monotonic() < self.hunt_due:
            return stopped
        self.schedule_hunt()
        if self.combat or self.state(db)['pending']:
            return b''
        db.execute('UPDATE town_state SET steps=steps+? WHERE user=? AND slot=?',
                   (self.encounter_steps(role['scene']), *self.key))
        return self.start_battle(db, self.wild_monster(db)) + self.fight(db, 'f9')

    def encounter_steps(self, scene):
        return self.encounter_config(scene)['steps']

    def vitals(self, db, pet):
        state = self.state(db)
        rule = self.convenience
        player = self.attributes(db)
        stats = self.pet_attributes(pet) if pet else {}
        pet_spent = (pet['hp_spent'], pet['energy_spent']) if pet and pet['id'] else (
            tuple(state[k] for k in VITALS[2:]) if pet else (0, 0))
        spent = tuple(state[k] for k in VITALS[:2]) + pet_spent
        return (int(player['hp']), rule['energy'] + player.get('mana', 0),
                int(stats.get('hp', 0)), int(stats.get('mana', 0))), spent

    def set_vitals(self, db, missing, pet_id):
        db.execute('UPDATE town_state SET hp_spent=?,energy_spent=? WHERE user=? AND slot=?',
                   (*missing[:2], *self.key))
        if pet_id == 0 and self.owned_pet(db, 0):
            db.execute('UPDATE town_state SET pet_hp_spent=?,pet_energy_spent=? WHERE user=? AND slot=?',
                       (*missing[2:], *self.key))
        elif pet_id > 0 and (pet := self.owned_pet(db, pet_id)):
            self.pet_update(db, pet, hp_spent=missing[2], energy_spent=missing[3])

    def restore_vitals(self, db, pet_id):
        self.set_vitals(db, (0, 0, 0, 0), pet_id)

    def heal(self, db):
        pet = self.active_pet(db)
        maxima, spent = self.vitals(db, pet)
        missing = [min(limit, deficit) for limit, deficit in zip(maxima, spent)]
        merc = self.active_mercenary(db)
        merc_hp = merc_mana = 0
        if merc:
            stats = self.mercenary_stats(merc)
            merc_hp = min(stats['hp'], merc['hp_spent'])
            merc_mana = min(stats['mana'], merc['mana_spent'])
        if not any(missing) and not (merc_hp or merc_mana):
            if merc:
                return lines('<pmg>人物、宠物和佣兵状态全满，无需补血')
            return lines('<pmg>人物和宠物状态全满，无需补血')
        rate = self.convenience['healing']
        amount = ceil((missing[0]+missing[2]+merc_hp)*rate['hp'] + (missing[1]+missing[3]+merc_mana)*rate['energy'])
        payment = self.spend_silver(db, amount)
        if payment is None:
            return lines(f'<pmg>银币不足，快速补血需要 {amount} 银币')
        self.restore_vitals(db, pet['id'] if pet else -1)
        extra = ''
        if merc:
            db.execute('UPDATE hired_mercenaries SET hp_spent=0,mana_spent=0 WHERE id=?', (merc['id'],))
            extra = f'　佣兵恢复生命 {merc_hp} / 法力 {merc_mana}'
        return lines(f'<pmg>扣费 {amount}（赠送银 {payment[0]}，银币 {payment[1]}）'
                     f'　人物恢复生命 {missing[0]} / 精力 {missing[1]}'
                     f'　宠物恢复生命 {missing[2]} / 精力 {missing[3]}'+extra)

    def settle_vitals(self, db, battle):
        missing = (battle['maxima'][0]-int(max(1,battle['hp'])), battle['maxima'][1]-battle['energy'],
                   battle['maxima'][2]-battle['pet_hp'], battle['maxima'][3]-battle['pet_energy'])
        pet_id = battle['pet_id']
        self.set_vitals(db, missing, pet_id)
        orbs = self.convenience['orb_capacity']
        orb = next((r for r in self.inventory(db) if r['equipped'] and r['item'] in orbs), None)
        if orb is None or not any(missing):
            return
        total = orb['orb_spent'] + sum(missing)
        if total < orbs[orb['item']]:
            db.execute('UPDATE inventory SET orb_spent=? WHERE user=? AND slot=? AND item=?', (total,*self.key,orb['item']))
            self.restore_vitals(db, pet_id)
            return
        self.consume(db, orb['item'])
        db.execute('UPDATE inventory SET equipped=0,orb_spent=0 WHERE user=? AND slot=? AND item=?', (*self.key,orb['item']))
        self.grant(db, {'用光的生命球':1}, bound=bool(orb['bound_qty']))
        if total == orbs[orb['item']]:
            self.restore_vitals(db, pet_id)
        else:
            remainder = total - orbs[orb['item']]
            remaining = []
            for deficit in missing:
                remaining.append(min(deficit, remainder))
                remainder -= remaining[-1]
            self.set_vitals(db, remaining, pet_id)

    def sale(self, db, category):
        categories = self.convenience['sale_categories']
        if not category:
            return lines(menu('快速出售背包里的杂物', [(f'town sell {k}',v) for k,v in categories.items()]))
        if category not in categories:
            return lines('<cnt>')
        total = 0
        detail = []
        for row in self.inventory(db):
            name = row['item']
            info = self.data['items'].get(name, {})
            free = row['qty'] - row['bound_qty']
            if not free or row['equipped'] or info.get('sale') != category:
                continue
            revenue = free * info['sale_price']
            db.execute('UPDATE inventory SET qty=qty-? WHERE user=? AND slot=? AND item=?', (free, *self.key, name))
            detail.append(f'{name} ×{free}（{revenue}）')
            total += revenue
        if not detail:
            return lines('<pmg>没有可出售的此类杂物')
        db.execute('UPDATE town_state SET silver=silver+? WHERE user=? AND slot=?', (total,*self.key))
        return lines(f'<pmg>{"、".join(detail)}　获得银币 {total}')

    def sale_rows(self, db):
        inventory = {row['item']: row for row in self.inventory(db)}
        for identity, (name, spec) in enumerate(sorted(self.data['items'].items()), 1):
            row = inventory.get(name)
            if row and not row['equipped'] and spec.get('sale') and spec['sale_price'] > 0:
                yield identity, row, spec['sale_price']

    def native_sale(self, db):
        panel = sell_panel('批量出售', (
            (identity, f"{row['item']} ×{row['qty'] - row['bound_qty']}（{price} 银币/件）")
            for identity, row, price in self.sale_rows(db) if row['qty'] > row['bound_qty']))
        # Unlike <menu>, the <sell> branch leaves Heart's request wait flag set (OO0O.java:304–313,331–349).
        return lines(panel, '<cnt>') if panel.startswith('<sell') else lines(panel)

    def batch_sale(self, db, payload):
        # OO0O00.java:137–175 submits ID,quantity pairs without a trailing semicolon.
        pairs = payload.split(';', SELL_LIMIT)
        if len(pairs) > SELL_LIMIT or any(not re.fullmatch(r'[1-9][0-9]{0,9},(?:-1|[1-9][0-9]{0,9})',
                                                           pair) for pair in pairs):
            return lines('<pmg>出售清单格式不正确')
        requested = [tuple(map(int, pair.split(','))) for pair in pairs]
        if len({identity for identity, _ in requested}) != len(requested):
            return lines('<pmg>出售清单包含重复物品')
        available = {identity: (row, price) for identity, row, price in self.sale_rows(db)}
        sales = []
        for identity, quantity in requested:
            if identity not in available:
                return lines('<pmg>清单包含不属于当前角色或不可出售的物品')
            row, price = available[identity]
            free = row['qty'] - row['bound_qty']
            if free == 0:
                return lines('<pmg>绑定物品不可出售')
            quantity = free if quantity == -1 else quantity
            if quantity > free:
                return lines('<pmg>出售数量超过非绑定库存')
            sales.append((row['item'], quantity, price * quantity))
        # Game.dispatch already holds Save.transaction's BEGIN IMMEDIATE for this request.
        total = sum(revenue for _, _, revenue in sales)
        if total > 2**63 - 1 - self.state(db)['silver']:
            return lines('<pmg>结算金额超出上限')
        db.executemany('UPDATE inventory SET qty=qty-? WHERE user=? AND slot=? AND item=?',
                       [(quantity, *self.key, item) for item, quantity, _ in sales])
        db.execute('UPDATE town_state SET silver=silver+? WHERE user=? AND slot=?', (total, *self.key))
        return lines(f'<pmg>已出售 {len(sales)} 种共 {sum(qty for _, qty, _ in sales)} 件物品，获得银币 {total}')
