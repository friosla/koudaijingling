"""Local compatibility endpoint. The socket peer is always the original MIDlet."""
import argparse
import json
import csv
import os
import secrets
import re
import select
import socketserver
import threading
from time import monotonic
from pathlib import Path

WORK = Path(__file__).resolve().parents[1]
import proto_codec as codec

from game import Game, LIST, lines
from save import Save, save_lock
from commerce import redeem

HOST, PORT = '127.0.0.1', 15926


class Captures:
    def __init__(self, directory):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.number = max((int(p.name.split('_')[0]) for p in directory.glob('[0-9]*_*.req.bin')), default=0)
        self.lock = threading.Lock()
        self.unknown = {}
        self.report = directory / 'unhandled.tsv'
        if self.report.exists():
            with self.report.open() as stream:
                for row in csv.DictReader(stream, delimiter='\t'):
                    self.unknown[row['command']] = [int(row['count']), row['first_sample'], row['reason']]
        self.write_report()

    def write_report(self):
        temp = self.report.with_suffix('.tmp')
        with temp.open('w', newline='') as stream:
            writer = csv.writer(stream, delimiter='\t')
            writer.writerow(('command','count','first_sample','reason'))
            for key, details in sorted(self.unknown.items()):
                writer.writerow((key, *details))
        temp.replace(self.report)

    def unhandled(self, command, sample):
        with self.lock:
            details = self.unknown.setdefault(command, [0, sample.with_suffix('.req.bin').name,
                '暂不实现：未识别的客户端请求，仅解除等待'])
            details[0] += 1
            self.write_report()

    def crash(self, command, sample):
        target = self.directory / 'crash'
        target.mkdir(exist_ok=True)
        (target / (sample.name + '.txt')).write_text(command + '\n' + sample.with_suffix('.req.bin').name + '\n')


    def request(self, label, raw, **metadata):
        with self.lock:
            self.number += 1
            stem = self.directory / f'{self.number:04d}_{label}'
            stem.with_suffix('.req.bin').write_bytes(raw)
            stem.with_suffix('.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2))
            print(stem.name, repr(metadata.get('commands', ''))[:200], flush=True)
            return stem

class Session(socketserver.StreamRequestHandler):
    # Keep select() and the request reader on the same unbuffered socket.
    rbufsize = 0

    def readn(self, size):
        data = bytearray()
        while len(data) < size:
            block = self.rfile.read(size - len(data))
            if not block:
                raise EOFError
            data.extend(block)
        return bytes(data)

    def send(self, stem, packet):
        stem.with_suffix('.resp.synthetic.bin').write_bytes(packet)
        self.wfile.write(packet)

    def handle(self):
        self.connection.settimeout(45)
        try:
            first=self.rfile.readline(8192)
            if first.startswith(b'CONNECT '):
                self.socket_session(first)
            elif first.startswith((b'GET ',b'POST ')):
                self.http(first)
        except (TimeoutError, ConnectionError, EOFError):
            pass

    def socket_session(self, first):
        capture=self.server.captures
        route=first[8:].strip().decode('ascii')
        capture.request('connect',first,route=route)
        hello=self.rfile.readline(100)
        if hello.startswith(b'\x80^rr'):
            hello+=self.rfile.readline(100)+self.readn(4)
        capture.request('hello',hello,route=route,hex=hello.hex())
        state=0
        game=Game(self.server.store,capture,route)
        while True:
            timers=[t for t in (game.town.hunt_due,game.town.broadcast_due) if t is not None]
            due=min(timers) if timers else None
            if due is not None:
                remaining = due-monotonic()
                ready = remaining > 0 and select.select([self.connection], [], [], remaining)[0]
            if due is not None and not ready:
                with game.store.transaction() as db:
                    payload = game.town.hunt_tick(db) if game.town.hunt_due is not None else b''
                    broadcast=game.town.broadcast_tick(db)
                if payload:
                    stem = capture.request('timer', b'', route=route, event='autohunt')
                    self.send(stem, codec.encode_socket_response(payload))
                if broadcast:
                    stem=capture.request('timer',b'',route=route,event='broadcast')
                    self.send(stem,codec.encode_socket_response(broadcast))
                continue
            header=self.readn(6)
            size, _=codec.socket_request_size(header,state)
            raw=header+self.readn(size)
            tag,body,state=codec.decode_socket_request(raw,state)
            commands=body.decode('utf-8')
            stem=capture.request('socket',raw,route=route,tag=tag.hex(),commands=commands)
            payload=game.dispatch(commands,stem)
            if payload:
                self.send(stem,codec.encode_socket_response(payload))

    def http(self, first):
        method, path, version=first.decode('ascii').strip().split()
        raw=bytearray(first)
        length=0
        while len(raw)<65536:
            line=self.rfile.readline(8192)
            if not line: raise EOFError
            raw+=line
            if line in (b'\r\n', b'\n'): break
            if line.lower().startswith(b'content-length:'):
                length=int(line.partition(b':')[2])
        if not 0<=length<=65535: raise ValueError('unsupported body length')
        body=self.readn(length)
        raw+=body
        label='http_'+(re.sub(r'[^A-Za-z0-9]+','_',path.split('?')[0]).strip('_') or 'root')
        metadata=dict(method=method,path=path)
        if method=='GET' and path.startswith('/listkd/idxkd.jsp'):
            payload=('<!--TROODONMARK-->$<cache>borough:'+LIST).encode()
        elif method=='GET' and path.startswith('/local/recharge?'):
            payload=redeem(self.server.store,path)
        elif method=='POST':
            sn=re.search(r'[?&]sn=(\d+)',path)
            seq=int(sn.group(1)) if sn else 0
            route, _, filename = path.split('?')[0].strip('/').partition('/')
            cid = filename.removesuffix('.jsp')
            key = sum(map(ord, cid))
            metadata['commands'] = codec.decode_http_request(body, key, seq).decode()
            stem = self.server.captures.request(label, raw, **metadata)
            with self.server.http_lock:
                if not cid:
                    cid = secrets.token_hex(5)
                    self.server.http_sessions[cid] = Game(self.server.store, self.server.captures, route, transport='http')
                    prefix = lines('<cid>' + cid)
                else:
                    prefix = b''
                game = self.server.http_sessions.get(cid)
                if game is None:
                    self.send(stem, b'HTTP/1.0 204 No Content\r\n\r\n')
                    return
                retry = getattr(game, 'last_http', None)
                if retry and retry[:2] == (seq, body):
                    payload = retry[2]
                else:
                    response = game.dispatch(metadata['commands'], stem)
                    due = game.town.hunt_due
                    if due is not None and monotonic() >= due:
                        with game.store.transaction() as db:
                            response += game.town.hunt_tick(db)
                    if game.town.broadcast_due is not None and monotonic()>=game.town.broadcast_due:
                        with game.store.transaction() as db:
                            response += game.town.broadcast_tick(db)
                    payload = codec.encode_http_response(prefix + response, key)
                    game.last_http = (seq, body, payload)
        else:
            stem=self.server.captures.request(label,raw,**metadata)
            self.send(stem,b'HTTP/1.0 404 Not Found\r\nContent-Length: 0\r\n\r\n')
            return
        if method != "POST":
            stem=self.server.captures.request(label,raw,**metadata)
        self.send(stem, f'HTTP/1.0 200 OK\r\nContent-Length: {len(payload)}\r\nConnection: close\r\n\r\n'.encode()+payload)

class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address=True
    daemon_threads=True

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--captures',type=Path,default=Path(os.environ.get('KD_CAPTURES', WORK/'captures')))
    args=ap.parse_args()
    save_path = Path(os.environ.get('KD_DB', WORK/'data'/'save.db'))
    with save_lock(save_path), Server((HOST,PORT),Session) as server:
        server.store=Save(save_path)
        server.http_sessions={}
        server.http_lock=threading.Lock()
        server.captures=Captures(args.captures)
        print(f'Listening on {HOST}:{PORT}',flush=True)
        server.serve_forever()
