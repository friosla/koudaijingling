"""Encode the original client's battle actors and 20-pixel vital bars."""
from hot_assets import appearance_code


def bar_percent(current, maximum):
    if current <= 0 or maximum <= 0:
        return 0
    return min(100, max(1, int(current * 100 // maximum)))


def person(side, name, sprite, actor, hp, max_hp, mana, max_mana, x, y):
    return (f'<r>person {side},{1 - side}, {name},{appearance_code(sprite)},{actor},'
            f'{bar_percent(hp, max_hp)},{bar_percent(mana, max_mana)},0,{x},{y}')


def hit_bar(delay, actor, damage, hp, max_hp):
    return f'<r>acty {delay},{actor},-{damage},h,{bar_percent(hp, max_hp)}'
