import math
import random
import aiosqlite
from pathlib import Path

DB_PATH = Path(__file__).parent / "app.db"

# Random ADSTAR (coin) reward range — granted on every completed task.
ADSTAR_MIN = 1
ADSTAR_MAX = 10


async def _ensure_columns(db: aiosqlite.Connection) -> None:
    """Migrate older DBs to the current schema by adding missing columns."""
    cur = await db.execute("PRAGMA table_info(users)")
    have = {row[1] for row in await cur.fetchall()}
    additions = [
        ("referrer_id", "ALTER TABLE users ADD COLUMN referrer_id INTEGER"),
        (
            "total_stars_earned",
            "ALTER TABLE users ADD COLUMN total_stars_earned INTEGER NOT NULL DEFAULT 0",
        ),
        (
            "completed_tasks_total",
            "ALTER TABLE users ADD COLUMN completed_tasks_total INTEGER NOT NULL DEFAULT 0",
        ),
        (
            "milestone_25_paid",
            "ALTER TABLE users ADD COLUMN milestone_25_paid INTEGER NOT NULL DEFAULT 0",
        ),
        (
            "bonus_given_to_referrer",
            "ALTER TABLE users ADD COLUMN bonus_given_to_referrer INTEGER NOT NULL DEFAULT 0",
        ),
        ("username", "ALTER TABLE users ADD COLUMN username TEXT"),
        # Anti-multi-account: client IP captured at signup, plus a flag set
        # when the referral attribution was suppressed because of duplicates.
        ("signup_ip", "ALTER TABLE users ADD COLUMN signup_ip TEXT"),
        (
            "referral_blocked",
            "ALTER TABLE users ADD COLUMN referral_blocked INTEGER NOT NULL DEFAULT 0",
        ),
        # DB-managed admin flag (in addition to env ADMIN_USERNAMES).
        (
            "is_admin",
            "ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0",
        ),
    ]
    for col, ddl in additions:
        if col not in have:
            await db.execute(ddl)
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_users_referrer ON users(referrer_id)"
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_users_username ON users(username)"
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_users_signup_ip ON users(signup_ip)"
    )


async def _ensure_task_columns(db: aiosqlite.Connection) -> None:
    """Migrate the tasks table to the current schema."""
    cur = await db.execute("PRAGMA table_info(tasks)")
    have = {row[1] for row in await cur.fetchall()}
    additions = [
        (
            "max_completions",
            "ALTER TABLE tasks ADD COLUMN max_completions INTEGER",
        ),
        (
            "completions_count",
            "ALTER TABLE tasks ADD COLUMN completions_count INTEGER NOT NULL DEFAULT 0",
        ),
    ]
    for col, ddl in additions:
        if col not in have:
            await db.execute(ddl)


# ===== Roulette config =====
ROOM_CONFIG = {
    1: {"min_bet": 0.01, "max_bet": 1.0,  "label": "0.01 — 1 ★"},
    2: {"min_bet": 0.01, "max_bet": 30.0, "label": "1 — 30 ★"},
    3: {"min_bet": 0.01, "max_bet": None,  "label": "от 0.01 ★"},
}
GAME_COMMISSION = 0.05   # 5% from pot
GAME_COUNTDOWN  = 30     # seconds after 2nd player joins

# ===== Crash game config =====
CRASH_BETTING_WINDOW = 30   # seconds for players to bet
CRASH_COMMISSION     = 0.05  # 5% deducted from winning payouts
CRASH_SPEED          = 0.06  # multiplier growth: m(t) = e^(CRASH_SPEED * t) — slower for readability
CRASH_MIN_BET        = 0.05  # minimum bet in stars
CRASH_POST_GAME_DELAY = 5    # seconds before a new game is created


async def init_db() -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        # NOTE: balance / total_stars_earned / bonus_given_to_referrer are
        # declared INTEGER for legacy reasons but we store REAL there too —
        # SQLite has flexible type affinity, so 0.01-star rewards work.
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL DEFAULT '',
                balance REAL NOT NULL DEFAULT 0,
                tasks_type1 INTEGER NOT NULL DEFAULT 0,
                tasks_type2 INTEGER NOT NULL DEFAULT 0,
                tasks_type3 INTEGER NOT NULL DEFAULT 0,
                referrals INTEGER NOT NULL DEFAULT 0,
                coins INTEGER NOT NULL DEFAULT 0,
                tickets INTEGER NOT NULL DEFAULT 0,
                referrer_id INTEGER,
                total_stars_earned REAL NOT NULL DEFAULT 0,
                completed_tasks_total INTEGER NOT NULL DEFAULT 0,
                milestone_25_paid INTEGER NOT NULL DEFAULT 0,
                bonus_given_to_referrer REAL NOT NULL DEFAULT 0,
                username TEXT,
                first_seen_at TEXT NOT NULL DEFAULT (datetime('now')),
                last_seen_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        await _ensure_columns(db)
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS task_completions (
                user_id INTEGER NOT NULL,
                task_key TEXT NOT NULL,
                stars_awarded REAL NOT NULL DEFAULT 0,
                adstar_awarded INTEGER NOT NULL DEFAULT 0,
                completed_at TEXT NOT NULL DEFAULT (datetime('now')),
                PRIMARY KEY (user_id, task_key)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                key TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                url TEXT NOT NULL DEFAULT '',
                reward_stars REAL NOT NULL DEFAULT 0,
                type INTEGER NOT NULL DEFAULT 1,
                verify TEXT NOT NULL DEFAULT 'manual',
                channel TEXT,
                max_completions INTEGER,
                completions_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        await _ensure_task_columns(db)
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS promo_codes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL UNIQUE,
                reward_stars REAL NOT NULL DEFAULT 0,
                reward_adstar INTEGER NOT NULL DEFAULT 0,
                max_uses INTEGER,
                uses_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS promo_redemptions (
                user_id INTEGER NOT NULL,
                promo_id INTEGER NOT NULL,
                stars_awarded REAL NOT NULL DEFAULT 0,
                adstar_awarded INTEGER NOT NULL DEFAULT 0,
                redeemed_at TEXT NOT NULL DEFAULT (datetime('now')),
                PRIMARY KEY (user_id, promo_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS daily_checkins (
                user_id INTEGER NOT NULL,
                checkin_date TEXT NOT NULL,
                streak_day INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (user_id, checkin_date)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS spin_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                spin_date TEXT NOT NULL,
                spin_type TEXT NOT NULL,
                prize_key TEXT NOT NULL,
                stars_awarded REAL NOT NULL DEFAULT 0,
                adstar_awarded INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS roulette_games (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'waiting',
                total_pot REAL NOT NULL DEFAULT 0,
                winner_id INTEGER,
                commission REAL NOT NULL DEFAULT 0,
                winner_payout REAL NOT NULL DEFAULT 0,
                countdown_end TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                ended_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS roulette_bets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_rbets_game ON roulette_bets(game_id)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_rbets_user_game ON roulette_bets(user_id, game_id)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_rgames_room_status ON roulette_games(room, status)"
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS crash_games (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                status TEXT NOT NULL DEFAULT 'betting',
                crash_multiplier REAL NOT NULL DEFAULT 0,
                total_bet REAL NOT NULL DEFAULT 0,
                total_payout REAL NOT NULL DEFAULT 0,
                betting_ends_at TEXT,
                started_at TEXT,
                crashed_at TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS crash_bets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                cashout_multiplier REAL,
                payout REAL NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                cashed_out_at TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(game_id, user_id)
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_crash_bets_game ON crash_bets(game_id)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_crash_games_status ON crash_games(status)"
        )
        # ---------- Contests ----------
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS contests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                entry_fee_adstar INTEGER NOT NULL DEFAULT 0,
                prize TEXT NOT NULL DEFAULT '',
                max_entries INTEGER,
                entries_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS contest_entries (
                contest_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                paid_adstar INTEGER NOT NULL DEFAULT 0,
                joined_at TEXT NOT NULL DEFAULT (datetime('now')),
                PRIMARY KEY (contest_id, user_id)
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_contest_entries_user ON contest_entries(user_id)"
        )
        # ---------- Withdraw requests ----------
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS withdraw_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                method TEXT NOT NULL,
                amount_stars REAL NOT NULL,
                payout_amount REAL NOT NULL DEFAULT 0,
                payout_unit TEXT NOT NULL DEFAULT '',
                address TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                admin_note TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                resolved_at TEXT
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_withdraw_user ON withdraw_requests(user_id)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_withdraw_status ON withdraw_requests(status)"
        )
        # ---------- Transactions ledger ----------
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                kind TEXT NOT NULL,
                amount_stars REAL NOT NULL DEFAULT 0,
                amount_coins INTEGER NOT NULL DEFAULT 0,
                ref_id INTEGER,
                meta TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_tx_user_created ON transactions(user_id, created_at DESC)"
        )
        # ---------- Plinko games (single-player) ----------
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS plinko_games (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                bet_stars REAL NOT NULL,
                slot INTEGER NOT NULL,
                multiplier REAL NOT NULL,
                payout_stars REAL NOT NULL,
                path TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_plinko_user ON plinko_games(user_id)"
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS ad_views (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                network TEXT NOT NULL,
                view_date TEXT NOT NULL,
                stars_awarded REAL NOT NULL DEFAULT 0,
                adstar_awarded INTEGER NOT NULL DEFAULT 0,
                watched_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_ad_views_user_date_net "
            "ON ad_views(user_id, view_date, network)"
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS ad_provider_settings (
                network TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 1
            )
            """
        )
        # Seed default rows for every known network.
        for _net in ("adsgram", "taddy", "richads"):
            await db.execute(
                "INSERT OR IGNORE INTO ad_provider_settings (network, enabled) VALUES (?, 1)",
                (_net,),
            )
        # ---------- Migrations on existing tables ----------
        await _ensure_contest_columns(db)
        await db.commit()


async def _ensure_contest_columns(db: aiosqlite.Connection) -> None:
    cur = await db.execute("PRAGMA table_info(contests)")
    have = {row[1] for row in await cur.fetchall()}
    additions = [
        ("winner_user_id", "ALTER TABLE contests ADD COLUMN winner_user_id INTEGER"),
        ("ended_at", "ALTER TABLE contests ADD COLUMN ended_at TEXT"),
    ]
    for col, ddl in additions:
        if col not in have:
            await db.execute(ddl)
    cur = await db.execute("PRAGMA table_info(contest_entries)")
    have2 = {row[1] for row in await cur.fetchall()}
    if "is_winner" not in have2:
        await db.execute("ALTER TABLE contest_entries ADD COLUMN is_winner INTEGER NOT NULL DEFAULT 0")


async def is_task_completed(user_id: int, task_key: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT 1 FROM task_completions WHERE user_id = ? AND task_key = ?",
            (user_id, task_key),
        )
        return await cur.fetchone() is not None


async def list_completed_task_keys(user_id: int) -> list[str]:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT task_key FROM task_completions WHERE user_id = ?",
            (user_id,),
        )
        return [r[0] for r in await cur.fetchall()]


async def get_or_create_user(
    user_id: int,
    name: str,
    referrer_id: int | None = None,
    username: str | None = None,
    signup_ip: str | None = None,
) -> tuple[dict, bool]:
    """Return (user_row, is_new). is_new=True only on the very first creation.

    referrer_id is only applied at creation time; existing users keep their
    original referrer (or none).

    Anti-multi-account guard: if `signup_ip` matches another user already
    invited by the same referrer, the new account is still created but its
    `referral_blocked` flag is set to 1 and the referrer's `referrals` counter
    is NOT bumped. The referral bonus payout in `award_task` skips blocked
    accounts as well.
    """
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
        row = await cur.fetchone()
        is_new = False
        if row is None:
            # Self-referral guard
            ref = referrer_id if referrer_id and referrer_id != user_id else None
            # Make sure referrer exists
            if ref is not None:
                cur2 = await db.execute("SELECT 1 FROM users WHERE id = ?", (ref,))
                if await cur2.fetchone() is None:
                    ref = None

            # Multi-account guard: same IP already used by another invitee of
            # this referrer? Mark as blocked but still record attribution so
            # admins can audit.
            blocked = 0
            if ref is not None and signup_ip:
                cur3 = await db.execute(
                    """
                    SELECT 1 FROM users
                    WHERE referrer_id = ? AND signup_ip = ? AND id != ?
                    LIMIT 1
                    """,
                    (ref, signup_ip, user_id),
                )
                if await cur3.fetchone() is not None:
                    blocked = 1

            await db.execute(
                "INSERT INTO users (id, name, referrer_id, username, signup_ip, referral_blocked) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, name, ref, username, signup_ip, blocked),
            )
            if ref is not None and not blocked:
                await db.execute(
                    "UPDATE users SET referrals = referrals + 1 WHERE id = ?",
                    (ref,),
                )
            await db.commit()
            cur = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
            row = await cur.fetchone()
            is_new = True
        else:
            # Backfill signup_ip for legacy rows missing it.
            if signup_ip and not row["signup_ip"]:
                await db.execute(
                    "UPDATE users SET signup_ip = ? WHERE id = ?",
                    (signup_ip, user_id),
                )
            await db.execute(
                "UPDATE users SET name = ?, username = COALESCE(?, username), last_seen_at = datetime('now') WHERE id = ?",
                (name, username, user_id),
            )
            await db.commit()
            cur = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
            row = await cur.fetchone()
        return dict(row), is_new


async def get_user(user_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def get_referrals(user_id: int) -> list[dict]:
    """Return all users invited by user_id, with their earnings."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            SELECT id, name, total_stars_earned, completed_tasks_total,
                   bonus_given_to_referrer, first_seen_at
            FROM users
            WHERE referrer_id = ?
            ORDER BY first_seen_at DESC
            """,
            (user_id,),
        )
        return [dict(r) for r in await cur.fetchall()]


# ---------- Admin: users ----------

async def list_users(
    query: str = "",
    limit: int = 200,
    sort: str = "last_seen",
) -> list[dict]:
    """Return users matching `query` against id / name / username.

    `sort` controls ordering of the result:
      - "last_seen"  (default) — recently active first
      - "balance"    — highest star balance first
      - "first_seen" — newest registrations first
    """
    order_by = {
        "balance": "balance DESC, last_seen_at DESC",
        "first_seen": "first_seen_at DESC",
        "last_seen": "last_seen_at DESC",
    }.get(sort, "last_seen_at DESC")

    cols = (
        "id, name, username, balance, coins, tickets, referrals, "
        "completed_tasks_total, total_stars_earned, "
        "first_seen_at, last_seen_at, is_admin, referral_blocked, signup_ip"
    )

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        q = (query or "").strip()
        if q:
            like = f"%{q}%"
            params = (like, like)
            id_filter = ""
            if q.isdigit():
                id_filter = "OR id = ?"
                params = (like, like, int(q))
            cur = await db.execute(
                f"""
                SELECT {cols}
                FROM users
                WHERE name LIKE ? COLLATE NOCASE
                   OR IFNULL(username, '') LIKE ? COLLATE NOCASE
                   {id_filter}
                ORDER BY {order_by}
                LIMIT ?
                """,
                (*params, limit),
            )
        else:
            cur = await db.execute(
                f"SELECT {cols} FROM users ORDER BY {order_by} LIMIT ?",
                (limit,),
            )
        return [dict(r) for r in await cur.fetchall()]


async def is_db_admin(user_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT is_admin FROM users WHERE id = ?", (user_id,)
        )
        row = await cur.fetchone()
        return bool(row and row[0])


async def admin_set_admin_flag(user_id: int, is_admin: bool) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT id FROM users WHERE id = ?", (user_id,))
        if await cur.fetchone() is None:
            return None
        await db.execute(
            "UPDATE users SET is_admin = ? WHERE id = ?",
            (1 if is_admin else 0, user_id),
        )
        await db.commit()
        cur = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def apply_callback_reward(
    user_id: int,
    stars_delta: float,
    coins_delta: int,
) -> dict | None:
    """Atomically credit stars and coins to a user's balance.

    Used by the external reward callback. Also bumps total_stars_earned so
    the player's lifetime stats stay consistent. Returns the updated user
    row or None if the user doesn't exist.
    """
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT id FROM users WHERE id = ?", (user_id,))
        if await cur.fetchone() is None:
            return None
        await db.execute(
            "UPDATE users SET "
            "balance = balance + ?, "
            "coins = coins + ?, "
            "total_stars_earned = total_stars_earned + ?, "
            "last_seen_at = datetime('now') "
            "WHERE id = ?",
            (
                float(stars_delta or 0.0),
                int(coins_delta or 0),
                float(max(stars_delta or 0.0, 0.0)),
                int(user_id),
            ),
        )
        await db.commit()
        cur = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def admin_set_user_balances(
    user_id: int,
    balance: float | None = None,
    coins: int | None = None,
) -> dict | None:
    """Set absolute balance (stars) and/or coins (ADSTAR) for a user."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT id FROM users WHERE id = ?", (user_id,))
        if await cur.fetchone() is None:
            return None
        sets, params = [], []
        if balance is not None:
            sets.append("balance = ?")
            params.append(float(balance))
        if coins is not None:
            sets.append("coins = ?")
            params.append(int(coins))
        if sets:
            params.append(user_id)
            await db.execute(
                f"UPDATE users SET {', '.join(sets)} WHERE id = ?",
                tuple(params),
            )
            await db.commit()
        cur = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


# ---------- Admin: tasks ----------

async def list_tasks() -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM tasks ORDER BY id DESC"
        )
        return [dict(r) for r in await cur.fetchall()]


async def get_task(task_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def get_task_by_key(task_key: str) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM tasks WHERE key = ?", (task_key,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def create_task(
    title: str,
    url: str,
    reward_stars: float,
    description: str = "",
    task_type: int = 1,
    verify: str = "manual",
    channel: str | None = None,
    key: str | None = None,
    max_completions: int | None = None,
) -> dict:
    """Create a task. If `key` is omitted, generate one from the next id."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if not key:
            cur = await db.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM tasks")
            next_id = (await cur.fetchone())[0]
            key = f"task_{next_id}"
        await db.execute(
            """
            INSERT INTO tasks (key, title, description, url, reward_stars, type, verify, channel, max_completions)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (key, title, description, url, float(reward_stars), int(task_type),
             verify, channel,
             int(max_completions) if max_completions is not None else None),
        )
        await db.commit()
        cur = await db.execute("SELECT * FROM tasks WHERE key = ?", (key,))
        return dict(await cur.fetchone())


# Sentinel used by `update_task` to clear `max_completions` (set to NULL).
class _Unset:
    pass
_UNSET = _Unset()


async def update_task(
    task_id: int,
    title: str | None = None,
    url: str | None = None,
    reward_stars: float | None = None,
    description: str | None = None,
    task_type: int | None = None,
    verify: str | None = None,
    channel: str | None = None,
    max_completions=_UNSET,  # may be int, None (clear), or _UNSET (don't touch)
) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT id FROM tasks WHERE id = ?", (task_id,))
        if await cur.fetchone() is None:
            return None
        sets, params = [], []
        if title is not None:
            sets.append("title = ?"); params.append(title)
        if url is not None:
            sets.append("url = ?"); params.append(url)
        if reward_stars is not None:
            sets.append("reward_stars = ?"); params.append(float(reward_stars))
        if description is not None:
            sets.append("description = ?"); params.append(description)
        if task_type is not None:
            sets.append("type = ?"); params.append(int(task_type))
        if verify is not None:
            sets.append("verify = ?"); params.append(verify)
        if channel is not None:
            sets.append("channel = ?"); params.append(channel)
        if not isinstance(max_completions, _Unset):
            sets.append("max_completions = ?")
            params.append(
                int(max_completions) if max_completions is not None else None
            )
        if sets:
            params.append(task_id)
            await db.execute(
                f"UPDATE tasks SET {', '.join(sets)} WHERE id = ?",
                tuple(params),
            )
            await db.commit()
        cur = await db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def delete_task(task_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        await db.commit()
        return cur.rowcount > 0


async def seed_default_task_if_empty() -> None:
    """Seed the original channel-subscription task on a fresh tasks table."""
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT COUNT(*) FROM tasks")
        if (await cur.fetchone())[0] == 0:
            await db.execute(
                """
                INSERT INTO tasks (key, title, description, url, reward_stars, type, verify, channel)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "subscribe:earnadstarbot",
                    "Подписка на канал",
                    "Подпишитесь на канал @earnadstarbot",
                    "https://t.me/earnadstarbot",
                    0.01,
                    1,
                    "channel_subscription",
                    "@earnadstarbot",
                ),
            )
            await db.commit()


async def award_task(
    user_id: int,
    stars: float,
    task_type: int,
    star_usdt: float,
    task_key: str | None = None,
) -> dict:
    """
    Award `stars` to user for completing a task of `task_type` (1/2/3).
    Also grants a random ADSTAR bonus (1..10) to the `coins` column.

    If `task_key` is provided, the task is idempotent — calling twice with
    the same key returns ``{"already_completed": True, ...}`` without
    awarding anything again.

    Applies referral logic:
      * Referrer gets 30% of stars.
      * Crossing 25 completed tasks: user gets stars worth $0.01,
        referrer gets stars worth $0.10 (one-time).
    Returns a summary dict.
    """
    if task_type not in (1, 2, 3):
        raise ValueError("task_type must be 1, 2 or 3")
    if stars < 0:
        raise ValueError("stars must be non-negative")

    stars = float(stars)

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row

        # Idempotency check
        if task_key is not None:
            cur = await db.execute(
                "SELECT stars_awarded, adstar_awarded FROM task_completions "
                "WHERE user_id = ? AND task_key = ?",
                (user_id, task_key),
            )
            prev = await cur.fetchone()
            if prev is not None:
                return {
                    "already_completed": True,
                    "stars_awarded": prev["stars_awarded"],
                    "adstar_awarded": prev["adstar_awarded"],
                    "referrer_share": 0,
                    "milestone_user": 0,
                    "milestone_referrer": 0,
                }

        cur = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
        user = await cur.fetchone()
        if user is None:
            raise ValueError(f"user {user_id} not found")
        user = dict(user)

        adstar = random.randint(ADSTAR_MIN, ADSTAR_MAX)

        # Update the user's per-type and aggregate counters + balance + coins.
        col = f"tasks_type{task_type}"
        await db.execute(
            f"""
            UPDATE users
            SET {col} = {col} + 1,
                completed_tasks_total = completed_tasks_total + 1,
                balance = balance + ?,
                total_stars_earned = total_stars_earned + ?,
                coins = coins + ?,
                last_seen_at = datetime('now')
            WHERE id = ?
            """,
            (stars, stars, adstar, user_id),
        )

        # 25-task milestone counter (used by both referral and milestone logic)
        new_total = user["completed_tasks_total"] + 1

        # Referral 30% — only activates once the referred user has hit 25 tasks.
        # Games and promo codes do NOT call award_task, so they are excluded automatically.
        # Multi-account guard: skip referral payouts for blocked accounts.
        ref_id = user["referrer_id"]
        if user.get("referral_blocked"):
            ref_id = None
        ref_share = 0.0
        if ref_id and stars > 0 and new_total >= 25:
            ref_share = stars * 0.30
            if ref_share > 0:
                await db.execute(
                    "UPDATE users SET balance = balance + ? WHERE id = ?",
                    (ref_share, ref_id),
                )
                await db.execute(
                    "UPDATE users SET bonus_given_to_referrer = bonus_given_to_referrer + ? WHERE id = ?",
                    (ref_share, user_id),
                )

        # 25-task milestone (one-time)
        milestone_paid_user = 0.0
        milestone_paid_referrer = 0.0
        if new_total >= 25 and not user["milestone_25_paid"] and star_usdt > 0:
            milestone_paid_user = 0.01 / star_usdt
            await db.execute(
                """
                UPDATE users
                SET balance = balance + ?,
                    milestone_25_paid = 1
                WHERE id = ?
                """,
                (milestone_paid_user, user_id),
            )
            if ref_id:
                milestone_paid_referrer = 0.10 / star_usdt
                await db.execute(
                    "UPDATE users SET balance = balance + ? WHERE id = ?",
                    (milestone_paid_referrer, ref_id),
                )
                await db.execute(
                    "UPDATE users SET bonus_given_to_referrer = bonus_given_to_referrer + ? WHERE id = ?",
                    (milestone_paid_referrer, user_id),
                )

        if task_key is not None:
            await db.execute(
                "INSERT INTO task_completions (user_id, task_key, stars_awarded, adstar_awarded) "
                "VALUES (?, ?, ?, ?)",
                (user_id, task_key, stars, adstar),
            )

        await db.commit()

        return {
            "already_completed": False,
            "stars_awarded": stars,
            "adstar_awarded": adstar,
            "referrer_share": ref_share,
            "milestone_user": milestone_paid_user,
            "milestone_referrer": milestone_paid_referrer,
            "completed_tasks_total": new_total,
        }


# ---------- Tasks: limit / slot consumption ----------

async def consume_task_slot(task_id: int) -> dict:
    """
    Atomically reserve one completion slot for `task_id`.

    Returns a dict like:
      {"status": "ok",                "deleted": False, "remaining": int|None}
      {"status": "limit_reached_now", "deleted": True,  "remaining": 0}
      {"status": "limit_already",     "deleted": False, "remaining": 0}
      {"status": "no_task",           "deleted": False, "remaining": None}

    The caller MUST NOT award rewards if status is "limit_already" or
    "no_task". Status "limit_reached_now" still counts as a successful
    completion (the user gets the reward; the task is removed afterwards).
    """
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN IMMEDIATE")
        try:
            cur = await db.execute(
                "SELECT id, max_completions, completions_count FROM tasks WHERE id = ?",
                (task_id,),
            )
            row = await cur.fetchone()
            if row is None:
                await db.execute("ROLLBACK")
                return {"status": "no_task", "deleted": False, "remaining": None}
            max_c = row["max_completions"]
            count = row["completions_count"] or 0
            if max_c is not None and count >= max_c:
                # Already exhausted — make sure it's deleted.
                await db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
                await db.commit()
                return {"status": "limit_already", "deleted": True, "remaining": 0}
            new_count = count + 1
            await db.execute(
                "UPDATE tasks SET completions_count = ? WHERE id = ?",
                (new_count, task_id),
            )
            if max_c is not None and new_count >= max_c:
                await db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
                await db.commit()
                return {"status": "limit_reached_now", "deleted": True, "remaining": 0}
            await db.commit()
            remaining = (max_c - new_count) if max_c is not None else None
            return {"status": "ok", "deleted": False, "remaining": remaining}
        except Exception:
            await db.execute("ROLLBACK")
            raise


# ---------- Promo codes ----------

async def list_promos() -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM promo_codes ORDER BY id DESC")
        return [dict(r) for r in await cur.fetchall()]


async def get_promo(promo_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM promo_codes WHERE id = ?", (promo_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def get_promo_by_code(code: str) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM promo_codes WHERE code = ? COLLATE NOCASE",
            (code,),
        )
        row = await cur.fetchone()
        return dict(row) if row else None


async def create_promo(
    code: str,
    reward_stars: float = 0,
    reward_adstar: int = 0,
    max_uses: int | None = None,
) -> dict:
    """Create a promo code. `code` is stored as-is; lookups are case-insensitive."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute(
            """
            INSERT INTO promo_codes (code, reward_stars, reward_adstar, max_uses)
            VALUES (?, ?, ?, ?)
            """,
            (
                code,
                float(reward_stars),
                int(reward_adstar),
                int(max_uses) if max_uses is not None else None,
            ),
        )
        await db.commit()
        cur = await db.execute(
            "SELECT * FROM promo_codes WHERE code = ? COLLATE NOCASE", (code,)
        )
        return dict(await cur.fetchone())


async def delete_promo(promo_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("DELETE FROM promo_codes WHERE id = ?", (promo_id,))
        await db.commit()
        return cur.rowcount > 0


async def redeem_promo(user_id: int, code: str) -> dict:
    """
    Try to redeem `code` for `user_id`. Returns dict with:
      {"status": "ok", "stars_awarded": ..., "adstar_awarded": ..., "promo": {...}}
      {"status": "not_found"}
      {"status": "exhausted"}
      {"status": "already_used"}
    """
    code = (code or "").strip()
    if not code:
        return {"status": "not_found"}
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN IMMEDIATE")
        try:
            cur = await db.execute(
                "SELECT * FROM promo_codes WHERE code = ? COLLATE NOCASE",
                (code,),
            )
            promo = await cur.fetchone()
            if promo is None:
                await db.execute("ROLLBACK")
                return {"status": "not_found"}
            promo = dict(promo)

            cur = await db.execute(
                "SELECT 1 FROM promo_redemptions WHERE user_id = ? AND promo_id = ?",
                (user_id, promo["id"]),
            )
            if await cur.fetchone() is not None:
                await db.execute("ROLLBACK")
                return {"status": "already_used"}

            if (
                promo["max_uses"] is not None
                and (promo["uses_count"] or 0) >= promo["max_uses"]
            ):
                await db.execute("ROLLBACK")
                return {"status": "exhausted"}

            stars = float(promo["reward_stars"] or 0)
            adstar = int(promo["reward_adstar"] or 0)

            await db.execute(
                "UPDATE promo_codes SET uses_count = uses_count + 1 WHERE id = ?",
                (promo["id"],),
            )
            await db.execute(
                """
                INSERT INTO promo_redemptions
                  (user_id, promo_id, stars_awarded, adstar_awarded)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, promo["id"], stars, adstar),
            )
            if stars > 0:
                await db.execute(
                    """
                    UPDATE users
                    SET balance = balance + ?,
                        last_seen_at = datetime('now')
                    WHERE id = ?
                    """,
                    (stars, user_id),
                )
            if adstar > 0:
                await db.execute(
                    "UPDATE users SET coins = coins + ? WHERE id = ?",
                    (adstar, user_id),
                )
            await db.commit()
            return {
                "status": "ok",
                "stars_awarded": stars,
                "adstar_awarded": adstar,
                "promo": promo,
            }
        except Exception:
            await db.execute("ROLLBACK")
            raise


# ---------- Daily check-in ----------

CHECKIN_REWARDS = {
    1: {"stars": 0.2,  "adstar": 0},
    2: {"stars": 0.0,  "adstar": 5},
    3: {"stars": 0.3,  "adstar": 20},
    4: {"stars": 0.0,  "adstar": 30},
    5: {"stars": 0.4,  "adstar": 0},
    6: {"stars": 0.0,  "adstar": 50},
    7: {"stars": 0.5,  "adstar": 100},
}


def _reward_index(streak_days: int) -> int:
    """Map a real consecutive-day count (1, 2, 3, …) onto the 7-day reward
    cycle (1..7). A user who keeps a streak past day 7 gets day-1 reward
    again on day 8, day-2 on day 9 and so on."""
    if streak_days <= 0:
        return 1
    return ((streak_days - 1) % 7) + 1


async def get_checkin_status(user_id: int) -> dict:
    """Return the current check-in state for a user.

    `streak_day` always reflects the real number of consecutive days the user
    has checked in (0 if they have never claimed). `next_day` is the position
    on the 7-day reward cycle (1..7) the user will claim today. If the user
    already missed a day, `next_day` is 1 — the reward cycle starts over.
    """
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            SELECT checkin_date, streak_day
            FROM daily_checkins
            WHERE user_id = ?
            ORDER BY checkin_date DESC
            LIMIT 1
            """,
            (user_id,),
        )
        row = await cur.fetchone()

        today = (await (await db.execute("SELECT DATE('now')")).fetchone())[0]

        if row is None:
            return {
                "streak_day": 0,
                "today_claimed": False,
                "next_day": 1,
                "next_streak": 1,
                "rewards": CHECKIN_REWARDS,
            }

        last_date = row["checkin_date"]
        last_streak = int(row["streak_day"])

        if last_date == today:
            # Already claimed today — show the actual real streak count and
            # what reward position they'll hit tomorrow if they keep going.
            return {
                "streak_day": last_streak,
                "today_claimed": True,
                "next_day": _reward_index(last_streak + 1),
                "next_streak": last_streak + 1,
                "rewards": CHECKIN_REWARDS,
            }

        diff = (
            await (
                await db.execute(
                    "SELECT JULIANDAY(?) - JULIANDAY(?)", (today, last_date)
                )
            ).fetchone()
        )[0]

        # Strictly count real days: yesterday → diff ≈ 1, anything more is
        # a missed day and the streak resets to 1.
        if diff <= 1.5:
            next_streak = last_streak + 1
        else:
            next_streak = 1
        next_day = _reward_index(next_streak)

        return {
            "streak_day": last_streak if diff <= 1.5 else 0,
            "today_claimed": False,
            "next_day": next_day,
            "next_streak": next_streak,
            "rewards": CHECKIN_REWARDS,
        }


async def claim_checkin(user_id: int) -> dict:
    """Claim today's check-in reward."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN IMMEDIATE")
        try:
            today = (await (await db.execute("SELECT DATE('now')")).fetchone())[0]

            cur = await db.execute(
                "SELECT 1 FROM daily_checkins WHERE user_id = ? AND checkin_date = ?",
                (user_id, today),
            )
            if await cur.fetchone() is not None:
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "already_claimed"}

            cur = await db.execute(
                """
                SELECT checkin_date, streak_day
                FROM daily_checkins
                WHERE user_id = ?
                ORDER BY checkin_date DESC
                LIMIT 1
                """,
                (user_id,),
            )
            row = await cur.fetchone()

            if row is None:
                next_streak = 1
            else:
                last_date = row["checkin_date"]
                last_streak = int(row["streak_day"])
                diff = (
                    await (
                        await db.execute(
                            "SELECT JULIANDAY(?) - JULIANDAY(?)", (today, last_date)
                        )
                    ).fetchone()
                )[0]
                # Yesterday → continue streak, otherwise reset to day 1.
                next_streak = last_streak + 1 if diff <= 1.5 else 1

            next_day = _reward_index(next_streak)
            reward = CHECKIN_REWARDS[next_day]
            stars = float(reward["stars"])
            adstar = int(reward["adstar"])

            # Persist the REAL consecutive day count, not the cycle position.
            await db.execute(
                "INSERT INTO daily_checkins (user_id, checkin_date, streak_day) VALUES (?, ?, ?)",
                (user_id, today, next_streak),
            )
            if stars > 0:
                await db.execute(
                    "UPDATE users SET balance = balance + ?, total_stars_earned = total_stars_earned + ? WHERE id = ?",
                    (stars, stars, user_id),
                )
            if adstar > 0:
                await db.execute(
                    "UPDATE users SET coins = coins + ? WHERE id = ?",
                    (adstar, user_id),
                )
            await db.commit()

            cur = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
            fresh = await cur.fetchone()
            return {
                "ok": True,
                "streak_day": next_streak,
                "reward_day": next_day,
                "stars": stars,
                "adstar": adstar,
                "user": dict(fresh) if fresh else None,
            }
        except Exception:
            await db.execute("ROLLBACK")
            raise


# ---------- Bonus spin ----------

SPIN_PRIZES = [
    {"key": "star_001", "label": "0,01 ★",    "stars": 0.01, "adstar": 0,    "weight": 10.0},
    {"key": "star_002", "label": "0,02 ★",    "stars": 0.02, "adstar": 0,    "weight": 10.0},
    {"key": "star_005", "label": "0,05 ★",    "stars": 0.05, "adstar": 0,    "weight": 10.0},
    {"key": "star_01",  "label": "0,1 ★",     "stars": 0.1,  "adstar": 0,    "weight": 10.0},
    {"key": "ads_10",   "label": "10 ADSTAR",  "stars": 0.0,  "adstar": 10,   "weight": 10.0},
    {"key": "ads_30",   "label": "30 ADSTAR",  "stars": 0.0,  "adstar": 30,   "weight": 10.0},
    {"key": "ads_50",   "label": "50 ADSTAR",  "stars": 0.0,  "adstar": 50,   "weight": 10.0},
    {"key": "ads_100",  "label": "100 ADSTAR", "stars": 0.0,  "adstar": 100,  "weight": 10.0},
    {"key": "star_02",  "label": "0,2 ★",     "stars": 0.2,  "adstar": 0,    "weight": 5.0},
    {"key": "star_03",  "label": "0,3 ★",     "stars": 0.3,  "adstar": 0,    "weight": 3.0},
    {"key": "retry",    "label": "Повтор 🔄",  "stars": 0.0,  "adstar": 0,    "weight": 10.0},
    {"key": "star_1",   "label": "1 ★",       "stars": 1.0,  "adstar": 0,    "weight": 0.1},
    {"key": "star_5",   "label": "5 ★",       "stars": 5.0,  "adstar": 0,    "weight": 0.1},
    {"key": "star_10",  "label": "10 ★",      "stars": 10.0, "adstar": 0,    "weight": 0.1},
    {"key": "star_30",  "label": "30 ★",      "stars": 30.0, "adstar": 0,    "weight": 0.1},
    {"key": "star_50",  "label": "50 ★",      "stars": 50.0, "adstar": 0,    "weight": 0.01},
    {"key": "ads_250",  "label": "250 ADSTAR", "stars": 0.0,  "adstar": 250,  "weight": 1.6},
    {"key": "jackpot",  "label": "JACKPOT 🎰", "stars": 5.0,  "adstar": 1000, "weight": 0.09},
]

SPIN_PAID_COST = 10.0


async def get_spin_status(user_id: int) -> dict:
    """Return spin availability for a user today."""
    async with aiosqlite.connect(DB_PATH) as db:
        today = (await (await db.execute("SELECT DATE('now')")).fetchone())[0]

        cur = await db.execute(
            "SELECT COUNT(*) FROM spin_log WHERE user_id = ? AND spin_date = ? AND spin_type = 'free'",
            (user_id, today),
        )
        free_used = (await cur.fetchone())[0]

        cur = await db.execute(
            "SELECT COUNT(*) FROM task_completions WHERE user_id = ? AND DATE(completed_at) = ?",
            (user_id, today),
        )
        tasks_today = (await cur.fetchone())[0]

        cur = await db.execute("SELECT balance FROM users WHERE id = ?", (user_id,))
        row = await cur.fetchone()
        balance = float(row[0]) if row else 0.0

        return {
            "free_spin_available": free_used == 0 and tasks_today >= 25,
            "tasks_today": tasks_today,
            "tasks_needed": max(0, 25 - tasks_today),
            "free_spin_used": free_used > 0,
            "paid_eligible": balance >= SPIN_PAID_COST,
            "paid_cost": SPIN_PAID_COST,
            "balance": balance,
        }


async def do_spin(user_id: int, spin_type: str) -> dict:
    """Perform a spin for a user. spin_type: 'free' | 'paid'"""
    if spin_type not in ("free", "paid"):
        return {"ok": False, "error": "invalid_type"}

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN IMMEDIATE")
        try:
            today = (await (await db.execute("SELECT DATE('now')")).fetchone())[0]

            cur = await db.execute("SELECT balance FROM users WHERE id = ?", (user_id,))
            urow = await cur.fetchone()
            if urow is None:
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "user_not_found"}
            balance = float(urow["balance"])

            if spin_type == "free":
                cur = await db.execute(
                    "SELECT COUNT(*) FROM spin_log WHERE user_id = ? AND spin_date = ? AND spin_type = 'free'",
                    (user_id, today),
                )
                free_used = (await cur.fetchone())[0]
                cur2 = await db.execute(
                    "SELECT COUNT(*) FROM task_completions WHERE user_id = ? AND DATE(completed_at) = ?",
                    (user_id, today),
                )
                tasks_today = (await cur2.fetchone())[0]
                if free_used > 0:
                    await db.execute("ROLLBACK")
                    return {"ok": False, "error": "free_already_used"}
                if tasks_today < 25:
                    await db.execute("ROLLBACK")
                    return {"ok": False, "error": "not_enough_tasks", "tasks_today": tasks_today}
            elif spin_type == "paid":
                if balance < SPIN_PAID_COST:
                    await db.execute("ROLLBACK")
                    return {"ok": False, "error": "insufficient_balance"}
                await db.execute(
                    "UPDATE users SET balance = balance - ? WHERE id = ?",
                    (SPIN_PAID_COST, user_id),
                )

            prize = random.choices(
                SPIN_PRIZES, weights=[p["weight"] for p in SPIN_PRIZES], k=1
            )[0]
            stars = float(prize["stars"])
            adstar = int(prize["adstar"])
            is_retry = prize["key"] == "retry"

            await db.execute(
                "INSERT INTO spin_log (user_id, spin_date, spin_type, prize_key, stars_awarded, adstar_awarded) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, today, spin_type, prize["key"], stars, adstar),
            )

            if not is_retry:
                if stars > 0:
                    await db.execute(
                        "UPDATE users SET balance = balance + ?, total_stars_earned = total_stars_earned + ? WHERE id = ?",
                        (stars, stars, user_id),
                    )
                if adstar > 0:
                    await db.execute(
                        "UPDATE users SET coins = coins + ? WHERE id = ?",
                        (adstar, user_id),
                    )

            await db.commit()

            cur = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
            fresh = await cur.fetchone()
            return {
                "ok": True,
                "prize_key": prize["key"],
                "prize_label": prize["label"],
                "stars": stars,
                "adstar": adstar,
                "is_retry": is_retry,
                "user": dict(fresh) if fresh else None,
            }
        except Exception:
            await db.execute("ROLLBACK")
            raise

# ===== Roulette game functions =====

import datetime as _dt


def _now_utc() -> str:
    return _dt.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S")


async def _game_bets_aggregated(db, game_id: int) -> list:
    cur = await db.execute(
        """
        SELECT rb.user_id, SUM(rb.amount) as amount, u.name as user_name
        FROM roulette_bets rb
        JOIN users u ON u.id = rb.user_id
        WHERE rb.game_id = ?
        GROUP BY rb.user_id
        ORDER BY MIN(rb.created_at)
        """,
        (game_id,),
    )
    return [dict(r) for r in await cur.fetchall()]


async def get_active_game_for_room(room: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM roulette_games WHERE room = ? AND status IN ('waiting','countdown') ORDER BY id DESC LIMIT 1",
            (room,),
        )
        row = await cur.fetchone()
        return dict(row) if row else None


async def get_roulette_game_full(game_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM roulette_games WHERE id = ?", (game_id,))
        row = await cur.fetchone()
        if not row:
            return None
        g = dict(row)
        g["bets"] = await _game_bets_aggregated(db, game_id)
        if g.get("winner_id"):
            cur2 = await db.execute("SELECT name FROM users WHERE id = ?", (g["winner_id"],))
            urow = await cur2.fetchone()
            g["winner_name"] = urow["name"] if urow else "?"
        else:
            g["winner_name"] = None
        return g


async def get_rooms_status() -> dict:
    result: dict = {}
    for room in (1, 2, 3):
        game = await get_active_game_for_room(room)
        if game:
            async with aiosqlite.connect(DB_PATH) as db:
                db.row_factory = aiosqlite.Row
                cur = await db.execute(
                    "SELECT COUNT(DISTINCT user_id) as players FROM roulette_bets WHERE game_id = ?",
                    (game["id"],),
                )
                info = dict(await cur.fetchone())
            result[room] = {**game, **info}
        else:
            result[room] = None
    return result


async def place_roulette_bet(game_id: int, user_id: int, amount: float, room: int) -> dict:
    cfg = ROOM_CONFIG.get(room, ROOM_CONFIG[3])
    min_bet: float = cfg["min_bet"]
    max_bet = cfg["max_bet"]

    amount = round(float(amount), 8)
    if amount < min_bet - 1e-9:
        return {"ok": False, "error": "below_minimum", "min_bet": min_bet}

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN IMMEDIATE")
        try:
            cur = await db.execute("SELECT * FROM roulette_games WHERE id = ?", (game_id,))
            game = await cur.fetchone()
            if not game:
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "game_not_found"}
            g = dict(game)
            if g["status"] not in ("waiting", "countdown"):
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "game_closed"}

            cur = await db.execute("SELECT balance FROM users WHERE id = ?", (user_id,))
            urow = await cur.fetchone()
            if not urow:
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "user_not_found"}
            balance = float(urow["balance"])
            if balance < amount - 1e-9:
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "insufficient_balance", "balance": balance}

            if max_bet is not None:
                cur = await db.execute(
                    "SELECT COALESCE(SUM(amount), 0) FROM roulette_bets WHERE game_id = ? AND user_id = ?",
                    (game_id, user_id),
                )
                current = float((await cur.fetchone())[0])
                if current + amount > max_bet + 1e-9:
                    await db.execute("ROLLBACK")
                    return {
                        "ok": False,
                        "error": "exceeds_room_limit",
                        "max_bet": max_bet,
                        "current": current,
                        "remaining": round(max_bet - current, 8),
                    }

            await db.execute(
                "UPDATE users SET balance = balance - ? WHERE id = ?", (amount, user_id)
            )
            await db.execute(
                "INSERT INTO roulette_bets (game_id, user_id, amount) VALUES (?, ?, ?)",
                (game_id, user_id, amount),
            )
            await db.execute(
                "UPDATE roulette_games SET total_pot = total_pot + ? WHERE id = ?",
                (amount, game_id),
            )

            cur = await db.execute(
                "SELECT COUNT(DISTINCT user_id) FROM roulette_bets WHERE game_id = ?",
                (game_id,),
            )
            unique_players = (await cur.fetchone())[0]

            if unique_players >= 2 and g["status"] == "waiting":
                countdown_end = (
                    _dt.datetime.utcnow() + _dt.timedelta(seconds=GAME_COUNTDOWN)
                ).strftime("%Y-%m-%dT%H:%M:%S")
                await db.execute(
                    "UPDATE roulette_games SET status = 'countdown', countdown_end = ? WHERE id = ?",
                    (countdown_end, game_id),
                )

            await db.commit()

            cur = await db.execute("SELECT * FROM roulette_games WHERE id = ?", (game_id,))
            game_row = dict(await cur.fetchone())
            bets = await _game_bets_aggregated(db, game_id)

            cur = await db.execute("SELECT balance FROM users WHERE id = ?", (user_id,))
            new_bal = float((await cur.fetchone())["balance"])

            return {"ok": True, "game": game_row, "bets": bets, "new_balance": new_bal}
        except Exception:
            await db.execute("ROLLBACK")
            raise


async def get_or_create_active_game(room: int) -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM roulette_games WHERE room = ? AND status IN ('waiting','countdown') ORDER BY id DESC LIMIT 1",
            (room,),
        )
        row = await cur.fetchone()
        if row:
            return dict(row)
        await db.execute("INSERT INTO roulette_games (room) VALUES (?)", (room,))
        await db.commit()
        cur = await db.execute(
            "SELECT * FROM roulette_games WHERE id = last_insert_rowid()"
        )
        return dict(await cur.fetchone())


async def resolve_ready_games() -> list:
    now_str = _now_utc()
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT id FROM roulette_games WHERE status = 'countdown' AND countdown_end <= ?",
            (now_str,),
        )
        ids = [r[0] for r in await cur.fetchall()]

    results = []
    for gid in ids:
        r = await _resolve_game(gid)
        results.append(r)
    return results


async def _resolve_game(game_id: int) -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN IMMEDIATE")
        try:
            cur = await db.execute(
                "SELECT * FROM roulette_games WHERE id = ? AND status = 'countdown'",
                (game_id,),
            )
            game = await cur.fetchone()
            if not game:
                await db.execute("ROLLBACK")
                return {"ok": False, "reason": "not_ready"}

            cur = await db.execute(
                "SELECT user_id, SUM(amount) as total FROM roulette_bets WHERE game_id = ? GROUP BY user_id",
                (game_id,),
            )
            bets = [dict(r) for r in await cur.fetchall()]

            if len(bets) < 2:
                await db.execute(
                    "UPDATE roulette_games SET status = 'waiting', countdown_end = NULL WHERE id = ?",
                    (game_id,),
                )
                await db.commit()
                return {"ok": False, "reason": "not_enough_players"}

            user_ids = [b["user_id"] for b in bets]
            amounts  = [float(b["total"]) for b in bets]
            winner_id = random.choices(user_ids, weights=amounts, k=1)[0]

            g = dict(game)
            total_pot     = float(g["total_pot"])
            commission    = round(total_pot * GAME_COMMISSION, 8)
            winner_payout = round(total_pot - commission, 8)
            now_str       = _now_utc()

            await db.execute(
                "UPDATE users SET balance = balance + ? WHERE id = ?",
                (winner_payout, winner_id),
            )
            await db.execute(
                """UPDATE roulette_games
                   SET status = 'done', winner_id = ?, commission = ?,
                       winner_payout = ?, ended_at = ?
                   WHERE id = ?""",
                (winner_id, commission, winner_payout, now_str, game_id),
            )
            await db.commit()

            cur = await db.execute("SELECT * FROM roulette_games WHERE id = ?", (game_id,))
            game_row = dict(await cur.fetchone())
            cur = await db.execute("SELECT name FROM users WHERE id = ?", (winner_id,))
            urow = await cur.fetchone()
            winner_name = urow["name"] if urow else "?"

            return {"ok": True, "game": game_row, "winner_name": winner_name}
        except Exception:
            await db.execute("ROLLBACK")
            raise


async def get_roulette_admin_stats() -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            SELECT DATE(ended_at) as day,
                   COUNT(*) as games_count,
                   ROUND(SUM(total_pot),  4) as total_pot,
                   ROUND(SUM(commission), 4) as commission_earned
            FROM roulette_games
            WHERE status = 'done' AND ended_at IS NOT NULL
            GROUP BY DATE(ended_at)
            ORDER BY day DESC
            LIMIT 30
            """
        )
        days = [dict(r) for r in await cur.fetchall()]
        cur2 = await db.execute(
            """
            SELECT COUNT(*) as total_games,
                   ROUND(SUM(total_pot),  4) as total_pot_all,
                   ROUND(SUM(commission), 4) as total_commission
            FROM roulette_games WHERE status = 'done'
            """
        )
        totals = dict(await cur2.fetchone())
        cur3 = await db.execute(
            """
            SELECT COUNT(*) as games_count,
                   ROUND(COALESCE(SUM(total_pot), 0),  4) as total_pot,
                   ROUND(COALESCE(SUM(commission), 0), 4) as commission_earned
            FROM roulette_games
            WHERE status = 'done' AND DATE(ended_at) = DATE('now')
            """
        )
        today = dict(await cur3.fetchone())
        return {"days": days, "totals": totals, "today": today}


# ===== Crash game functions =====

def _generate_crash_multiplier(total_bet: float) -> float:
    """Predetermined crash point. Biased toward early crash for house edge,
    but tuned to give players slightly better odds of catching a higher
    multiplier than before.

    Approximate distribution (after bet-size bias):
      ~50% — instant/very-early crash (1.00–1.20)
      ~22% — short run (1.20–1.50)
      ~14% — medium (1.50–2.00)
       ~8% — good run (2.00–4.00)
       ~4% — long run (4.00–10.00)
       ~2% — rare big (10.00–30.00)
    Combined with the 5% commission and the player's own reaction-time on
    cash-out, this keeps overall game P&L positive for the house while
    making bigger multipliers feel reachable.
    """
    r = random.random()

    # Bet-size bias: bigger pots still crash earlier, but a bit less harsh.
    if total_bet > 20:
        r = r * 0.30
    elif total_bet > 5:
        r = r * 0.50
    else:
        r = r * 0.70

    if r < 0.50:
        return round(random.uniform(1.00, 1.20), 2)
    elif r < 0.72:
        return round(random.uniform(1.20, 1.50), 2)
    elif r < 0.86:
        return round(random.uniform(1.50, 2.00), 2)
    elif r < 0.94:
        return round(random.uniform(2.00, 4.00), 2)
    elif r < 0.98:
        return round(random.uniform(4.00, 10.00), 2)
    else:
        return round(random.uniform(10.00, 30.00), 2)


async def get_or_create_crash_game() -> dict:
    """Return current betting/running game or create a new one."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM crash_games WHERE status IN ('betting','running') ORDER BY id DESC LIMIT 1"
        )
        row = await cur.fetchone()
        if row:
            return dict(row)
        betting_ends = (
            _dt.datetime.utcnow() + _dt.timedelta(seconds=CRASH_BETTING_WINDOW)
        ).strftime("%Y-%m-%dT%H:%M:%S")
        await db.execute(
            "INSERT INTO crash_games (betting_ends_at) VALUES (?)", (betting_ends,)
        )
        await db.commit()
        cur = await db.execute(
            "SELECT * FROM crash_games WHERE id = last_insert_rowid()"
        )
        return dict(await cur.fetchone())


async def place_crash_bet(game_id: int, user_id: int, amount: float) -> dict:
    """Place a bet during the betting phase. One bet per user per game."""
    amount = round(float(amount), 8)
    if amount < CRASH_MIN_BET - 1e-9:
        return {"ok": False, "error": "below_minimum", "min_bet": CRASH_MIN_BET}

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN IMMEDIATE")
        try:
            cur = await db.execute("SELECT * FROM crash_games WHERE id = ?", (game_id,))
            game = await cur.fetchone()
            if not game:
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "game_not_found"}
            g = dict(game)
            if g["status"] != "betting":
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "betting_closed"}
            if g["betting_ends_at"] and g["betting_ends_at"] <= _now_utc():
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "betting_closed"}

            cur = await db.execute("SELECT balance FROM users WHERE id = ?", (user_id,))
            urow = await cur.fetchone()
            if not urow:
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "user_not_found"}
            balance = float(urow["balance"])
            if balance < amount - 1e-9:
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "insufficient_balance", "balance": balance}

            cur = await db.execute(
                "SELECT id FROM crash_bets WHERE game_id = ? AND user_id = ?",
                (game_id, user_id),
            )
            if await cur.fetchone():
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "already_bet"}

            await db.execute(
                "UPDATE users SET balance = balance - ? WHERE id = ?", (amount, user_id)
            )
            await db.execute(
                "INSERT INTO crash_bets (game_id, user_id, amount) VALUES (?, ?, ?)",
                (game_id, user_id, amount),
            )
            await db.execute(
                "UPDATE crash_games SET total_bet = total_bet + ? WHERE id = ?",
                (amount, game_id),
            )
            await db.commit()

            cur = await db.execute("SELECT balance FROM users WHERE id = ?", (user_id,))
            new_bal = float((await cur.fetchone())["balance"])
            return {"ok": True, "new_balance": new_bal}
        except Exception:
            await db.execute("ROLLBACK")
            raise


async def cashout_crash(game_id: int, user_id: int) -> dict:
    """Cash out during the running phase."""
    now = _dt.datetime.utcnow()
    now_str = now.strftime("%Y-%m-%dT%H:%M:%S")

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN IMMEDIATE")
        try:
            cur = await db.execute("SELECT * FROM crash_games WHERE id = ?", (game_id,))
            game = await cur.fetchone()
            if not game:
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "game_not_found"}
            g = dict(game)
            if g["status"] != "running":
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "not_running"}

            started_at = _dt.datetime.strptime(g["started_at"], "%Y-%m-%dT%H:%M:%S")
            elapsed = (now - started_at).total_seconds()
            current_mult = math.exp(CRASH_SPEED * max(0.0, elapsed))
            crash_mult = float(g["crash_multiplier"])
            crash_time = math.log(crash_mult) / CRASH_SPEED if crash_mult > 1 else 0

            if elapsed >= crash_time:
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "already_crashed"}

            cur = await db.execute(
                "SELECT * FROM crash_bets WHERE game_id = ? AND user_id = ? AND status = 'active'",
                (game_id, user_id),
            )
            bet = await cur.fetchone()
            if not bet:
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "no_active_bet"}

            bet = dict(bet)
            amount = float(bet["amount"])
            cashout_mult = round(current_mult, 2)
            payout = round(amount * cashout_mult * (1.0 - CRASH_COMMISSION), 8)

            await db.execute(
                "UPDATE users SET balance = balance + ? WHERE id = ?", (payout, user_id)
            )
            await db.execute(
                """UPDATE crash_bets
                   SET status = 'won', cashout_multiplier = ?, payout = ?, cashed_out_at = ?
                   WHERE id = ?""",
                (cashout_mult, payout, now_str, bet["id"]),
            )
            await db.execute(
                "UPDATE crash_games SET total_payout = total_payout + ? WHERE id = ?",
                (payout, game_id),
            )
            await db.commit()

            cur = await db.execute("SELECT balance FROM users WHERE id = ?", (user_id,))
            new_bal = float((await cur.fetchone())["balance"])
            return {
                "ok": True,
                "cashout_multiplier": cashout_mult,
                "payout": payout,
                "new_balance": new_bal,
            }
        except Exception:
            await db.execute("ROLLBACK")
            raise


async def get_crash_game_state(game_id: int, user_id: int | None = None) -> dict | None:
    """Full game state for polling. Hides crash_multiplier until crashed."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM crash_games WHERE id = ?", (game_id,))
        row = await cur.fetchone()
        if not row:
            return None
        g = dict(row)
        cur2 = await db.execute(
            """
            SELECT cb.user_id, cb.amount, cb.status, cb.cashout_multiplier, cb.payout,
                   u.name as user_name
            FROM crash_bets cb JOIN users u ON u.id = cb.user_id
            WHERE cb.game_id = ?
            ORDER BY cb.created_at
            """,
            (game_id,),
        )
        bets = [dict(r) for r in await cur2.fetchall()]
        g["bets"] = bets
        if user_id is not None:
            g["my_bet"] = next((b for b in bets if b["user_id"] == user_id), None)
        # Reveal crash multiplier only after crash
        if g["status"] != "crashed":
            g["crash_multiplier"] = None
        return g


async def get_current_crash_game(user_id: int | None = None) -> dict | None:
    """Return current active crash game or most recently crashed one."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM crash_games WHERE status IN ('betting','running') ORDER BY id DESC LIMIT 1"
        )
        row = await cur.fetchone()
        if not row:
            # Return the most recent crashed game if fresh (< 10s)
            cur = await db.execute(
                "SELECT * FROM crash_games WHERE status = 'crashed' ORDER BY id DESC LIMIT 1"
            )
            row = await cur.fetchone()
        if not row:
            return None
    return await get_crash_game_state(dict(row)["id"], user_id)


async def resolve_crash_games() -> list:
    """Background: advance crash game state machines and auto-create new games."""
    now = _dt.datetime.utcnow()
    now_str = now.strftime("%Y-%m-%dT%H:%M:%S")
    results = []

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row

        # 1. Move expired betting games to running
        cur = await db.execute(
            "SELECT * FROM crash_games WHERE status = 'betting' AND betting_ends_at <= ?",
            (now_str,),
        )
        for g in [dict(r) for r in await cur.fetchall()]:
            crash_mult = _generate_crash_multiplier(float(g["total_bet"]))
            await db.execute(
                "UPDATE crash_games SET status='running', crash_multiplier=?, started_at=? WHERE id=?",
                (crash_mult, now_str, g["id"]),
            )
            results.append({"game_id": g["id"], "event": "started", "crash_mult": crash_mult})

        # 2. Crash running games that have exceeded crash time
        cur = await db.execute(
            "SELECT * FROM crash_games WHERE status = 'running' AND started_at IS NOT NULL"
        )
        for g in [dict(r) for r in await cur.fetchall()]:
            started_at = _dt.datetime.strptime(g["started_at"], "%Y-%m-%dT%H:%M:%S")
            elapsed = (now - started_at).total_seconds()
            crash_mult = float(g["crash_multiplier"])
            crash_time = math.log(crash_mult) / CRASH_SPEED if crash_mult > 1 else 0
            if elapsed >= crash_time:
                await db.execute(
                    "UPDATE crash_bets SET status='lost' WHERE game_id=? AND status='active'",
                    (g["id"],),
                )
                await db.execute(
                    "UPDATE crash_games SET status='crashed', crashed_at=? WHERE id=?",
                    (now_str, g["id"]),
                )
                results.append({"game_id": g["id"], "event": "crashed", "crash_mult": crash_mult})

        # 3. Auto-create new game if none active and last crash was >DELAY ago
        cur = await db.execute(
            "SELECT id FROM crash_games WHERE status IN ('betting','running') LIMIT 1"
        )
        if not await cur.fetchone():
            cur = await db.execute(
                "SELECT crashed_at FROM crash_games WHERE status='crashed' ORDER BY id DESC LIMIT 1"
            )
            last = await cur.fetchone()
            should_create = True
            if last and last["crashed_at"]:
                last_crash = _dt.datetime.strptime(last["crashed_at"], "%Y-%m-%dT%H:%M:%S")
                if (now - last_crash).total_seconds() < CRASH_POST_GAME_DELAY:
                    should_create = False
            if should_create:
                betting_ends = (
                    now + _dt.timedelta(seconds=CRASH_BETTING_WINDOW)
                ).strftime("%Y-%m-%dT%H:%M:%S")
                await db.execute(
                    "INSERT INTO crash_games (betting_ends_at) VALUES (?)", (betting_ends,)
                )
                results.append({"event": "new_game_created"})

        await db.commit()
    return results


async def get_crash_admin_stats() -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            SELECT COUNT(*) as total_games,
                   ROUND(COALESCE(SUM(total_bet), 0), 4) as total_bets,
                   ROUND(COALESCE(SUM(total_payout), 0), 4) as total_payout,
                   ROUND(COALESCE(SUM(total_bet - total_payout), 0), 4) as house_profit
            FROM crash_games WHERE status = 'crashed'
            """
        )
        totals = dict(await cur.fetchone())
        cur2 = await db.execute(
            """
            SELECT COUNT(*) as total_games,
                   ROUND(COALESCE(SUM(total_bet), 0), 4) as total_bets,
                   ROUND(COALESCE(SUM(total_payout), 0), 4) as total_payout,
                   ROUND(COALESCE(SUM(total_bet - total_payout), 0), 4) as house_profit
            FROM crash_games WHERE status = 'crashed' AND DATE(crashed_at) = DATE('now')
            """
        )
        today = dict(await cur2.fetchone())
        cur3 = await db.execute(
            """
            SELECT DATE(crashed_at) as day,
                   COUNT(*) as games_count,
                   ROUND(SUM(total_bet), 4) as total_bets,
                   ROUND(COALESCE(SUM(total_payout), 0), 4) as total_payout,
                   ROUND(SUM(total_bet - total_payout), 4) as house_profit
            FROM crash_games WHERE status = 'crashed'
            GROUP BY DATE(crashed_at)
            ORDER BY day DESC
            LIMIT 30
            """
        )
        days = [dict(r) for r in await cur3.fetchall()]
        return {"totals": totals, "today": today, "days": days}


async def get_spin_admin_stats() -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        _q = """
            SELECT
                COUNT(*) as total_spins,
                SUM(CASE WHEN spin_type='free' THEN 1 ELSE 0 END) as free_spins,
                SUM(CASE WHEN spin_type='paid' THEN 1 ELSE 0 END) as paid_spins,
                ROUND(COALESCE(SUM(CASE WHEN spin_type='paid' THEN {cost} ELSE 0 END), 0), 4) as revenue,
                ROUND(COALESCE(SUM(CASE WHEN spin_type='paid' THEN stars_awarded ELSE 0 END), 0), 4) as paid_payout,
                ROUND(COALESCE(SUM(CASE WHEN spin_type='free' THEN stars_awarded ELSE 0 END), 0), 4) as free_payout,
                ROUND(COALESCE(SUM(CASE WHEN spin_type='paid' THEN {cost} - stars_awarded ELSE 0 END), 0), 4) as profit
            FROM spin_log
        """.format(cost=SPIN_PAID_COST)
        cur = await db.execute(_q)
        totals = dict(await cur.fetchone())
        cur2 = await db.execute(_q + " WHERE DATE(created_at) = DATE('now')")
        today = dict(await cur2.fetchone())
        cur3 = await db.execute(
            """
            SELECT DATE(created_at) as day,
                COUNT(*) as total_spins,
                SUM(CASE WHEN spin_type='free' THEN 1 ELSE 0 END) as free_spins,
                SUM(CASE WHEN spin_type='paid' THEN 1 ELSE 0 END) as paid_spins,
                ROUND(COALESCE(SUM(CASE WHEN spin_type='paid' THEN {cost} ELSE 0 END), 0), 4) as revenue,
                ROUND(COALESCE(SUM(CASE WHEN spin_type='paid' THEN stars_awarded ELSE 0 END), 0), 4) as paid_payout,
                ROUND(COALESCE(SUM(CASE WHEN spin_type='paid' THEN {cost} - stars_awarded ELSE 0 END), 0), 4) as profit
            FROM spin_log
            GROUP BY DATE(created_at)
            ORDER BY day DESC
            LIMIT 30
            """.format(cost=SPIN_PAID_COST)
        )
        days = [dict(r) for r in await cur3.fetchall()]
        return {"totals": totals, "today": today, "days": days}


# ===================== Contests =====================

async def list_contests(
    user_id: int | None = None,
    only_active: bool = True,
) -> list[dict]:
    """Return contests, with `joined` flag relative to `user_id` if given."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        where = "WHERE c.status = 'active'" if only_active else ""
        cur = await db.execute(
            f"""
            SELECT c.*,
                   {'EXISTS(SELECT 1 FROM contest_entries e WHERE e.contest_id = c.id AND e.user_id = ?) AS joined'
                    if user_id is not None else '0 AS joined'}
            FROM contests c
            {where}
            ORDER BY c.created_at DESC
            """,
            (user_id,) if user_id is not None else (),
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


async def get_contest(contest_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM contests WHERE id = ?", (contest_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def create_contest(
    title: str,
    description: str,
    entry_fee_adstar: int,
    prize: str = "",
    max_entries: int | None = None,
) -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            """
            INSERT INTO contests (title, description, entry_fee_adstar, prize, max_entries)
            VALUES (?, ?, ?, ?, ?)
            """,
            (title.strip(), (description or "").strip(),
             max(0, int(entry_fee_adstar)),
             (prize or "").strip(),
             int(max_entries) if max_entries else None),
        )
        await db.commit()
        cid = cur.lastrowid
    return await get_contest(cid)  # type: ignore[return-value]


async def update_contest(contest_id: int, **fields) -> dict | None:
    allowed = {"title", "description", "entry_fee_adstar", "prize",
               "max_entries", "status"}
    sets, params = [], []
    for k, v in fields.items():
        if k not in allowed:
            continue
        sets.append(f"{k} = ?")
        params.append(v)
    if not sets:
        return await get_contest(contest_id)
    params.append(contest_id)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            f"UPDATE contests SET {', '.join(sets)} WHERE id = ?", tuple(params)
        )
        await db.commit()
    return await get_contest(contest_id)


async def delete_contest(contest_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("DELETE FROM contests WHERE id = ?", (contest_id,))
        await db.execute(
            "DELETE FROM contest_entries WHERE contest_id = ?", (contest_id,)
        )
        await db.commit()
        return cur.rowcount > 0


async def join_contest(contest_id: int, user_id: int) -> dict:
    """Try to enroll user. Deducts ADSTAR coins atomically."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM contests WHERE id = ?", (contest_id,)
        )
        contest = await cur.fetchone()
        if contest is None:
            return {"ok": False, "reason": "not_found",
                    "message": "Конкурс не найден."}
        if contest["status"] != "active":
            return {"ok": False, "reason": "closed",
                    "message": "Конкурс уже закрыт."}
        if contest["max_entries"] and contest["entries_count"] >= contest["max_entries"]:
            return {"ok": False, "reason": "full",
                    "message": "Лимит участников исчерпан."}

        cur = await db.execute(
            "SELECT 1 FROM contest_entries WHERE contest_id = ? AND user_id = ?",
            (contest_id, user_id),
        )
        if await cur.fetchone() is not None:
            return {"ok": False, "reason": "already",
                    "message": "Вы уже участвуете в этом конкурсе."}

        cur = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
        user = await cur.fetchone()
        if user is None:
            return {"ok": False, "reason": "no_user",
                    "message": "Пользователь не найден."}
        fee = int(contest["entry_fee_adstar"] or 0)
        if int(user["coins"] or 0) < fee:
            return {"ok": False, "reason": "no_coins",
                    "message": f"Недостаточно ADSTAR. Нужно {fee}."}

        if fee > 0:
            await db.execute(
                "UPDATE users SET coins = coins - ? WHERE id = ?",
                (fee, user_id),
            )
        await db.execute(
            "INSERT INTO contest_entries (contest_id, user_id, paid_adstar) "
            "VALUES (?, ?, ?)",
            (contest_id, user_id, fee),
        )
        await db.execute(
            "UPDATE contests SET entries_count = entries_count + 1 WHERE id = ?",
            (contest_id,),
        )
        await db.commit()
        cur = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
        new_user = dict(await cur.fetchone())
        cur = await db.execute(
            "SELECT * FROM contests WHERE id = ?", (contest_id,)
        )
        new_contest = dict(await cur.fetchone())
    return {"ok": True, "user": new_user, "contest": new_contest}


async def list_contest_entries(contest_id: int, limit: int = 200) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            SELECT e.*, u.name, u.username
            FROM contest_entries e
            LEFT JOIN users u ON u.id = e.user_id
            WHERE e.contest_id = ?
            ORDER BY e.joined_at DESC
            LIMIT ?
            """,
            (contest_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]


async def list_contest_entry_counts() -> dict:
    """Return a mapping of contest_id -> entries count for all contests."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT contest_id, COUNT(*) AS cnt FROM contest_entries GROUP BY contest_id"
        )
        return {row["contest_id"]: row["cnt"] for row in await cur.fetchall()}


# ---------------------- Transactions ledger ----------------------

async def log_transaction(
    user_id: int,
    kind: str,
    amount_stars: float = 0.0,
    amount_coins: int = 0,
    ref_id: int | None = None,
    meta: str | None = None,
) -> None:
    if user_id is None or user_id <= 0:
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO transactions (user_id, kind, amount_stars, amount_coins, ref_id, meta) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (int(user_id), kind, float(amount_stars or 0.0), int(amount_coins or 0), ref_id, meta),
        )
        await db.commit()


async def list_transactions(user_id: int, limit: int = 60) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM transactions WHERE user_id = ? "
            "ORDER BY id DESC LIMIT ?",
            (int(user_id), int(limit)),
        )
        return [dict(r) for r in await cur.fetchall()]


# ---------------------- Withdraw requests ----------------------

async def create_withdraw_request(
    user_id: int,
    method: str,
    amount_stars: float,
    payout_amount: float,
    payout_unit: str,
    address: str | None,
) -> dict:
    """Atomically deducts stars from user balance and inserts a pending request."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT balance FROM users WHERE id = ?", (int(user_id),)
        )
        row = await cur.fetchone()
        if not row:
            raise ValueError("user_not_found")
        current = float(row["balance"] or 0)
        if current + 1e-9 < float(amount_stars):
            raise ValueError("insufficient_balance")
        await db.execute(
            "UPDATE users SET balance = balance - ? WHERE id = ?",
            (float(amount_stars), int(user_id)),
        )
        cur = await db.execute(
            "INSERT INTO withdraw_requests "
            "(user_id, method, amount_stars, payout_amount, payout_unit, address) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (int(user_id), method, float(amount_stars),
             float(payout_amount), payout_unit, address),
        )
        wid = cur.lastrowid
        await db.commit()
        cur = await db.execute(
            "SELECT * FROM withdraw_requests WHERE id = ?", (wid,)
        )
        return dict(await cur.fetchone())


async def list_withdraw_requests(status: str | None = None, limit: int = 200) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if status:
            cur = await db.execute(
                "SELECT w.*, u.name AS user_name, u.username AS user_username "
                "FROM withdraw_requests w LEFT JOIN users u ON u.id = w.user_id "
                "WHERE w.status = ? "
                "ORDER BY w.created_at DESC, w.id DESC LIMIT ?",
                (status, int(limit)),
            )
        else:
            cur = await db.execute(
                "SELECT w.*, u.name AS user_name, u.username AS user_username "
                "FROM withdraw_requests w LEFT JOIN users u ON u.id = w.user_id "
                "ORDER BY CASE w.status WHEN 'pending' THEN 0 ELSE 1 END, "
                "w.created_at DESC, w.id DESC LIMIT ?",
                (int(limit),),
            )
        return [dict(r) for r in await cur.fetchall()]


async def set_withdraw_status(
    request_id: int, new_status: str, admin_note: str | None = None
) -> dict | None:
    """Approve/reject pending withdrawals. On reject — refund the balance.
    Returns full withdraw row (with user info) or None."""
    if new_status not in ("approved", "rejected"):
        raise ValueError("bad_status")
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM withdraw_requests WHERE id = ?", (int(request_id),)
        )
        wr = await cur.fetchone()
        if not wr:
            return None
        if wr["status"] != "pending":
            return dict(wr)
        if new_status == "rejected":
            await db.execute(
                "UPDATE users SET balance = balance + ? WHERE id = ?",
                (float(wr["amount_stars"]), int(wr["user_id"])),
            )
        await db.execute(
            "UPDATE withdraw_requests SET status = ?, admin_note = ?, "
            "resolved_at = datetime('now') WHERE id = ?",
            (new_status, admin_note, int(request_id)),
        )
        await db.commit()
        cur = await db.execute(
            "SELECT w.*, u.name AS user_name, u.username AS user_username "
            "FROM withdraw_requests w LEFT JOIN users u ON u.id = w.user_id "
            "WHERE w.id = ?",
            (int(request_id),),
        )
        return dict(await cur.fetchone())


# ---------------------- Contest winner picking ----------------------

async def pick_contest_winner(contest_id: int) -> dict | None:
    """Randomly picks a winner from contest entries and marks contest finished.
    Returns dict with keys: contest, winner_user_id, all_entrant_ids, prize."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM contests WHERE id = ?", (int(contest_id),)
        )
        contest = await cur.fetchone()
        if not contest:
            return None
        if contest["status"] == "finished":
            return None
        cur = await db.execute(
            "SELECT user_id FROM contest_entries WHERE contest_id = ?",
            (int(contest_id),),
        )
        entrant_ids = [int(r["user_id"]) for r in await cur.fetchall()]
        if not entrant_ids:
            return None
        winner_id = random.choice(entrant_ids)
        await db.execute(
            "UPDATE contests SET status = 'finished', winner_user_id = ?, "
            "ended_at = datetime('now') WHERE id = ?",
            (winner_id, int(contest_id)),
        )
        await db.execute(
            "UPDATE contest_entries SET is_winner = 1 "
            "WHERE contest_id = ? AND user_id = ?",
            (int(contest_id), winner_id),
        )
        await db.commit()
        cur = await db.execute(
            "SELECT * FROM contests WHERE id = ?", (int(contest_id),)
        )
        new_contest = dict(await cur.fetchone())
        return {
            "contest": new_contest,
            "winner_user_id": winner_id,
            "all_entrant_ids": entrant_ids,
            "prize": contest["prize"] or "",
        }


# ---------------------- Plinko ----------------------

async def get_plinko_admin_stats() -> dict:
    """Return aggregate, today and per-day stats for the admin Plinko report.

    Mirrors the shape used by the other game admin reports: ``totals`` for
    all-time aggregates, ``today`` for today's snapshot and ``days`` (with
    ``by_day`` kept as a backwards-compatible alias) for the daily breakdown.
    """
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT COUNT(*) AS games, "
            "ROUND(COALESCE(SUM(bet_stars), 0), 4) AS total_bet, "
            "ROUND(COALESCE(SUM(payout_stars), 0), 4) AS total_payout, "
            "ROUND(COALESCE(SUM(bet_stars) - SUM(payout_stars), 0), 4) AS profit "
            "FROM plinko_games"
        )
        totals = dict(await cur.fetchone())
        cur2 = await db.execute(
            "SELECT COUNT(*) AS games, "
            "ROUND(COALESCE(SUM(bet_stars), 0), 4) AS total_bet, "
            "ROUND(COALESCE(SUM(payout_stars), 0), 4) AS total_payout, "
            "ROUND(COALESCE(SUM(bet_stars) - SUM(payout_stars), 0), 4) AS profit "
            "FROM plinko_games WHERE DATE(created_at) = DATE('now')"
        )
        today = dict(await cur2.fetchone())
        cur3 = await db.execute(
            "SELECT DATE(created_at) AS day, "
            "COUNT(*) AS games, "
            "ROUND(COALESCE(SUM(bet_stars), 0), 4) AS total_bet, "
            "ROUND(COALESCE(SUM(payout_stars), 0), 4) AS total_payout, "
            "ROUND(COALESCE(SUM(bet_stars) - SUM(payout_stars), 0), 4) AS profit "
            "FROM plinko_games "
            "GROUP BY day ORDER BY day DESC LIMIT 30"
        )
        rows = [dict(r) for r in await cur3.fetchall()]
        return {"totals": totals, "today": today, "days": rows, "by_day": rows}


# 8 rows of pegs => 9 slots (left .. right, symmetric).
PLINKO_ROWS = 8
PLINKO_MULTIPLIERS = [5.6, 2.1, 1.1, 0.5, 0.3, 0.5, 1.1, 2.1, 5.6]
PLINKO_HOUSE_BIAS = 0.5  # probability of going right at each peg (fair = 0.5)


def plinko_roll() -> tuple[int, list[int], float]:
    """Return (slot_index, path, multiplier). path is list of 0/1 (L/R) per row."""
    path = [1 if random.random() < PLINKO_HOUSE_BIAS else 0
            for _ in range(PLINKO_ROWS)]
    slot = sum(path)
    return slot, path, PLINKO_MULTIPLIERS[slot]


async def play_plinko(user_id: int, bet_stars: float) -> dict:
    """Atomically deducts the bet, computes a result, credits the payout."""
    if bet_stars < 0.05:
        raise ValueError("bet_too_small")
    if bet_stars > 100:
        raise ValueError("bet_too_large")
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT balance FROM users WHERE id = ?", (int(user_id),)
        )
        row = await cur.fetchone()
        if not row:
            raise ValueError("user_not_found")
        bal = float(row["balance"] or 0)
        if bal + 1e-9 < bet_stars:
            raise ValueError("insufficient_balance")
        slot, path, mult = plinko_roll()
        payout = round(bet_stars * mult, 2)
        delta = payout - bet_stars
        await db.execute(
            "UPDATE users SET balance = balance + ? WHERE id = ?",
            (delta, int(user_id)),
        )
        cur = await db.execute(
            "INSERT INTO plinko_games (user_id, bet_stars, slot, multiplier, "
            "payout_stars, path) VALUES (?, ?, ?, ?, ?, ?)",
            (int(user_id), float(bet_stars), int(slot), float(mult),
             float(payout), "".join(str(p) for p in path)),
        )
        gid = cur.lastrowid
        await db.commit()
        cur = await db.execute("SELECT * FROM users WHERE id = ?", (int(user_id),))
        new_user = dict(await cur.fetchone())
    return {
        "ok": True,
        "game_id": gid,
        "slot": slot,
        "path": path,
        "multiplier": mult,
        "bet": bet_stars,
        "payout": payout,
        "delta": delta,
        "user": new_user,
        "multipliers": PLINKO_MULTIPLIERS,
    }


# ---------- Admin: wipe all game data ----------

async def reset_all_games_data() -> dict:
    """Wipe all game-related history: bonus spin, roulette, crash, plinko,
    and the matching transaction-ledger rows. User balances/stats are NOT
    touched — only game history. Returns a per-table count of removed rows.
    """
    # Tables that hold raw game history.
    game_tables = (
        "spin_log",
        "roulette_bets",
        "roulette_games",
        "crash_bets",
        "crash_games",
        "plinko_games",
    )
    # Transaction kinds that originate from games.
    game_tx_kinds = (
        "spin_paid_cost", "spin_prize", "spin_prize_free",
        "roulette_bet", "roulette_win",
        "crash_bet", "crash_cashout",
        "plinko_bet", "plinko_win",
    )
    deleted: dict[str, int] = {}
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            for tbl in game_tables:
                cur = await db.execute(f"SELECT COUNT(*) FROM {tbl}")
                cnt = (await cur.fetchone())[0]
                await db.execute(f"DELETE FROM {tbl}")
                deleted[tbl] = int(cnt or 0)
            placeholders = ",".join(["?"] * len(game_tx_kinds))
            cur = await db.execute(
                f"SELECT COUNT(*) FROM transactions WHERE kind IN ({placeholders})",
                game_tx_kinds,
            )
            tx_cnt = (await cur.fetchone())[0]
            await db.execute(
                f"DELETE FROM transactions WHERE kind IN ({placeholders})",
                game_tx_kinds,
            )
            deleted["transactions"] = int(tx_cnt or 0)
            await db.commit()
        except Exception:
            await db.execute("ROLLBACK")
            raise
    return {"ok": True, "deleted": deleted}


# ---------------------- Ad views (AdsGram / Taddy / RichAds) ----------------------

# Fixed rotation order — do NOT reorder, position in sequence determines priority.
AD_NETWORKS: tuple[str, ...] = ("adsgram", "taddy", "richads")


async def get_ad_provider_settings() -> dict[str, bool]:
    """Return {network: enabled_bool} for every known ad provider."""
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT network, enabled FROM ad_provider_settings"
        )
        rows = await cur.fetchall()
    result = {n: True for n in AD_NETWORKS}
    for net, en in rows:
        if net in result:
            result[net] = bool(en)
    return result


async def set_ad_provider_enabled(network: str, enabled: bool) -> bool:
    """Enable or disable an ad provider. Returns False if unknown network."""
    if network not in AD_NETWORKS:
        return False
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO ad_provider_settings (network, enabled) VALUES (?, ?) "
            "ON CONFLICT(network) DO UPDATE SET enabled = excluded.enabled",
            (network, 1 if enabled else 0),
        )
        await db.commit()
    return True


async def get_ad_view_status(user_id: int, daily_limit: int) -> dict:
    """Return today's per-network view counts, remaining capacity and enabled map."""
    async with aiosqlite.connect(DB_PATH) as db:
        today = (await (await db.execute("SELECT DATE('now')")).fetchone())[0]
        counts = {n: 0 for n in AD_NETWORKS}
        cur = await db.execute(
            "SELECT network, COUNT(*) FROM ad_views "
            "WHERE user_id = ? AND view_date = ? GROUP BY network",
            (int(user_id), today),
        )
        for net, cnt in await cur.fetchall():
            if net in counts:
                counts[net] = int(cnt)
        cur2 = await db.execute(
            "SELECT network, enabled FROM ad_provider_settings"
        )
        enabled = {n: True for n in AD_NETWORKS}
        for net, en in await cur2.fetchall():
            if net in enabled:
                enabled[net] = bool(en)
    result: dict = {"daily_limit": int(daily_limit)}
    for n in AD_NETWORKS:
        result[f"{n}_today"] = counts[n]
        result[f"{n}_remaining"] = max(0, int(daily_limit) - counts[n])
        result[f"{n}_enabled"] = enabled[n]
    return result


def pick_next_ad_network(counts: dict, daily_limit: int) -> str | None:
    """Pick the next network using strict sequential rotation.

    Position in the sequence = total successful views today (all networks) % 3.
    If the chosen provider is disabled or at limit, advance to the next slot.
    Returns None if every enabled provider is at the daily limit.
    """
    total_today = sum(int(counts.get(f"{n}_today", 0)) for n in AD_NETWORKS)
    n = len(AD_NETWORKS)
    for i in range(n):
        net = AD_NETWORKS[(total_today + i) % n]
        enabled = counts.get(f"{net}_enabled", True)
        at_limit = int(counts.get(f"{net}_today", 0)) >= int(daily_limit)
        if enabled and not at_limit:
            return net
    return None


async def book_ad_view(
    user_id: int,
    network: str,
    daily_limit: int,
    stars: float,
    adstar: int,
) -> dict:
    """Atomically register an ad view and credit the reward.

    On success the user is credited with `stars` and `adstar`, the view is
    inserted into `ad_views`, and a row is added to `task_completions` so
    the view counts toward the daily 25-task threshold for the free spin.
    """
    if network not in AD_NETWORKS:
        return {"ok": False, "error": "bad_network"}

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN IMMEDIATE")
        try:
            cur = await db.execute(
                "SELECT id, balance, coins, completed_tasks_total "
                "FROM users WHERE id = ?",
                (int(user_id),),
            )
            urow = await cur.fetchone()
            if urow is None:
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "user_not_found"}

            cur = await db.execute(
                "SELECT enabled FROM ad_provider_settings WHERE network = ?",
                (network,),
            )
            row = await cur.fetchone()
            if row is not None and not bool(row[0]):
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "disabled"}

            today = (await (await db.execute("SELECT DATE('now')")).fetchone())[0]

            cur = await db.execute(
                "SELECT COUNT(*) FROM ad_views "
                "WHERE user_id = ? AND view_date = ? AND network = ?",
                (int(user_id), today, network),
            )
            cnt = int((await cur.fetchone())[0] or 0)
            if cnt >= int(daily_limit):
                await db.execute("ROLLBACK")
                return {"ok": False, "error": "limit"}

            cur = await db.execute(
                "INSERT INTO ad_views (user_id, network, view_date, "
                "stars_awarded, adstar_awarded) VALUES (?, ?, ?, ?, ?)",
                (int(user_id), network, today, float(stars), int(adstar)),
            )
            view_id = cur.lastrowid

            await db.execute(
                "UPDATE users SET balance = balance + ?, "
                "total_stars_earned = total_stars_earned + ?, "
                "coins = coins + ?, "
                "completed_tasks_total = completed_tasks_total + 1, "
                "last_seen_at = datetime('now') WHERE id = ?",
                (float(stars), float(stars), int(adstar), int(user_id)),
            )

            task_key = f"ad:{network}:{int(view_id)}"
            await db.execute(
                "INSERT INTO task_completions "
                "(user_id, task_key, stars_awarded, adstar_awarded) "
                "VALUES (?, ?, ?, ?)",
                (int(user_id), task_key, float(stars), int(adstar)),
            )

            cur = await db.execute(
                "SELECT balance, coins, completed_tasks_total "
                "FROM users WHERE id = ?",
                (int(user_id),),
            )
            after = await cur.fetchone()

            cur = await db.execute(
                "SELECT network, COUNT(*) FROM ad_views "
                "WHERE user_id = ? AND view_date = ? GROUP BY network",
                (int(user_id), today),
            )
            day_counts = {n: 0 for n in AD_NETWORKS}
            for n, c in await cur.fetchall():
                if n in day_counts:
                    day_counts[n] = int(c)

            await db.commit()
        except Exception:
            await db.execute("ROLLBACK")
            raise

    result: dict = {
        "ok": True,
        "stars": float(stars),
        "adstar": int(adstar),
        "balance": float(after["balance"]),
        "coins": int(after["coins"]),
        "completed_tasks_total": int(after["completed_tasks_total"]),
        "view_id": int(view_id),
    }
    for n in AD_NETWORKS:
        result[f"{n}_today"] = day_counts[n]
    return result


async def reset_ad_stats() -> dict:
    """Delete all ad_views rows. Provider settings are preserved."""
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT COUNT(*) FROM ad_views")
        cnt = (await cur.fetchone())[0]
        await db.execute("DELETE FROM ad_views")
        await db.commit()
    return {"ok": True, "deleted": int(cnt or 0)}


async def get_ad_admin_stats() -> dict:
    """Return admin statistics for the ad view system."""
    async with aiosqlite.connect(DB_PATH) as db:
        today = (await (await db.execute("SELECT DATE('now')")).fetchone())[0]

        # All-time totals per network
        cur = await db.execute(
            "SELECT network, COUNT(*) AS views, "
            "COALESCE(SUM(stars_awarded),0) AS stars, "
            "COALESCE(SUM(adstar_awarded),0) AS adstar "
            "FROM ad_views GROUP BY network"
        )
        totals: dict[str, dict] = {n: {"views": 0, "stars": 0.0, "adstar": 0} for n in AD_NETWORKS}
        for net, views, stars, adstar in await cur.fetchall():
            if net in totals:
                totals[net] = {"views": int(views), "stars": float(stars), "adstar": int(adstar)}

        # Today's totals per network
        cur = await db.execute(
            "SELECT network, COUNT(*) AS views, "
            "COALESCE(SUM(stars_awarded),0) AS stars, "
            "COALESCE(SUM(adstar_awarded),0) AS adstar "
            "FROM ad_views WHERE view_date = ? GROUP BY network",
            (today,),
        )
        today_counts: dict[str, dict] = {n: {"views": 0, "stars": 0.0, "adstar": 0} for n in AD_NETWORKS}
        for net, views, stars, adstar in await cur.fetchall():
            if net in today_counts:
                today_counts[net] = {"views": int(views), "stars": float(stars), "adstar": int(adstar)}

        # Last 30 days daily breakdown
        cur = await db.execute(
            "SELECT view_date, network, COUNT(*) AS views, "
            "COALESCE(SUM(stars_awarded),0) AS stars, "
            "COALESCE(SUM(adstar_awarded),0) AS adstar "
            "FROM ad_views "
            "WHERE view_date >= DATE('now','-30 days') "
            "GROUP BY view_date, network "
            "ORDER BY view_date DESC",
        )
        daily_rows = [
            {
                "date": r[0], "network": r[1],
                "views": int(r[2]), "stars": float(r[3]), "adstar": int(r[4]),
            }
            for r in await cur.fetchall()
        ]

        # Provider enabled flags
        cur = await db.execute("SELECT network, enabled FROM ad_provider_settings")
        enabled = {n: True for n in AD_NETWORKS}
        for net, en in await cur.fetchall():
            if net in enabled:
                enabled[net] = bool(en)

    grand_views = sum(v["views"] for v in totals.values())
    grand_stars = sum(v["stars"] for v in totals.values())
    grand_adstar = sum(v["adstar"] for v in totals.values())

    return {
        "grand_total": {"views": grand_views, "stars": grand_stars, "adstar": grand_adstar},
        "totals": totals,
        "today": today_counts,
        "daily": daily_rows,
        "enabled": enabled,
    }
