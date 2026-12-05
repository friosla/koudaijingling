"""Original opcode-125 character downloads, with an unmistakable synthetic fallback."""
import csv
import re
import struct
import zlib
from functools import lru_cache
from pathlib import Path
from zipfile import ZipFile

WORK=Path(__file__).resolve().parents[1]
CHJ_LIMITS = {'tcp': 65_527, 'http': 65_526}


def appearance_code(sprite):
    """Encode a base ID or a key such as '123a' as a native appearance."""
    match = re.fullmatch(r'([0-9]+)([a-i]?)', str(sprite))
    if not match or not 0 <= (base := int(match[1])) <= 65535:
        raise ValueError(f'Invalid appearance {sprite!r}')
    return base * 10 + (ord(match[2]) - ord('a') + 1 if match[2] else 0)


@lru_cache(maxsize=4)
def original_members(path, size, modified):
    with ZipFile(path) as package:
        return frozenset(package.namelist())


def asset_location(identity):
    member = f'c/{identity}.chj'
    package = WORK.parent / '随手口袋.jar'
    if package.is_file():
        stat = package.stat()
        if member in original_members(package, stat.st_size, stat.st_mtime_ns):
            return '【原包】', package, member
    for directory, source in (('assets_official', '【官方】'), ('assets_redraw', '【重绘】')):
        path = WORK / directory / member
        if path.is_file():
            return source, path, None
    return '【占位】synthetic', None, None


def placeholder_suffix(sprite):
    return '【占位】' if asset_location(appearance_code(sprite) // 10)[1] is None else ''


def synthetic():
    width,height=18,28
    def chunk(kind,body):
        return struct.pack('>I',len(body))+kind+body+struct.pack('>I',zlib.crc32(kind+body))
    pixels=bytearray()
    for y in range(height):
        pixels.append(0)
        for x in range(width):
            border=x in (0,width-1) or y in (0,height-1)
            cross=abs(x-width//2)<2 or abs(y-height//2)<2
            pixels.extend((255,220,0,255) if cross else (255,0,255,255) if border else (35,30,45,255))
    png=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,6,0,0,0))
    png+=chunk(b'IDAT',zlib.compress(pixels))+chunk(b'IEND',b'')
    return bytes((2,13,width,height,0,0,12))+bytes(range(13))+bytes(12)+png


def download(identity,captures,sample,*,transport='tcp'):
    key = str(identity)
    if not re.fullmatch(r'[0-9]{1,5}', key) or not 1 <= (identity := int(key)) <= 65535:
        return b'<cnt>\n'
    source, path, member = asset_location(identity)
    if member:
        with ZipFile(path) as package:
            raw = package.read(member)
        location = f'{path}!/{member}'
    elif path:
        raw, location = path.read_bytes(), str(path)
    else:
        raw, location = synthetic(), 'synthetic'
    if len(raw)<8 or raw[:2]!=b'\x02\x0d':
        raise ValueError(f'Invalid downloaded CHJ {location}')
    limit = CHJ_LIMITS[transport]
    if len(raw) > limit:
        raise ValueError(f'CHJ {location} is {len(raw)} bytes, exceeding {transport} limit of {limit}')
    with captures.lock:
        reports=[captures.directory/'asset_requests.tsv']
        if (WORK/'captures') in captures.directory.parents:
            reports.append(WORK/'captures/asset_requests.tsv')
        for report in reports:
            first=not report.exists()
            with report.open('a',newline='',encoding='utf-8') as stream:
                writer=csv.writer(stream,delimiter='\t')
                if first:
                    writer.writerow(('id','source','path','sample'))
                writer.writerow((identity,source,location,str(sample)))
    # Special records consume their own LE length, independent of the two-byte envelope.
    return b'\0\0\x7d\x01'+struct.pack('<HH',len(raw),identity)+raw
