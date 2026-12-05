"""Transactions are scoped to one original-client request."""
import errno
import os
import sqlite3
from pathlib import Path
from contextlib import contextmanager

if os.name == 'nt':
    import msvcrt
else:
    import fcntl


@contextmanager
def save_lock(path):
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(path.name+'-lock').open('a+b') as lock:
        try:
            if os.name == 'nt':
                # Lock the first byte even when the lock file is empty.
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            raise ValueError('存档正在使用，请先退出游戏或等待备份工具完成') from error
        try:
            yield
        finally:
            if os.name == 'nt':
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


class Save:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS accounts (user TEXT PRIMARY KEY, password TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS roles (
                    user TEXT REFERENCES accounts, slot INTEGER CHECK(slot BETWEEN 1 AND 3),
                    name TEXT NOT NULL, sprite INTEGER NOT NULL, scene TEXT DEFAULT 'field',
                    x INTEGER DEFAULT 7, y INTEGER DEFAULT 10, quest INTEGER DEFAULT 0,
                    xp INTEGER DEFAULT 0, PRIMARY KEY(user,slot), UNIQUE(user,name)
                );
            """)

            columns={r[1] for r in db.execute('PRAGMA table_info(roles)')}
            if 'epoch' not in columns:
                db.execute('ALTER TABLE roles ADD COLUMN epoch TEXT')
            db.execute("UPDATE roles SET epoch=lower(hex(randomblob(16))) WHERE epoch IS NULL")
            db.executescript((Path(__file__).with_name('save_town.sql')).read_text())
            db.execute('''CREATE TABLE IF NOT EXISTS forge_pending (
                user TEXT NOT NULL, slot INTEGER NOT NULL, token TEXT NOT NULL, session TEXT NOT NULL,
                phase TEXT NOT NULL, item TEXT NOT NULL, rank INTEGER NOT NULL, stone TEXT NOT NULL,
                ready REAL NOT NULL, PRIMARY KEY(user,slot),
                FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
            )''')
            db.execute('''CREATE TABLE IF NOT EXISTS warehouse_items (
                user TEXT NOT NULL, slot INTEGER NOT NULL, item TEXT NOT NULL,
                qty INTEGER NOT NULL CHECK(qty>0),
                bound_qty INTEGER NOT NULL CHECK(bound_qty BETWEEN 0 AND qty),
                PRIMARY KEY(user,slot,item), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
            )''')
            pet_columns = {
                'allocated': "TEXT NOT NULL DEFAULT '{}'",
                'passive_slots': 'TEXT',
                'auto_skill': 'TEXT',
            }
            for table, additions in {
                'town_state': {
                    'gift_silver': 'INTEGER NOT NULL DEFAULT 0 CHECK(gift_silver>=0)',
                    **{stat: 'INTEGER NOT NULL DEFAULT 0' for stat in
                       ('hp_spent', 'energy_spent', 'pet_hp_spent', 'pet_energy_spent')},
                },
                'inventory': {
                    'bound_qty': 'INTEGER NOT NULL DEFAULT 0 CHECK(bound_qty BETWEEN 0 AND qty)',
                    'orb_spent': 'INTEGER NOT NULL DEFAULT 0',
                    'damaged': 'INTEGER NOT NULL DEFAULT 0 CHECK(damaged IN (0,1))',
                },
                'pet_state': {
                    **pet_columns,
                    'qualities': "TEXT NOT NULL DEFAULT '{}'",
                    'skills': "TEXT NOT NULL DEFAULT '[]'",
                },
                'captured_pets': {
                    **pet_columns,
                    'xp': 'INTEGER NOT NULL DEFAULT 0 CHECK(xp>=0)',
                    'hp_spent': 'INTEGER NOT NULL DEFAULT 0 CHECK(hp_spent>=0)',
                    'energy_spent': 'INTEGER NOT NULL DEFAULT 0 CHECK(energy_spent>=0)',
                },
            }.items():
                columns = {r[1] for r in db.execute(f'PRAGMA table_info({table})')}
                for column, definition in additions.items():
                    if column not in columns:
                        db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
                if table == 'captured_pets' and 'xp' not in columns:
                    db.execute("""INSERT INTO captured_pets(user,slot,species,qualities,skills)
                                  SELECT user,slot,'mantis','{}','[]' FROM inventory
                                  WHERE item='螳螂' AND qty>0""")
            db.execute("INSERT OR IGNORE INTO pet_state(user,slot) SELECT user,slot FROM inventory WHERE item='跳跳猪' AND qty>0")

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute('PRAGMA foreign_keys=ON')
                db.execute('BEGIN IMMEDIATE')
                yield db
        finally:
            db.close()
