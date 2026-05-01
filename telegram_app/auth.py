import hashlib
import hmac
import json
import os
from urllib.parse import parse_qsl

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")

# Telegram username(s) (without "@") that have access to the admin panel.
# You can override this at runtime via the ADMIN_USERNAMES env var
# (comma-separated list, e.g. "zanami812,xanami812").
ADMIN_USERNAMES: set[str] = {
    u.strip().lstrip("@").lower()
    for u in (
        os.environ.get("ADMIN_USERNAMES")
        or "zanami812,xanami812"
    ).split(",")
    if u.strip()
}

# Backwards-compat single value used in a few places (UI hints, etc.)
ADMIN_USERNAME = next(iter(ADMIN_USERNAMES)) if ADMIN_USERNAMES else ""


def is_admin_user(tg_user: dict | None) -> bool:
    """Return True if the given Telegram user object is the admin."""
    if not tg_user:
        return False
    uname = (tg_user.get("username") or "").lstrip("@").lower()
    return uname in ADMIN_USERNAMES


def verify_init_data(init_data: str) -> dict | None:
    """
    Verify Telegram WebApp initData per:
    https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
    Returns a dict like {"user": {...}, "start_param": Optional[str]} on
    success, None on failure.
    """
    if not init_data or not BOT_TOKEN:
        return None
    try:
        parsed = dict(parse_qsl(init_data, keep_blank_values=True))
    except Exception:
        return None

    received_hash = parsed.pop("hash", None)
    if not received_hash:
        return None

    data_check_string = "\n".join(
        f"{k}={parsed[k]}" for k in sorted(parsed.keys())
    )
    secret_key = hmac.new(
        b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256
    ).digest()
    calc_hash = hmac.new(
        secret_key, data_check_string.encode(), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(calc_hash, received_hash):
        return None

    user_raw = parsed.get("user")
    if not user_raw:
        return None
    try:
        user = json.loads(user_raw)
    except Exception:
        return None

    return {
        "user": user,
        "start_param": parsed.get("start_param"),
    }


def parse_referrer(start_param: str | None) -> int | None:
    """Decode 'ref<id>' / 'r<id>' / plain digits into a referrer user id."""
    if not start_param:
        return None
    s = start_param.strip().lower()
    for prefix in ("ref", "r_", "r"):
        if s.startswith(prefix):
            s = s[len(prefix):]
            break
    if s.isdigit():
        try:
            return int(s)
        except ValueError:
            return None
    return None


def verify_admin_init_data(init_data: str) -> dict | None:
    """Verify init data AND require the admin username. Returns the verified
    payload on success, None otherwise."""
    verified = verify_init_data(init_data)
    if not verified:
        return None
    if not is_admin_user(verified.get("user")):
        return None
    return verified
