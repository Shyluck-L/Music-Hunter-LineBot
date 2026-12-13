
import os
import requests
from dotenv import load_dotenv

load_dotenv()
api_key = os.getenv("TAVILY_API_KEY")
if not api_key:
    raise ValueError("找不到 TAVILY_API_KEY，請檢查 .env")

# 每次只測試一組，避免浪費 API 額度
query = "halucinegenics lyrics song"
# query = "hallucinogenics lyrics song"

response = requests.post(
    "https://api.tavily.com/search",
    headers={"Authorization": f"Bearer {api_key}"},
    json={"query": query, "search_depth": "basic", "max_results": 5, "include_answer": False},
    timeout=20
)
response.raise_for_status()

print("搜尋關鍵字：", query)
for i, item in enumerate(response.json().get("results", []), 1):
    print(f"\n{i}. {item.get('title', '')}")
    print(item.get("url", ""))
    print(item.get("content", "")[:400])
