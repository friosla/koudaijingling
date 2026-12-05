"""The live server and offline simulator use the same data-driven battle rules."""
import random
from content import catalogue


def stats(xp, equipment=(), upgrade=0, rune=0, mounted=False):
    data = catalogue()
    level = max((r for r in data['levels'].values() if xp >= r['threshold']), key=lambda r:int(r['id']))
    result = {k:level[k] for k in ('hp','attack','defense')}
    f = data['formulas']['town']
    for item in equipment:
        spec = data['items'][item]
        for k in result:
            result[k] += spec.get(k,0) * (f['weapon_factor'] if k=='attack' else 1)
    result['attack'] += sum((f['upgrade_bonus'] + data['formulas']['forge_extra']['attack_bonus'])[:upgrade]) * f['weapon_factor'] + rune*f['rune_bonus']
    if mounted:
        for k,v in f['mount'].items():
            result[k] += v
    result['level'] = int(level['id'])
    return result


def damage(attack, defense, rng, *, critical_bonus=0, critical_damage=0, reduction=0, details=None):
    f = catalogue()['formulas']['town']
    base = max(1,attack-defense*f['defense_factor'])
    critical = rng.random() < f['critical'] + critical_bonus
    if details is not None:
        details['critical'] = critical
    multiplier = max(1, f['multiplier'] + critical_damage) if critical else 1
    return max(1,round(base*rng.uniform(1-f['variance'],1+f['variance'])*multiplier*(1-reduction)))


def strike(attacker, defender, power, rng, *, physical=True, details=None):
    defense = defender['defense']
    pierce = attacker.get('armor_pierce_percent', 0)
    if physical and pierce:
        defense *= max(0, 100 - pierce) / 100
    modifiers = ('speed', 'accuracy', 'crit', 'crit_damage', 'crit_resist',
                 'anti_crit_damage', 'physical_resist', 'physical_pierce')
    if not any(attacker.get(k, 0) or defender.get(k, 0) for k in modifiers):
        if details is None:
            return damage(attacker['attack'] * power, defense, rng)
        return damage(attacker['attack'] * power, defense, rng, details=details)
    rule = catalogue()['formulas']['growth_combat']
    rate = rule['point_rate']
    speed_gap = max(0, defender.get('speed', 0) - attacker.get('speed', 0))
    dodge = min(rule['maximum_dodge'], max(0, speed_gap * rule['speed_weight'] - attacker.get('accuracy', 0)) * rate)
    if dodge and rng.random() < dodge:
        return 0
    critical_bonus = (attacker.get('crit', 0) - defender.get('crit_resist', 0)) * rate
    critical_damage = (attacker.get('crit_damage', 0) - defender.get('anti_crit_damage', 0)) * rate
    reduction = max(0, defender.get('physical_resist', 0) - attacker.get('physical_pierce', 0)) * rate if physical else 0
    return damage(attacker['attack'] * power, defense, rng,
                  critical_bonus=critical_bonus, critical_damage=critical_damage, reduction=reduction, details=details)


def simulate(level, equipment, trials, seed, *, monster='mantis'):
    d=catalogue()
    xp=d['levels'][str(level)]['threshold']
    player=stats(xp,equipment)
    foe=d['monsters'][monster]
    opponents=[foe, foe['partner']] if 'partner' in foe else [foe]
    companion=d['formulas']['town']['pet_attack']
    rng=random.Random(seed)
    wins=0
    turns=[]
    for _ in range(trials):
        hp=player['hp']
        enemies=[dict(m) for m in opponents]
        turn=0
        while hp>0 and any(m['hp']>0 for m in enemies):
            turn+=1
            target=next(i for i,m in enumerate(enemies) if m['hp']>0)
            _,hurt=battle_round(player,hp,enemies,target,1,companion,rng)
            hp-=hurt
        wins+=hp>0
        turns.append(turn)
    return dict(level=level,equipment=equipment,trials=trials,seed=seed,
                win_rate=wins/trials,average_turns=sum(turns)/trials,
                minimum_turns=min(turns),maximum_turns=max(turns),source='【平衡】普通玩家模型')


def pet_attack(xp):
    data = catalogue()['formulas']
    bonus = data['plains']['pet_attack_bonus'] if xp >= data['plains']['pet_power_xp'] else 0
    return data['town']['pet_attack'] + bonus


def battle_round(player, hp, enemies, target, power, companion, rng, *, physical=True,
                 conditions=None, mercenary=None, events=None):
    # Keep defeated opponents in their native target slots until the fight ends.
    if events is None:
        events = []
    attack_order = bool(power)
    counter_percent = player.get('crit_counter_percent', 0)
    if conditions:
        if conditions.get('curse', 0):
            power *= catalogue()['formulas']['growth_combat']['curse_attack_factor']
        if conditions.get('paralysis', 0):
            power = 0
            companion = 0
            counter_percent = 0
        for name in conditions:
            conditions[name] = max(0, conditions[name] - 1)
    foe = enemies[target]
    hit = strike(player, foe, power, rng, physical=physical) if power else 0
    if hit:
        hit += player.get('rune_damage', 0)
    if power and companion:
        hit += strike({'attack': companion}, foe, 1, rng)
    hit = min(foe['hp'], hit)
    foe['hp'] -= hit
    if attack_order and mercenary and mercenary['hp'] and mercenary['mana'] >= mercenary['turn_mana']:
        index = target if foe['hp'] else next((i for i, row in enumerate(enemies) if row['hp'] > 0), None)
        if index is not None:
            other = enemies[index]
            mercenary['mana'] -= mercenary['turn_mana']
            amount = min(other['hp'], strike(mercenary, other, 1, rng))
            other['hp'] -= amount
            if amount:
                events.append(('mercenary', index, amount, other['hp']))
    retaliation = 0
    for index, enemy in enumerate(enemies):
        if enemy['hp'] <= 0:
            continue
        details = {} if counter_percent else None
        damage_taken = strike(enemy, player, 1, rng, details=details)
        retaliation += damage_taken
        if mercenary and mercenary['hp']:
            merc_hurt = min(mercenary['hp'], strike(enemy, mercenary, 1, rng))
            mercenary['hp'] -= merc_hurt
            if merc_hurt:
                events.append(('mercenary_hurt', index, merc_hurt, mercenary['hp']))
        if details and details['critical'] and retaliation < hp and (
                counter_percent >= 100 or rng.random() * 100 < counter_percent):
            power_percent = catalogue()['formulas']['talents']['counter_power_percent']
            returned = min(enemy['hp'], strike(player, enemy, power_percent / 100, rng))
            enemy['hp'] -= returned
            if returned:
                events.append(('counter', index, returned, enemy['hp']))
        effect = enemy.get('status_effect')
        if conditions is None or not damage_taken or not effect or retaliation >= hp:
            continue
        kind = effect['kind']
        if kind in ('curse', 'paralysis'):
            chance = effect['chance'] - player.get(kind+'_resist', 0) * catalogue()['formulas']['growth_combat']['point_rate']
            if chance > 0 and rng.random() < chance:
                conditions[kind] = max(conditions.get(kind, 0), effect['turns'])
    retaliation = min(hp, retaliation)
    return hit, retaliation


def simulate_tournament(level, trials, seed, infused=True):
    data=catalogue()
    gear=['三品.闪光剑','二品.闪光衬衫','五品.镶银长裤','二品.追风靴']
    player=stats(data['levels'][str(level)]['threshold'],gear,upgrade=3,mounted=True)
    rng=random.Random(seed)
    result={}
    survivors=0
    for _ in range(trials):
        survived=True
        for key in ('qualifier','semifinal','final'):
            m=data['monsters'][key]
            enemies=[dict(m),dict(m['partner'])]
            hp=player['hp']
            turns=0
            while hp>0 and any(e['hp']>0 for e in enemies):
                target=next(i for i,e in enumerate(enemies) if e['hp']>0)
                _,hurt=battle_round(player,hp,enemies,target,1,pet_attack(2000 if infused else 0),rng)
                hp-=hurt
                turns+=1
            row=result.setdefault(key,{'wins':0,'turns':0,'min_turns':turns,'max_turns':turns})
            row['wins']+=hp>0
            row['turns']+=turns
            row['min_turns']=min(row['min_turns'],turns)
            row['max_turns']=max(row['max_turns'],turns)
            survived=survived and hp>0
        survivors+=survived
    for row in result.values():
        row['average_turns']=row.pop('turns')/trials
        row['win_rate']=row.pop('wins')/trials
    return dict(level=level,trials=trials,seed=seed,infused=infused,equipment=gear,
                rounds=result,all_three_win_rate=survivors/trials,source='【平衡】普通玩家，坐骑、武器+3，无充值或符文加成')
