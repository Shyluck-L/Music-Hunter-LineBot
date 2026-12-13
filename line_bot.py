
import os, re, threading
from flask import Flask, request, abort
from dotenv import load_dotenv
from linebot.v3 import WebhookHandler
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.webhooks import MessageEvent, TextMessageContent
from linebot.v3.messaging import Configuration, ApiClient, MessagingApi, ReplyMessageRequest, PushMessageRequest, TextMessage
from app import search as music_search

load_dotenv()
CHANNEL_SECRET = os.getenv("LINE_CHANNEL_SECRET")
CHANNEL_ACCESS_TOKEN = os.getenv("LINE_CHANNEL_ACCESS_TOKEN")
if not CHANNEL_SECRET or not CHANNEL_ACCESS_TOKEN:
    raise ValueError("請設定 LINE_CHANNEL_SECRET 和 LINE_CHANNEL_ACCESS_TOKEN")

app = Flask(__name__)
handler = WebhookHandler(CHANNEL_SECRET)
configuration = Configuration(access_token=CHANNEL_ACCESS_TOKEN)


def clean_markdown(text):
    text = re.sub(r'\[([^\]]+)\]\((https?://[^)]+)\)', lambda m: f"{m.group(1)}\n{m.group(2)}", text)
    text = re.sub(r'(?m)^#{1,6}\s*', '', text)
    text = re.sub(r'\*\*(.*?)\*\*', r'\1', text)
    text = re.sub(r'(?m)^\s*[-*]\s+', '• ', text)
    text = re.sub(r'(?m)^---+\s*$', '', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def split_message(text, limit=4500, max_parts=3):
    if len(text) <= limit:
        return [text]
    parts, current = [], ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > limit:
            if current:
                parts.append(current.strip())
                current = ""
            while len(line) > limit:
                parts.append(line[:limit])
                line = line[limit:]
        current += line
    if current.strip():
        parts.append(current.strip())
    if len(parts) > max_parts:
        parts = parts[:max_parts]
        parts[-1] = parts[-1][:limit - 30].rstrip() + "\n\n（部分內容已省略）"
    return parts


def reply_text(reply_token, text):
    with ApiClient(configuration) as api_client:
        MessagingApi(api_client).reply_message(
            ReplyMessageRequest(
                reply_token=reply_token,
                messages=[TextMessage(text=text[:5000])]
            )
        )


def push_text(user_id, text):
    parts = split_message(text)
    with ApiClient(configuration) as api_client:
        MessagingApi(api_client).push_message(
            PushMessageRequest(
                to=user_id,
                messages=[TextMessage(text=part) for part in parts]
            )
        )


def process_music_search(user_id, query):
    try:
        result, debug = music_search(query)
        result = clean_markdown(result)
        if not result:
            result = "目前找不到相關結果，請換個方式描述歌曲或專輯。"
        push_text(user_id, f"🎵 Music Hunter\n\n{result}")
    except Exception as e:
        app.logger.exception("音樂搜尋失敗：%s", e)
        try:
            push_text(user_id, "抱歉，搜尋時發生問題，請稍後再試一次。")
        except Exception:
            app.logger.exception("LINE 錯誤訊息傳送失敗")


@app.route("/", methods=["GET"])
def home():
    return "Music Hunter LINE Bot is running!"


@app.route("/callback", methods=["POST"])
def callback():
    signature = request.headers.get("X-Line-Signature", "")
    body = request.get_data(as_text=True)
    try:
        handler.handle(body, signature)
    except InvalidSignatureError:
        abort(400)
    return "OK", 200


@handler.add(MessageEvent, message=TextMessageContent)
def handle_message(event):
    user_text = event.message.text.strip()
    if not user_text:
        return

    if user_text.lower() in ("help", "幫助", "使用說明"):
        reply_text(event.reply_token,
            "🎵 Music Hunter 使用說明\n\n"
            "你可以直接輸入：\n\n"
            "1. Billie Eilish 的 bad guy 在哪張專輯？\n\n"
            "2. Ariana Grande 的 eternal sunshine 有 Bonus Tracks 嗎？\n\n"
            "3. Lorde 的 Pure Heroine CD 哪裡買？\n\n"
            "4. 輸入一段記得的歌詞找歌\n\n"
            "傳送歌曲相關問題，就可以開始搜尋！")
        return

    user_id = getattr(event.source, "user_id", None)
    if not user_id:
        reply_text(event.reply_token, "目前請先在與 Music Hunter 的一對一聊天室使用音樂搜尋。")
        return

    reply_text(event.reply_token, "🎵 Music Hunter\n\n正在搜尋音樂資料，完成後會再傳送結果。")
    threading.Thread(target=process_music_search, args=(user_id, user_text), daemon=True).start()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)))
