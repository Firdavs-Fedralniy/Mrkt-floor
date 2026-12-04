import asyncio
import base64
import os
from urllib.parse import unquote

from curl_cffi import AsyncSession
from dotenv import load_dotenv

try:
    asyncio.get_event_loop()
except RuntimeError:
    asyncio.set_event_loop(asyncio.new_event_loop())

from pyrogram import Client
from pyrogram.raw.functions.messages import RequestAppWebView
from pyrogram.raw.types import InputBotAppShortName
load_dotenv()

BASE = "https://api.tgmrkt.io"
HERE = os.path.dirname(os.path.abspath(__file__))

# Если файла main.session нет (например, при деплое на сервер),
# восстанавливаем его из переменной окружения SESSION_B64
SESSION_FILE = os.path.join(HERE, "main.session")
if not os.path.exists(SESSION_FILE) and os.environ.get("SESSION_B64"):
    with open(SESSION_FILE, "wb") as f:
        f.write(base64.b64decode(os.environ["SESSION_B64"]))

_token = None
_session = None
_token_lock = asyncio.Lock()


def _session_obj():
    global _session
    if _session is None:
        _session = AsyncSession(impersonate="chrome120")
    return _session


async def _auth_via_pyrogram():
    """Заходит в мини-апп маркета через аккаунт и меняет init_data на токен."""
    client = Client(
        "main",
        api_id=int(os.environ["API_ID"]),
        api_hash=os.environ["API_HASH"],
        workdir=HERE,
    )
    await client.start()
    try:
        peer = await client.resolve_peer("mrkt")
        bot_entity = await client.get_users("mrkt")
        web_view = await client.invoke(
            RequestAppWebView(
                peer=peer,
                app=InputBotAppShortName(
                    bot_id=await client.resolve_peer(bot_entity.id),
                    short_name="app",
                ),
                platform="android",
            )
        )
    finally:
        try:
            await client.stop()
        except Exception:
            pass

    init_data = unquote(
        web_view.url.split("tgWebAppData=", 1)[1].split("&tgWebAppVersion", 1)[0]
    )
    r = await _session_obj().post(f"{BASE}/api/v1/auth", json={"data": init_data})
    r.raise_for_status()
    return r.json().get("token")


async def get_token(force=False):
    global _token
    async with _token_lock:
        if _token is None or force:
            _token = await _auth_via_pyrogram()
        return _token


def _headers(token):
    return {
        "Accept": "application/json, text/plain, */*",
        "Authorization": token,
        "Content-Type": "application/json",
        "Origin": "https://cdn.tgmrkt.io",
        "Referer": "https://cdn.tgmrkt.io/",
        "Cookie": f"access_token={token}",
    }


async def fetch_gifts(collection=None, model=None, count=20, ordering="Price"):
    """Возвращает список подарков (сырые dict от API). Сам обновляет токен при 401."""
    payload = {
        "collectionNames": [collection] if collection else [],
        "modelNames": [model] if model else [],
        "backdropNames": [],
        "symbolNames": [],
        "ordering": ordering,
        "lowToHigh": True,
        "maxPrice": None,
        "minPrice": None,
        "mintable": None,
        "number": None,
        "count": count,
        "cursor": "",
        "query": None,
        "promotedFirst": False,
    }
    for attempt in range(3):
        token = await get_token(force=(attempt == 1))
        r = await _session_obj().post(
            f"{BASE}/api/v1/gifts/saling", headers=_headers(token), json=payload
        )
        if r.status_code == 401:
            continue
        if r.status_code == 429:
            await asyncio.sleep(5)
            continue
        r.raise_for_status()
        return r.json().get("gifts", [])
    return []


async def get_floor(collection):
    """Floor коллекции в TON (самый дешёвый листинг) или None."""
    gifts = await fetch_gifts(collection=collection, count=1)
    if not gifts:
        return None
    return int(gifts[0].get("salePrice", 0)) / 1e9


async def get_floors(collections, concurrency=3):
    """{название коллекции: floor в TON}. Коллекции без листингов пропускаются."""
    sem = asyncio.Semaphore(concurrency)
    result = {}

    async def one(name):
        async with sem:
            try:
                price = await get_floor(name)
            except Exception as e:
                print(f"[mrkt] {name}: {e}")
                return
            await asyncio.sleep(0.3)
        if price:
            result[name] = price

    await asyncio.gather(*(one(c) for c in collections))
    return result