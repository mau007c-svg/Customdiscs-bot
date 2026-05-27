import os
import re
import json
import base64
import asyncio
import aiohttp
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage

BOT_TOKEN = os.environ["BOT_TOKEN"]
GH_TOKEN  = os.environ["GH_TOKEN"]
GH_OWNER  = os.environ["GH_OWNER"]
GH_REPO   = os.environ["GH_REPO"]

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
        token = message.text.split()[1]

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
            "Привет! Введи токен из игры (команда `/disc upload`):",
            parse_mode="Markdown"
        )

# ── Токен ─────────────────────────────────────────────────────────────

@dp.message(UploadState.waiting_token)
async def got_token(message: types.Message, state: FSMContext):
    token = message.text.strip()
    if len(token) < 8:
        await message.answer("❌ Токен слишком короткий. Попробуй ещё раз:")
        return
    await state.update_data(mc_token=token)
    await state.set_state(UploadState.waiting_disc_name)
    await message.answer("✅ Токен принят!\n\nТеперь напиши название пластинки:")

# ── Название ──────────────────────────────────────────────────────────

@dp.message(UploadState.waiting_disc_name)
async def got_name(message: types.Message, state: FSMContext):
    if not message.text:
        await message.answer("❌ Напиши название текстом.")
        return
    name = message.text.strip() if message.text else ""
    if not name:
        await message.answer("❌ Название не может быть пустым. Попробуй ещё раз:")
        return
    if len(name) > 32:
        await message.answer("❌ Название слишком длинное (макс. 32 символа):")
        return
    await state.update_data(disc_name=name)
    await state.set_state(UploadState.waiting_file)
    await message.answer(
        f"✅ Название: *{name}*\n\n"
        "Теперь отправь аудиофайл — как документ, аудио или голосовое сообщение.\n\n"
        "Для конвертации MP3 → OGG: [convertio.co](https://convertio.co/ru/mp3-ogg/)",
        parse_mode="Markdown"
    )

# ── Файл (документ) ───────────────────────────────────────────────────

@dp.message(UploadState.waiting_file, F.document)
async def got_document(message: types.Message, state: FSMContext):
    doc = message.document
    if doc.file_size > 15 * 1024 * 1024:
        await message.answer("❌ Файл слишком большой (макс. 15 МБ).")
        return
    await process_audio(message, state, doc.file_id)

# ── Файл (аудио) ──────────────────────────────────────────────────────

@dp.message(UploadState.waiting_file, F.audio)
async def got_audio(message: types.Message, state: FSMContext):
    audio = message.audio
    if audio.file_size > 15 * 1024 * 1024:
        await message.answer("❌ Файл слишком большой (макс. 15 МБ).")
        return
    await process_audio(message, state, audio.file_id)

# ── Голосовое сообщение ───────────────────────────────────────────────

@dp.message(UploadState.waiting_file, F.voice)
async def got_voice(message: types.Message, state: FSMContext):
    voice = message.voice
    if voice.file_size > 15 * 1024 * 1024:
        await message.answer("❌ Файл слишком большой (макс. 15 МБ).")
        return
    await process_audio(message, state, voice.file_id)

# ── Что-то другое ─────────────────────────────────────────────────────

@dp.message(UploadState.waiting_file)
async def got_wrong(message: types.Message):
    await message.answer("❌ Отправь аудиофайл, документ или голосовое сообщение.")

# ── Основная логика загрузки ──────────────────────────────────────────

async def process_audio(message: types.Message, state: FSMContext, file_id: str):
    data      = await state.get_data()
    mc_token  = data.get("mc_token")
    disc_name = data.get("disc_name")
    await state.clear()

    msg = await message.answer("⏳ Загружаю файл на сервер...")

    try:
        # Скачиваем файл из Telegram
        file     = await bot.get_file(file_id)
        file_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file.file_path}"

        async with aiohttp.ClientSession() as session:
            async with session.get(file_url) as resp:
                file_bytes = await resp.read()

        file_b64  = base64.b64encode(file_bytes).decode()
        safe_name = re.sub(r'[^a-zA-Z0-9_]', '_', disc_name).lower()
        ogg_path  = f"uploads/{mc_token}_{safe_name}.ogg"
        json_path = f"uploads/{mc_token}_{safe_name}.json"

        async with aiohttp.ClientSession() as session:
            headers = {
                "Authorization": f"token {GH_TOKEN}",
                "Accept": "application/vnd.github.v3+json",
                "Content-Type": "application/json"
            }
            await github_put(session, headers, ogg_path, file_b64, f"Upload: {disc_name}")

            meta     = json.dumps({"discName": disc_name, "token": mc_token})
            meta_b64 = base64.b64encode(meta.encode()).decode()
            await github_put(session, headers, json_path, meta_b64, f"Meta: {disc_name}")

        await msg.edit_text(
            f"✅ *Готово!*\n\n"
            f"Пластинка *{disc_name}* загружена.\n"
            f"Зайди в игру — через 10–30 секунд пластинка появится в инвентаре!",
            parse_mode="Markdown"
        )

    except Exception as e:
        await msg.edit_text(f"❌ Ошибка: {e}")

# ── GitHub helpers ────────────────────────────────────────────────────

async def github_put(session, headers, path, content_b64, commit_msg):
    url = f"https://api.github.com/repos/{GH_OWNER}/{GH_REPO}/contents/{path}"
    sha = None
    async with session.get(url, headers=headers) as r:
        if r.status == 200:
            data = await r.json()
            sha  = data.get("sha")
    body = {"message": commit_msg, "content": content_b64}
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
