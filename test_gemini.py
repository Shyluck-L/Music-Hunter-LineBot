
import os
from dotenv import load_dotenv
from google import genai

load_dotenv()

api_key = os.getenv("GEMINI_API_KEY")

if not api_key:
    raise ValueError("找不到 GEMINI_API_KEY")

client = genai.Client(api_key=api_key)

response = client.models.generate_content(
    model="gemini-3.5-flash-lite",
    contents=(
        "請從以下文字中辨識歌名與歌手，"
        "用繁體中文簡短回答："
        "我想找 Billie Eilish 的 bad guy"
    )
)

print(response.text)
