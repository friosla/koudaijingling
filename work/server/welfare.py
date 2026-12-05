"""Daily and milestone rewards stored in the role's request transaction."""
from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo

from map_fixture import lines, menu


def today():
    return datetime.now(ZoneInfo('Asia/Shanghai')).date()


def reward_label(reward):
    parts = [f'{item} ×{qty}' for item, qty in reward.get('items', {}).items()]
    if reward.get('gift_silver'):
        parts.append(f"赠送银币 {reward['gift_silver']}")
    return '、'.join(parts)


class Welfare:
    @property
    def daily_rules(self):
        return self.data['systems']['daily']

    def welfare(self, db):
        db.execute('INSERT OR IGNORE INTO welfare(user,slot) VALUES(?,?)', self.key)
        return db.execute('SELECT * FROM welfare WHERE user=? AND slot=?', self.key).fetchone()

    def activity(self, db, day):
        db.execute('INSERT OR IGNORE INTO daily_activity(user,slot,day) VALUES(?,?,?)', (*self.key, day))
        return db.execute('SELECT * FROM daily_activity WHERE user=? AND slot=? AND day=?',
                          (*self.key, day)).fetchone()

    def add_activity(self, db, event, day):
        self.add_activity_points(db, day, self.daily_rules['activity_points'][event])

    def add_activity_points(self, db, day, points):
        self.activity(db, day)
        db.execute('UPDATE daily_activity SET points=points+? WHERE user=? AND slot=? AND day=?',
                   (points, *self.key, day))

    def record_login(self, db, day):
        state = self.welfare(db)
        if state['login_day'] != day:
            consecutive = state['login_day'] == (date.fromisoformat(day) - timedelta(days=1)).isoformat()
            streak = state['streak'] + 1 if consecutive else 1
            db.execute('UPDATE welfare SET login_day=?,streak=? WHERE user=? AND slot=?',
                       (day, streak, *self.key))

    def claims(self, db, period):
        return {row[0] for row in db.execute(
            'SELECT reward FROM reward_claims WHERE user=? AND slot=? AND period=?', (*self.key, period))}

    def claim(self, db, period, key, reward):
        claimed = db.execute('INSERT OR IGNORE INTO reward_claims VALUES(?,?,?,?)',
                             (*self.key, period, key)).rowcount
        if not claimed:
            return lines('<pmg>已领取')
        return self.give_welfare(db, reward)

    def give_welfare(self, db, reward):
        for item, qty in reward.get('items', {}).items():
            self.grant(db, {item: qty}, bound=self.data['items'].get(item, {}).get('bound', False), log=False)
        db.execute('UPDATE town_state SET gift_silver=gift_silver+? WHERE user=? AND slot=?',
                   (reward.get('gift_silver', 0), *self.key))
        return lines('<pmg>获得 ' + reward_label(reward))

    def spend_silver(self, db, amount):
        state = self.state(db)
        gift = min(state['gift_silver'], amount)
        silver = amount - gift
        if state['silver'] < silver:
            return None
        db.execute('UPDATE town_state SET gift_silver=gift_silver-?,silver=silver-? WHERE user=? AND slot=?',
                   (gift, silver, *self.key))
        return gift, silver

    def salary(self, db, day):
        spec = self.daily_rules['salary']
        row = self.welfare(db)
        left = spec['uses'] if row['salary_left'] is None else row['salary_left']
        if not left or not self.has_items(db, {'新手工资卡': 1}):
            return lines('<pmg>没有可使用的新手工资卡')
        if 'salary' in self.claims(db, day):
            return lines(f'<pmg>今日工资已领取　剩余 {left} 次')
        db.execute('UPDATE welfare SET salary_left=? WHERE user=? AND slot=?', (left - 1, *self.key))
        if left == 1:
            self.consume(db, '新手工资卡')
        self.claim(db, day, 'salary', {'gift_silver': spec['gift_silver']})
        return lines(f"<pmg>获得赠送银币 {spec['gift_silver']}　工资卡剩余 {left - 1} 次")

    def welfare_action(self, db, cmd):
        rules = self.daily_rules
        day = today().isoformat()
        if cmd == 'salary':
            return self.salary(db, day)
        if cmd == 'daily':
            return lines(menu('每日活动', [('town daily choices', '领取每日奖励'),
                                           ('town activity', '每日活跃奖励'), ('town signin', '新兵报到')]))
        if cmd == 'daily choices' or cmd.startswith('daily claim '):
            progress = self.activity(db, day)
            limits = rules['limits']
            limit = limits['vip' if self.state(db)['vip'] >= 1 else 'normal']
            left = max(0, limit - progress['rewards'])
            if cmd == 'daily choices':
                return lines(menu(f'领取每日奖励　今日剩余 {left} 次',
                                  [(f"town daily claim {day} {progress['rewards']} {i}", reward_label(r))
                                   for i, r in enumerate(rules['choices'], 1)]))
            args = cmd.removeprefix('daily claim ').split()
            if len(args) != 3 or args[2] not in {str(i) for i in range(1, len(rules['choices']) + 1)}:
                return lines('<cnt>')
            if not left:
                return lines('<pmg>今日每日奖励次数已用完')
            if args[:2] != [day, str(progress['rewards'])]:
                return lines('<pmg>此领取请求已处理或已过期，请重新打开每日奖励')
            selection = args[2]
            db.execute('UPDATE daily_activity SET rewards=rewards+1 WHERE user=? AND slot=? AND day=?',
                       (*self.key, day))
            if not progress['rewards']:
                self.add_activity(db, 'daily', day)
            return self.give_welfare(db, rules['choices'][int(selection) - 1])
        if cmd == 'activity' or cmd.startswith('activity '):
            points = self.activity(db, day)['points']
            claims = self.claims(db, day)
            tiers = {k: {'items': v['items'] | rules['activity_base']} for k, v in rules['tiers'].items()}
            if cmd == 'activity':
                choices = [(f'town activity {k}', f'{k}档 ' + reward_label(r) +
                            (' 已领取' if 'activity:' + k in claims else ' 未达标' if points < int(k) else ''))
                           for k, r in tiers.items()]
                return lines(menu(f'每日活跃奖励　当前 {points}', choices))
            tier = cmd.removeprefix('activity ')
            if tier not in tiers or points < int(tier):
                return lines('<pmg>活跃度未达标')
            return self.claim(db, day, 'activity:' + tier, tiers[tier])
        if cmd == 'signin' or cmd.startswith('signin '):
            self.record_login(db, day)
            streak = self.welfare(db)['streak']
            if cmd == 'signin':
                claimed = self.claims(db, 'streak')
                return lines(menu(f'新兵报到　连续 {streak} 天', [
                    (f'town signin {k}', f'{k}天 ' + reward_label(reward) + (' 已领取' if k in claimed else ''))
                    for k, reward in rules['streak'].items()]))
            milestone = cmd.removeprefix('signin ')
            if milestone not in rules['streak'] or streak < int(milestone):
                return lines('<pmg>连续签到天数不足')
            return self.claim(db, 'streak', milestone, rules['streak'][milestone])
        if cmd == 'boxes':
            claimed = self.claims(db, 'boxes')
            level = self.attributes(db)['level']
            for tier, reward in rules['boxes'].items():
                if tier not in claimed:
                    if level < int(tier):
                        return lines(f'<pmg>下一档新手礼盒需要 Lv.{tier}')
                    return self.claim(db, 'boxes', tier, reward)
            return lines('<pmg>本地新手礼盒已全部领取')
        return None
