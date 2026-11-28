import os
import io
import base64
import logging
from collections import defaultdict, deque

from dotenv import load_dotenv
from openai import OpenAI
from telegram import Update
from telegram.ext import (
    Application, CommandHandler, MessageHandler, ContextTypes, filters
)

load_dotenv()
logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("telegram-ai-bot")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
TEXT_MODEL = os.getenv("OPENAI_TEXT_MODEL", "gpt-5.5")
IMAGE_MODEL = os.getenv("OPENAI_IMAGE_MODEL", "gpt-5.5")

if not TELEGRAM_BOT_TOKEN or not OPENAI_API_KEY:
    raise RuntimeError(
        "ضع TELEGRAM_BOT_TOKEN و OPENAI_API_KEY في ملف .env أولاً."
    )

client = OpenAI(api_key=OPENAI_API_KEY)
# سجل محادثة منفصل لكل محادثة، مع حد أقصى لتجنب تضخم الطلبات.
histories = defaultdict(lambda: deque(maxlen=16))

SYSTEM_INSTRUCTIONS = (
    "أنت مساعد ذكاء اصطناعي مفيد وواضح. أجب بلغة المستخدم، "
    "واشرح الخطوات بدقة. ساعد في التعلم والبرمجة والإبداع والأمن الدفاعي "
    "المصرح به. لا تساعد على سرقة الحسابات أو كلمات المرور أو إيذاء الآخرين."
)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أهلاً! أنا مساعدك الذكي 🤖\n\n"
        "أرسل رسالة للمحادثة.\n"
        "أرسل صورة ومعها سؤال لتحليلها.\n"
        "استخدم /image متبوعاً بوصف لإنشاء صورة.\n"
        "استخدم /new لمسح سياق المحادثة."
    )

async def new_chat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    histories[update.effective_chat.id].clear()
    await update.message.reply_text("بدأنا محادثة جديدة.")

async def answer_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_text = update.message.text or ""
    history = list(histories[chat_id])
    await update.message.chat.send_action("typing")
    try:
        response = await __import__("asyncio").to_thread(
            client.responses.create,
            model=TEXT_MODEL,
            instructions=SYSTEM_INSTRUCTIONS,
            input=history + [{"role": "user", "content": user_text}],
        )
        answer = response.output_text or "لم أتمكن من إنشاء إجابة نصية."
        histories[chat_id].append({"role": "user", "content": user_text})
        histories[chat_id].append({"role": "assistant", "content": answer})
        # Telegram text limit is 4096 characters.
        for start_at in range(0, len(answer), 4000):
            await update.message.reply_text(answer[start_at:start_at + 4000])
    except Exception:
        log.exception("Text request failed")
        await update.message.reply_text(
            "حدث خطأ أثناء الاتصال بخدمة الذكاء الاصطناعي. "
            "تحقق من المفتاح والرصيد ثم حاول مجدداً."
        )

async def analyze_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    message = update.message
    caption = message.caption or "صف الصورة واشرح ما يظهر فيها."
    await message.chat.send_action("typing")
    try:
        photo = message.photo[-1]
        tg_file = await context.bot.get_file(photo.file_id)
        image_bytes = bytes(await tg_file.download_as_bytearray())
        encoded = base64.b64encode(image_bytes).decode("ascii")
        data_url = f"data:image/jpeg;base64,{encoded}"

        response = await __import__("asyncio").to_thread(
            client.responses.create,
            model=TEXT_MODEL,
            instructions=SYSTEM_INSTRUCTIONS,
            input=[{
                "role": "user",
                "content": [
                    {"type": "input_text", "text": caption},
                    {"type": "input_image", "image_url": data_url},
                ],
            }],
        )
        await message.reply_text(
            response.output_text or "لم أتمكن من تحليل الصورة."
        )
    except Exception:
        log.exception("Image analysis failed")
        await message.reply_text("تعذر تحليل الصورة. حاول بصورة أصغر أو تحقق من إعدادات API.")

async def generate_image(update: Update, context: ContextTypes.DEFAULT_TYPE):
    prompt = " ".join(context.args).strip()
    if not prompt:
        await update.message.reply_text(
            "اكتب الوصف بعد الأمر، مثال:\n"
            "/image مدينة مستقبلية ليلاً بأسلوب سينمائي واقعي"
        )
        return

    await update.message.chat.send_action("upload_photo")
    try:
        response = await __import__("asyncio").to_thread(
            client.responses.create,
            model=TEXT_MODEL,
            input=f"أنشئ صورة بناءً على هذا الوصف: {prompt}",
            tools=[{"type": "image_generation"}],
        )
        image_b64 = None
        for item in response.output:
            if getattr(item, "type", None) == "image_generation_call":
                image_b64 = getattr(item, "result", None)
                if image_b64:
                    break

        if not image_b64:
            await update.message.reply_text(
                "لم تُرجع خدمة الصور ملفاً. تحقق من تفعيل أداة إنشاء الصور "
                "لحساب API ثم حاول مجدداً."
            )
            return

        image_data = base64.b64decode(image_b64)
        photo_file = io.BytesIO(image_data)
        photo_file.name = "generated.png"
        await update.message.reply_photo(photo=photo_file, caption="تم إنشاء الصورة ✨")
    except Exception:
        log.exception("Image generation failed")
        await update.message.reply_text(
            "تعذر إنشاء الصورة. تحقق من صلاحية نموذج الصور وإعدادات حساب API."
        )

def main():
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("new", new_chat))
    app.add_handler(CommandHandler("image", generate_image))
    app.add_handler(MessageHandler(filters.PHOTO, analyze_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, answer_text))
    print("Bot is running...")
    app.run_polling()

if __name__ == "__main__":
    main()
