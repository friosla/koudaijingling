"""Compile structured cutscenes into Heart's native animation queue."""
import re

from hot_assets import appearance_code
from rich_text import dialogue_prompt
from sj_compiler import integer

# OO0O0O.java:227–268, 305–325, 462–482: movement digits and turns share a path.
DIRECTIONS = {(0, -1): 1, (0, 1): 2, (-1, 0): 3, (1, 0): 4}
FACING = dict(up='a', down='b', left='c', right='d')
# OO00OO.java:1488–1499 initializes the native heading from action / 2.
ACTION_DIRECTIONS = (2, 1, 3, 4)
KEY = re.compile(r'[A-Za-z0-9_-]+')
RELOAD = re.compile(r'reload ([A-Za-z0-9_-]+)(?: ([0-9]{1,3}) ([0-9]{1,3}))?')


def coordinate(value, label):
    return integer(value, 0, 254, label)


def line(value, label):
    if not isinstance(value, str) or not value.strip() or any(c in value for c in '\0\r\n'):
        raise ValueError(f'{label} must be non-empty and fit on one wire line')
    return value


def compile_cutscene(script, dialogue, prompt=dialogue_prompt):
    token = script.get('token')
    if not isinstance(token, str) or not KEY.fullmatch(token):
        raise ValueError('invalid storyend token')
    steps = script.get('steps')
    if not isinstance(steps, list) or not steps:
        raise ValueError('cutscene steps must be a non-empty list')
    # OO00OO.java:1285–1296, 1385–1386, 1409–1413: token and final wait.
    events = [f'<a>n {token}']
    headings = {}
    for index, step in enumerate(steps):
        try:
            events.extend(compile_step(step, dialogue, headings, prompt))
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f'cutscene step {index}: {error}') from error
    return (*events, '<a>w 1')


def compile_step(step, dialogue, headings, prompt=dialogue_prompt):
    op = step['op']
    if op in ('spawn', 'move', 'turn', 'remove'):
        identity = step['id']
        if not (type(identity) is int and identity == 1 and op in ('move', 'turn')):
            integer(identity, 10, 999, 'actor id')
    if op in ('wait', 'shake', 'camera', 'dialogue'):
        ticks = integer(step.get('ticks', 36000 if op == 'dialogue' else None), 1, 2147483647, 'ticks')

    if op == 'fade':
        # OO00OO.java:1430–1439 clears on 0, otherwise loads csys/tou<suffix>.dat.
        suffix = step['suffix']
        if suffix not in ('0', '3', '5', '7', 'a'):
            raise ValueError('fade suffix must be one of 0, 3, 5, 7, a')
        return (f'<a>t {suffix}',)
    if op == 'spawn':
        # OO00OO.java:1360–1384, 1449–1485: name, appearance, action, id, tile x/y.
        name = line(step['name'], 'name')
        if any(c.isspace() for c in name):
            raise ValueError('spawn name must be a single token')
        sprite = appearance_code(step['sprite'])
        integer(sprite, 10, 65500, 'appearance')
        action = integer(step['action'], 0, 7, 'action')
        x, y = (coordinate(step[k], k) for k in ('x', 'y'))
        headings[identity] = ACTION_DIRECTIONS[action//2] if identity < 999 else None
        return (f'<a>c {name} {sprite} {action} {identity} {x} {y}',)
    if op in ('move', 'turn'):
        path = ''
        if op == 'move':
            points = step['path']
            if not isinstance(points, list) or len(points) < 2:
                raise ValueError('path requires at least two points')
            points = [(coordinate(x, 'x'), coordinate(y, 'y')) for x, y in points]
            digits = [DIRECTIONS.get((x2-x1, y2-y1)) for (x1,y1),(x2,y2) in zip(points, points[1:])]
            if None in digits:
                raise ValueError('path steps must be orthogonally adjacent')
            if identity == 1:
                path = ''.join(map(str, digits))
            else:
                # OO0O0O.java:262–270, 305–330: a new heading consumes one NPC digit.
                encoded = []
                heading = headings.get(identity)
                for digit in digits:
                    encoded.append(str(digit) * (1 if digit == heading else 2))
                    heading = digit
                headings[identity] = heading
                path = ''.join(encoded)
        if 'facing' in step or op == 'turn':
            path += FACING[step['facing']]
        # OO00OO.java:1390–1402, 1414–1427: actor path and protagonist path.
        return (f'<a>p {path}' if identity == 1 else f'<a>m {identity} {path}',)
    if op == 'dialogue':
        # OO00OO.java:1262–1272, 1310–1322: timed native prompt.
        item = dialogue[str(step['dialogue_id'])] if 'dialogue_id' in step else step
        speaker = line(item['speaker'], 'speaker')
        text = line(item['text'], 'text')
        return (f'<a>s {ticks} {prompt(speaker, text)}',)
    if op == 'wait':
        return (f'<a>w {ticks}',)
    if op == 'shake':
        # OO00OO.java:1240–1253, 1323–1334: shake for the specified ticks.
        return (f'<a>k {ticks}',)
    if op == 'camera':
        # OO00OO.java:1254–1260, 1335–1359: absolute/relative camera in tiles.
        if step['mode'] == 'abs':
            x, y = (coordinate(step[k], k) for k in ('x', 'y'))
            return (f'<a>f {ticks} {x} {y}',)
        if step['mode'] == 'rel':
            dx, dy = (integer(step[k], -32768, 32767, k) for k in ('dx', 'dy'))
            if dx and dy:  # The native X update cancels a simultaneous Y change.
                return (f'<a>z {ticks} {dx} 0', f'<a>z {ticks} 0 {dy}')
            return (f'<a>z {ticks} {dx} {dy}',)
        raise ValueError('unknown camera mode')
    if op == 'callback':
        # OO00OO.java:1440–1441: send one command back to the server.
        command = line(step['cmd'], 'callback command')
        if not command.startswith('storyfx ') or not RELOAD.fullmatch(command[8:]):
            raise ValueError('callback requires storyfx reload <scene> [x y]')
        headings.clear()  # The reload clears the native actor list.
        return (f'<a>r {command}',)
    if op == 'remove':
        # OO00OO.java:1387–1389, 2014–2037: remove by entity ID.
        headings.pop(identity, None)
        return (f'<a>d {identity}',)
    raise ValueError(f'unknown cutscene op {op!r}')
