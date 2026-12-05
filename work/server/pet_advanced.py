"""Data-driven pet training using the role's request transaction."""
import json
import secrets

from map_fixture import lines, menu


def pet_identity(value):
    if value.isascii() and value.isdecimal() and len(value) <= 19 and int(value) < 2**63:
        return int(value)
    return None


class PetAdvanced:
    @property
    def pet_training(self):
        return self.data['formulas']['pet_training']

    def pet_skill_label(self, skill):
        return self.pet_rules['skills'].get(skill, {}).get('label', skill)

    def clear_pet_pending(self, db):
        db.execute('DELETE FROM pet_pending WHERE user=? AND slot=?', self.key)

    def set_pet_pending(self, db, kind, **payload):
        token = secrets.token_hex(16)
        db.execute('''INSERT INTO pet_pending(user,slot,token,kind,payload) VALUES(?,?,?,?,?)
                      ON CONFLICT(user,slot) DO UPDATE SET token=excluded.token,
                      kind=excluded.kind,payload=excluded.payload''',
                   (*self.key, token, kind, json.dumps(payload, ensure_ascii=False)))
        return token

    def pet_advanced_action(self, db, action, args):
        if self.combat:
            return lines('<pmg>战斗中无法更改宠物')
        if action == 'fusion':
            return self.pet_fusion(db, args)
        if not args:
            return lines('<pmg>请重新确认')
        token, *selection = args
        pending = db.execute('SELECT kind,payload FROM pet_pending WHERE user=? AND slot=? AND token=?',
                             (*self.key, token)).fetchone()
        if not pending:
            return lines('<pmg>请重新确认')
        kind, payload = pending['kind'], json.loads(pending['payload'])
        self.clear_pet_pending(db)
        if action == 'cancel':
            return lines('<pmg>已保留旧资质' if kind == 'wash' else '<pmg>已取消')
        pet = self.owned_pet(db, payload['pet'])
        if not pet:
            return lines('<pmg>未持有这只宠物')
        if action == 'replace' and kind == 'book' and len(selection) == 1:
            index = pet_identity(selection[0])
            if index is not None and index < len(payload['skills']) and pet['skills'] == payload['skills']:
                return self.learn_pet_book(db, pet, payload['book'], pet['skills'][index])
        if action == 'confirm' and not selection:
            if kind == 'roll':
                return self.roll_pet_qualities(db, pet)
            if kind == 'wash':
                self.pet_update(db, pet, qualities=json.dumps(payload['qualities'], ensure_ascii=False))
                return lines('<pmg>已保留新资质') + self.pet_action(db, f'pet {pet["id"]} attr')
            if kind == 'fusion':
                return self.fuse_pets(db, pet, payload['donor'])
        return lines('<pmg>请重新确认')

    def pet_cost_label(self, cost):
        parts = [f'{item} ×{qty}' for item, qty in cost['items'].items()]
        if cost['silver']:
            parts.append(f'{cost["silver"]} 银币')
        return '消耗 ' + '、'.join(parts) if parts else '免费'

    def pay_pet_cost(self, db, cost):
        for item, qty in cost['items'].items():
            if not self.has_items(db, {item: qty}):
                return lines(f'<pmg>{item}不足')
        if cost['silver'] and self.spend_silver(db, cost['silver']) is None:
            return lines('<pmg>银币不足')
        for item, qty in cost['items'].items():
            self.consume(db, item, qty)
        return None

    def pet_wash(self, db, pet, args):
        if args:
            return lines('<cnt>')
        token = self.set_pet_pending(db, 'roll', pet=pet['id'])
        return lines(menu('资质洗练', [
            (f'town pet confirm {token}', '开始洗练'),
            (f'town pet cancel {token}', '取消'),
        ], details=[self.pet_cost_label(self.pet_training['wash']['cost'])]))

    def roll_pet_qualities(self, db, pet):
        rule = self.pet_training['wash']
        if error := self.pay_pet_cost(db, rule['cost']):
            return error
        old = pet['qualities']
        rolled = {stat: self.rng.randint(*bounds) for stat, bounds in rule['ranges'].items()}
        token = self.set_pet_pending(db, 'wash', pet=pet['id'], qualities=rolled)
        total = f'总资质 {sum(old.values())} → {sum(rolled.values())}'
        details = [f'{stat} {old.get(stat, 0)} → {value}' for stat, value in rolled.items()]
        return lines(menu('资质洗练预览', [
            (f'town pet confirm {token}', '保留新资质'),
            (f'town pet cancel {token}', '放弃，保留旧资质'),
        ], details=[total, *details]))

    def pet_book(self, db, pet, args):
        books = self.pet_training['books']
        if not args:
            return lines(menu('学习技能书', [
                (f'town pet {pet["id"]} book {code}', book['item'])
                for code, book in books.items()
            ]))
        if len(args) != 1 or args[0] not in books:
            return lines('<pmg>没有对应技能书')
        return self.learn_pet_book(db, pet, args[0])

    def learn_pet_book(self, db, pet, code, forgotten=None):
        book = self.pet_training['books'][code]
        skill = book['skill']
        skills = pet['skills'].copy()
        if skill in skills or skill == self.pet_slots(pet)[1]:
            return lines('<pmg>已学会这个技能')
        if not self.has_items(db, {book['item']: 1}):
            return lines(f'<pmg>{book["item"]}不足')
        if forgotten is None and len(skills) >= self.pet_training['skill_limit']:
            token = self.set_pet_pending(db, 'book', pet=pet['id'], book=code, skills=skills)
            choices = [(f'town pet replace {token} {i}', '替换 ' + self.pet_skill_label(old))
                       for i, old in enumerate(skills)]
            choices.append((f'town pet cancel {token}', '取消'))
            return lines(menu('已满，选择替换技能', choices, details=['学习 ' + self.pet_skill_label(skill)]))
        passive, _ = self.pet_slots(pet)
        if forgotten is not None:
            skills.remove(forgotten)
            if forgotten in passive:
                passive.remove(forgotten)
        self.consume(db, book['item'])
        skills.append(skill)
        if len(passive) < self.pet_rules['passive_slots']:
            passive.append(skill)
        self.save_pet_skills(db, pet, skills, passive)
        return lines('<pmg>已学会 ' + self.pet_skill_label(skill)) + self.pet_action(db, f'pet {pet["id"]} skills')

    def save_pet_skills(self, db, pet, skills, passive, **fields):
        self.pet_update(db, pet, **fields, skills=json.dumps(skills, ensure_ascii=False),
                        passive_slots=json.dumps(passive, ensure_ascii=False))

    def pet_fusion(self, db, args):
        if len(args) > 2:
            return lines('<cnt>')
        ids = self.pet_ids(db)
        if not args:
            if len(ids) < 2:
                return lines('<pmg>合宠需要至少两只宠物')
            return lines(menu('合宠：选择主宠', [
                (f'town pet fusion {identity}', self.owned_pet(db, identity)['name']) for identity in ids
            ]))
        main_id = pet_identity(args[0])
        if main_id not in ids:
            return lines('<pmg>未持有这只主宠')
        if len(args) == 1:
            return lines(menu('合宠：选择副宠', [
                (f'town pet fusion {main_id} {identity}', self.owned_pet(db, identity)['name'])
                for identity in ids if identity != main_id
            ])) if len(ids) >= 2 else lines('<pmg>合宠需要至少两只宠物')
        main = self.owned_pet(db, main_id)
        donor_id = pet_identity(args[1])
        donor, error = self.fusion_donor(db, main, donor_id)
        if error:
            return error
        token = self.set_pet_pending(db, 'fusion', pet=main_id, donor=donor_id)
        details = [f'主宠 {main["name"]}', f'消耗副宠 {donor["name"]}',
                   self.pet_cost_label(self.pet_training['fusion']['cost'])]
        return lines(menu('确认宠物合宠', [
            (f'town pet confirm {token}', '确认合宠'),
            (f'town pet cancel {token}', '取消'),
        ], details=details))

    def fusion_donor(self, db, main, donor_id):
        if main['id'] == donor_id:
            return None, lines('<pmg>主宠与副宠不能相同')
        donor = self.owned_pet(db, donor_id) if donor_id is not None else None
        if not donor:
            return None, lines('<pmg>未持有这只副宠')
        active = self.active_pet(db)
        if active and active['id'] == donor_id:
            return None, lines('<pmg>请先收回出战中的副宠')
        return donor, None

    def fuse_pets(self, db, main, donor_id):
        donor, error = self.fusion_donor(db, main, donor_id)
        if error:
            return error
        rule = self.pet_training['fusion']
        if error := self.pay_pet_cost(db, rule['cost']):
            return error
        share = rule['donor_percent']
        qualities = {}
        defaults = self.pet_rules['default_qualities']
        for stat, (minimum, maximum) in rule['ranges'].items():
            primary = main['qualities'].get(stat, defaults[stat])
            secondary = donor['qualities'].get(stat, defaults[stat])
            average = (primary * (100 - share) + secondary * share + 50) // 100
            qualities[stat] = min(maximum, max(minimum, average + self.rng.randint(*rule['variation'])))
        skills = main['skills'].copy()
        passive, natural = self.pet_slots(main)
        _, donor_natural = self.pet_slots(donor)
        for skill in dict.fromkeys(donor['skills']):
            if len(skills) >= self.pet_training['skill_limit']:
                break
            if skill in skills or skill in (natural, donor_natural) or skill not in self.pet_rules['skills']:
                continue
            if self.rng.randrange(100) < rule['inherit_percent']:
                skills.append(skill)
                if len(passive) < self.pet_rules['passive_slots']:
                    passive.append(skill)
        self.save_pet_skills(db, main, skills, passive, qualities=json.dumps(qualities, ensure_ascii=False))
        self.delete_pet(db, donor_id)
        return lines('<pmg>合宠成功') + self.pet_action(db, f'pet {main["id"]} attr')
