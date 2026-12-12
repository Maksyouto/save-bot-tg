import asyncio
import time
import logging

from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart
from aiogram.types import BusinessMessagesDeleted, BusinessConnection

# ==================== НАСТРОЙКИ ====================
BOT_TOKEN = "9065005103:AAFhOdEYxrEM1Eulo3Ve9lrPpTLToXFM2hY"
CACHE_TTL = 60 * 60 * 24  # сколько секунд хранить сообщение в памяти (24 часа)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
log = logging.getLogger("business-bot")

# ==================== ГЛОБАЛЬНОЕ СОСТОЯНИЕ ====================
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

message_cache: dict[int, dict] = {}
owner_id: int | None = None


# ==================== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ====================

async def resolve_owner(connection_id: str) -> int | None:
    global owner_id
    if owner_id:
        return owner_id
    try:
        conn = await bot.get_business_connection(connection_id)
        owner_id = conn.user.id
        log.info(f"Владелец определён: {conn.user.full_name} (ID: {owner_id})")
    except Exception as e:
        log.error(f"Не удалось получить владельца: {e}")
    return owner_id


def get_sender_label(user: types.User) -> str:
    """Возвращает @username, если есть, иначе полное имя с ID."""
    if user.username:
        return f"@{user.username} ({user.full_name})"
    return f"{user.full_name} (id: {user.id})"


def get_content(msg: types.Message) -> str:
    if msg.text:
        return msg.text
    if msg.caption:
        return msg.caption
    for attr, label in [
        ("photo", "[Фото]"),
        ("video", "[Видео]"),
        ("document", "[Документ]"),
        ("voice", "[Голосовое]"),
        ("sticker", "[Стикер]"),
        ("audio", "[Аудио]"),
        ("animation", "[GIF]"),
        ("video_note", "[Видеосообщение]"),
    ]:
        if getattr(msg, attr, None):
            return label
    return "[Медиа]"


def get_media(msg: types.Message):
    if msg.photo:
        return "photo", msg.photo[-1].file_id
    for attr in ("video", "document", "voice", "audio", "animation", "video_note"):
        obj = getattr(msg, attr, None)
        if obj:
            return attr, obj.file_id
    if msg.sticker:
        return "sticker", msg.sticker.file_id
    return None, None


async def send_to_owner(target_id: int, text: str,
                        media_type: str | None = None,
                        file_id: str | None = None,
                        caption: str | None = None):
    try:
        if media_type and file_id:
            senders = {
                "photo": bot.send_photo,
                "video": bot.send_video,
                "document": bot.send_document,
                "voice": bot.send_voice,
                "audio": bot.send_audio,
                "animation": bot.send_animation,
                "video_note": bot.send_video_note,
                "sticker": bot.send_sticker,
            }
            fn = senders.get(media_type)
            if fn:
                if media_type in ("sticker", "video_note"):
                    await fn(target_id, file_id)
                    await bot.send_message(target_id, caption or text)
                else:
                    await fn(target_id, file_id, caption=caption or text)
                return
        await bot.send_message(target_id, text)
    except Exception as e:
        log.error(f"Ошибка отправки владельцу: {e}")


# ==================== КОМАНДА /start ====================

@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    """Отвечает на /start приветствием."""
    await message.answer("привет вугакс, бот работает❤️")


# ==================== ОБРАБОТЧИКИ БИЗНЕС-СОБЫТИЙ ====================

@dp.business_connection()
async def on_connect(connection: BusinessConnection):
    global owner_id
    owner_id = connection.user.id
    log.info(f"Бот подключён к: {connection.user.full_name} (ID: {owner_id})")


@dp.business_message()
async def save_message(message: types.Message):
    if message.ephemeral_message_id is not None or message.from_user is None:
        return

    await resolve_owner(message.business_connection_id)

    media_type, file_id = get_media(message)
    message_cache[message.message_id] = {
        "content": get_content(message),
        "sender": get_sender_label(message.from_user),
        "sender_id": message.from_user.id,
        "media_type": media_type,
        "file_id": file_id,
        "ts": time.time(),
    }


@dp.deleted_business_messages()
async def on_delete(event: BusinessMessagesDeleted):
    target = await resolve_owner(event.business_connection_id)
    if not target:
        return

    for msg_id in event.message_ids:
        saved = message_cache.pop(msg_id, None)
        if not saved:
            continue

        text = (
            f"🗑️ Удалено\n"
            f"Кто удалил: {saved['sender']}\n"
            f"Сообщение: {saved['content']}"
        )
        caption = f"🗑️ Удалённое от {saved['sender']}: {saved['content']}"
        await send_to_owner(target, text, saved["media_type"], saved["file_id"], caption)


@dp.edited_business_message()
async def on_edit(edited: types.Message):
    if edited.ephemeral_message_id is not None or edited.from_user is None:
        return

    target = await resolve_owner(edited.business_connection_id)
    if not target:
        return

    old = message_cache.get(edited.message_id)
    if not old:
        return

    new_content = get_content(edited)
    if new_content == old["content"]:
        return

    await send_to_owner(
        target,
        f"✏️ Изменено\n"
        f"Кто изменил: {old['sender']}\n"
        f"Было: {old['content']}\n"
        f"Стало: {new_content}",
    )

    media_type, file_id = get_media(edited)
    old["content"] = new_content
    old["media_type"] = media_type or old["media_type"]
    old["file_id"] = file_id or old["file_id"]
    old["ts"] = time.time()


# ==================== АВТООЧИСТКА ====================

async def cleanup_loop():
    while True:
        await asyncio.sleep(3600)
        now = time.time()
        stale = [mid for mid, d in message_cache.items() if now - d["ts"] > CACHE_TTL]
        for mid in stale:
            del message_cache[mid]
        if stale:
            log.info(f"Автоочистка: удалено {len(stale)}, в памяти осталось {len(message_cache)}")


# ==================== ЗАПУСК ====================

async def main():
    asyncio.create_task(cleanup_loop())
    log.info("Бот запущен. Слежу за сообщениями...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())