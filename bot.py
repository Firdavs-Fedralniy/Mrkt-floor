import asyncio
import json
import os
import time
from aiogram import Bot, Dispatcher
from aiogram.filters import Command
from aiogram.types import Message
from aiohttp import web
from dotenv import load_dotenv

import mrkt

load_dotenv()

HERE = os.path.dirname(os.path.abspath(__file__))
COLLECTIONS_FILE = os.path.join(HERE, "collections.txt")
CHATS_FILE = os.path.join(HERE, "chats.json")
HISTORY_FILE = os.path.join(HERE, "history.json")
SNAPSHOT_FILE = os.path.join(HERE, "snapshot.json")

TOP_N = 10
INTERVAL = 3600       # секунд между снимками (1 час)
MIN_CHANGE = 0.3      # игнорировать изменения меньше 0.3%
KEEP_DAYS = 7         # хранить историю снимков 7 дней

dp = Dispatcher()
bot = Bot(os.environ["BOT_TOKEN"])


# ------------- хранилище -------------
def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _save(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def load_collections():
    try:
        with open(COLLECTIONS_FILE, encoding="utf-8") as f:
            return [line.strip() for line in f if line.strip() and not line.startswith("#")]
    except FileNotFoundError:
        return []


def add_chat(chat_id: int):
    chats = set(_load(CHATS_FILE, []))
    chats.add(chat_id)
    _save(CHATS_FILE, sorted(chats))


def get_chats():
    return _load(CHATS_FILE, [])


def record_snapshot(floors: dict):
    now = int(time.time())
    history = _load(HISTORY_FILE, [])
    history.append({"ts": now, "floors": floors})
    cutoff = now - KEEP_DAYS * 86400
    history = [h for h in history if h["ts"] >= cutoff]
    _save(HISTORY_FILE, history)
    _save(SNAPSHOT_FILE, floors)


def get_baseline(seconds_ago: int):
    history = _load(HISTORY_FILE, [])
    if not history:
        return {}
    target = int(time.time()) - seconds_ago
    best = min(history, key=lambda h: abs(h["ts"] - target))
    return best.get("floors", {})


# ------------- форматирование -------------
def format_top(floors: dict, title: str = "📊 Текущий floor (топ-10)"):
    if not floors:
        return "Данных пока нет."
    items = sorted(floors.items(), key=lambda x: x[1], reverse=True)[:TOP_N]
    lines = [f"<b>{title}</b>\n"]
    for i, (name, price) in enumerate(items, 1):
        lines.append(f"{i}. <b>{name}</b> — <code>{price:.2f} TON</code>")
    return "\n".join(lines)


def format_diff(old_floors: dict, new_floors: dict, title: str):
    diffs = []
    for name, new_p in new_floors.items():
        old_p = old_floors.get(name)
        if not old_p or old_p <= 0:
            continue
        pct = ((new_p - old_p) / old_p) * 100
        if abs(pct) >= MIN_CHANGE:
            diffs.append((abs(pct), pct, name, old_p, new_p))

    if not diffs:
        return None

    diffs.sort(reverse=True)
    lines = [f"<b>{title}</b>\n"]
    for _, pct, name, old_p, new_p in diffs[:TOP_N]:
        arrow = "🟢 ▲" if pct > 0 else "🔴 ▼"
        lines.append(
            f"{arrow} <b>{name}</b>: <code>{old_p:.2f}</code> → <code>{new_p:.2f} TON</code> ({pct:+.1f}%)"
        )
    return "\n".join(lines)


# ------------- команды -------------
@dp.message(Command("start"))
async def cmd_start(message: Message):
    add_chat(message.chat.id)
    await message.answer(
        "✅ Подписка на мониторинг floor включена!\n\n"
        "Команды:\n"
        "/top — текущий топ-10 самых дорогих коллекций\n"
        "/1d — изменения за 24 часа\n"
        "/7d — изменения за 7 дней"
    )


@dp.message(Command("top"))
async def cmd_top(message: Message):
    add_chat(message.chat.id)
    floors = _load(SNAPSHOT_FILE, {})
    if not floors:
        msg = await message.answer("⏳ Собираю свежие данные с маркета...")
        floors = await mrkt.get_floors(load_collections())
        if floors:
            record_snapshot(floors)
        await msg.delete()
    await message.answer(format_top(floors), parse_mode="HTML")


@dp.message(Command("1d"))
async def cmd_1d(message: Message):
    current = _load(SNAPSHOT_FILE, {})
    old = get_baseline(86400)
    text = format_diff(old, current, "📈 Изменения за 24 часа")
    await message.answer(text or "За 24 часа заметных изменений нет (или ещё не накопилась история).", parse_mode="HTML")


@dp.message(Command("7d"))
async def cmd_7d(message: Message):
    current = _load(SNAPSHOT_FILE, {})
    old = get_baseline(7 * 86400)
    text = format_diff(old, current, "📈 Изменения за 7 дней")
    await message.answer(text or "За 7 дней заметных изменений нет (или ещё не накопилась история).", parse_mode="HTML")


# ------------- фоновый цикл и веб-заглушка -------------
async def hourly_loop():
    while True:
        try:
            collections = load_collections()
            if collections:
                old_floors = _load(SNAPSHOT_FILE, {})
                new_floors = await mrkt.get_floors(collections)
                if new_floors:
                    record_snapshot(new_floors)
                    text = format_diff(old_floors, new_floors, "🔔 Изменения floor за час")
                    if text:
                        for chat_id in get_chats():
                            try:
                                await bot.send_message(chat_id, text, parse_mode="HTML")
                            except Exception as e:
                                print(f"[send {chat_id}] {e}")
        except Exception as e:
            print(f"[hourly_loop] {e}")
        await asyncio.sleep(INTERVAL)


async def _health(request):
    return web.Response(text="OK")


async def _start_web():
    app = web.Application()
    app.router.add_get("/", _health)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 10000))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    print(f"Web healthcheck listening on port {port}")


async def main():
    await _start_web()
    asyncio.create_task(hourly_loop())
    print("Бот запущен")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())