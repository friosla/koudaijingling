"""Data-driven rows for Heart's six native menu tabs."""
import re

from map_fixture import MAIN_TABS, main_menu, region_text


def validate_menus(spec):
    tabs = spec.get('tabs', {})
    if spec.get('key5_mode', 'legacy') not in ('legacy', 'nearby') or not isinstance(tabs, dict):
        raise ValueError('invalid menus.json options')
    for key, tab in tabs.items():
        if key not in MAIN_TABS or not isinstance(tab, dict) or not region_text(tab.get('title'), '[]{}'):
            raise ValueError(f'invalid main menu tab: {key}')
        items = tab.get('items')
        if not isinstance(items, list) or not 1 <= len(items) <= 10:
            raise ValueError(f'main menu tab {key} needs 1–10 items')
        for item in items:
            if not isinstance(item, dict):
                raise ValueError(f'invalid item on main menu tab {key}')
            validate_item(item)


def validate_item(item):
    cmd, icon = item.get('cmd'), item.get('icon', '')
    if (not isinstance(cmd, str) or not region_text(cmd.lstrip('\x1b\x1c~`'), '[]') or
            not isinstance(icon, str) or icon and not re.fullmatch(r'\{[A-Za-z0-9_-]+\}', icon)):
        raise ValueError('invalid main menu command or icon')
    for key, default in (('color', '0'), ('locked_color', '4')):
        color = item.get(key, default)
        if not isinstance(color, str) or len(color) != 1 or not '0' <= color <= '<':
            raise ValueError(f'invalid main menu {key}')
    for key, default in (('label', None), ('locked_label', '未解锁'), ('locked_msg', '尚未解锁')):
        if not region_text(item.get(key, default), '[]{}'):
            raise ValueError(f'invalid main menu {key}')
    unlock = item.get('unlock', {})
    if (not isinstance(unlock, dict) or unlock.keys() - {'min_level', 'min_quest', 'flag'} or
            any(type(unlock.get(key, 0)) is not int or unlock.get(key, 0) < 0
                for key in ('min_level', 'min_quest')) or
            'flag' in unlock and not region_text(unlock['flag'], '[]{}')):
        raise ValueError('invalid main menu unlock rules')


def render_tab(key, tab, level, quest, flags):
    choices = []
    for index, item in enumerate(tab['items']):
        cmd, label = item['cmd'], item['label']
        icon, color = item.get('icon', ''), item.get('color', '0')
        need = item.get('unlock', {})
        if (level < need.get('min_level', 0) or quest < need.get('min_quest', 0) or
                'flag' in need and not flags.get(need['flag'])):
            cmd = f'town locked {key}-{index}'
            label, color = item.get('locked_label', '未解锁'), item.get('locked_color', '4')
        # O000OO.java:12–14,34–75,76–182 parses colors and braced icons in order.
        # O0O0O.java:429–480,593–618 loads and draws the native icon sheets.
        choices.append((cmd, f'{icon}\x1b{color}{label}{icon}'))
    return main_menu(key, tab['title'], choices)


def locked_message(tabs, key):
    match = re.fullmatch(r'([13790r])-([0-9])', key)
    if match and match[1] in tabs and int(match[2]) < len(tabs[match[1]]['items']):
        item = tabs[match[1]]['items'][int(match[2])]
        return item.get('locked_msg', '尚未解锁')
    return next((item.get('locked_msg', '尚未解锁') for tab in tabs.values() for item in tab['items']
                 if item['cmd'] == 'town locked ' + key), '尚未解锁')
