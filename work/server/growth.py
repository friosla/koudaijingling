"""Data-driven character growth and its native client menus."""
from map_fixture import lines, menu
from welfare import today


class Growth:
    @property
    def dragon_rules(self):
        return self.data['formulas']['dragon_growth']

    def dragon_progress(self, db, day):
        soul = db.execute('SELECT xp FROM dragon_souls WHERE user=? AND slot=?', self.key).fetchone()
        daily = db.execute('SELECT used,great FROM dragon_daily WHERE user=? AND slot=? AND day=?',
                           (*self.key, day)).fetchone()
        return (soul['xp'] if soul else 0, *(daily if daily else (0, 0)))

    def dragon_level(self, xp):
        return xp // self.dragon_rules['xp_per_level']

    def dragon_attributes(self, xp):
        return {key: amount * self.dragon_level(xp) for key, amount in self.dragon_rules['attributes'].items()}

    def apply_growth(self, db, stats):
        row = db.execute('SELECT xp FROM dragon_souls WHERE user=? AND slot=?', self.key).fetchone()
        if row:
            for key, bonus in self.dragon_attributes(row['xp']).items():
                stats[key] = stats.get(key, 0) + bonus
        channels = self.qi_rules['channels']
        for key, level in self.qi_levels(db).items():
            spec = channels[key]
            attr = spec['stat']
            stats[attr] = stats.get(attr, 0) + level * spec['per_level']

    def dragon_menu(self, db, day, xp, used, great, message=''):
        rule = self.dragon_rules
        remaining = rule['daily_limit'] - used
        stock = next((row['qty'] for row in self.inventory(db) if row['item'] == rule['powder']), 0)
        title = message or f'龙魂 Lv.{self.dragon_level(xp)}　经验 {xp}'
        return lines(menu(title, [
            (f'town dragon evolve {day} {xp}', f"灵魂进化（{rule['powder']} ×{rule['cost']}，持有 {stock}）"),
            ('town dragon stats', f'八维加成　今日剩余 {remaining} 次　大成功 {great} 次'),
        ]))

    def dragon_action(self, db, cmd):
        day = today().isoformat()
        xp, used, great = self.dragon_progress(db, day)
        if cmd == 'dragon':
            return self.dragon_menu(db, day, xp, used, great)
        rule = self.dragon_rules
        if cmd == 'dragon stats':
            labels = rule['labels']
            return lines(menu(f'龙魂 Lv.{self.dragon_level(xp)} 八维加成', [
                ('town dragon', f'{labels[k]} +{v}') for k, v in self.dragon_attributes(xp).items()
            ]))
        if cmd != f'dragon evolve {day} {xp}':
            return self.dragon_menu(db, day, xp, used, great, '请重新确认　')
        if self.combat:
            return lines('<pmg>战斗中无法进化龙魂')
        if used >= rule['daily_limit']:
            return lines('<pmg>今日进化次数已用完')
        if not self.consume(db, rule['powder'], rule['cost']):
            return lines('<pmg>'+rule['powder']+'不足')
        large = self.rng.random() < rule['great_chance']
        gain = rule['great_xp'] if large else rule['success_xp']
        xp += gain
        used += int(not large)
        great += int(large)
        db.execute('''INSERT INTO dragon_souls(user,slot,xp) VALUES(?,?,?)
                      ON CONFLICT(user,slot) DO UPDATE SET xp=excluded.xp''', (*self.key, xp))
        db.execute('''INSERT INTO dragon_daily(user,slot,day,used,great) VALUES(?,?,?,?,?)
                      ON CONFLICT(user,slot,day) DO UPDATE SET used=excluded.used,great=excluded.great''',
                   (*self.key, day, used, great))
        milestone = rule['activity'].get(str(great)) if large else None
        if milestone:
            self.add_activity_points(db, day, milestone)
        return self.dragon_menu(db, day, xp, used, great,
                                f"{'灵魂进化大成功' if large else '灵魂进化成功'} +{gain}经验　总经验 {xp}")

    def character_growth_menu(self, db):
        attrs = self.attributes(db)
        return lines(menu(f"人物属性 Lv.{attrs['level']}", [
            ('town character stats', '战斗属性'),
            ('town character resist', '各项抗性'),
            ('town tasks', '任务奖励'),
            ('town sets', '套装灵魂值'),
            ('town talent', '人物天赋'),
        ]))

    def character_stats(self, db):
        attrs = self.attributes(db)
        labels = self.dragon_rules['labels']
        choices = [('town character', f'{label} {int(attrs.get(key, 0))}') for key, label in labels.items()]
        for key, label in [('attack_percent', '攻击强化'), ('defense_percent', '防御强化'),
                           ('crit', '暴击加成'), ('crit_counter_percent', '受暴反击'),
                           ('armor_pierce_percent', '物理破甲')]:
            if attrs.get(key):
                choices.append(('town character', f'{label} {attrs[key]}%'))
        return lines(menu('战斗属性', choices))

    @property
    def qi_rules(self):
        return self.data['formulas']['qi_growth']

    def qi_levels(self, db):
        return dict(db.execute('SELECT channel,level FROM qi_channels WHERE user=? AND slot=?', self.key))

    def qi_menu(self, db, message=''):
        levels = self.qi_levels(db)
        rule = self.qi_rules
        return lines(menu(message + '仙气修炼', [
            (f'town qi train {key} {levels.get(key, 0)}',
             f"{spec['label']} {spec['effect']} +{levels.get(key, 0) * spec['per_level']} / {spec['cap']}"
             f"（{rule['item']} ×{spec['cost']}）")
            for key, spec in rule['channels'].items()
        ]))

    def qi_action(self, db, cmd):
        if cmd == 'qi':
            return self.qi_menu(db)
        if self.combat:
            return lines('<pmg>战斗中无法修炼')
        levels = self.qi_levels(db)
        for key, spec in self.qi_rules['channels'].items():
            level = levels.get(key, 0)
            if cmd != f'qi train {key} {level}':
                continue
            if level >= spec['cap']:
                return lines('<pmg>已达经脉修炼上限')
            item = self.qi_rules['item']
            if not self.consume(db, item, spec['cost']):
                return lines(f'<pmg>{item}不足')
            db.execute('''INSERT INTO qi_channels(user,slot,channel,level) VALUES(?,?,?,?)
                          ON CONFLICT(user,slot,channel) DO UPDATE SET level=excluded.level''',
                       (*self.key, key, level + 1))
            return self.qi_menu(db, '修炼完成　')
        return self.qi_menu(db, '请重新确认　')

    def character_resists(self, db):
        attrs = self.attributes(db)
        choices = [('town character', f"{spec['effect']} {attrs.get(spec['stat'], 0)}")
                   for spec in self.qi_rules['channels'].values()]
        choices.append(('town character', f"抗暴伤 {attrs.get('anti_crit_damage', 0)}"))
        return lines(menu('各项抗性', choices))

    @property
    def warehouse_rules(self):
        return self.data['formulas']['warehouse_growth']

    def warehouse_capacity(self, db):
        row = db.execute('SELECT capacity FROM warehouse_capacity WHERE user=? AND slot=?', self.key).fetchone()
        return row['capacity'] if row else self.warehouse_rules['initial']

    def warehouse_menu(self, db, message=''):
        rule = self.warehouse_rules
        capacity = self.warehouse_capacity(db)
        storage = [('town warehouse deposit', '存入物品'), ('town warehouse withdraw', '取出物品')]
        if capacity >= rule['cap']:
            title = f"{message}仓库容量 {capacity}/{rule['cap']} 格（已满）"
            if self.game.role(db)['scene'] == 'mayor' or self.warehouse_items(db):
                return lines(menu(title, storage))
            return lines('<pmg>' + title)
        offer = self.data['shops']['warehouse-expansion']
        choices = [
            (f'town warehouse expand {capacity}', f"使用{rule['item']}（+{rule['increment']} 格）"),
            ('town buy warehouse-expansion', f"购买{rule['item']}（{offer['price']} 银币）"),
        ]
        return lines(menu(f"{message}仓库容量 {capacity} 格 / 上限 {rule['cap']} 格", choices + storage))

    def warehouse_items(self, db):
        return db.execute('SELECT * FROM warehouse_items WHERE user=? AND slot=? ORDER BY item',
                          self.key).fetchall()

    def warehouse_storable(self, row):
        # Inventory-affiliated pets, individually tracked runes and modified items keep their existing owner state.
        return (row['item'] != '跳跳猪' and self.data['items'].get(row['item'], {}).get('equipment') is False
                and row['item'] not in self.rune_rules['socket_items']
                and not any(row[key] for key in ('equipped', 'upgrade', 'rune', 'orb_spent', 'damaged')))

    def warehouse_move(self, db, cmd):
        if self.combat or self.state(db)['pending']:
            return lines('<pmg>当前无法操作仓库')
        action, _, item = cmd.partition(' ')
        deposit = action == 'deposit'
        stored = {row['item']: row for row in self.warehouse_items(db)}
        rows = ({row['item']: row for row in self.inventory(db) if self.warehouse_storable(row)}
                if deposit else stored)
        if not item:
            choices = [(f'town warehouse {action} {name}', f"{name} ×{row['qty']}") for name, row in rows.items()]
            return lines(menu('存入物品' if deposit else '取出物品', choices)) if choices else lines('<pmg>没有可操作的物品')
        if item not in rows:
            return lines('<pmg>该物品无法存取')
        row = rows[item]
        if deposit:
            if item not in stored and len(stored) >= self.warehouse_capacity(db):
                return lines('<pmg>仓库格位已满')
            db.execute('''INSERT INTO warehouse_items(user,slot,item,qty,bound_qty) VALUES(?,?,?,?,?)
                          ON CONFLICT(user,slot,item) DO UPDATE SET
                          qty=qty+excluded.qty,bound_qty=bound_qty+excluded.bound_qty''',
                       (*self.key, item, row['qty'], row['bound_qty']))
            db.execute('UPDATE inventory SET qty=0,bound_qty=0 WHERE user=? AND slot=? AND item=?', (*self.key, item))
        else:
            free = row['qty'] - row['bound_qty']
            if free:
                self.grant(db, {item: free}, log=False)
            if row['bound_qty']:
                self.grant(db, {item: row['bound_qty']}, bound=True, log=False)
            db.execute('DELETE FROM warehouse_items WHERE user=? AND slot=? AND item=?', (*self.key, item))
        return self.warehouse_menu(db, ('已存入' if deposit else '已取出') + f" {item} ×{row['qty']}　")

    def expand_warehouse(self, db, cmd):
        rule = self.warehouse_rules
        capacity = self.warehouse_capacity(db)
        if self.combat:
            return lines('<pmg>战斗中无法扩容')
        if capacity >= rule['cap']:
            return lines(f"<pmg>仓库已达 {rule['cap']} 格上限")
        if cmd not in (f'warehouse expand {capacity}', f"use {rule['item']}"):
            return self.warehouse_menu(db, '请重新确认　')
        if not self.consume(db, rule['item']):
            return lines(f"<pmg>{rule['item']}不足")
        db.execute('''INSERT INTO warehouse_capacity(user,slot,capacity) VALUES(?,?,?)
                      ON CONFLICT(user,slot) DO UPDATE SET capacity=excluded.capacity''',
                   (*self.key, min(rule['cap'], capacity + rule['increment'])))
        return self.warehouse_menu(db, '扩容成功　')
