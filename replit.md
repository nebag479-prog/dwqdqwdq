# Telegram Bot — EARN ADSTARS (Plinko, Crash, Roulette, Tasks)

## Overview

Python Telegram WebApp bot (FastAPI + aiogram) serving a mini-app with games
(Plinko, Crash, Roulette, Spin), tasks, daily check-in, promo codes,
contests, referrals, withdrawals, and an admin panel.

The frontend (HTML/CSS/JS) is served by FastAPI from `telegram_app/static/`.
The bot runs polling in the same process and registers a WebApp menu button
pointing at the public Replit domain.

## Stack

- **Language**: Python 3.12
- **Web framework**: FastAPI + Uvicorn
- **Bot framework**: aiogram 3
- **Database**: SQLite (aiosqlite) — `telegram_app/app.db`
- **Frontend**: Static HTML/CSS/JS in `telegram_app/static/`

## Running

The bot runs as the workflow `artifacts/api-server: Telegram Bot`.

Command:

```
python -m uvicorn telegram_app.main:app --host 0.0.0.0 --port 8080
```

The service is exposed at `/` on the public Replit domain (port 8080 → 80).

## Environment

- `TELEGRAM_BOT_TOKEN` — required, stored as a Replit secret.
- `ADMIN_USERNAMES` — comma-separated Telegram usernames (no `@`) granted
  admin access. Defaults to `zanami812,xanami812`.
- `PORT` — bound to `8080` so the existing port mapping (`8080 → 80`) reaches
  the public domain.

## Telegram setup

The bot is `@earnadstars_bot`. On startup it sets the chat menu button to
the public Replit URL, so opening the chat shows a "Open" button that
launches the WebApp.

## Files

- `telegram_app/main.py` — FastAPI app, aiogram dispatcher, all REST routes,
  startup hooks (DB init, polling).
- `telegram_app/auth.py` — Telegram WebApp `initData` HMAC verification and
  admin checks.
- `telegram_app/db.py` — aiosqlite schema, migrations, queries, game logic
  (Plinko, Crash, Roulette, Spin, tasks, promos, contests, withdrawals).
- `telegram_app/static/` — Mini-app frontend (HTML, CSS, JS).
- `telegram_app/app.db` — SQLite database file (auto-created/migrated).

## Notes

- The public URL is taken from `REPLIT_DOMAINS` / `REPLIT_DEV_DOMAIN`.
- The two pre-existing TypeScript artifacts (`api-server` shell, `mockup-sandbox`)
  are unused; the api-server artifact's service was repointed to run the
  Python bot.
