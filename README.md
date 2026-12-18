# AI Music Hunter V2.8

Architecture & UX Update｜2026-12-18

此完整覆蓋版來自 V2.7.8.2.1 回覆層、V2.7.8.3 歌詞／短歌名搜尋、原本的 app.py 與原始搜尋核心。保留 Gradio 入口；LINE 改為單一 Router 與 Action Controller。先用同一組 LINE Bot 驗收後再視為正式最終版。

## 檔案

- `line_bot.py`：Flask、LINE Webhook、Reply-first、工作排程／取消／背景結果、分頁、簽章、去重。
- `mh_router.py`：無網路呼叫的規則 Router。
- `mh_service.py`：對象、候選、待執行動作、雙向導航、Postback 和 Quick Reply，負責呼叫各功能。
- `music_hunter_core.py`：沿用原本 MusicBrainz、歌曲背景、歌詞尋歌、曲目／版本與 Flex 核心；LINE 舊 Router 不再執行。
- `app.py`：原 Gradio UI、測試解析與 CSV；MusicBrainz、Gemini、Tavily 共用限制與來源比對。
- `mh_lyrics.py`：授權 LRCLIB 來源、逐行繁中翻譯、短歌名精確查詢。
- `mh_rights.py`：帳號存取政策與按 recording ID / LRCLIB ID、權限、有效期的歌詞授權政策。
- `mh_budget.py`：外部請求／使用者／單次工作／每日／每月預算與 429 暫停（記憶體）。
- `requirements.txt`：安裝相依套件的版本範圍；未在有網路的全新環境驗證各套件組合。原專案若已有可正常部署的鎖定版本，優先保留。
- `tests/`：離線測試，以替代 SDK／HTTP 的測試 fixture 執行；不消耗 API 額度。
- `lyrics_rights.example.json`、`.env.example`：範例，不含有效授權或金鑰。

## 更新及本機測試

1. 在原本的 Git 專案建立備份分支，保留原有 `.env`、Render 變數及其他自有設定。將此 ZIP 中的完整檔案解壓到專案根目錄，覆蓋同名程式，保留舊版於 Git 歷史。不要使用舊的 `line_bot_v2783.py` 作為服務入口。
2. 確認已在原環境安裝相依套件（必要時 `pip install -r requirements.txt`）。不需要申請另一組金鑰。
3. 執行語法檢查：`python -m compileall -q app.py line_bot.py music_hunter_core.py mh_router.py mh_service.py mh_lyrics.py mh_rights.py mh_budget.py`
4. 離線測試：`python -m unittest discover -s tests -p test_v28.py -v`
5. 本機啟動：`python line_bot.py`，打開 http://127.0.0.1:5000/ 可確認 health endpoint。這不是正式 LINE webhook 聊天測試；實機 LINE 須由可被 LINE 存取的 HTTPS 部署端測試。
6. Gradio 可另開終端機執行 `python app.py`。

## Git / Render

- Render Start Command：`gunicorn --workers 1 --threads 4 --timeout 120 line_bot:app`
- 使用一個 worker，避免記憶體的候選、工作、授權快取和分頁在不同程序間不一致。保留原本 Callback URL 的 /callback、現有金鑰及簽章驗證。
- 先 `git status`，確認不包含 .env、授權證明或其他秘密，才提交指定檔案：

```bash
git add app.py line_bot.py music_hunter_core.py mh_router.py mh_service.py mh_budget.py mh_lyrics.py mh_rights.py requirements.txt README.md tests .gitignore .env.example lyrics_rights.example.json
git commit -m "V2.8 architecture and UX update"
git push
```

既有 `requirements.txt` 或 `.gitignore` 若有你自有設定，請先合併而非無條件刪除。Render 更新後查看首頁版本，再用下方情境驗收。未取得你的 Git remote／正式 Render 連線，因此此包尚未替你推送或部署。

## 歌詞設定

存取政策：`LINE_LYRICS_ACCESS=private`（白名單）、或 `public`。群組另受 `LINE_LYRICS_ALLOW_GROUP` 控制。白名單不是授權證明。

Rights Policy：預設沒有有效授權就不自動取得／回傳完整歌詞，保留使用者貼上有權使用的原文翻譯以及歌曲解讀。若具備有效許可，可將實際授權資訊填入不提交 Git 的 `lyrics_rights.json`，或在部署服務設定 `LINE_LYRICS_RIGHTS_JSON`（完整 JSON 陣列字串），前者可用 `LINE_LYRICS_RIGHTS_FILE` 設定路徑。範例的 verified=false 必須保留至權利及資料來源條件確實核實。程式檢查管理者記錄，不會自行查證法律文件真偽。必填：MusicBrainz recording ID、實際 LRCLIB numeric ID、授權證明參考、授權版本、worldwide、具時區 expiry、允許的操作；原文與翻譯權分別驗證。只接受 worldwide，因為 LINE 無法可靠判斷收件者所在地。授權可允許 cache，但無條件快取或公播並未開啟。

## 免費預算

各項 MH_* 上限只是本程式的保守初始值，並非供應商免費方案保證。請自行核對現行免費配額，調低限制並保持帳號未開啟付費；不會自行購買額度。記憶體預算、會話及快取會在程序重啟後遺失，故月額度仍須結合供應商 Dashboard 驗證，不可宣稱跨重啟硬性免費保證。

## 真實 LINE 驗收

- /0、BPM、確認搜尋歌曲、有叫 BPM 的歌嗎、/1 BPM、/2 BPM、歌名叫做 /0。
- 34+35 by Ariana Grande → BPM/Key → 歌詞解讀 → 所屬專輯 → 曲目列表 → safety net → BPM → 返回專輯。
- Perfect 的 BPM → 選擇候選 → 直接呈現 BPM。查看更多後原序號仍指同一項。
- Positions Bonus Tracks → 詳細版本 → 專輯版本 → 第二個版本 → 購買連結；CD、彩膠與日版加收曲目。
- I Love You So F***ing Much. 版本 → 選專輯版本；Glass Animals 的 I Love You So F***ing Much. 專輯版本。
- 歌詞片段搜尋 → 第一首的歌詞；授權未核實時不提供完整原文，原文手動翻譯仍可用。
- 查看使用說明不重置、舊按鈕失效、/0 清空、超時後查看上次結果和下一頁結果。
- Gradio 原本歌曲、專輯、Bonus Tracks、購買、測試 CSV。

## 驗證狀態與已知限制

離線測試通過 35 個測試項目（Router 表格另含 29 個情境）。測試涵蓋歌曲/專輯狀態、候選、短歌名模式、過期按鈕、獨立 Bonus Tracks、已授權原文及譯文快取、無授權拒絕、群聊隔離、長文字、逾時取回、取消後不回寫、Webhook 去重、回覆失敗取回、Flex 備援與預算。測試使用模擬資料，不保證外部資料庫有全部實際曲目或網站來源可取得。

本機環境沒有正式 Flask/LINE SDK/Gemini/Gradio 相依套件及部署憑證，未做正式 webhook 或 API 呼叫、未確認最新供應商免費額度。版本名稱、拍號、歌曲背景、資料來源或錄音歧異仍可能因外部資料不足而顯示未確認。版本比較基準為可核實的首發年份正式標準版，資料缺漏時不以曲目數猜測。沒有保留舊版所有 Flex 排版細節：一般卡片不再預查所有版本；版本比較於點選版本時顯示，目的為減少 API。原始 Git 及 Render 部署未取得，請用真實環境完成最後驗收。
