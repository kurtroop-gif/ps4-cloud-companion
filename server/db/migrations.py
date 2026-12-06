SCHEMA = """
CREATE TABLE IF NOT EXISTS feedback_limits (
    telegram_id INTEGER PRIMARY KEY,
    sent_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback_messages (
    admin_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    telegram_id INTEGER NOT NULL,
    PRIMARY KEY (admin_id, message_id)
);
CREATE TABLE IF NOT EXISTS devices (
    device_id TEXT PRIMARY KEY,
    console_name TEXT,
    code TEXT UNIQUE,
    expires_at INTEGER NOT NULL,
    telegram_id INTEGER,
    api_token TEXT UNIQUE,
    recovery_enabled INTEGER NOT NULL DEFAULT 0 CHECK(recovery_enabled IN (0, 1)),
    encrypted_recovery_key BLOB
);
CREATE TABLE IF NOT EXISTS recovery_transfers (
    device_id TEXT PRIMARY KEY,
    transfer_id TEXT NOT NULL UNIQUE,
    encrypted_key BLOB NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    telegram_id INTEGER PRIMARY KEY,
    plan TEXT NOT NULL DEFAULT 'free' CHECK(plan IN ('free', 'pro')),
    pro_expires_at TEXT,
    is_banned INTEGER NOT NULL DEFAULT 0 CHECK(is_banned IN (0, 1)),
    display_name TEXT,
    username TEXT
);
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES users(telegram_id),
    provider TEXT NOT NULL,
    charge_id TEXT NOT NULL UNIQUE,
    payload TEXT NOT NULL,
    amount INTEGER NOT NULL CHECK(amount > 0),
    currency TEXT NOT NULL,
    days INTEGER NOT NULL CHECK(days >= 0),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS payments_account ON payments(account_id, id);
CREATE INDEX IF NOT EXISTS devices_user ON devices(telegram_id);
CREATE INDEX IF NOT EXISTS devices_expiry ON devices(expires_at) WHERE code IS NOT NULL;
CREATE TABLE IF NOT EXISTS console_profiles (
    device_id TEXT NOT NULL,
    ps4_user_id INTEGER NOT NULL,
    ps4_user_name TEXT NOT NULL,
    account_id TEXT,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (device_id, ps4_user_id)
);
CREATE TABLE IF NOT EXISTS saves (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER NOT NULL,
    title_id TEXT NOT NULL,
    game_name TEXT NOT NULL,
    game_title TEXT,
    save_subtitle TEXT,
    dir_name TEXT,
    filename TEXT NOT NULL,
    size INTEGER NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE TABLE IF NOT EXISTS imported_saves (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER NOT NULL,
    filename TEXT NOT NULL,
    title_id TEXT NOT NULL,
    slot TEXT NOT NULL,
    subtitle TEXT NOT NULL,
    account_id TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS imported_owner ON imported_saves(telegram_id, id DESC);
CREATE TABLE IF NOT EXISTS restore_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL,
    ps4_user_id INTEGER NOT NULL,
    title_id TEXT NOT NULL,
    slot TEXT NOT NULL,
    save_id INTEGER,
    package TEXT,
    status TEXT NOT NULL DEFAULT 'queued'
);
CREATE INDEX IF NOT EXISTS restore_target ON restore_jobs(device_id, ps4_user_id, title_id, status);
CREATE INDEX IF NOT EXISTS saves_user_title ON saves(telegram_id, title_id, id DESC);
CREATE TABLE IF NOT EXISTS web_tokens (
    digest TEXT PRIMARY KEY,
    telegram_id INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('link', 'session')),
    expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS web_tokens_expiry ON web_tokens(expires_at);
CREATE TABLE IF NOT EXISTS title_regions (
    title_id TEXT PRIMARY KEY,
    group_id TEXT NOT NULL,
    region TEXT NOT NULL CHECK(region IN ('US', 'EU', 'JP', 'ASIA')),
    game_name TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS title_regions_group ON title_regions(group_id, region, title_id);
CREATE TABLE IF NOT EXISTS cheats (
    id INTEGER PRIMARY KEY,
    title_id TEXT NOT NULL,
    game_name TEXT NOT NULL,
    version TEXT NOT NULL,
    cheat_name TEXT NOT NULL,
    format TEXT NOT NULL CHECK(format IN ('json', 'shn')),
    payload_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE(title_id, version, cheat_name, format)
);
"""


USER_COLUMNS = {
    "plan": "TEXT NOT NULL DEFAULT 'free' CHECK(plan IN ('free', 'pro'))",
    "pro_expires_at": "TEXT",
    "is_banned": "INTEGER NOT NULL DEFAULT 0 CHECK(is_banned IN (0, 1))",
    "display_name": "TEXT",
    "username": "TEXT",
}


async def migrate_users(connection):
    columns = await connection.execute_fetchall("PRAGMA table_info(users)")
    existing = {column["name"] for column in columns}
    for name, definition in USER_COLUMNS.items():
        if name not in existing:
            await connection.execute(f"ALTER TABLE users ADD COLUMN {name} {definition}")


async def migrate(connection):
    await connection.executescript("PRAGMA journal_mode=WAL; PRAGMA secure_delete=ON; " + SCHEMA)
    device_columns = {column["name"] for column in await connection.execute_fetchall("PRAGMA table_info(devices)")}
    if "recovery_enabled" not in device_columns:
        await connection.execute(
            "ALTER TABLE devices ADD COLUMN recovery_enabled INTEGER NOT NULL DEFAULT 0 CHECK(recovery_enabled IN (0, 1))"
        )
    if "encrypted_recovery_key" not in device_columns:
        await connection.execute("ALTER TABLE devices ADD COLUMN encrypted_recovery_key BLOB")
    columns = await connection.execute_fetchall("PRAGMA table_info(saves)")
    existing = {column["name"] for column in columns}
    additions = {
        "pinned": "INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0, 1))",
        "game_title": "TEXT",
        "save_subtitle": "TEXT",
        "dir_name": "TEXT",
        "source_device_id": "TEXT",
        "ps4_user_id": "INTEGER",
        "ps4_user_name": "TEXT",
    }
    for name, schema in additions.items():
        if name not in existing:
            await connection.execute(f"ALTER TABLE saves ADD COLUMN {name} {schema}")
    profiles = await connection.execute_fetchall("PRAGMA table_info(console_profiles)")
    if not any(column["name"] == "account_id" for column in profiles):
        await connection.execute("ALTER TABLE console_profiles ADD COLUMN account_id TEXT")
    await migrate_users(connection)
    await connection.execute("""INSERT OR IGNORE INTO users (telegram_id)
        SELECT telegram_id FROM devices WHERE telegram_id IS NOT NULL
        UNION SELECT telegram_id FROM saves
        UNION SELECT telegram_id FROM web_tokens""")
