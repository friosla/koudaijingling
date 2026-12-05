"""Data-driven mercenaries, equipment production and character talents."""
from secrets import token_hex

from map_fixture import lines, menu


class Midgame:
    def mercenaries(self, db):
        return db.execute('SELECT * FROM hired_mercenaries WHERE user=? AND slot=? ORDER BY id', self.key).fetchall()

    def active_mercenary(self, db):
        return next((row for row in self.mercenaries(db)
                     if row['active'] and row['kind'] in self.data['mercenaries']), None)

    def mercenary_stats(self, row):
        spec = self.data['mercenaries'][row['kind']]
        steps = row['xp'] // spec['xp_per_level']
        return dict({k: base + steps * spec['growth'][k] for k, base in spec['base'].items()},
                    level=spec['starting_level'] + steps)

    def settle_mercenary(self, db, battle, merc, victory):
        xp = self.data['monsters'][battle['species']]['xp'] * merc['xp_percent'] // 100 if victory else 0
        db.execute('UPDATE hired_mercenaries SET xp=xp+?,hp_spent=?,mana_spent=? WHERE id=?',
                   (xp, merc['max_hp']-merc['hp'], merc['max_mana']-merc['mana'], merc['id']))

    def mercenary_menu(self, db):
        specs = self.data['mercenaries']
        roster = self.mercenaries(db)
        owned = {r['kind'] for r in roster}
        choices = [(f"town mercenary view {r['id']}", specs.get(r['kind'], {}).get('name', '佣兵资料缺失') +
                    (' ★出战' if r['active'] else '')) for r in roster]
        choices.extend((f'town mercenary recruit {kind}', f"招募{spec['name']} {spec['silver']}银")
                       for kind, spec in specs.items() if kind not in owned)
        return lines(menu('佣兵指令' if choices else '当前无可招募佣兵', choices))

    def mercenary_action(self, db, cmd):
        if cmd == 'mercenary':
            self.mercenary_confirmation = None
            return self.mercenary_menu(db)
        if self.combat:
            return lines('<pmg>战斗中无法管理佣兵')
        action, _, arg = cmd.removeprefix('mercenary ').partition(' ')
        if action == 'recruit':
            spec = self.data['mercenaries'].get(arg)
            if not spec or any(row['kind'] == arg for row in self.mercenaries(db)):
                return lines('<pmg>当前无法招募此佣兵')
            if self.spend_silver(db, spec['silver']) is None:
                return lines('<pmg>银币不足，无法招募')
            db.execute('INSERT INTO hired_mercenaries(user,slot,kind) VALUES(?,?,?)', (*self.key, arg))
            return lines('<pmg>已招募'+spec['name'])
        identity, _, confirmation = arg.partition(' ')
        row = next((r for r in self.mercenaries(db) if str(r['id']) == identity), None)
        if row is None:
            return lines('<pmg>未找到此佣兵')
        spec = self.data['mercenaries'].get(row['kind'])
        name = spec['name'] if spec else '佣兵'
        if action == 'view':
            self.mercenary_confirmation = None
            if spec is None:
                return lines(menu('佣兵资料缺失', [(f'town mercenary dismiss {identity}', '解雇')]))
            stats = self.mercenary_stats(row)
            order = 'recall' if row['active'] else 'deploy'
            return lines(menu(f"{name} Lv.{stats['level']}", [
                (f'town mercenary {order} {identity}', '收回' if row['active'] else '叫出参战'),
                (f'town mercenary dismiss {identity}', '解雇'),
                (f'town mercenary view {identity}', f"经验 {row['xp']}"),
                (f'town mercenary view {identity}', f"生命 {max(0, stats['hp']-row['hp_spent'])}/{stats['hp']}"),
                (f'town mercenary view {identity}', f"法力 {max(0, stats['mana']-row['mana_spent'])}/{stats['mana']}"),
                (f'town mercenary view {identity}', f"攻 {stats['attack']} 防 {stats['defense']} 速 {stats['speed']}"),
            ]))
        if action in ('deploy', 'recall'):
            if action == 'deploy' and not spec:
                return lines('<pmg>佣兵资料缺失')
            if action == 'deploy':
                db.execute('UPDATE hired_mercenaries SET active=0 WHERE user=? AND slot=? AND active=1', self.key)
            db.execute('UPDATE hired_mercenaries SET active=? WHERE id=?', (int(action == 'deploy'), row['id']))
            return lines('<pmg>'+name+(' ★出战' if action == 'deploy' else ' 已收回'))
        if action == 'dismiss':
            token = token_hex(8)
            self.mercenary_confirmation = (self.key, self.game.epoch, row['id'], token)
            return lines(menu('确认解雇'+name, [
                (f'town mercenary confirm {identity} {token}', '确认解雇'),
                (f'town mercenary view {identity}', '取消'),
            ]))
        if action == 'confirm' and self.mercenary_confirmation == (self.key, self.game.epoch, row['id'], confirmation):
            self.mercenary_confirmation = None
            db.execute('DELETE FROM hired_mercenaries WHERE id=?', (row['id'],))
            return lines('<pmg>已解雇'+name)
        return lines('<pmg>请重新确认佣兵操作')

    def production_action(self, db, cmd):
        rules = self.data['formulas']['production']
        row = db.execute('SELECT capacity FROM recipe_memory WHERE user=? AND slot=?', self.key).fetchone()
        capacity = row['capacity'] if row else rules['initial_capacity']
        learned = {r[0] for r in db.execute('SELECT recipe FROM learned_recipes WHERE user=? AND slot=?', self.key)}
        recipes = self.data['recipes']
        if cmd == 'production':
            choices = [('town production learn', '学习配方'),
                       ('town use '+rules['memory_item'], '使用'+rules['memory_item'])]
            choices.extend((f'town production view {key}', f"打造 {spec['output']}")
                           for key, spec in recipes.items() if key in learned)
            return lines(menu(f'装备生产 {len(learned)}/{capacity}', choices))
        if self.combat:
            return lines('<pmg>战斗中无法生产装备')
        if cmd == 'use '+rules['memory_item']:
            if not self.consume(db, rules['memory_item']):
                return lines('<pmg>没有'+rules['memory_item'])
            capacity += rules['memory_increment']
            db.execute('''INSERT INTO recipe_memory VALUES(?,?,?)
                          ON CONFLICT(user,slot) DO UPDATE SET capacity=excluded.capacity''', (*self.key, capacity))
            return lines(f'<pmg>配方上限增至 {capacity}')
        if cmd == 'production learn':
            choices = [(f'town production learn {key}', f"学习 {spec['output']}")
                       for key, spec in recipes.items() if key not in learned]
            return lines(menu('学习配方' if choices else '没有可学习配方', choices))
        action, _, key = cmd.removeprefix('production ').partition(' ')
        spec = recipes.get(key)
        if spec is None:
            return lines('<pmg>配方不存在')
        if action == 'learn':
            if key in learned:
                return lines('<pmg>配方已学习')
            if len(learned) >= capacity:
                return lines('<pmg>配方记忆已满')
            db.execute('INSERT INTO learned_recipes VALUES(?,?,?)', (*self.key, key))
            return lines('<pmg>已学习 '+spec['output'])
        if key not in learned:
            return lines('<pmg>请先学习此配方')
        materials = spec['materials']
        output = spec['output']
        if action == 'view':
            choices = [(f'town production make {key}', '确认打造')]
            choices.extend((f'town production view {key}', f'{item} ×{qty}') for item, qty in materials.items())
            return lines(menu(output, choices))
        if action != 'make':
            return lines('<pmg>请重新选择配方')
        stock = {r['item']: r['qty'] for r in self.inventory(db)}
        if any(stock.get(item, 0) < qty for item, qty in materials.items()):
            return lines('<pmg>打造材料不足')
        slots_after = len(stock) - sum(stock[item] == qty for item, qty in materials.items()) + int(output not in stock)
        if output not in stock and slots_after > rules['bag_slots']:
            return lines('<pmg>背包已满，无法打造')
        for item, qty in materials.items():
            self.consume(db, item, qty)
        self.grant(db, {output: 1}, log=False)
        return lines('<pmg>打造成功 '+output)

    def soul_sets(self, usable):
        equipped = {}
        for row in usable:
            spec = self.data['items'].get(row['item'], {})
            if 'set_id' in spec:
                parts = equipped.setdefault(spec['set_id'], {})
                value = spec['quality_rank'] * row['upgrade']
                parts[spec['part']] = max(parts.get(spec['part'], 0), value)
        tiers = self.data['formulas']['soul_value']['tiers']
        for key, parts in equipped.items():
            spec = self.data['equipment_sets'][key]
            total = sum(parts.values())
            active = [tier for tier in tiers if tier['threshold'] <= total and set(parts) == set(spec['parts'])]
            percent = active[-1]['percent'] if active else 0
            yield spec, len(parts), total, [tier['threshold'] for tier in active], {
                k: value * percent // 100 for k, value in spec['bonuses'].items()}

    def soul_menu(self, db):
        choices = []
        for spec, count, total, active, bonuses in self.soul_sets(
                r for r in self.inventory(db) if r['equipped'] and not r['damaged']):
            choices.append(('town sets', f"{spec['name']} {count}/{len(spec['parts'])} 灵魂值{total}"))
            tier = f"已激活 {active[-1]}" if active else '未激活'
            choices.append(('town sets', tier))
            labels = self.dragon_rules['labels']
            choices.extend(('town sets', f"{labels[k]} +{v}") for k,v in bonuses.items() if v)
        return lines(menu('套装灵魂值' if choices else '未穿戴套装', choices))

    def talent_ranks(self, db):
        return dict(db.execute('SELECT node,rank FROM talent_ranks WHERE user=? AND slot=?', self.key))

    def talent_action(self, db, cmd):
        rules = self.data['formulas']['talents']
        nodes = rules['nodes']
        ranks = self.talent_ranks(db)
        points = max(0, self.attributes(db)['level'] - rules['first_level'] + 1) * rules['points_per_level']
        remaining = max(0, points - sum(ranks.values()))
        if cmd == 'talent':
            return lines(menu(f'人物天赋 余{remaining}点', [
                (f'town talent view {node}', f"{spec['name']} {ranks.get(node, 0)}/{spec['max_rank']}")
                for node, spec in nodes.items()]))
        action, _, arg = cmd.removeprefix('talent ').partition(' ')
        node, _, expected = arg.partition(' ')
        spec = nodes.get(node)
        if spec is None:
            return lines('<pmg>天赋节点不存在')
        rank = ranks.get(node, 0)
        unlocked = all(ranks.get(key, 0) >= need for key, need in spec.get('requires', {}).items())
        if action == 'view':
            suffix = '%' if spec['stat'].endswith('_percent') or spec['stat'] == 'crit' else ''
            choices = [(f'town talent add {node} {rank}', f"投入1点 +{spec['amount']}{suffix}"),
                       ('town talent', f"当前 {rank}/{spec['max_rank']}")]
            choices.extend(('town talent view '+key, f"需{nodes[key]['name']} {need}级")
                           for key, need in spec.get('requires', {}).items())
            return lines(menu(spec['name'], choices))
        if self.combat or action != 'add' or expected != str(rank):
            return lines('<pmg>当前无法加点，请重新确认')
        if rank >= spec['max_rank']:
            return lines('<pmg>该天赋已满级')
        if not unlocked:
            return lines('<pmg>前置天赋未满足')
        if not remaining:
            return lines('<pmg>天赋点不足')
        db.execute('''INSERT INTO talent_ranks VALUES(?,?,?,?)
                      ON CONFLICT(user,slot,node) DO UPDATE SET rank=excluded.rank''',
                   (*self.key, node, rank+1))
        return lines(f"<pmg>{spec['name']}提升至 {rank+1} 级")

    def apply_midgame_growth(self, db, result, usable):
        for _, _, _, _, bonuses in self.soul_sets(usable):
            for stat, value in bonuses.items():
                result[stat] = result.get(stat, 0) + value
        rules = self.data['formulas']['talents']
        nodes = rules['nodes']
        ranks = self.talent_ranks(db)
        if ranks:
            spent = sum(ranks.values())
            for stat, value in rules['per_point'].items():
                result[stat] += value * spent
        for node, rank in ranks.items():
            if node in nodes:
                spec = nodes[node]
                attr = spec['stat']
                result[attr] = result.get(attr, 0) + rank * spec['amount']
        for stat in ('attack', 'defense'):
            percent = result.get(stat+'_percent', 0)
            if percent:
                result[stat] += int(result[stat] * percent / 100)
