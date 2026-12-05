CREATE TABLE IF NOT EXISTS town_state (
    user TEXT, slot INTEGER, silver INTEGER NOT NULL DEFAULT 0 CHECK(silver>=0),
    yuan INTEGER NOT NULL DEFAULT 0 CHECK(yuan>=0), paid INTEGER NOT NULL DEFAULT 0,
    vip INTEGER NOT NULL DEFAULT 0, kills INTEGER NOT NULL DEFAULT 0,
    chests TEXT NOT NULL DEFAULT '', pending TEXT NOT NULL DEFAULT '',
    steps INTEGER NOT NULL DEFAULT 0, mounted INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(user,slot), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS inventory (
    user TEXT, slot INTEGER, item TEXT, qty INTEGER NOT NULL CHECK(qty>=0),
    equipped INTEGER NOT NULL DEFAULT 0, upgrade INTEGER NOT NULL DEFAULT 0, rune INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(user,slot,item), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS recharge (
    nonce TEXT PRIMARY KEY, user TEXT, slot INTEGER, credit INTEGER NOT NULL,
    bonus INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS legacy_progress (
    user TEXT, slot INTEGER, scene TEXT, x INTEGER, y INTEGER, quest INTEGER,
    PRIMARY KEY(user,slot), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS pet_state (
    user TEXT, slot INTEGER, name TEXT NOT NULL DEFAULT '跳跳猪', xp INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(user,slot), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS visited (
    user TEXT, slot INTEGER, scene TEXT, PRIMARY KEY (user,slot,scene),
    FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS captured_pets (
    id INTEGER PRIMARY KEY, user TEXT, slot INTEGER, species TEXT NOT NULL,
    qualities TEXT NOT NULL, skills TEXT NOT NULL,
    FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS forge_lesson (
    user TEXT, slot INTEGER, stage INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user,slot), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS welfare (
    user TEXT, slot INTEGER, salary_left INTEGER, login_day TEXT, streak INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(user,slot), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS daily_activity (
    user TEXT, slot INTEGER, day TEXT, rewards INTEGER NOT NULL DEFAULT 0,
    points INTEGER NOT NULL DEFAULT 0, draws INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(user,slot,day), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS reward_claims (
    user TEXT, slot INTEGER, period TEXT, reward TEXT,
    PRIMARY KEY(user,slot,period,reward), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS weapon_runes (
    user TEXT, slot INTEGER, weapon TEXT, socket TEXT CHECK(socket IN ('main','aux')),
    item TEXT NOT NULL, base INTEGER NOT NULL CHECK(base>0), level INTEGER NOT NULL DEFAULT 0 CHECK(level>=0),
    PRIMARY KEY(user,slot,weapon,socket),
    FOREIGN KEY(user,slot,weapon) REFERENCES inventory(user,slot,item) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS powder_claims (
    user TEXT, slot INTEGER, tier TEXT, next_at INTEGER NOT NULL,
    PRIMARY KEY(user,slot,tier), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS loose_runes (
    id INTEGER PRIMARY KEY, user TEXT, slot INTEGER, item TEXT NOT NULL, base INTEGER NOT NULL, level INTEGER NOT NULL,
    FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS pet_selection (
    user TEXT, slot INTEGER, pet INTEGER CHECK(pet>=0),
    PRIMARY KEY(user,slot), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS pet_pending (
    user TEXT NOT NULL, slot INTEGER NOT NULL, token TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(user,slot), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS dragon_souls (
    user TEXT, slot INTEGER, xp INTEGER NOT NULL DEFAULT 0 CHECK(xp>=0),
    PRIMARY KEY(user,slot), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS dragon_daily (
    user TEXT, slot INTEGER, day TEXT,
    used INTEGER NOT NULL DEFAULT 0 CHECK(used>=0), great INTEGER NOT NULL DEFAULT 0 CHECK(great>=0),
    PRIMARY KEY(user,slot,day), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS qi_channels (
    user TEXT, slot INTEGER, channel TEXT, level INTEGER NOT NULL CHECK(level>0),
    PRIMARY KEY(user,slot,channel), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS warehouse_capacity (
    user TEXT, slot INTEGER, capacity INTEGER NOT NULL CHECK(capacity>0),
    PRIMARY KEY(user,slot), FOREIGN KEY(user,slot) REFERENCES roles ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS arena_local (
    user TEXT NOT NULL, slot INTEGER NOT NULL, points INTEGER NOT NULL CHECK(points>=0),
    wins INTEGER NOT NULL DEFAULT 0, losses INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(user,slot), FOREIGN KEY(user,slot) REFERENCES roles(user,slot) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS arena_weekly (
    user TEXT NOT NULL, slot INTEGER NOT NULL, week TEXT NOT NULL, rank INTEGER NOT NULL,
    PRIMARY KEY(user,slot,week), FOREIGN KEY(user,slot) REFERENCES roles(user,slot) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS local_preferences (
    user TEXT NOT NULL, slot INTEGER NOT NULL, broadcast INTEGER NOT NULL CHECK(broadcast IN (0,1)),
    PRIMARY KEY(user,slot), FOREIGN KEY(user,slot) REFERENCES roles(user,slot) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS local_log (
    id INTEGER PRIMARY KEY, user TEXT NOT NULL, slot INTEGER NOT NULL, channel TEXT NOT NULL, text TEXT NOT NULL,
    FOREIGN KEY(user,slot) REFERENCES roles(user,slot) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS monster_kills (
    user TEXT NOT NULL, slot INTEGER NOT NULL, monster TEXT NOT NULL, qty INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(user,slot,monster), FOREIGN KEY(user,slot) REFERENCES roles(user,slot) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS hired_mercenaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user TEXT NOT NULL, slot INTEGER NOT NULL, kind TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 0 CHECK(active IN (0,1)),
    xp INTEGER NOT NULL DEFAULT 0 CHECK(xp>=0),
    hp_spent INTEGER NOT NULL DEFAULT 0 CHECK(hp_spent>=0),
    mana_spent INTEGER NOT NULL DEFAULT 0 CHECK(mana_spent>=0),
    UNIQUE(user,slot,kind), FOREIGN KEY(user,slot) REFERENCES roles(user,slot) ON DELETE CASCADE
);
CREATE UNIQUE INDEX IF NOT EXISTS hired_mercenaries_active
    ON hired_mercenaries(user,slot) WHERE active=1;
CREATE TABLE IF NOT EXISTS recipe_memory (
    user TEXT NOT NULL, slot INTEGER NOT NULL, capacity INTEGER NOT NULL CHECK(capacity>0),
    PRIMARY KEY(user,slot), FOREIGN KEY(user,slot) REFERENCES roles(user,slot) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS learned_recipes (
    user TEXT NOT NULL, slot INTEGER NOT NULL, recipe TEXT NOT NULL,
    PRIMARY KEY(user,slot,recipe), FOREIGN KEY(user,slot) REFERENCES roles(user,slot) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS talent_ranks (
    user TEXT NOT NULL, slot INTEGER NOT NULL, node TEXT NOT NULL, rank INTEGER NOT NULL CHECK(rank>0),
    PRIMARY KEY(user,slot,node), FOREIGN KEY(user,slot) REFERENCES roles(user,slot) ON DELETE CASCADE
);
