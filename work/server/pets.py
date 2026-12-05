"""Owned pets, allocation, skill slots and the selected companion."""
import json
import re
from decimal import Decimal

from map_fixture import add_points, lines, menu
from pet_advanced import PetAdvanced, pet_identity
from rules import pet_attack


class Pets(PetAdvanced):
    @property
    def pet_rules(self):
        return self.data['formulas']['pet_growth']

    def owned_pet(self, db, identity):
        if identity == 0:
            row = db.execute('SELECT * FROM pet_state WHERE user=? AND slot=?', self.key).fetchone()
            if row:
                name, species = row['name'], 'pig'
        else:
            row = db.execute('SELECT * FROM captured_pets WHERE user=? AND slot=? AND id=?',
                             (*self.key, identity)).fetchone()
            if row:
                species = row['species']
                name = self.data['pets'][species]['name']
        if row:
            return dict(row, id=identity, name=name, species=species,
                        qualities=json.loads(row['qualities']) or self.pet_rules['default_qualities'],
                        skills=json.loads(row['skills']))

    def pet_ids(self, db):
        initial = [0] if self.owned_pet(db, 0) else []
        return initial + [row[0] for row in db.execute(
            'SELECT id FROM captured_pets WHERE user=? AND slot=? ORDER BY id', self.key)]

    def active_pet(self, db):
        selected = db.execute('SELECT pet FROM pet_selection WHERE user=? AND slot=?', self.key).fetchone()
        identity = selected[0] if selected else 0
        return self.owned_pet(db, identity) if identity is not None else None

    def pet_update(self, db, pet, **fields):
        identity = pet['id']
        table, condition, key = ('captured_pets', ' AND id=?', (*self.key, identity)) if identity else (
            'pet_state', '', self.key)
        db.execute(f"UPDATE {table} SET " + ','.join(f'{field}=?' for field in fields)
                   + ' WHERE user=? AND slot=?' + condition, (*fields.values(), *key))

    def pet_progress(self, pet):
        rule = self.pet_rules
        levels_gained = pet['xp'] // rule['xp_per_level']
        allocated = json.loads(pet['allocated'])
        return (rule['starting_level'] + levels_gained,
                levels_gained * rule['points_per_level'] - sum(allocated.values()), allocated)

    def pet_slots(self, pet):
        rule = self.pet_rules
        passive = json.loads(pet['passive_slots']) if pet['passive_slots'] is not None else pet['skills'][:rule['passive_slots']]
        natural = self.data['pets'][pet['species']].get('natural_skill', rule['default_natural_skill'])
        return passive, natural

    def pet_attributes(self, pet):
        rule = self.pet_rules
        spec = self.data['pets'][pet['species']]
        values = dict(hp=spec.get('hp', self.data['pets']['pig']['hp']), attack=pet_attack(pet['xp']),
                      mana=self.convenience['pet_energy'], speed=0, defense=0)
        _, _, allocated = self.pet_progress(pet)
        per_point = sum(pet['qualities'].values()) * Decimal(rule['quality_factor'])
        for attr, points in allocated.items():
            values[attr] += float(points * per_point)
        passive, _ = self.pet_slots(pet)
        for skill in passive:
            for attr, amount in rule['skills'].get(skill, {}).get('bonus', {}).items():
                values[attr] += amount
        return values

    def select_pet(self, db, identity):
        db.execute('''INSERT INTO pet_selection(user,slot,pet) VALUES(?,?,?)
                      ON CONFLICT(user,slot) DO UPDATE SET pet=excluded.pet''', (*self.key, identity))

    def pet_panel(self, db, pet):
        level, remaining, _ = self.pet_progress(pet)
        active = self.active_pet(db)
        identity = pet['id']
        prefix = f'town pet {identity} '
        status = '出战' if active and active['id'] == identity else '休息'
        summary = f"Lv.{level} {status} 经验 {pet['xp']}　可用点 {remaining}"
        return lines(menu(pet['name'], [
            (prefix+'attr', '属性与自由加点'), (prefix+'skills', '技能槽'),
            (prefix+'recall', '收回') if status == '出战' else (prefix+'deploy', '出战'),
            (prefix+'release', '放生'),
            *([('town rename', '使用宠物命名卡')] if not identity else []),
            (prefix+'wash', '资质洗练'),
        ], details=[summary]), '<cnt>')

    def pet_allocation_panel(self, db, pet):
        level, remaining, allocated = self.pet_progress(pet)
        attrs = self.pet_attributes(pet)
        qualities = sum(pet['qualities'].values())
        token = self.set_pet_pending(db, 'allocate', pet=pet['id'], session=self.native_session,
                                     allocated=allocated)
        return lines(add_points(f'town pet allocate {token}', remaining, '宠物属性',
                                f'Lv.{level} 可用点 {remaining}\x1a总资质 {qualities}',
                                [(allocated.get(key, 0), f'{label} {attrs[key]:g}',
                                  f'已加 {allocated.get(key, 0)} 点', not self.combat)
                                 for key, label in self.pet_rules['stats'].items()]), '<cnt>')

    def cancel_pet_allocation(self, db):
        db.execute("DELETE FROM pet_pending WHERE user=? AND slot=? AND kind='allocate' "
                   "AND json_extract(payload,'$.session')=?", (*self.key, self.native_session))
        return lines('<cnt>')

    def allocate_pet(self, db, args):
        if not args:
            return lines('<cnt>')
        token, *values = args
        pending = db.execute("SELECT payload FROM pet_pending WHERE user=? AND slot=? AND token=? "
                             "AND kind='allocate'", (*self.key, token)).fetchone()
        if not pending:
            return lines('<cnt>')
        payload = json.loads(pending['payload'])
        if payload['session'] != self.native_session:
            return lines('<cnt>')
        self.clear_pet_pending(db)
        labels = self.pet_rules['stats']
        if self.combat or len(values) != 1 or not re.fullmatch(r'(?:[0-9]{1,20},){5}', values[0]):
            return lines('<cnt>')
        pet = self.owned_pet(db, payload['pet'])
        if pet is None:
            return lines('<cnt>')
        _, remaining, allocated = self.pet_progress(pet)
        deltas = [int(value) for value in values[0][:-1].split(',')]
        if allocated != payload['allocated'] or sum(deltas) > remaining:
            return lines('<cnt>')
        if not any(deltas):
            return lines('<cnt>')
        for stat, delta in zip(labels, deltas, strict=True):
            if delta:
                allocated[stat] = allocated.get(stat, 0) + delta
        self.pet_update(db, pet, allocated=json.dumps(allocated))
        return self.pet_allocation_panel(db, self.owned_pet(db, pet['id']))

    def pet_action(self, db, cmd):
        if cmd == 'pets':
            active = self.active_pet(db)
            choices = []
            for identity in self.pet_ids(db):
                pet = self.owned_pet(db, identity)
                status = '（出战）' if active and active['id'] == identity else ''
                choices.append((f'town pet {identity}', pet['name']+status))
            if choices:
                choices.append(('town pet fusion', '宠物合宠'))
            return lines(menu('宠物指令', choices)) if choices else lines('<pmg>尚无宠物')
        identity, *op = cmd[4:].split() or ['']
        if identity == 'allocate':
            return self.allocate_pet(db, op)
        if identity in ('fusion', 'confirm', 'cancel', 'replace'):
            return self.pet_advanced_action(db, identity, op)
        identity = pet_identity(identity)
        if identity is None:
            return lines('<cnt>')
        pet = self.owned_pet(db, identity)
        if pet is None:
            return lines('<pmg>未持有这只宠物')
        identity = pet['id']
        prefix = f'town pet {identity} '
        action = op[0] if op else ''
        if not action:
            return self.pet_panel(db, pet)
        if self.combat and action not in ('attr', 'skills'):
            return lines('<pmg>战斗中无法更改宠物')
        if action == 'wash':
            return self.pet_wash(db, pet, op[1:])
        if action == 'book':
            return self.pet_book(db, pet, op[1:])
        _, remaining, allocated = self.pet_progress(pet)
        labels = self.pet_rules['stats']
        if action == 'attr':
            return self.pet_allocation_panel(db, pet)
        if action == 'add' and len(op) == 2 and op[1] in labels:
            if remaining <= 0:
                return lines('<pmg>自由属性点不足')
            attr = op[1]
            allocated[attr] = allocated.get(attr, 0) + 1
            self.pet_update(db, pet, allocated=json.dumps(allocated))
            return self.pet_action(db, f'pet {identity} attr')
        if action == 'release':
            return lines(menu('确认放生 '+pet['name'], [(prefix+'release-confirm', '确认放生')]))
        if action in ('deploy', 'recall', 'release-confirm'):
            active = self.active_pet(db)
            if action == 'deploy':
                self.select_pet(db, identity)
            elif active and active['id'] == identity:
                self.select_pet(db, None)
            if action == 'release-confirm':
                self.delete_pet(db, identity)
            return self.scene(db) + lines('<pmg>' + {'deploy': '宠物已出战', 'recall': '宠物已收回',
                                                     'release-confirm': '宠物已放生'}[action])
        passive, natural = self.pet_slots(pet)
        if action == 'skills':
            label = self.pet_rules['skills'][natural]['label']
            flag = '（挂机技）' if pet['auto_skill'] == natural else ''
            choices = [(prefix+'auto', '天生技 '+label+flag)]
            choices.extend((prefix+f'passive {i}', ('已装 ' if s in passive else '未装 ')+self.pet_skill_label(s))
                           for i, s in enumerate(pet['skills']))
            choices.append((prefix+'book', '学习技能书'))
            return lines(menu('技能槽 · 选择切换', choices))
        if action == 'auto':
            self.pet_update(db, pet, auto_skill=None if pet['auto_skill'] == natural else natural)
            return self.pet_action(db, f'pet {identity} skills')
        if action == 'passive' and len(op) == 2 and op[1].isascii() and op[1].isdecimal() and len(op[1]) <= 3:
            index = int(op[1])
            if index < len(pet['skills']):
                skill = pet['skills'][index]
                if skill in passive:
                    passive.remove(skill)
                elif len(passive) < self.pet_rules['passive_slots']:
                    passive.append(skill)
                else:
                    return lines('<pmg>普通被动技能槽已满')
                self.pet_update(db, pet, passive_slots=json.dumps(passive, ensure_ascii=False))
                return self.pet_action(db, f'pet {identity} skills')
        return lines('<cnt>')

    def delete_pet(self, db, identity):
        if identity:
            db.execute('DELETE FROM captured_pets WHERE user=? AND slot=? AND id=?', (*self.key, identity))
        else:
            db.execute('DELETE FROM pet_state WHERE user=? AND slot=?', self.key)
            db.execute('DELETE FROM inventory WHERE user=? AND slot=? AND item=?',
                       (*self.key, self.data['pets']['pig']['name']))
            db.execute('UPDATE town_state SET pet_hp_spent=0,pet_energy_spent=0 WHERE user=? AND slot=?', self.key)
