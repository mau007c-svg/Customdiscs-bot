import os
import json
import base64
import asyncio
import aiohttp
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage

BOT_TOKEN  = os.environ["BOT_TOKEN"]
GH_TOKEN   = os.environ["GH_TOKEN"]
GH_OWNER   = os.environ["GH_OWNER"]
GH_REPO    = os.environ["GH_REPO"]

bot = Bot(token=BOT_TOKEN)
dp  = Dispatcher(storage=MemoryStorage())

class UploadState(StatesGroup):
    waiting_token     = State()
    waiting_disc_name = State()
    waiting_file      = State()

# ── /start ────────────────────────────────────────────────────────────

@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    token = None
    if message.text and len(message.text.split()) > 1:
        token = message.text.split()[1]  # /start TOKEN

    if token:
        await state.update_data(mc_token=token)
        await state.set_state(UploadState.waiting_disc_name)
        await message.answer(
            "🎵 *CustomDiscs*\n\nТокен принят! Теперь напиши название пластинки:",
            parse_mode="Markdown"
        )
    else:
        await state.set_state(UploadState.waiting_token)
        await message.answer(
            "🎵 *CustomDiscs*\n\n"
            "Привет! Я помогу загрузить кастомную пластинку на сервер.\n\n"
            "Введи токен из игры (команда `/disc upload`):",
            parse_mode="Markdown"
        )

# ── Получаем токен ────────────────────────────────────────────────────

@dp.message(UploadState.waiting_token)
async def got_token(message: types.Message, state: FSMContext):
    token = message.text.strip()
    if len(token) < 8:
        await message.answer("❌ Токен слишком короткий. Попробуй ещё раз:")
        return
    await state.update_data(mc_token=token)
    await state.set_state(UploadState.waiting_disc_name)
    await message.answer("✅ Токен принят!\n\nТеперь напиши название пластинки:")

# ── Получаем название ─────────────────────────────────────────────────

@dp.message(UploadState.waiting_disc_name)
async def got_name(message: types.Message, state: FSMContext):
    name = message.text.strip()
    if not name:
        await message.answer("❌ Название не может быть пустым. Попробуй ещё раз:")
        return
    if len(name) > 32:
        await message.answer("❌ Название слишком длинное (макс. 32 символа). Попробуй ещё раз:")
        return
    await state.update_data(disc_name=name)
    await state.set_state(UploadState.waiting_file)
    await message.answer(
        f"✅ Название: *{name}*\n\nТеперь отправь .ogg файл с музыкой.\n\n"
        "Для конвертации MP3 → OGG: [convertio.co](https://convertio.co/ru/mp3-ogg/)",
        parse_mode="Markdown"
    )
    
# ── Получаем файл (документ, аудио или голосовое) ─────────────────────
@dp.message(UploadState.waiting_file, F.document | F.audio | F.voice)
async def got_file(message: types.Message, state: FSMContext):
    # Определяем, какой тип файла пришел, и берем file_id
    if message.document:
        if not message.document.file_name.lower().endswith(".ogg"):
            await message.answer("❌ Нужен файл в формате .ogg!\n\nКонвертируй на [convertio.co](https://convertio.co/ru/mp3-ogg/)", parse_mode="Markdown")
            return
        file_id = message.document.file_id
        file_size = message.document.file_size
    elif message.audio:
        # Аудио часто бывает в mp3, но Telegram иногда разрешает и ogg как audio
        file_id = message.audio.file_id
        file_size = message.audio.file_size
    elif message.voice:
        # Голосовые сообщения в Telegram ВСЕГДА в формате .ogg (Opus)
        file_id = message.voice.file_id
        file_size = message.voice.file_size

    if file_size > 15 * 1024 * 1024:
        await message.answer("❌ Файл слишком большой (макс. 15 МБ).")
        return

    data = await state.get_data()
    mc_token  = data.get("mc_token")
    disc_name = data.get("disc_name")
    await state.clear()

    msg = await message.answer("⏳ Обрабатываю и загружаю...")

    try:
        # Скачиваем файл из Telegram
        file = await bot.get_file(file_id)
        file_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file.file_path}"

        async with aiohttp.ClientSession() as session:
            async with session.get(file_url) as resp:
                file_bytes = await resp.read()

        file_b64 = base64.b64encode(file_bytes).decode()

        # Безопасное имя файла
        import re
        safe_name = re.sub(r'[^a-zA-Z0-9_]', '_', disc_name).lower()
        # Сохраняем всегда с расширением .ogg
        ogg_path  = f"uploads/{mc_token}_{safe_name}.ogg"
        json_path = f"uploads/{mc_token}_{safe_name}.json"

        async with aiohttp.ClientSession() as session:
            headers = {
                "Authorization": f"token {GH_TOKEN}",
                "Accept": "application/vnd.github.v3+json",
                "Content-Type": "application/json"
            }

            # Загружаем OGG (или голосовое, которое и так ogg)
            await github_put(session, headers, ogg_path, file_b64,
                             f"Upload disc: {disc_name}")

            # Загружаем метаданные
            meta = json.dumps({"discName": disc_name, "token": mc_token})
            meta_b64 = base64.b64encode(meta.encode()).decode()
            await github_put(session, headers, json_path, meta_b64,
                             f"Meta: {disc_name}")

        await msg.edit_text(
            f"✅ *Готово!*\n\n"
            f"Пластинка *{disc_name}* загружена.\n"
            f"Зайди в игру — через 10-30 секунд пластинка появится в инвентаре!",
            parse_mode="Markdown"
        )

    except Exception as e:
        await msg.edit_text(f"❌ Ошибка: {e}")

@dp.message(UploadState.waiting_file)
async def got_not_file(message: types.Message):
    await message.answer("❌ Пожалуйста, отправь именно файл (.ogg), не голосовое сообщение и не музыку.")

# ── GitHub helpers ────────────────────────────────────────────────────

async def github_put(session, headers, path, content_b64, message):
    url = f"https://api.github.com/repos/{GH_OWNER}/{GH_REPO}/contents/{path}"

    # Проверяем SHA если файл существует
    sha = None
    async with session.get(url, headers=headers) as r:
        if r.status == 200:
            data = await r.json()
            sha = data.get("sha")

    body = {"message": message, "content": content_b64}
    if sha:
        body["sha"] = sha

    async with session.put(url, headers=headers, json=body) as r:
        if r.status not in (200, 201):
            text = await r.text()
            raise Exception(f"GitHub API {r.status}: {text}")

# ── Main ──────────────────────────────────────────────────────────────

async def main():
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
