import asyncio
import hmac
import logging
import os
import random
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart, CommandObject
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from telegram_app.auth import (
    ADMIN_USERNAME,
    is_admin_user,
    parse_referrer,
    verify_admin_init_data,
    verify_init_data,
)
from telegram_app.db import (
    admin_set_admin_flag,
    admin_set_user_balances,
    apply_callback_reward,
    award_task,
    book_ad_view,
    get_ad_admin_stats,
    get_ad_provider_settings,
    get_ad_view_status,
    pick_next_ad_network,
    reset_ad_stats,
    set_ad_provider_enabled,
    cashout_crash,
    claim_checkin,
    consume_task_slot,
    create_contest,
    create_promo,
    create_task,
    create_withdraw_request,
    delete_contest,
    delete_promo,
    delete_task,
    do_spin,
    get_active_game_for_room,
    get_checkin_status,
    get_contest,
    get_crash_admin_stats,
    get_crash_game_state,
    get_current_crash_game,
    get_or_create_active_game,
    get_or_create_crash_game,
    get_or_create_user,
    get_promo,
    get_referrals,
    get_rooms_status,
    get_plinko_admin_stats,
    reset_all_games_data,
    get_roulette_admin_stats,
    get_roulette_game_full,
    get_spin_admin_stats,
    get_spin_status,
    get_task,
    get_task_by_key,
    get_user,
    init_db,
    is_db_admin,
    join_contest,
    list_completed_task_keys,
    list_contest_entries,
    list_contest_entry_counts,
    list_contests,
    list_promos,
    list_tasks,
    list_transactions,
    list_users,
    list_withdraw_requests,
    log_transaction,
    pick_contest_winner,
    place_crash_bet,
    place_roulette_bet,
    play_plinko,
    redeem_promo,
    resolve_crash_games,
    resolve_ready_games,
    seed_default_task_if_empty,
    set_withdraw_status,
    update_contest,
    update_task,
    CRASH_MIN_BET,
    PLINKO_MULTIPLIERS,
    PLINKO_ROWS,
    ROOM_CONFIG,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("telegram_app")


def _to_unix(value) -> int | None:
    """Convert a value (int/float/str datetime) to a unix timestamp, or None."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip()
    if not s:
        return None
    # SQLite stores datetimes as 'YYYY-MM-DD HH:MM:SS'
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            dt = datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except Exception:
        return None


_TX_CURRENCY_BY_KIND = {
    # ADSTAR-only events
    "task_reward": "adstar",
    "referral_bonus": "adstar",
    "milestone_25": "adstar",
    "referral_milestone": "adstar",
    "promo_redeem": "adstar",
    "contest_entry": "adstar",
    "contest_won": "adstar",
}


def _normalize_transaction(row: dict) -> dict:
    """Pick the most relevant amount + currency for a tx row."""
    kind = row.get("kind") or ""
    stars = float(row.get("amount_stars") or 0)
    coins = int(row.get("amount_coins") or 0)
    if kind in _TX_CURRENCY_BY_KIND:
        amount = float(coins)
        currency = "adstar"
    elif coins != 0 and stars == 0:
        amount = float(coins)
        currency = "adstar"
    else:
        amount = stars
        currency = "stars"
    return {
        "id": row.get("id"),
        "kind": kind,
        "amount": amount,
        "currency": currency,
        "amount_stars": stars,
        "amount_coins": coins,
        "ref_id": row.get("ref_id"),
        "meta": row.get("meta"),
        "description": row.get("meta") or "",
        "created_at": _to_unix(row.get("created_at")),
    }


def _normalize_withdrawal(row: dict) -> dict:
    method = row.get("method") or ""
    payout_amount = row.get("payout_amount")
    payout_unit = row.get("payout_unit") or ""
    return {
        "id": row.get("id"),
        "user_id": row.get("user_id"),
        "username": row.get("user_username"),
        "first_name": row.get("user_name"),
        "method": method,
        "amount_stars": float(row.get("amount_stars") or 0),
        "payout_amount": float(payout_amount) if payout_amount is not None else None,
        "payout_unit": payout_unit,
        "payout_ton": (float(payout_amount) if payout_amount is not None
                        and payout_unit.lower() == "ton" else None),
        "address": row.get("address") or "",
        "status": row.get("status") or "pending",
        "admin_note": row.get("admin_note") or "",
        "created_at": _to_unix(row.get("created_at")),
        "resolved_at": _to_unix(row.get("resolved_at")),
    }

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
PORT = int(os.environ.get("PORT", "8080"))

# Cached info about the bot itself (filled at startup).
BOT_INFO: dict = {"username": None}


def public_base_url() -> str:
    domains = os.environ.get("REPLIT_DOMAINS", "")
    if domains:
        return f"https://{domains.split(',')[0].strip()}"
    dev = os.environ.get("REPLIT_DEV_DOMAIN", "")
    if dev:
        return f"https://{dev}"
    return ""


def invite_url_for(user_id: int) -> str:
    """Build the t.me referral link for the given user id."""
    username = BOT_INFO.get("username")
    if not username:
        return ""
    return f"https://t.me/{username}?start=ref{user_id}"


bot: Bot | None = None
dp = Dispatcher()
if BOT_TOKEN:
    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
else:
    logger.warning("TELEGRAM_BOT_TOKEN is not set; bot polling is disabled.")


def _user_display_name(tg_user) -> str:
    parts = [tg_user.first_name or "", tg_user.last_name or ""]
    name = " ".join(p for p in parts if p).strip()
    return name or (tg_user.username or "Пользователь")


def _client_ip(request: Request) -> str | None:
    """Best-effort client IP — honours common proxy headers."""
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip() or None
    real = request.headers.get("x-real-ip")
    if real:
        return real.strip() or None
    if request.client and request.client.host:
        return request.client.host
    return None


async def _is_admin_full(verified: dict) -> bool:
    """True if the verified Telegram user is admin via env list OR DB flag."""
    user = (verified or {}).get("user") or {}
    if is_admin_user(user):
        return True
    try:
        uid = int(user.get("id") or 0)
    except (TypeError, ValueError):
        return False
    if uid <= 0:
        return False
    return await is_db_admin(uid)


@dp.message(CommandStart())
async def start_handler(message: Message, command: CommandObject) -> None:
    base = public_base_url()
    tg_user = message.from_user
    if tg_user is None:
        return

    referrer_id = parse_referrer(command.args)
    name = _user_display_name(tg_user)
    _, is_new = await get_or_create_user(
        tg_user.id, name, referrer_id=referrer_id, username=tg_user.username,
    )

    if is_new and referrer_id and referrer_id != tg_user.id:
        intro = (
            "Добро пожаловать! Вы перешли по приглашению. "
            "Откройте мини-приложение, чтобы начать."
        )
    else:
        intro = (
            "Добро пожаловать! Нажмите кнопку ниже, чтобы открыть мини-приложение."
        )

    if base:
        web_app = WebAppInfo(url=f"{base}/")
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[
                InlineKeyboardButton(text="Открыть приложение", web_app=web_app)
            ]]
        )
        await message.answer(intro, reply_markup=kb)
    else:
        await message.answer(
            "Добро пожаловать! Публичный URL пока не настроен — "
            "откройте приложение из меню."
        )


async def configure_menu_button() -> None:
    if not bot:
        return
    base = public_base_url()
    if not base:
        logger.warning("No public URL available; menu button not configured")
        return
    try:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(
                text="Открыть",
                web_app=WebAppInfo(url=f"{base}/"),
            )
        )
        logger.info("Menu button set to %s", base)
    except Exception as e:
        logger.error("Failed to set menu button: %s", e)


async def cache_bot_info() -> None:
    if not bot:
        return
    try:
        me = await bot.get_me()
        BOT_INFO["username"] = me.username
        logger.info("Bot username: @%s", me.username)
    except Exception as e:
        logger.error("Failed to fetch bot info: %s", e)


async def _game_resolver():
    """Background task: resolves crash games quickly (≈250ms) and roulette
    games once per second. Crash needs sub-second resolution so the client
    cannot animate past the real crash multiplier before the server reports
    the round as crashed."""
    tick = 0
    while True:
        await asyncio.sleep(0.25)
        tick = (tick + 1) % 4
        try:
            await resolve_crash_games()
        except Exception as e:
            logger.warning("crash resolver error: %s", e)
        if tick == 0:
            try:
                await resolve_ready_games()
            except Exception as e:
                logger.warning("roulette resolver error: %s", e)


async def notify_user(user_id: int, text: str) -> bool:
    """Best-effort send a Telegram message to a user. Returns True on success."""
    if not bot or not user_id:
        return False
    try:
        await bot.send_message(int(user_id), text, disable_web_page_preview=True)
        return True
    except Exception as e:
        logger.info("notify_user failed for %s: %s", user_id, e)
        return False


HOURLY_TASKS_TEXT = (
    "🔔 Доступно новое задание!\n\n"
    "Откройте мини-приложение и заработайте звёзды прямо сейчас."
)


async def _hourly_task_notifier():
    """Every hour, broadcast a short reminder to all known users."""
    # Wait a bit so we don't blast right after restart.
    await asyncio.sleep(60)
    while True:
        try:
            users = await list_users(query="", limit=10000, sort="last_seen")
            sent = 0
            for u in users:
                uid = u.get("id")
                if not uid:
                    continue
                ok = await notify_user(uid, HOURLY_TASKS_TEXT)
                if ok:
                    sent += 1
                # Stay well under Telegram's 30 msg/sec global limit.
                await asyncio.sleep(0.05)
            logger.info("hourly task notifier: sent=%d / total=%d", sent, len(users))
        except Exception as e:
            logger.warning("hourly notifier error: %s", e)
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await seed_default_task_if_empty()
    resolver_task = asyncio.create_task(_game_resolver())
    notifier_task = asyncio.create_task(_hourly_task_notifier())
    polling_task = None
    if bot:
        await cache_bot_info()
        await configure_menu_button()
        polling_task = asyncio.create_task(
            dp.start_polling(bot, handle_signals=False)
        )
    try:
        yield
    finally:
        for t in (resolver_task, notifier_task):
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass
        if polling_task:
            polling_task.cancel()
            try:
                await polling_task
            except asyncio.CancelledError:
                pass
        if bot:
            await bot.session.close()


app = FastAPI(lifespan=lifespan)


@app.middleware("http")
async def no_cache_static(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith((".html", ".js", ".css")):
        response.headers["Cache-Control"] = "no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

STATIC_DIR = Path(__file__).parent / "static"


@app.post("/api/init")
async def api_init(request: Request) -> JSONResponse:
    body = await request.json()
    init_data = body.get("initData", "")
    verified = verify_init_data(init_data)

    if verified is None:
        # Fallback for opening outside Telegram (e.g. preview pane).
        # We DO NOT trust this — but we let the UI render in demo mode.
        return JSONResponse(
            {
                "ok": False,
                "demo": True,
                "user": {
                    "id": 0,
                    "name": "Гость",
                    "balance": 0,
                    "tasks_type1": 0,
                    "tasks_type2": 0,
                    "tasks_type3": 0,
                    "referrals": 0,
                    "coins": 0,
                    "tickets": 0,
                },
                "is_new": False,
                "is_admin": False,
                "invite_url": "",
            }
        )

    tg_user = verified["user"]
    user_id = int(tg_user["id"])
    name = (
        tg_user.get("first_name", "")
        + (" " + tg_user["last_name"] if tg_user.get("last_name") else "")
    ).strip() or tg_user.get("username") or "Пользователь"

    referrer_id = parse_referrer(verified.get("start_param"))
    signup_ip = _client_ip(request)
    row, is_new = await get_or_create_user(
        user_id, name,
        referrer_id=referrer_id,
        username=tg_user.get("username"),
        signup_ip=signup_ip,
    )
    is_admin = await _is_admin_full(verified)
    logger.info(
        "init: user_id=%s username=%r is_admin=%s ip=%s",
        user_id, tg_user.get("username"), is_admin, signup_ip,
    )
    return JSONResponse(
        {
            "ok": True,
            "demo": False,
            "user": row,
            "is_new": is_new,
            "is_admin": is_admin,
            "invite_url": invite_url_for(user_id),
        }
    )


@app.get("/api/me/{user_id}")
async def api_me(user_id: int) -> JSONResponse:
    row = await get_user(user_id)
    if not row:
        raise HTTPException(status_code=404, detail="not found")
    return JSONResponse(row)


@app.get("/api/invite/{user_id}")
async def api_invite(user_id: int) -> JSONResponse:
    row = await get_user(user_id)
    if not row:
        raise HTTPException(status_code=404, detail="not found")
    return JSONResponse(
        {
            "invite_url": invite_url_for(user_id),
            "bot_username": BOT_INFO.get("username") or "",
        }
    )


@app.get("/api/friends/{user_id}")
async def api_friends(user_id: int) -> JSONResponse:
    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="not found")
    refs = await get_referrals(user_id)
    total_bonus = sum(r["bonus_given_to_referrer"] for r in refs)
    total_friend_earnings = sum(r["total_stars_earned"] for r in refs)
    return JSONResponse(
        {
            "count": len(refs),
            "total_bonus_stars": total_bonus,
            "total_friend_earnings_stars": total_friend_earnings,
            "invite_url": invite_url_for(user_id),
            "friends": [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "stars_earned": r["total_stars_earned"],
                    "bonus_to_me": r["bonus_given_to_referrer"],
                    "completed_tasks": r["completed_tasks_total"],
                    "joined_at": r["first_seen_at"],
                }
                for r in refs
            ],
        }
    )


# --- Star → USDT live rate -------------------------------------------------
STAR_USDT_FIXED = 0.013  # Fragment payout value (~$13 per 1000 stars)
RATE_CACHE: dict = {"ts": 0.0, "ton_usdt": None, "star_usdt": None}
RATE_TTL = 60.0


async def _try_okx(session: aiohttp.ClientSession) -> float | None:
    try:
        async with session.get(
            "https://www.okx.com/api/v5/market/ticker?instId=TON-USDT"
        ) as r:
            if r.status != 200:
                return None
            data = await r.json()
            arr = data.get("data") or []
            if not arr:
                return None
            return float(arr[0].get("last"))
    except Exception as e:
        logger.warning("okx fetch failed: %s", e)
        return None


async def _try_coingecko(session: aiohttp.ClientSession) -> float | None:
    try:
        async with session.get(
            "https://api.coingecko.com/api/v3/simple/price"
            "?ids=the-open-network&vs_currencies=usd"
        ) as r:
            if r.status != 200:
                return None
            data = await r.json()
            return float(data.get("the-open-network", {}).get("usd"))
    except Exception as e:
        logger.warning("coingecko fetch failed: %s", e)
        return None


async def fetch_ton_usdt() -> float | None:
    timeout = aiohttp.ClientTimeout(total=5)
    async with aiohttp.ClientSession(timeout=timeout) as s:
        for fn in (_try_okx, _try_coingecko):
            v = await fn(s)
            if v and v > 0:
                return v
    return None


async def get_star_usdt() -> float:
    now = time.time()
    if (
        RATE_CACHE["star_usdt"] is not None
        and now - RATE_CACHE["ts"] < RATE_TTL
    ):
        return RATE_CACHE["star_usdt"]
    ton = await fetch_ton_usdt() or RATE_CACHE["ton_usdt"]
    RATE_CACHE.update(
        {"ts": now, "ton_usdt": ton, "star_usdt": STAR_USDT_FIXED}
    )
    return STAR_USDT_FIXED


@app.get("/api/rate")
async def api_rate() -> JSONResponse:
    now = time.time()
    if (
        RATE_CACHE["star_usdt"] is not None
        and now - RATE_CACHE["ts"] < RATE_TTL
    ):
        return JSONResponse(
            {
                "star_usdt": RATE_CACHE["star_usdt"],
                "ton_usdt": RATE_CACHE["ton_usdt"],
                "source": "fragment_fixed",
                "cached": True,
            }
        )

    star_usdt = await get_star_usdt()
    return JSONResponse(
        {
            "star_usdt": star_usdt,
            "ton_usdt": RATE_CACHE["ton_usdt"],
            "source": "fragment_fixed",
            "cached": False,
        }
    )


# --- Internal helper for task completion ----------------------------------
async def complete_task_for(
    user_id: int,
    stars: float,
    task_type: int,
    task_key: str | None = None,
) -> dict:
    star_usdt = await get_star_usdt()
    return await award_task(user_id, stars, task_type, star_usdt, task_key)


# --- Tasks (DB-backed) ----------------------------------------------------

def _public_task(t: dict, completed_keys: set[str]) -> dict:
    max_c = t.get("max_completions")
    count = t.get("completions_count") or 0
    remaining = (max_c - count) if max_c is not None else None
    return {
        "id": t["id"],
        "key": t["key"],
        "title": t["title"],
        "description": t.get("description") or "",
        "url": t["url"],
        "reward_stars": t["reward_stars"],
        "verify": t.get("verify") or "manual",
        "completed": t["key"] in completed_keys,
        "max_completions": max_c,
        "completions_count": count,
        "remaining": remaining,
    }


@app.get("/api/tasks/{user_id}")
async def api_tasks_list(user_id: int) -> JSONResponse:
    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")
    done = set(await list_completed_task_keys(user_id))
    tasks = await list_tasks()
    # Hide tasks already at limit (defensive — they should be auto-deleted).
    visible = [
        t for t in tasks
        if t.get("max_completions") is None
        or (t.get("completions_count") or 0) < t["max_completions"]
    ]
    return JSONResponse(
        {"tasks": [_public_task(t, done) for t in visible]}
    )


async def _is_subscribed(channel: str, user_id: int) -> bool:
    """Return True if the user is a member of the given channel."""
    if not bot:
        return False
    try:
        member = await bot.get_chat_member(chat_id=channel, user_id=user_id)
    except Exception as e:
        logger.warning(
            "get_chat_member failed for channel=%s user=%s: %s",
            channel, user_id, e,
        )
        return False
    return member.status in ("creator", "administrator", "member", "restricted")


@app.post("/api/tasks/check")
async def api_tasks_check(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        user_id = int(body.get("user_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid user_id")
    task_key = str(body.get("task_key") or "")
    task = await get_task_by_key(task_key)
    if task is None:
        raise HTTPException(status_code=404, detail="unknown task")

    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")

    verify_mode = task.get("verify") or "manual"
    if verify_mode == "channel_subscription":
        channel = task.get("channel")
        if not channel:
            raise HTTPException(status_code=500, detail="task has no channel")
        ok = await _is_subscribed(channel, user_id)
        if not ok:
            return JSONResponse(
                {
                    "ok": False,
                    "reason": "not_subscribed",
                    "message": "Подписка не найдена. Подпишитесь на канал и нажмите «Проверить» снова.",
                }
            )
    elif verify_mode == "manual":
        # No automated verification — trust the user clicked through.
        pass
    else:
        raise HTTPException(status_code=500, detail="unknown verifier")

    # If the user already completed this task before, just return the
    # idempotent response without consuming a slot.
    already_done_keys = set(await list_completed_task_keys(user_id))
    if task["key"] in already_done_keys:
        result = await complete_task_for(
            user_id,
            stars=task["reward_stars"],
            task_type=int(task.get("type") or 1),
            task_key=task["key"],
        )
        fresh = await get_user(user_id)
        return JSONResponse(
            {
                "ok": True,
                "already_completed": True,
                "stars_awarded": result["stars_awarded"],
                "adstar_awarded": result.get("adstar_awarded", 0),
                "user": fresh,
            }
        )

    # Reserve a completion slot. Auto-deletes the task if the limit is hit.
    slot = await consume_task_slot(int(task["id"]))
    if slot["status"] in ("limit_already", "no_task"):
        return JSONResponse(
            {
                "ok": False,
                "reason": "limit_reached",
                "message": "Лимит выполнений по этому заданию исчерпан.",
            }
        )

    result = await complete_task_for(
        user_id,
        stars=task["reward_stars"],
        task_type=int(task.get("type") or 1),
        task_key=task["key"],
    )
    if not result.get("already_completed"):
        await log_transaction(
            user_id, "task_reward",
            amount_stars=float(result.get("stars_awarded") or 0),
            amount_coins=int(result.get("adstar_awarded") or 0),
            ref_id=int(task["id"]), meta=task.get("title") or task["key"],
        )
        # Referral bonuses paid to the referrer in award_task — log them too.
        ref_share = float(result.get("referrer_share") or 0)
        ms_user = float(result.get("milestone_user") or 0)
        ms_ref = float(result.get("milestone_referrer") or 0)
        ref_uid = (user.get("referrer_id") if user else None)
        if ref_share > 0 and ref_uid:
            await log_transaction(
                int(ref_uid), "referral_bonus",
                amount_stars=ref_share, ref_id=int(task["id"]),
                meta=f"30% от {user_id}",
            )
        if ms_user > 0:
            await log_transaction(
                user_id, "milestone_25",
                amount_stars=ms_user, ref_id=int(task["id"]),
                meta="25 заданий",
            )
        if ms_ref > 0 and ref_uid:
            await log_transaction(
                int(ref_uid), "referral_milestone",
                amount_stars=ms_ref, ref_id=int(task["id"]),
                meta=f"25 заданий от {user_id}",
            )
    fresh = await get_user(user_id)
    return JSONResponse(
        {
            "ok": True,
            "already_completed": result.get("already_completed", False),
            "stars_awarded": result["stars_awarded"],
            "adstar_awarded": result.get("adstar_awarded", 0),
            "task_removed": slot.get("deleted", False),
            "user": fresh,
        }
    )


# --- Withdraw -------------------------------------------------------------
WITHDRAW_MIN = {"xrocket_ton": 200, "telegram_stars": 50}
WITHDRAW_METHODS = set(WITHDRAW_MIN.keys())


@app.post("/api/withdraw")
async def api_withdraw(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        user_id = int(body.get("user_id"))
        stars = int(body.get("stars"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid user_id or stars")
    method = str(body.get("method") or "")
    address = (body.get("address") or "").strip() or None

    if method not in WITHDRAW_METHODS:
        raise HTTPException(status_code=400, detail="unknown method")
    if stars <= 0:
        raise HTTPException(status_code=400, detail="amount must be positive")
    if stars < WITHDRAW_MIN[method]:
        raise HTTPException(
            status_code=400,
            detail=f"minimum for this method is {WITHDRAW_MIN[method]} stars",
        )

    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")
    if stars > (user["balance"] or 0):
        raise HTTPException(status_code=400, detail="insufficient balance")

    # Compute payout amount in the destination unit (informational only —
    # actual processing is manual by the admin).
    payout_amount = float(stars)
    payout_unit = "★"
    try:
        if method == "xrocket_ton":
            star_usdt = await get_star_usdt()
            ton_usdt = float(RATE_CACHE.get("ton_usdt") or 0)
            if star_usdt and ton_usdt:
                payout_amount = round(stars * star_usdt / ton_usdt, 4)
                payout_unit = "TON"
    except Exception:
        pass

    try:
        wr = await create_withdraw_request(
            user_id=user_id,
            method=method,
            amount_stars=float(stars),
            payout_amount=payout_amount,
            payout_unit=payout_unit,
            address=address,
        )
    except ValueError as e:
        if str(e) == "insufficient_balance":
            raise HTTPException(status_code=400, detail="insufficient balance")
        raise HTTPException(status_code=400, detail=str(e))

    await log_transaction(
        user_id, "withdraw_request", amount_stars=-float(stars),
        ref_id=wr["id"], meta=method,
    )

    logger.info(
        "withdraw request created: id=%s user=%s method=%s stars=%s",
        wr["id"], user_id, method, stars,
    )

    fresh = await get_user(user_id)
    return JSONResponse(
        {
            "ok": True,
            "status": "pending",
            "request_id": wr["id"],
            "method": method,
            "stars": stars,
            "payout_amount": payout_amount,
            "payout_unit": payout_unit,
            "user": fresh,
            "message": "Заявка принята. Обработка занимает до 24 часов.",
        }
    )


# --- Admin endpoints ------------------------------------------------------
# Every admin endpoint requires Telegram WebApp initData with username matching
# ADMIN_USERNAME. The init data is sent in the X-Init-Data header.

async def _require_admin(request: Request) -> dict:
    """Authorize an admin: verify Telegram initData AND check env or DB admin flag."""
    init_data = request.headers.get("X-Init-Data", "")
    verified = verify_init_data(init_data)
    if verified is None:
        raise HTTPException(status_code=403, detail="forbidden")
    if not await _is_admin_full(verified):
        raise HTTPException(status_code=403, detail="forbidden")
    return verified


@app.get("/api/admin/users")
async def api_admin_users(request: Request) -> JSONResponse:
    await _require_admin(request)
    q = request.query_params.get("q", "")
    sort = request.query_params.get("sort", "last_seen")
    users = await list_users(query=q, limit=300, sort=sort)

    # Mark which users count as admins (env list OR DB flag) and which are
    # protected env admins that cannot be revoked from the panel.
    from telegram_app.auth import ADMIN_USERNAMES as _ENV_ADMINS
    for u in users:
        uname = (u.get("username") or "").lstrip("@").lower()
        env_admin = uname in _ENV_ADMINS
        u["is_env_admin"] = bool(env_admin)
        u["is_admin"] = bool(env_admin or u.get("is_admin"))
    return JSONResponse({"users": users, "admin_username": ADMIN_USERNAME})


@app.post("/api/admin/users/{user_id}/admin")
async def api_admin_set_admin(user_id: int, request: Request) -> JSONResponse:
    """Toggle the DB admin flag for a user (env-list admins are protected)."""
    await _require_admin(request)
    body = await request.json()
    grant = bool(body.get("is_admin"))

    target = await get_user(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="user not found")

    from telegram_app.auth import ADMIN_USERNAMES as _ENV_ADMINS
    uname = (target.get("username") or "").lstrip("@").lower()
    if not grant and uname in _ENV_ADMINS:
        raise HTTPException(
            status_code=400,
            detail="cannot revoke a built-in admin (set via ADMIN_USERNAMES)",
        )

    updated = await admin_set_admin_flag(user_id, grant)
    if updated is None:
        raise HTTPException(status_code=404, detail="user not found")
    return JSONResponse({"ok": True, "user": updated})


@app.post("/api/admin/users/{user_id}")
async def api_admin_update_user(
    user_id: int, request: Request
) -> JSONResponse:
    await _require_admin(request)
    body = await request.json()
    balance = body.get("balance")
    coins = body.get("coins")

    if balance is not None:
        try:
            balance = float(balance)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="balance must be a number")
        if balance < 0:
            raise HTTPException(status_code=400, detail="balance must be non-negative")

    if coins is not None:
        try:
            coins = int(coins)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="coins must be an integer")
        if coins < 0:
            raise HTTPException(status_code=400, detail="coins must be non-negative")

    if balance is None and coins is None:
        raise HTTPException(status_code=400, detail="nothing to update")

    updated = await admin_set_user_balances(
        user_id, balance=balance, coins=coins
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="user not found")
    return JSONResponse({"ok": True, "user": updated})


@app.get("/api/admin/tasks")
async def api_admin_tasks(request: Request) -> JSONResponse:
    await _require_admin(request)
    tasks = await list_tasks()
    return JSONResponse({"tasks": tasks})


def _slugify(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:48] or "task"


def _parse_optional_positive_int(raw, field: str) -> int | None:
    """Return None for null/empty/0, else a positive int. Raises on invalid."""
    if raw is None or raw == "" or raw == "null":
        return None
    try:
        v = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"invalid {field}")
    if v <= 0:
        return None
    return v


@app.post("/api/admin/tasks")
async def api_admin_create_task(request: Request) -> JSONResponse:
    await _require_admin(request)
    body = await request.json()
    title = (body.get("title") or "").strip()
    url = (body.get("url") or "").strip()
    try:
        reward_stars = float(body.get("reward_stars") or 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid reward_stars")
    description = (body.get("description") or "").strip()
    max_completions = _parse_optional_positive_int(
        body.get("max_completions"), "max_completions"
    )

    if not title:
        raise HTTPException(status_code=400, detail="title is required")
    if not url:
        raise HTTPException(status_code=400, detail="url is required")
    if reward_stars < 0:
        raise HTTPException(status_code=400, detail="reward_stars must be >= 0")

    base_key = _slugify(title)
    candidate = base_key
    n = 2
    while await get_task_by_key(candidate) is not None:
        candidate = f"{base_key}-{n}"
        n += 1

    task = await create_task(
        title=title,
        url=url,
        reward_stars=reward_stars,
        description=description,
        task_type=1,
        verify="manual",
        key=candidate,
        max_completions=max_completions,
    )
    return JSONResponse({"ok": True, "task": task})


@app.put("/api/admin/tasks/{task_id}")
async def api_admin_update_task(
    task_id: int, request: Request
) -> JSONResponse:
    await _require_admin(request)
    body = await request.json()
    payload: dict = {}
    if "title" in body:
        payload["title"] = (body["title"] or "").strip()
        if not payload["title"]:
            raise HTTPException(status_code=400, detail="title cannot be empty")
    if "url" in body:
        payload["url"] = (body["url"] or "").strip()
        if not payload["url"]:
            raise HTTPException(status_code=400, detail="url cannot be empty")
    if "description" in body:
        payload["description"] = (body["description"] or "").strip()
    if "reward_stars" in body:
        try:
            payload["reward_stars"] = float(body["reward_stars"])
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="invalid reward_stars")
        if payload["reward_stars"] < 0:
            raise HTTPException(status_code=400, detail="reward_stars must be >= 0")
    if "max_completions" in body:
        payload["max_completions"] = _parse_optional_positive_int(
            body["max_completions"], "max_completions"
        )

    if not payload:
        raise HTTPException(status_code=400, detail="nothing to update")

    task = await update_task(task_id, **payload)
    if task is None:
        raise HTTPException(status_code=404, detail="task not found")
    return JSONResponse({"ok": True, "task": task})


@app.delete("/api/admin/tasks/{task_id}")
async def api_admin_delete_task(
    task_id: int, request: Request
) -> JSONResponse:
    await _require_admin(request)
    existing = await get_task(task_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="task not found")
    await delete_task(task_id)
    return JSONResponse({"ok": True, "deleted_id": task_id})


# --- Admin: promo codes ---------------------------------------------------

@app.get("/api/admin/promos")
async def api_admin_list_promos(request: Request) -> JSONResponse:
    await _require_admin(request)
    return JSONResponse({"promos": await list_promos()})


@app.post("/api/admin/promos")
async def api_admin_create_promo(request: Request) -> JSONResponse:
    await _require_admin(request)
    body = await request.json()
    code = (body.get("code") or "").strip()
    if not code:
        raise HTTPException(status_code=400, detail="code is required")
    try:
        reward_stars = float(body.get("reward_stars") or 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid reward_stars")
    try:
        reward_adstar = int(body.get("reward_adstar") or 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid reward_adstar")
    if reward_stars < 0 or reward_adstar < 0:
        raise HTTPException(status_code=400, detail="rewards must be >= 0")
    max_uses = _parse_optional_positive_int(body.get("max_uses"), "max_uses")

    from telegram_app.db import get_promo_by_code
    if await get_promo_by_code(code) is not None:
        raise HTTPException(status_code=409, detail="promo code already exists")

    promo = await create_promo(
        code=code,
        reward_stars=reward_stars,
        reward_adstar=reward_adstar,
        max_uses=max_uses,
    )
    return JSONResponse({"ok": True, "promo": promo})


@app.delete("/api/admin/promos/{promo_id}")
async def api_admin_delete_promo(promo_id: int, request: Request) -> JSONResponse:
    await _require_admin(request)
    if await get_promo(promo_id) is None:
        raise HTTPException(status_code=404, detail="promo not found")
    await delete_promo(promo_id)
    return JSONResponse({"ok": True, "deleted_id": promo_id})


# --- User: promo redemption -----------------------------------------------

@app.post("/api/promo/redeem")
async def api_promo_redeem(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        user_id = int(body.get("user_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid user_id")
    code = (body.get("code") or "").strip()
    if not code:
        raise HTTPException(status_code=400, detail="code is required")

    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")

    result = await redeem_promo(user_id, code)
    status = result["status"]
    if status == "not_found":
        return JSONResponse(
            {"ok": False, "reason": "not_found",
             "message": "Промокод не найден."}
        )
    if status == "exhausted":
        return JSONResponse(
            {"ok": False, "reason": "exhausted",
             "message": "Лимит активаций промокода исчерпан."}
        )
    if status == "already_used":
        return JSONResponse(
            {"ok": False, "reason": "already_used",
             "message": "Вы уже активировали этот промокод."}
        )
    await log_transaction(
        user_id, "promo_redeem",
        amount_stars=float(result.get("stars_awarded") or 0),
        amount_coins=int(result.get("adstar_awarded") or 0),
        meta=code.upper(),
    )
    fresh = await get_user(user_id)
    return JSONResponse({
        "ok": True,
        "stars_awarded": result["stars_awarded"],
        "adstar_awarded": result["adstar_awarded"],
        "user": fresh,
    })


# --- Check-in ---------------------------------------------------------------

@app.get("/api/checkin/{user_id}")
async def api_checkin_status(user_id: int) -> JSONResponse:
    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")
    status = await get_checkin_status(user_id)
    return JSONResponse(status)


@app.post("/api/checkin/claim")
async def api_checkin_claim(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        user_id = int(body.get("user_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid user_id")
    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")
    result = await claim_checkin(user_id)
    if not result["ok"]:
        err = result.get("error", "")
        if err == "already_claimed":
            return JSONResponse(
                {"ok": False, "reason": "already_claimed",
                 "message": "Вы уже получили награду сегодня. Возвращайтесь завтра!"}
            )
        raise HTTPException(status_code=500, detail="checkin failed")
    # claim_checkin returns `stars` / `adstar` (not _awarded suffixes), and
    # both `streak_day` (real consecutive days) and `reward_day` (1..7 cycle).
    streak_day = result.get("streak_day") or 0
    reward_day = result.get("reward_day") or result.get("streak_day") or 0
    await log_transaction(
        user_id, "daily_checkin",
        amount_stars=float(result.get("stars") or 0),
        amount_coins=int(result.get("adstar") or 0),
        meta=f"день {reward_day} · {streak_day} подряд",
    )
    return JSONResponse(result)


# --- Spin -------------------------------------------------------------------

@app.get("/api/spin/status/{user_id}")
async def api_spin_status(user_id: int) -> JSONResponse:
    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")
    status = await get_spin_status(user_id)
    return JSONResponse(status)


@app.post("/api/spin/do")
async def api_spin_do(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        user_id = int(body.get("user_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid user_id")
    spin_type = str(body.get("spin_type") or "")
    if spin_type not in ("free", "paid"):
        raise HTTPException(status_code=400, detail="spin_type must be 'free' or 'paid'")
    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")
    result = await do_spin(user_id, spin_type)
    if not result.get("ok"):
        err = result.get("error", "")
        msg_map = {
            "free_already_used": "Бесплатное вращение сегодня уже использовано.",
            "not_enough_tasks": f"Для бесплатного вращения нужно выполнить 25 заданий сегодня.",
            "insufficient_balance": f"Недостаточно звёзд. Нужно 10 ★.",
            "user_not_found": "Пользователь не найден.",
        }
        return JSONResponse(
            {"ok": False, "reason": err, "message": msg_map.get(err, "Не удалось выполнить вращение.")}
        )
    # Log spin: cost (paid only) and prize. do_spin returns `stars`/`adstar`
    # plus `prize_label`. Free spin → no cost row, paid spin → -10★ cost row.
    # We also log "retry" outcomes (zero prize) so the player can see in the
    # history that a spin happened but didn't pay out.
    if spin_type == "paid":
        await log_transaction(
            user_id, "spin_paid_cost", amount_stars=-10.0,
            meta="Платное вращение",
        )
    prize_stars = float(result.get("stars") or 0)
    prize_coins = int(result.get("adstar") or 0)
    prize_label = str(result.get("prize_label") or "")
    is_retry = bool(result.get("is_retry"))
    spin_kind = "spin_prize_free" if spin_type == "free" else "spin_prize"
    spin_meta = prize_label or ("Бесплатное вращение" if spin_type == "free" else "Платное вращение")
    if is_retry:
        # Log a zero-value entry so the user can see the spin happened.
        await log_transaction(
            user_id, spin_kind,
            amount_stars=0, amount_coins=0,
            meta=f"{spin_meta} (повтор)",
        )
    elif prize_stars or prize_coins:
        await log_transaction(
            user_id, spin_kind,
            amount_stars=prize_stars, amount_coins=prize_coins,
            meta=spin_meta,
        )
    return JSONResponse(result)


# --- Roulette game -----------------------------------------------------------

@app.get("/api/roulette/rooms")
async def api_roulette_rooms() -> JSONResponse:
    rooms = await get_rooms_status()
    cfg = {k: {"label": v["label"], "min_bet": v["min_bet"], "max_bet": v["max_bet"]}
           for k, v in ROOM_CONFIG.items()}
    return JSONResponse({"rooms": {str(k): v for k, v in rooms.items()}, "config": cfg})


@app.get("/api/roulette/game/{game_id}")
async def api_roulette_game(game_id: int) -> JSONResponse:
    game = await get_roulette_game_full(game_id)
    if not game:
        raise HTTPException(status_code=404, detail="game not found")
    return JSONResponse(game)


@app.post("/api/roulette/join")
async def api_roulette_join(request: Request) -> JSONResponse:
    """Get or create the active game for a room, return it."""
    body = await request.json()
    try:
        room = int(body.get("room"))
        user_id = int(body.get("user_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid room or user_id")
    if room not in ROOM_CONFIG:
        raise HTTPException(status_code=400, detail="invalid room")
    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")
    game = await get_or_create_active_game(room)
    full = await get_roulette_game_full(game["id"])
    return JSONResponse(full)


@app.post("/api/roulette/bet")
async def api_roulette_bet(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        game_id = int(body.get("game_id"))
        user_id = int(body.get("user_id"))
        amount  = float(body.get("amount"))
        room    = int(body.get("room"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid parameters")

    if room not in ROOM_CONFIG:
        raise HTTPException(status_code=400, detail="invalid room")
    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")

    result = await place_roulette_bet(game_id, user_id, amount, room)
    if result.get("ok"):
        await log_transaction(
            user_id, "roulette_bet", amount_stars=-float(amount),
            ref_id=int(game_id), meta=f"комната {room}",
        )
    if not result.get("ok"):
        err = result.get("error", "")
        msgs = {
            "below_minimum":     f"Минимальная ставка {result.get('min_bet')} ★.",
            "insufficient_balance": f"Недостаточно звёзд. Баланс: {result.get('balance', 0):.2f} ★.",
            "exceeds_room_limit": f"Превышен лимит комнаты {result.get('max_bet')} ★. Доступно ещё {result.get('remaining', 0):.4f} ★.",
            "game_not_found":    "Игра не найдена.",
            "game_closed":       "Игра уже завершена.",
            "user_not_found":    "Пользователь не найден.",
        }
        return JSONResponse(
            {"ok": False, "reason": err, "message": msgs.get(err, "Ошибка ставки.")}
        )
    return JSONResponse(result)


# --- Admin: roulette stats ---------------------------------------------------

@app.get("/api/admin/roulette/stats")
async def api_admin_roulette_stats(request: Request) -> JSONResponse:
    await _require_admin(request)
    stats = await get_roulette_admin_stats()
    return JSONResponse(stats)


# --- Admin: games stats -------------------------------------------------------

@app.get("/api/admin/games/spin/stats")
async def api_admin_spin_stats(request: Request) -> JSONResponse:
    await _require_admin(request)
    return JSONResponse(await get_spin_admin_stats())


@app.get("/api/admin/games/crash/stats")
async def api_admin_crash_stats(request: Request) -> JSONResponse:
    await _require_admin(request)
    return JSONResponse(await get_crash_admin_stats())


@app.get("/api/admin/games/plinko/stats")
async def api_admin_plinko_stats(request: Request) -> JSONResponse:
    await _require_admin(request)
    return JSONResponse(await get_plinko_admin_stats())


@app.post("/api/admin/games/reset")
async def api_admin_games_reset(request: Request) -> JSONResponse:
    """Wipe all game history (spin, roulette, crash, plinko) and the matching
    transaction-ledger rows. User balances/coins/stats stay untouched."""
    await _require_admin(request)
    result = await reset_all_games_data()
    logger.warning("Admin wiped all games data: %s", result.get("deleted"))
    return JSONResponse(result)


# --- Crash game ---------------------------------------------------------------

@app.get("/api/crash/current")
async def api_crash_current(user_id: int | None = None) -> JSONResponse:
    game = await get_current_crash_game(user_id)
    if not game:
        # Create first game
        g = await get_or_create_crash_game()
        game = await get_crash_game_state(g["id"], user_id)
    return JSONResponse(game)


@app.post("/api/crash/bet")
async def api_crash_bet(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        game_id = int(body.get("game_id"))
        user_id = int(body.get("user_id"))
        amount  = float(body.get("amount"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid parameters")

    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")

    result = await place_crash_bet(game_id, user_id, amount)
    if result.get("ok"):
        await log_transaction(
            user_id, "crash_bet", amount_stars=-float(amount),
            ref_id=int(game_id),
        )
    if not result.get("ok"):
        err = result.get("error", "")
        msgs = {
            "below_minimum":       f"Минимальная ставка {CRASH_MIN_BET} ★.",
            "betting_closed":      "Ставки закрыты, игра уже идёт.",
            "insufficient_balance": f"Недостаточно звёзд. Баланс: {result.get('balance',0):.2f} ★.",
            "already_bet":         "Вы уже поставили в этой игре.",
            "game_not_found":      "Игра не найдена.",
            "user_not_found":      "Пользователь не найден.",
        }
        return JSONResponse({"ok": False, "reason": err, "message": msgs.get(err, "Ошибка ставки.")})
    return JSONResponse(result)


@app.post("/api/crash/cashout")
async def api_crash_cashout(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        game_id = int(body.get("game_id"))
        user_id = int(body.get("user_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid parameters")

    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")

    result = await cashout_crash(game_id, user_id)
    if result.get("ok"):
        payout = float(result.get("payout") or 0)
        if payout > 0:
            await log_transaction(
                user_id, "crash_cashout", amount_stars=payout,
                ref_id=int(game_id),
                meta=f"x{result.get('multiplier') or ''}",
            )
    if not result.get("ok"):
        err = result.get("error", "")
        msgs = {
            "not_running":     "Игра ещё не началась или уже завершилась.",
            "already_crashed": "Слишком поздно — краш уже произошёл!",
            "no_active_bet":   "У вас нет активной ставки.",
            "game_not_found":  "Игра не найдена.",
        }
        return JSONResponse({"ok": False, "reason": err, "message": msgs.get(err, "Не удалось вывести.")})
    return JSONResponse(result)


# --- Contests -------------------------------------------------------------

@app.get("/api/contests")
async def api_contests_list(request: Request) -> JSONResponse:
    """Public list of active contests, with `joined` flag for the user."""
    raw = request.query_params.get("user_id")
    user_id: int | None = None
    if raw:
        try:
            user_id = int(raw)
        except ValueError:
            user_id = None
    items = await list_contests(user_id=user_id, only_active=True)
    return JSONResponse({"contests": items})


@app.post("/api/contests/join")
async def api_contests_join(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        contest_id = int(body.get("contest_id"))
        user_id = int(body.get("user_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="contest_id and user_id required")
    result = await join_contest(contest_id, user_id)
    if result.get("ok"):
        contest = result.get("contest") or {}
        fee = int(contest.get("entry_fee_adstar") or 0)
        title = contest.get("title") or f"Конкурс #{contest_id}"
        if fee > 0:
            await log_transaction(
                user_id, "contest_entry", amount_coins=-fee,
                ref_id=int(contest_id), meta=title,
            )
        else:
            await log_transaction(
                user_id, "contest_entry", ref_id=int(contest_id), meta=title,
            )
    return JSONResponse(result)


@app.get("/api/admin/contests")
async def api_admin_contests_list(request: Request) -> JSONResponse:
    await _require_admin(request)
    items = await list_contests(only_active=False)
    entry_counts = await list_contest_entry_counts()
    # Enrich with winner username/name and entries_count.
    for c in items:
        c["entries_count"] = entry_counts.get(c["id"], 0)
        wid = c.get("winner_user_id")
        if wid:
            wu = await get_user(int(wid))
            if wu:
                c["winner_username"] = wu.get("username")
                c["winner_first_name"] = wu.get("name")
    return JSONResponse({"contests": items})


@app.post("/api/admin/contests")
async def api_admin_contests_create(request: Request) -> JSONResponse:
    await _require_admin(request)
    body = await request.json()
    title = (body.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="title required")
    description = (body.get("description") or "").strip()
    prize = (body.get("prize") or "").strip()
    try:
        fee = max(0, int(body.get("entry_fee_adstar", 0) or 0))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="entry_fee_adstar must be int")
    max_entries_raw = body.get("max_entries")
    max_entries: int | None
    try:
        max_entries = int(max_entries_raw) if max_entries_raw not in (None, "", 0) else None
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="max_entries must be int")
    contest = await create_contest(
        title=title,
        description=description,
        entry_fee_adstar=fee,
        prize=prize,
        max_entries=max_entries,
    )
    return JSONResponse({"ok": True, "contest": contest})


@app.put("/api/admin/contests/{contest_id}")
async def api_admin_contests_update(contest_id: int, request: Request) -> JSONResponse:
    await _require_admin(request)
    body = await request.json()
    fields: dict = {}
    for k in ("title", "description", "prize", "status"):
        if k in body and body[k] is not None:
            fields[k] = str(body[k]).strip()
    if "entry_fee_adstar" in body:
        try:
            fields["entry_fee_adstar"] = max(0, int(body["entry_fee_adstar"] or 0))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="entry_fee_adstar must be int")
    if "max_entries" in body:
        v = body["max_entries"]
        try:
            fields["max_entries"] = int(v) if v not in (None, "", 0) else None
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="max_entries must be int")
    contest = await update_contest(contest_id, **fields)
    if contest is None:
        raise HTTPException(status_code=404, detail="contest not found")
    return JSONResponse({"ok": True, "contest": contest})


@app.delete("/api/admin/contests/{contest_id}")
async def api_admin_contests_delete(contest_id: int, request: Request) -> JSONResponse:
    await _require_admin(request)
    ok = await delete_contest(contest_id)
    if not ok:
        raise HTTPException(status_code=404, detail="contest not found")
    return JSONResponse({"ok": True})


@app.get("/api/admin/contests/{contest_id}/entries")
async def api_admin_contest_entries(contest_id: int, request: Request) -> JSONResponse:
    await _require_admin(request)
    rows = await list_contest_entries(contest_id)
    out: list[dict] = []
    for r in rows:
        joined = r.get("joined_at")
        ts = _to_unix(joined)
        out.append({
            "id": r.get("id"),
            "user_id": r.get("user_id"),
            "username": r.get("username"),
            "first_name": r.get("name"),
            "is_winner": bool(r.get("is_winner") or 0),
            "joined_at": ts,
        })
    return JSONResponse({"entries": out})


@app.post("/api/admin/contests/{contest_id}/pick-winner")
async def api_admin_contest_pick_winner(
    contest_id: int, request: Request
) -> JSONResponse:
    """Pick a random winner, mark contest finished, notify everyone."""
    await _require_admin(request)
    result = await pick_contest_winner(contest_id)
    if result is None:
        raise HTTPException(
            status_code=400,
            detail="contest not found, already finished, or has no entries",
        )
    contest = result["contest"]
    winner_id = result["winner_user_id"]
    prize = result["prize"]
    title = contest.get("title") or f"Конкурс #{contest_id}"

    # Log a stars-prize transaction for the winner (zero-value, just a marker
    # — actual prize delivery is manual by admin).
    await log_transaction(
        winner_id, "contest_won", amount_stars=0,
        ref_id=contest_id, meta=f"{title}: {prize}",
    )

    # Notify the winner
    await notify_user(
        winner_id,
        f"🏆 Поздравляем! Вы выиграли конкурс «{title}».\n\n"
        f"Приз: {prize or 'указан в условиях'}.\n\n"
        f"Скоро с вами свяжется администратор для вручения.",
    )
    # Notify all other entrants
    for uid in result["all_entrant_ids"]:
        if uid == winner_id:
            continue
        await notify_user(
            uid,
            f"😔 Конкурс «{title}» завершён.\n\n"
            f"К сожалению, в этот раз победил другой участник. "
            f"Не расстраивайтесь — впереди новые конкурсы!",
        )
        await asyncio.sleep(0.05)

    winner_user = await get_user(winner_id) or {}
    return JSONResponse({
        "ok": True,
        "contest": contest,
        "winner_user_id": winner_id,
        "winner": {
            "user_id": winner_id,
            "username": winner_user.get("username"),
            "first_name": winner_user.get("name"),
        },
    })


# --- Admin: withdrawals --------------------------------------------------

@app.get("/api/admin/withdrawals")
async def api_admin_withdrawals_list(request: Request) -> JSONResponse:
    await _require_admin(request)
    status = request.query_params.get("status") or None
    if status not in (None, "pending", "approved", "rejected"):
        raise HTTPException(status_code=400, detail="bad status")
    rows = await list_withdraw_requests(status=status, limit=300)
    pending_rows = await list_withdraw_requests(status="pending", limit=500)
    return JSONResponse({
        "withdrawals": [_normalize_withdrawal(r) for r in rows],
        "pending_count": len(pending_rows),
    })


@app.post("/api/admin/withdrawals/{request_id}")
async def api_admin_withdrawal_update(
    request_id: int, request: Request
) -> JSONResponse:
    await _require_admin(request)
    body = await request.json()
    raw_status = str(body.get("status") or body.get("action") or "")
    # Accept both "approve"/"approved" and "reject"/"rejected"
    aliases = {"approve": "approved", "reject": "rejected"}
    new_status = aliases.get(raw_status, raw_status)
    note = (body.get("note") or "").strip() or None
    if new_status not in ("approved", "rejected"):
        raise HTTPException(status_code=400, detail="status must be approved/rejected")
    try:
        wr = await set_withdraw_status(request_id, new_status, admin_note=note)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if wr is None:
        raise HTTPException(status_code=404, detail="request not found")

    if new_status == "rejected":
        # Refund logged
        await log_transaction(
            wr["user_id"], "withdraw_refund",
            amount_stars=float(wr["amount_stars"]),
            ref_id=wr["id"], meta=note or "",
        )
        await notify_user(
            wr["user_id"],
            f"❌ Заявка на вывод #{wr['id']} отклонена.\n\n"
            f"Сумма {wr['amount_stars']:.2f} ★ возвращена на ваш баланс."
            + (f"\n\nКомментарий: {note}" if note else ""),
        )
    else:
        await notify_user(
            wr["user_id"],
            f"✅ Ваша заявка на вывод #{wr['id']} одобрена!\n\n"
            f"Сумма: {wr['amount_stars']:.2f} ★ "
            f"(~ {wr['payout_amount']} {wr['payout_unit']}).\n"
            f"Средства будут отправлены в ближайшее время.",
        )

    return JSONResponse({"ok": True, "request": _normalize_withdrawal(wr)})


# --- User: transactions history ------------------------------------------

@app.get("/api/me/{user_id}/transactions")
async def api_my_transactions(user_id: int) -> JSONResponse:
    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")
    rows = await list_transactions(user_id, limit=80)
    return JSONResponse({
        "transactions": [_normalize_transaction(r) for r in rows],
    })


# --- Plinko (single-player) -----------------------------------------------

@app.get("/api/plinko/config")
async def api_plinko_config() -> JSONResponse:
    return JSONResponse({
        "rows": PLINKO_ROWS,
        "multipliers": PLINKO_MULTIPLIERS,
        "min_bet": 0.05,
        "max_bet": 100,
    })


@app.post("/api/plinko/play")
async def api_plinko_play(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        user_id = int(body.get("user_id"))
        bet = float(body.get("bet"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid parameters")
    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")
    try:
        result = await play_plinko(user_id, bet)
    except ValueError as e:
        msgs = {
            "bet_too_small": "Минимальная ставка 0.05 ★.",
            "bet_too_large": "Максимальная ставка 100 ★.",
            "insufficient_balance": "Недостаточно звёзд на балансе.",
            "user_not_found": "Пользователь не найден.",
        }
        return JSONResponse(
            {"ok": False, "reason": str(e),
             "message": msgs.get(str(e), "Не удалось сыграть.")}
        )
    # Log the bet and the (possibly zero) payout.
    await log_transaction(
        user_id, "plinko_bet", amount_stars=-float(bet),
        ref_id=result["game_id"], meta=f"slot={result['slot']}",
    )
    if result["payout"] > 0:
        await log_transaction(
            user_id, "plinko_win", amount_stars=float(result["payout"]),
            ref_id=result["game_id"], meta=f"x{result['multiplier']}",
        )
    # Add a JS-friendly alias for the new balance.
    new_user = result.get("user") or {}
    result["new_balance"] = float(new_user.get("balance") or 0)
    return JSONResponse(result)


# --- External reward callback --------------------------------------------
# Partner servers call GET /api/reward/{user_id}?token=<REWARD_CALLBACK_SECRET>
# when a reward event happens. The user is credited with a small random
# stars amount (0.04-0.06) and a small random ADSTAR amount (1-10).

REWARD_STARS_MIN = 0.04
REWARD_STARS_MAX = 0.06
REWARD_ADSTAR_MIN = 1
REWARD_ADSTAR_MAX = 10

# Per-network daily view limit for the in-app "Watch ad" button.
AD_DAILY_LIMIT = int(os.environ.get("AD_DAILY_LIMIT", "30"))


def _roll_ad_reward() -> tuple[float, int]:
    """Random reward identical to the partner-server postback payout."""
    stars = round(random.uniform(REWARD_STARS_MIN, REWARD_STARS_MAX), 4)
    coins = random.randint(REWARD_ADSTAR_MIN, REWARD_ADSTAR_MAX)
    return stars, coins


@app.post("/api/ad/start")
async def api_ad_start(request: Request) -> JSONResponse:
    """Decide which ad network to show next.

    Body: {"initData": "<telegram WebApp initData>"}
    Alternates AdsGram <-> Taddy and refuses past the per-network daily limit.
    """
    body = await request.json()
    init_data = body.get("initData", "")
    verified = verify_init_data(init_data)
    if not verified:
        raise HTTPException(status_code=403, detail="bad initData")
    tg_user = verified["user"]
    user_id = int(tg_user.get("id") or 0)
    if user_id <= 0:
        raise HTTPException(status_code=400, detail="bad user")

    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")

    counts = await get_ad_view_status(user_id, AD_DAILY_LIMIT)
    network = pick_next_ad_network(counts, AD_DAILY_LIMIT)
    if not network:
        return JSONResponse({
            "ok": False,
            "reason": "limit",
            "message": (
                f"Дневной лимит просмотров исчерпан "
                f"({AD_DAILY_LIMIT} в каждой сети). Возвращайтесь завтра."
            ),
            **counts,
        })

    return JSONResponse({"ok": True, "network": network, **counts})


@app.post("/api/ad/claim")
async def api_ad_claim(request: Request) -> JSONResponse:
    """Credit the reward after the client confirms an ad was watched.

    Body: {"initData": "...", "network": "adsgram"|"taddy"}
    Atomically increments the daily counter and pays out the reward.
    The view also counts as a completed task for the free spin.
    """
    body = await request.json()
    init_data = body.get("initData", "")
    network = str(body.get("network") or "").lower()
    verified = verify_init_data(init_data)
    if not verified:
        raise HTTPException(status_code=403, detail="bad initData")
    tg_user = verified["user"]
    user_id = int(tg_user.get("id") or 0)
    if user_id <= 0:
        raise HTTPException(status_code=400, detail="bad user")
    if network not in ("adsgram", "taddy", "richads"):
        raise HTTPException(status_code=400, detail="bad network")

    stars, coins = _roll_ad_reward()
    result = await book_ad_view(
        user_id, network, AD_DAILY_LIMIT, stars, coins,
    )
    if not result.get("ok"):
        err = result.get("error") or "error"
        if err == "limit":
            counts = await get_ad_view_status(user_id, AD_DAILY_LIMIT)
            return JSONResponse({
                "ok": False, "reason": "limit",
                "message": (
                    f"Дневной лимит просмотров для {network} исчерпан "
                    f"({AD_DAILY_LIMIT} в день)."
                ),
                **counts,
            })
        if err == "disabled":
            return JSONResponse({
                "ok": False, "reason": "disabled",
                "message": f"Провайдер {network} временно отключён.",
            })
        if err == "user_not_found":
            raise HTTPException(status_code=404, detail="user not found")
        raise HTTPException(status_code=400, detail=err)

    _net_labels = {"adsgram": "AdsGram", "taddy": "Taddy", "richads": "RichAds"}
    await log_transaction(
        user_id, f"ad_view_{network}",
        amount_stars=float(result["stars"]),
        amount_coins=int(result["adstar"]),
        meta=_net_labels.get(network, network),
    )

    logger.info(
        "ad view: user=%s network=%s stars=%s adstar=%s today=%s",
        user_id, network, result["stars"], result["adstar"],
        {n: result.get(f"{n}_today", 0) for n in ("adsgram", "taddy", "richads")},
    )

    resp: dict = {
        "ok": True,
        "network": network,
        "stars_awarded": float(result["stars"]),
        "adstar_awarded": int(result["adstar"]),
        "balance": float(result["balance"]),
        "coins": int(result["coins"]),
        "completed_tasks_total": int(result["completed_tasks_total"]),
        "daily_limit": AD_DAILY_LIMIT,
    }
    for n in ("adsgram", "taddy", "richads"):
        resp[f"{n}_today"] = int(result.get(f"{n}_today", 0))
    return JSONResponse(resp)


@app.get("/api/admin/ads/stats")
async def api_admin_ads_stats(request: Request) -> JSONResponse:
    """Admin: ad view statistics and provider enable flags."""
    await _require_admin(request)
    return JSONResponse(await get_ad_admin_stats())


@app.post("/api/admin/ads/provider/{network}/toggle")
async def api_admin_ads_provider_toggle(
    network: str, request: Request
) -> JSONResponse:
    """Admin: toggle a provider on or off.  Body: {"enabled": true|false}"""
    await _require_admin(request)
    body = await request.json()
    enabled = bool(body.get("enabled", True))
    ok = await set_ad_provider_enabled(network, enabled)
    if not ok:
        raise HTTPException(status_code=400, detail="unknown network")
    logger.info("admin: ad provider %s enabled=%s", network, enabled)
    return JSONResponse({"ok": True, "network": network, "enabled": enabled})


@app.post("/api/admin/ads/reset")
async def api_admin_ads_reset(request: Request) -> JSONResponse:
    """Admin: wipe all ad view history (provider settings kept)."""
    await _require_admin(request)
    result = await reset_ad_stats()
    logger.info("admin: ad stats reset, deleted %s rows", result.get("deleted"))
    return JSONResponse(result)


@app.get("/api/reward/{user_id}")
async def api_reward_callback(user_id: int, request: Request) -> JSONResponse:
    expected = os.environ.get("REWARD_CALLBACK_SECRET", "")
    if not expected:
        logger.error("REWARD_CALLBACK_SECRET is not configured")
        raise HTTPException(status_code=503, detail="reward callback disabled")

    token = request.query_params.get("token", "")
    if not token or not hmac.compare_digest(token, expected):
        logger.warning(
            "reward callback: bad token from %s for user %s",
            request.client.host if request.client else "?", user_id,
        )
        raise HTTPException(status_code=403, detail="forbidden")

    user = await get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")

    stars = round(random.uniform(REWARD_STARS_MIN, REWARD_STARS_MAX), 4)
    coins = random.randint(REWARD_ADSTAR_MIN, REWARD_ADSTAR_MAX)

    updated = await apply_callback_reward(user_id, stars, coins)
    if updated is None:
        raise HTTPException(status_code=404, detail="user not found")

    await log_transaction(
        user_id, "reward_callback",
        amount_stars=float(stars),
        amount_coins=int(coins),
        meta="external",
    )

    logger.info(
        "reward callback: user=%s stars=%s adstar=%s",
        user_id, stars, coins,
    )

    return JSONResponse({
        "ok": True,
        "user_id": user_id,
        "stars_awarded": stars,
        "adstar_awarded": coins,
        "balance": float(updated.get("balance") or 0),
        "coins": int(updated.get("coins") or 0),
    })


@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True}


# Static frontend last so /api routes win.
app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "telegram_app.main:app",
        host="0.0.0.0",
        port=PORT,
        log_level="info",
    )
