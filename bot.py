import asyncio
import json
import logging
import os
from pathlib import Path

import requests
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

BOT_TOKEN = os.environ["BOT_TOKEN"]
JAR_SHORT_ID = os.environ.get("JAR_SHORT_ID", "7DsqJZ9vss")
POLL_SECONDS = max(30, int(os.environ.get("POLL_SECONDS", "60")))
DATA_FILE = Path(os.environ.get("DATA_FILE", "subscribers.json"))

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("mono-jar-monitor")

long_jar_id = None
last_amount = None
subscribers = set()


def load_subscribers():
    global subscribers
    try:
        subscribers = {int(x) for x in json.loads(DATA_FILE.read_text("utf-8"))}
    except FileNotFoundError:
        subscribers = set()
    except Exception:
        log.exception("Could not read subscribers file; starting with an empty list")
        subscribers = set()


def save_subscribers():
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    DATA_FILE.write_text(json.dumps(sorted(subscribers)), encoding="utf-8")


def resolve_short_id():
    response = requests.post(
        "https://send.monobank.ua/api/handler",
        json={"c": "hello", "clientId": JAR_SHORT_ID, "Pc": "random"},
        headers={"Accept": "application/json"},
        timeout=20,
    )
    response.raise_for_status()
    data = response.json()
    resolved = data.get("longJarId") or data.get("extJarId")
    if not resolved:
        raise RuntimeError(f"Monobank did not return longJarId/extJarId: {data}")
    return resolved


def fetch_jar():
    response = requests.get(
        f"https://api.monobank.ua/bank/jar/{long_jar_id}",
        headers={"Accept": "application/json"},
        timeout=20,
    )
    response.raise_for_status()
    data = response.json()
    if "amount" not in data:
        raise RuntimeError(f"Monobank response has no amount field: {data}")
    return data


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    subscribers.add(chat_id)
    save_subscribers()
    try:
        info = await asyncio.to_thread(fetch_jar)
        amount = info["amount"] / 100
        goal = info.get("goal", 0) / 100
        title = info.get("title") or "Monobank Банка"
        await update.message.reply_text(
            f"Моніторинг увімкнено для «{title}».\n"
            f"Поточна сума: {amount:,.2f} грн\n"
            f"Ціль: {goal:,.2f} грн\n\n"
            f"Перевірка приблизно кожні {POLL_SECONDS} секунд.\n"
            f"Команди: /balance, /stop, /help"
        )
    except Exception as exc:
        log.exception("Could not fetch jar on /start")
        await update.message.reply_text(
            "Підписку збережено, але зараз не вдалося отримати баланс. "
            "Спробуй /balance трохи пізніше."
        )


async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        info = await asyncio.to_thread(fetch_jar)
        amount = info["amount"] / 100
        goal = info.get("goal", 0) / 100
        title = info.get("title") or "Monobank Банка"
        await update.message.reply_text(
            f"«{title}»\nПоточна сума: {amount:,.2f} грн\n"
            f"Ціль: {goal:,.2f} грн"
        )
    except Exception:
        log.exception("Could not fetch jar for /balance")
        await update.message.reply_text("Не вдалося отримати баланс. Спробуй пізніше.")


async def stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    subscribers.discard(chat_id)
    save_subscribers()
    await update.message.reply_text("Сповіщення вимкнено. Щоб увімкнути знову, напиши /start.")


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Я відстежую зміну загальної суми публічної Monobank Банки.\n\n"
        "/start — увімкнути сповіщення\n"
        "/balance — перевірити суму зараз\n"
        "/stop — вимкнути сповіщення\n"
        "/help — ця довідка"
    )


async def monitor_loop(app: Application):
    global last_amount
    while True:
        try:
            info = await asyncio.to_thread(fetch_jar)
            current = int(info["amount"])
            if last_amount is None:
                last_amount = current
            elif current != last_amount:
                difference = current - last_amount
                title = info.get("title") or "Monobank Банка"
                sign = "+" if difference > 0 else ""
                direction = "Сума збільшилася" if difference > 0 else "Сума зменшилася"
                message = (
                    f"🔔 {direction}\n"
                    f"Банка: {title}\n"
                    f"Зміна: {sign}{difference / 100:,.2f} грн\n"
                    f"Було: {last_amount / 100:,.2f} грн\n"
                    f"Стало: {current / 100:,.2f} грн"
                )
                for chat_id in list(subscribers):
                    try:
                        await app.bot.send_message(chat_id=chat_id, text=message)
                    except Exception:
                        log.exception("Could not send notification to chat %s", chat_id)
                last_amount = current
        except Exception:
            log.exception("Balance check failed; will retry")
        await asyncio.sleep(POLL_SECONDS)


async def post_init(app: Application):
    global long_jar_id, last_amount
    load_subscribers()
    log.info("Resolving public jar short ID...")
    long_jar_id = await asyncio.to_thread(resolve_short_id)
    initial = await asyncio.to_thread(fetch_jar)
    last_amount = int(initial["amount"])
    log.info("Monitoring jar %s; starting balance is %.2f UAH",
             initial.get("title", JAR_SHORT_ID), last_amount / 100)
    app.create_task(monitor_loop(app), name="jar-monitor")


def main():
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("balance", balance))
    app.add_handler(CommandHandler("stop", stop))
    app.add_handler(CommandHandler("help", help_command))
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
