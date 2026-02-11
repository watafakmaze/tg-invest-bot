from __future__ import annotations
import asyncio
import hashlib
import json
from json.tool import main
import os
from typing import List, Dict

import feedparser
import requests
from bs4 import BeautifulSoup
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, ContextTypes

# НЕ храним токен в коде
TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not TOKEN:
    raise SystemExit("Нет BOT_TOKEN. Задай переменную окружения BOT_TOKEN и запусти снова.")

SUBSCRIBERS_FILE = "subscribers.json"
SENT_FILE = "sent.json"
CHECK_EVERY_SECONDS = 15 * 60  # 15 минут

HEADERS = {"User-Agent": "Mozilla/5.0 tg-news-bot/1.0"}


# --- Хранилище ---
def load_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, data) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# --- Команды ---
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = str(update.effective_chat.id)
    subs = load_json(SUBSCRIBERS_FILE, [])
    if chat_id not in subs:
        subs.append(chat_id)
        save_json(SUBSCRIBERS_FILE, subs)

    await update.message.reply_text(
        "✅ Подписка включена. Буду присылать инвестиционные новости.\n"
        "Команды: /stop — отписаться"
    )


async def cmd_stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = str(update.effective_chat.id)
    subs = load_json(SUBSCRIBERS_FILE, [])
    subs = [x for x in subs if x != chat_id]
    save_json(SUBSCRIBERS_FILE, subs)
    await update.message.reply_text("🛑 Ок, отписал. Чтобы подписаться снова — /start")


# --- Источники ---
SOURCES = [
    # Ведомости (официальные RSS)
    {
        "name": "Ведомости: Финансы / Рынки",
        "type": "rss",
        "url": "https://www.vedomosti.ru/rss/rubric/finance/markets",
    },
    # Investing.com (официальный RSS “All News”)
    {
        "name": "Investing.com: Latest News",
        "type": "rss",
        "url": "https://www.investing.com/rss/news.rss",
    },
    # Вести — парсинг страницы "Инвестиции"
    {
        "name": "Вести: Инвестиции",
        "type": "html",
        "url": "https://www.vesti.ru/ekonomika/finansy/investitsii",
        "selector": 'a[href^="/article/"]',
        "base": "https://www.vesti.ru",
    },
    # (по желанию) Коммерсант — инвестиции (если хочешь оставить)
    # {
    #     "name": "Коммерсантъ: Инвестиции",
    #     "type": "html",
    #     "url": "https://www.kommersant.ru/publishing/321",
    #     "selector": 'a[href^="/doc/"]',
    #     "base": "https://www.kommersant.ru",
    # },
]


def make_id(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def fetch_rss(url: str) -> List[Dict[str, str]]:
    feed = feedparser.parse(url)
    items = []
    for e in feed.entries[:40]:
        title = (e.get("title") or "").strip()
        link = (e.get("link") or "").strip()
        if not title or not link:
            continue
        items.append({
            "id": make_id(link),
            "title": title,
            "link": link,
        })
    return items


def fetch_html(url: str, selector: str, base: str) -> List[Dict[str, str]]:
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "lxml")

    items = []
    seen = set()

    for a in soup.select(selector):
        title = (a.get_text(" ", strip=True) or "").strip()
        href = (a.get("href") or "").strip()
        if not href or len(title) < 8:
            continue

        link = href if href.startswith("http") else (base + href)
        if link in seen:
            continue
        seen.add(link)

        items.append({
            "id": make_id(link),
            "title": title,
            "link": link,
        })

    return items


def fetch_all_sources() -> List[Dict[str, str]]:
    all_items = []
    for s in SOURCES:
        try:
            if s["type"] == "rss":
                all_items.extend(fetch_rss(s["url"]))
            else:
                all_items.extend(fetch_html(s["url"], s["selector"], s["base"]))
        except Exception as e:
            print(f"[{s['name']}] ошибка: {e}")

    # уникализация по id, сохраняя порядок
    uniq = {}
    for it in all_items:
        uniq.setdefault(it["id"], it)
    return list(uniq.values())


def format_message(item: Dict[str, str]) -> str:
    # HTML проще, чем MarkdownV2
    return f"📰 <b>{item['title']}</b>\n{item['link']}"


async def news_loop(app: Application):
    sent = load_json(SENT_FILE, {})  # id -> true

    while True:
        subs = load_json(SUBSCRIBERS_FILE, [])
        if subs:
            items = fetch_all_sources()
            print("Найдено новостей:", len(items))   
        
            new_items = [x for x in items if x["id"] not in sent][:10]  # лимит за цикл

            for item in new_items:
                text = format_message(item)

                for chat_id in subs:
                    try:
                        await app.bot.send_message(
                            chat_id=int(chat_id),
                            text=text,
                            parse_mode=ParseMode.HTML,
                            disable_web_page_preview=False,
                        )
                    except Exception:
                        pass

                sent[item["id"]] = True

            save_json(SENT_FILE, sent)

        await asyncio.sleep(CHECK_EVERY_SECONDS)


async def on_startup(app):
    asyncio.create_task(news_loop(app))

def main():
    app = Application.builder().token(TOKEN).post_init(on_startup).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("stop", cmd_stop))

    print("Bot started.")
    app.run_polling()


if __name__ == "__main__":
    main()
