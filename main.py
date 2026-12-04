import asyncio
import warnings
from pyrogram import Client
from pyrogram.raw.functions.messages import RequestAppWebView
from pyrogram.raw.types import InputBotAppShortName
from urllib.parse import unquote
from curl_cffi import AsyncSession
import os

warnings.filterwarnings("ignore", category=RuntimeWarning)

# Обратите внимание: базовый URL для запросов к маркету должен быть без /api/v1,
# так как в самом эндпоинте мы прописываем /api/v1/gifts/saling
API_BASE_URL = 'https://api.tgmrkt.io'
api_id = 29954061
api_hash = 'c7b9e277082ab22a63a62b55b90df1f2'
client = Client('main', api_id, api_hash)


async def get_auth_token():
    await client.start()
    token = None
    try:
        peer = await client.resolve_peer('mrkt')
        bot_entity = await client.get_users('mrkt')

        web_view = await client.invoke(
            RequestAppWebView(
                peer=peer,
                app=InputBotAppShortName(
                    bot_id=await client.resolve_peer(bot_entity.id),
                    short_name='app'
                ),
                platform="android",
            )
        )

        init_data = unquote(web_view.url.split('tgWebAppData=', 1)[1].split('&tgWebAppVersion', 1)[0])
        auth_data = {"data": init_data}

        async with AsyncSession() as s:
            r = await s.post(url=f"{API_BASE_URL}/api/v1/auth", json=auth_data)
            print(f"Статус авторизации: {r.status_code}")
            if r.status_code == 200:
                rj = r.json()
                token = rj.get('token', None)
    except Exception as e:
        print("Ошибка при получении токена:", e)
    finally:
        try:
            await client.stop()
        except Exception:
            pass

    return token


async def main():
    token = await get_auth_token()
    if not token:
        print("Не удалось получить токен авторизации!")
        return

    print(f"Используемый токен: {token}")

    headers = {
        'Accept': 'application/json, text/plain, */*',
        'Accept-Language': 'ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7',
        'Authorization': token,
        'Content-Type': 'application/json',
        'Origin': 'https://cdn.tgmrkt.io',
        'Referer': 'https://cdn.tgmrkt.io/',
        'Sec-Fetch-Dest': 'empty',
        'Sec-Fetch-Mode': 'cors',
        'Sec-Fetch-Site': 'same-site',
        'User-Agent': 'Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:120.0) Gecko/20100101 Firefox/120.0',
        'Cookie': f'access_token={token}'
    }

    json_data = {
        "collectionNames": ["Lunar Snake"],
        "modelNames": ["Albino"],
        "backdropNames": [],
        "symbolNames": [],
        "ordering": "Price",
        "lowToHigh": True,
        "maxPrice": None,
        "minPrice": None,
        "mintable": None,
        "number": None,
        "count": 20,
        "cursor": "",
        "query": None,
        "promotedFirst": False
    }

    async with AsyncSession(impersonate="chrome120") as s:
        url = f"{API_BASE_URL}/api/v1/gifts/saling"
        print(f"Отправка POST запроса на: {url}")

        try:
            r = await s.post(url, headers=headers, json=json_data)
            print(f"Статус ответа: {r.status_code}\n")

            if r.status_code == 200:
                rj = r.json()
                gifts = rj.get('gifts', [])
                print(f"УСПЕХ! Получено подарков: {len(gifts)}\n")
                print("-" * 60)

                # Красивый вывод каждого подарка в столбик
                for i, gift in enumerate(gifts, 1):
                    title = gift.get('title')
                    model = gift.get('modelTitle')
                    number = gift.get('number')
                    backdrop = gift.get('backdropName')
                    # Перевод из нанотоннов в TON
                    price_ton = int(gift.get('salePrice', 0)) / 10 ** 9

                    print(f"{i}. {title} ({model})")
                    print(f"   ├─ Номер лота: #{number}")
                    print(f"   ├─ Фон: {backdrop}")
                    print(f"   └─ Цена: {price_ton:.2f} TON")
                    print("-" * 60)
            else:
                print(f"Ответ сервера: {r.text[:400]}")
        except Exception as e:
            print("Ошибка при запросе к маркету:", e)

    # Чистый выход без мусора в консоли
    os._exit(0)


if __name__ == '__main__':
    asyncio.run(main())