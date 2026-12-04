import asyncio
from datetime import datetime
import json
import os
import re
import time
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher
from aiogram.filters import Command, CommandObject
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

TZ = ZoneInfo("Asia/Tashkent")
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


def remove_chat(chat_id: int):
    chats = set(_load(CHATS_FILE, []))
    chats.discard(chat_id)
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
    _save(SNAPSHOT_FILE, {"ts": now, "floors": floors})


def load_snapshot():
    data = _load(SNAPSHOT_FILE, {})
    if isinstance(data, dict) and "floors" in data and isinstance(data["floors"], dict):
        return data.get("ts"), data["floors"]
    if isinstance(data, dict):
        return None, data
    return None, {}


def get_baseline(seconds_ago: int):
    history = _load(HISTORY_FILE, [])
    if not history:
        return None, {}
    target = int(time.time()) - seconds_ago
    best = min(history, key=lambda h: abs(h["ts"] - target))
    return best.get("ts"), best.get("floors", {})


def parse_period(arg: str | None) -> tuple[int, str]:
    if not arg:
        return 3600, "1 ч."
    raw = arg.strip().lower()
    m = re.fullmatch(r"(\d+)\s*(h|ч|d|д)", raw)
    if not m:
        return 3600, "1 ч."
    val = int(m.group(1))
    unit = m.group(2)
    if unit in ("h", "ч"):
        val = max(1, min(val, 24 * KEEP_DAYS))
        return val * 3600, f"{val} ч."
    val = max(1, min(val, KEEP_DAYS))
    label = "1 день" if val == 1 else f"{val} дн."
    return val * 86400, label


# ------------- форматирование -------------
def _fmt_ts(ts: int | None) -> str:
    if not ts:
        return "недавно"
    return datetime.fromtimestamp(ts, TZ).strftime("%d.%m %H:%M")


def format_report(old_ts: int | None, old_floors: dict, new_floors: dict, period_label: str, total_count: int):
    fell = []
    rose = []

    for name, new_p in new_floors.items():
        old_p = old_floors.get(name)
        if not old_p or old_p <= 0:
            continue
        pct = ((new_p - old_p) / old_p) * 100
        if abs(pct) < MIN_CHANGE:
            continue
        item = (abs(pct), pct, name, old_p, new_p)
        if pct < 0:
            fell.append(item)
        else:
            rose.append(item)

    fell.sort(reverse=True)
    rose.sort(reverse=True)

    header = f"📊 Floor-цены (за {period_label}) с {_fmt_ts(old_ts)} (коллекций в трекинге: {total_count})"

    if not fell and not rose:
        return f"{header}\n\n📉 Упали (топ {TOP_N}):\n— нет\n\n📈 Выросли (топ {TOP_N}):\n— нет"

    lines = [header]

    lines.append(f"\n📉 Упали (топ {TOP_N}):")
    if fell:
        for _, pct, name, old_p, new_p in fell[:TOP_N]:
            lines.append(f"🔴 {name}: {old_p:.2f} → {new_p:.2f} TON ({pct:+.1f}%)")
    else:
        lines.append("— нет")

    lines.append(f"\n📈 Выросли (топ {TOP_N}):")
    if rose:
        for _, pct, name, old_p, new_p in rose[:TOP_N]:
            lines.append(f"🟢 {name}: {old_p:.2f} → {new_p:.2f} TON ({pct:+.1f}%)")
    else:
        lines.append("— нет")

    return "\n".join(lines)


# ------------- команды -------------
@dp.message(Command("start"))
async def cmd_start(message: Message):
    add_chat(message.chat.id)
    await message.answer(
        "Подписал на ежечасный отчёт: топ-10 упавших и выросших коллекций.\n\n"
        "/1h (или /1ч) — изменения за 1 час\n"
        "/6h (или /6ч) — изменения за 6 часов\n"
        "/12h (или /12ч) — изменения за 12 часов\n"
        "/1d (или /1д) — изменения за 1 день\n"
        "/7d (или /7д) — изменения за 7 дней\n"
        "/top [период] — отчёт за час или произвольный период (например, /top 8h)\n"
        "/collections — какие коллекции отслеживаются\n"
        "/stop — отписаться"
    )


@dp.message(Command("stop"))
async def cmd_stop(message: Message):
    remove_chat(message.chat.id)
    await message.answer("Отписал от ежечасных отчётов. Чтобы вернуть — отправь /start.")


@dp.message(Command("collections"))
async def cmd_collections(message: Message):
    cols = load_collections()
    if not cols:
        await message.answer("Список коллекций в collections.txt пуст.")
        return
    body = "\n".join(f"{i}. {c}" for i, c in enumerate(cols, 1))
    await message.answer(f"Отслеживаемые коллекции ({len(cols)}):\n\n{body}")


async def _send_period_report(message: Message, seconds_ago: int, period_label: str):
    add_chat(message.chat.id)
    collections = load_collections()
    _, current = load_snapshot()

    if not current:
        msg = await message.answer("⏳ Собираю первый снимок цен с маркета...")
        fresh = await mrkt.get_floors(collections)
        if fresh:
            record_snapshot(fresh)
            current = fresh
        await msg.delete()

    old_ts, old_floors = get_baseline(seconds_ago)
    if not old_floors:
        old_ts, old_floors = None, current

    text = format_report(old_ts, old_floors, current, period_label, len(collections))
    await message.answer(text)


@dp.message(Command("top"))
async def cmd_top(message: Message, command: CommandObject):
    sec, label = parse_period(command.args)
    await _send_period_report(message, sec, label)


@dp.message(Command("1h", "1ч"))
async def cmd_1h(message: Message):
    await _send_period_report(message, 3600, "1 ч.")


@dp.message(Command("6h", "6ч"))
async def cmd_6h(message: Message):
    await _send_period_report(message, 6 * 3600, "6 ч.")


@dp.message(Command("12h", "12ч"))
async def cmd_12h(message: Message):
    await _send_period_report(message, 12 * 3600, "12 ч.")


@dp.message(Command("1d", "1д"))
async def cmd_1d(message: Message):
    await _send_period_report(message, 86400, "1 день")


@dp.message(Command("7d", "7д"))
async def cmd_7d(message: Message):
    await _send_period_report(message, 7 * 86400, "7 дней")


# ------------- фоновый цикл и веб-заглушка -------------
async def hourly_loop():
    while True:
        try:
            collections = load_collections()
            if collections:
                old_ts, old_floors = load_snapshot()
                new_floors = await mrkt.get_floors(collections)
                if new_floors:
                    record_snapshot(new_floors)
                    if old_floors:
                        text = format_report(old_ts, old_floors, new_floors, "1 ч.", len(collections))
                        for chat_id in get_chats():
                            try:
                                await bot.send_message(chat_id, text)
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