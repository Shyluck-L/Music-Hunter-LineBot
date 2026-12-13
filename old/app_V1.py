
import gradio as gr
import requests
import time
import threading
import re
import os
import json
from dotenv import load_dotenv
from google import genai
# ==============================
# 1. API 基本設定
# ==============================

API_URL = "https://musicbrainz.org/ws/2/recording"

HEADERS = {
    "User-Agent": "AIMusicHunterStudentProject/0.2 (student project)",
    "Accept": "application/json"
}

request_lock = threading.Lock()
last_request_time = 0

session = requests.Session()
session.headers.update(HEADERS)

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

if not GEMINI_API_KEY:
    raise ValueError("找不到 GEMINI_API_KEY，請檢查 .env")

client = genai.Client(api_key=GEMINI_API_KEY)

# 使用 test_gemini.py 已成功執行的模型名稱
GEMINI_MODEL = "請填入你測試成功的模型名稱"

# ==============================
# 2. 常見名稱與別名
# ==============================

# 可依照測試結果逐步增加
SONG_ALIASES = {
    "green window": ["초록창가"],
    "초록창가": ["Green Window"]
}

ARTIST_ALIASES = {
    "akmu": ["Akdong Musician", "AKDONG MUSICIAN", "악동뮤지션"],
    "akdong musician": ["AKMU", "악동뮤지션"],
    "악동뮤지션": ["AKMU", "Akdong Musician"]
}


def normalize(text):
    return re.sub(r"\s+", " ", text.strip()).casefold()


def get_aliases(name, alias_dict):
    names = [name]
    names += alias_dict.get(normalize(name), [])

    return list(dict.fromkeys(names))


def escape_query(text):
    return text.replace("\\", "\\\\").replace('"', '\\"')


# ==============================
# 3. MusicBrainz API
# ==============================

def fetch_musicbrainz(query):
    global last_request_time

    for attempt in range(3):
        try:
            with request_lock:
                elapsed = time.monotonic() - last_request_time

                if elapsed < 1.2:
                    time.sleep(1.2 - elapsed)

                last_request_time = time.monotonic()

                response = session.get(
                    API_URL,
                    params={
                        "query": query,
                        "fmt": "json",
                        "limit": 50
                    },
                    timeout=20
                )

            if response.status_code in (429, 503):
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue

                return None, "MusicBrainz 暫時繁忙，請稍後再試。"

            response.raise_for_status()
            return response.json(), None

        except requests.RequestException:
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue

            return None, "API 查詢失敗，請檢查網路連線。"

    return None, "查詢失敗。"


# ==============================
# 4. 取得歌手資訊
# ==============================

def get_artist_names(recording):
    names = []

    for item in recording.get("artist-credit", []):
        if isinstance(item, dict):
            artist = item.get("artist", {})

            if artist.get("name"):
                names.append(artist["name"])

            if item.get("name"):
                names.append(item["name"])

    return list(dict.fromkeys(names))


def artist_matches(recording, artist):
    if not artist:
        return True

    target_names = {
        normalize(name)
        for name in get_aliases(artist, ARTIST_ALIASES)
    }

    actual_names = {
        normalize(name)
        for name in get_artist_names(recording)
    }

    return bool(target_names & actual_names)


# ==============================
# 5. 多階段歌曲搜尋
# ==============================

def find_recordings(song, artist):
    song_names = get_aliases(song, SONG_ALIASES)

    artist_names = (
        get_aliases(artist, ARTIST_ALIASES)
        if artist else []
    )

    queries = []

    # 第一階段：歌名 + 歌手
    for s in song_names:
        for a in artist_names:
            queries.append(
                f'recording:"{escape_query(s)}" '
                f'AND artist:"{escape_query(a)}"'
            )

    # 第二階段：只搜尋歌名
    for s in song_names:
        queries.append(
            f'recording:"{escape_query(s)}"'
        )

    # 移除重複搜尋條件
    queries = list(dict.fromkeys(queries))

    found = {}
    api_errors = []

    for query in queries:
        data, error = fetch_musicbrainz(query)

        if error:
            api_errors.append(error)
            continue

        for recording in data.get("recordings", []):

            # 指定歌手時，不回傳其他歌手的作品
            if not artist_matches(recording, artist):
                continue

            recording_id = recording.get("id")

            if recording_id:
                found[recording_id] = recording

        # 已找到符合歌手的結果就停止
        if found:
            break

    if found:
        return list(found.values()), None

    if api_errors:
        return [], api_errors[0]

    return [], None


# ==============================
# 6. 整理專輯資訊
# ==============================

TYPE_NAMES = {
    "Album": "正式專輯",
    "EP": "EP",
    "Single": "單曲",
    "Other": "其他"
}


def get_albums(recording):
    groups = {}

    for release in recording.get("releases", []):
        group = release.get("release-group", {})

        group_id = group.get("id")

        if not group_id:
            continue

        album_type = group.get("primary-type", "Other")
        secondary = group.get("secondary-types", [])

        # 排除合輯
        if "Compilation" in secondary:
            continue

        if album_type not in ("Album", "EP"):
            continue

        title = group.get("title") or release.get("title", "未知")

        date = (
            group.get("first-release-date")
            or release.get("date", "")
        )

        year = date[:4] if date else "未知"

        groups[group_id] = {
            "title": title,
            "type": album_type,
            "year": year
        }

    albums = list(groups.values())

    albums.sort(
        key=lambda x: (
            0 if x["type"] == "Album" else 1,
            x["year"]
        )
    )

    return albums


# ==============================
# 7. 搜尋主程式
# ==============================



def search_song(song, artist):
    song = song.strip()
    artist = artist.strip()

    if not song:
        return "請先輸入歌曲名稱。"

    recordings, error = find_recordings(song, artist)

    if not recordings:
        if error:
            return error
        return "找不到符合的歌曲，請嘗試其他名稱。"

    accepted_titles = {
        normalize(name)
        for name in get_aliases(song, SONG_ALIASES)
    }

    candidates = []

    for recording in recordings:
        title = recording.get("title", "")
        title_lower = normalize(title)

        # 只保留歌名完全符合的結果
        if title_lower not in accepted_titles:
            continue

        # 取得正式參與演出的歌手
        credits = [
            item for item in recording.get("artist-credit", [])
            if isinstance(item, dict) and "artist" in item
        ]

        artist_names = [
            item.get("name") or item["artist"].get("name", "")
            for item in credits
        ]

        artist_names = list(dict.fromkeys(artist_names))

        # 單一歌手版本優先於合作版本
        artist_count = len(credits)

        for release in recording.get("releases", []):
            group = release.get("release-group", {})

            group_id = group.get("id")
            if not group_id:
                continue

            album_type = group.get("primary-type", "Other")
            secondary = group.get("secondary-types", [])

            if album_type not in ("Album", "EP"):
                continue

            # 排除合輯、電影原聲帶及現場專輯
            excluded_types = {
                "Compilation",
                "Soundtrack",
                "Live"
            }

            if excluded_types.intersection(secondary):
                continue

            album_title = (
                group.get("title")
                or release.get("title", "未知")
            )

            # 額外過濾名稱明顯屬於其他類型的作品
            excluded_words = [
                "soundtrack",
                "greatest hits",
                "best albums",
                "the tour (live)",
                "live at"
            ]

            if any(
                word in album_title.casefold()
                for word in excluded_words
            ):
                continue

            date = (
                group.get("first-release-date")
                or release.get("date", "")
            )

            year = date[:4] if date else "未知"

            # 排序依據
            year_sort = (
                int(year) if year.isdigit() else 9999
            )

            candidates.append({
                "title": title,
                "artist": ", ".join(artist_names),
                "artist_count": artist_count,
                "album": album_title,
                "album_id": group_id,
                "type": album_type,
                "year": year,
                "year_sort": year_sort,
                "score": recording.get("score", 0)
            })

    if not candidates:
        return (
            "已找到相關歌曲，但目前沒有查到"
            "符合條件的正式專輯或 EP。\n\n"
            "可能是資料庫尚未完整收錄。"
        )

    # 優先：
    # 1. 較少合作歌手的版本
    # 2. 較早發行的專輯
    # 3. MusicBrainz 搜尋分數較高者
    candidates.sort(
        key=lambda x: (
            x["artist_count"],
            x["year_sort"],
            -x["score"]
        )
    )

    # 合併相同 Release Group 的結果
    unique_albums = {}

    for item in candidates:
        album_id = item["album_id"]

        if album_id not in unique_albums:
            unique_albums[album_id] = item

    results = list(unique_albums.values())

    # 主要顯示排序第一的專輯
    best = results[0]

    album_type = TYPE_NAMES.get(
        best["type"],
        best["type"]
    )

    output = (
        f"### {best['title']}\n\n"
        f"**歌手：** {best['artist']}\n\n"
        f"**所屬專輯：** {best['album']}\n\n"
        f"**類型：** {album_type}\n\n"
        f"**發行年份：** {best['year']}"
    )

    # 其他相關專輯
    if len(results) > 1:
        output += "\n\n---\n\n**其他收錄專輯／EP：**\n\n"

        for item in results[1:4]:
            output += (
                f"- {item['album']}（{item['year']}）\n"
            )

    return output

    song = song.strip()
    artist = artist.strip()

    if not song:
        return "請先輸入歌曲名稱。"

    recordings, error = find_recordings(song, artist)

    if not recordings:
        if error:
            return error
        return "找不到符合的歌曲，請嘗試其他名稱。"

    # 接受原始歌名與已知別名
    accepted_titles = {
        normalize(name)
        for name in get_aliases(song, SONG_ALIASES)
    }

    candidates = []

    for recording in recordings:
        title = recording.get("title", "")
        normalized_title = normalize(title)

        # 只保留歌名相符的錄音，排除 instrumental 等版本
        if normalized_title not in accepted_titles:
            continue

        albums = get_albums(recording)

        if not albums:
            continue

        for album in albums:
            album_name = album["title"].casefold()

            # 暫時排除明顯的現場或合輯版本
            excluded = [
                "live at",
                "live in",
                "the tour",
                "best albums",
                "greatest hits"
            ]

            if any(word in album_name for word in excluded):
                continue

            candidates.append({
                "title": title,
                "artist": ", ".join(
                    get_artist_names(recording)[:2]
                ),
                "album": album
            })

    if not candidates:
        return (
            "已找到相關錄音，但目前沒有找到"
            "符合條件的正式專輯或 EP。"
        )

    # 優先顯示較早發行的專輯
    candidates.sort(
        key=lambda x: (
            x["album"]["year"]
            if x["album"]["year"].isdigit()
            else "9999"
        )
    )

    # 排除相同專輯的重複資料
    seen = set()
    results = []

    for item in candidates:
        album = item["album"]

        key = (
            normalize(item["title"]),
            normalize(album["title"])
        )

        if key in seen:
            continue

        seen.add(key)

        album_type = TYPE_NAMES.get(
            album["type"],
            album["type"]
        )

        results.append(
            f"### {item['title']}\n\n"
            f"**歌手：** {item['artist']}\n\n"
            f"**所屬專輯：** {album['title']}\n\n"
            f"**類型：** {album_type}\n\n"
            f"**發行年份：** {album['year']}"
        )

        if len(results) >= 3:
            break

    return "\n\n---\n\n".join(results)

    song = song.strip()
    artist = artist.strip()

    if not song:
        return "請先輸入歌曲名稱。"

    recordings, error = find_recordings(song, artist)

    if not recordings:
        if error:
            return error

        return (
            "找不到符合的歌曲。\n\n"
            "可能是歌曲尚未收錄於 MusicBrainz，"
            "或資料庫使用不同語言的名稱。\n\n"
            "請嘗試其他歌名或歌手名稱。"
        )

    # 優先選擇搜尋分數較高的錄音
    recordings.sort(
        key=lambda r: r.get("score", 0),
        reverse=True
    )

    results = []
    seen = set()

    for recording in recordings:
        title = recording.get("title", "未知")
        artist_names = get_artist_names(recording)

        artist_name = (
            ", ".join(artist_names[:3])
            if artist_names else "未知"
        )

        albums = get_albums(recording)

        # 合併重複的歌曲與專輯組合
        key = (
            normalize(title),
            normalize(artist_name),
            tuple(a["title"] for a in albums)
        )

        if key in seen:
            continue

        seen.add(key)

        if albums:
            album_lines = []

            for album in albums[:5]:
                type_name = TYPE_NAMES.get(
                    album["type"],
                    album["type"]
                )

                album_lines.append(
                    f"- **{album['title']}** "
                    f"（{type_name}，{album['year']}）"
                )

            album_text = "\n".join(album_lines)

        else:
            album_text = (
                "目前沒有查到相關正式專輯或 EP，"
                "不代表這首歌一定沒有收錄於專輯。"
            )

        result = (
            f"### {title}\n\n"
            f"**歌手：** {artist_name}\n\n"
            f"**相關專輯／EP：**\n\n"
            f"{album_text}"
        )

        results.append(result)

        if len(results) >= 5:
            break

    return "\n\n---\n\n".join(results)

# ==============================
# 9. Gemini 自然語言解析
# ==============================

def parse_query(user_input):
    prompt = f"""
你是音樂搜尋系統的查詢解析助手。

請從使用者的文字中擷取：
1. song：歌曲名稱
2. artist：歌手名稱
3. intent：查詢目的

規則：
- 如果沒有明確提供歌名或歌手，使用空字串。
- 不要自行猜測歌曲名稱。
- 不要直接回答專輯資訊。
- 查詢目的目前統一設為 album_lookup。

使用者輸入：
{user_input}
"""

    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config={
            "response_mime_type": "application/json",
            "response_schema": {
                "type": "OBJECT",
                "properties": {
                    "song": {"type": "STRING"},
                    "artist": {"type": "STRING"},
                    "intent": {"type": "STRING"}
                },
                "required": ["song", "artist", "intent"]
            }
        }
    )

    return json.loads(response.text)


# ==============================
# 10. 整合 Gemini + MusicBrainz
# ==============================

def ai_search(user_input):
    if not user_input.strip():
        return "請先輸入想搜尋的歌曲資訊。"

    try:
        parsed = parse_query(user_input)

    except Exception as e:
        print("Gemini Error:", e)
        return "Gemini 解析失敗，請檢查 API 設定或額度。"

    song = parsed.get("song", "").strip()
    artist = parsed.get("artist", "").strip()

    if not song:
        return (
            "目前無法從描述中確認歌曲名稱。\n\n"
            "請提供歌名或更明確的線索。\n\n"
            "部分歌詞搜尋將在後續版本加入。"
        )

    # 沿用已完成的 V1.3 搜尋功能
    result = search_song(song, artist)

    output = (
        "### Gemini 搜尋解析\n\n"
        f"- **歌曲：** {song}\n"
        f"- **歌手：** {artist or '未指定'}\n\n"
        "---\n\n"
        "### MusicBrainz 搜尋結果\n\n"
        f"{result}"
    )

    return output

# ==============================
# 11. Gradio 介面 V2.0
# ==============================

demo = gr.Interface(
    fn=ai_search,
    inputs=gr.Textbox(
        label="輸入歌曲相關資訊",
        placeholder="例如：幫我找 Ariana Grande 的 supernatural",
        lines=3
    ),
    outputs=gr.Markdown(
        label="AI Music Hunter 搜尋結果"
    ),
    title="AI Music Hunter",
    description="V2.0：Gemini 自然語言歌曲搜尋",
    examples=[
        ["幫我找 Billie Eilish 的 bad guy"],
        ["Ariana Grande 的 supernatural 在哪張專輯？"],
        ["幫我查 AKMU 的 Green Window"],
        ["我想找一首叫 초록창가 的韓文歌"]
    ]
)

demo.launch()