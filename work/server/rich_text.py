"""Render dialogue with the rich-text tokens recognized by Heart."""
import json
import re
from collections.abc import Mapping
from functools import lru_cache

from hot_assets import appearance_code, asset_location

# t/list.dat's first three sections, including the client's generated face0–53.
ICONS = frozenset((
    ':-) :-D :-( X:( 8-| :`( |-) X-| 8-D :% [H] [X] Z-) [R] [S] :-O [Y] [N] '
    'pic link warn info b nb r f p rht ght chat dice flw say talk ok del jian jia '
    'la ra ua da l up u n d1 d2 d3 d4 s1 s2 s3 a1 a2 a3 gr sr sg lg gt bk dd boh crd box'
).split()) | frozenset(f'{prefix}{i}' for prefix, stop in (
    ('face', 54), ('m', 6), ('y', 22), ('dt', 10), ('x', 28))
    for i in range(0 if prefix in ('face', 'x') else 1, stop))
BUILTIN = {
    '火': '{y19}', '赞': '{[Y]}', '微笑': '{:-)}', '笑': '{:-D}', '惊': '{8-|}',
    '惊恐': '{8-|}', '惊喜': '{:-D}', '璃梦头像': '{.2006|32}',
    '!': '{warn}', '叹号': '{warn}', '图标': '{info}', '宝箱图标': '{box}',
}
TAG = re.compile(r'\[([^\[\]\r\n]+)\]')
WIRE_TOKEN = re.compile(r'\{([^{}]+)\}')
PORTRAIT = re.compile(r'\.([1-9][0-9]{0,3}[a-i]?)\|32')


@lru_cache(maxsize=256)
def portrait(sprite):
    key = str(sprite)
    if PORTRAIT.fullmatch(f'.{key}|32') and asset_location(appearance_code(key)//10)[1]:
        return f'{{.{key}|32}}'
    return ''


def valid_token(value):
    token = WIRE_TOKEN.fullmatch(value) if isinstance(value, str) else None
    if not token:
        return False
    key = token[1]
    if key in ICONS:
        return True
    appearance = PORTRAIT.fullmatch(key)
    return bool(appearance and portrait(appearance[1]))


@lru_cache(maxsize=8)
def load_emoji_map(path):
    """Merge validated aliases. Unknown labels remain readable as literal text."""
    result = {key: value for key, value in BUILTIN.items() if valid_token(value)}
    try:
        entries = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return result
    if isinstance(entries, Mapping):
        result.update({key: value for key, value in entries.items()
                       if TAG.fullmatch(f'[{key}]') and valid_token(value)})
    return result


def dialogue_prompt(speaker, text, *, name='李白100', emoji=None, sprite=None, confirm=None):
    # Keep literal braces from OCR/player-facing text out of the client's token parser.
    body = text.translate(str.maketrans('{}', '｛｝')).replace('\\n', '\x1a')
    body = TAG.sub(lambda alias: (emoji or {}).get(alias[1], alias[0]), body)
    speaker = speaker.translate(str.maketrans('{}', '｛｝')).replace('李白100', name)
    body = body.replace('李白100', name)
    badge = portrait(sprite) if sprite is not None else ''
    button = f'(c:[~{confirm}]{{ok}}继续|)' if confirm else ''
    title = f'{badge} {speaker}' if badge else speaker
    return f'<pmg(_)(t:l){button}>{title}\x1d{body}' if title else f'<pmg(_){button}>{body}'
