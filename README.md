# AI Music Hunter

結合生成式 AI、音樂資料庫與 LINE Bot 的音樂查詢工具，並透過 MUlab 網站整合專輯推薦、個人音樂收藏及音樂知識。

## 使用入口

- [MUlab 主網站](https://shyluck-l.github.io/Music-Hunter-LineBot/)
- [AI Music Hunter 使用說明](https://shyluck-l.github.io/Music-Hunter-LineBot/linebot/)
- [Music Hunter LINE Bot](https://lin.ee/sPpXLVu)

## 主要功能

### Music Hunter LINE Bot

- 歌曲、歌手及專輯搜尋
- 自然語言查詢與歌詞片段尋歌
- 專輯資訊、曲目列表、不同發行版本及 Bonus Tracks 比較
- BPM、調性（Key）、拍號、歌曲背景及歌詞解讀
- 歌詞翻譯（依資料來源及使用權限提供）
- 唱片購買搜尋連結
- 快速回覆、候選選擇與重新查詢

### MUlab

- [AI Music Hunter](https://shyluck-l.github.io/Music-Hunter-LineBot/linebot/)：LINE Bot 介紹、加好友與使用說明。
- [隨機專輯推薦](https://shyluck-l.github.io/Music-Hunter-LineBot/discovery/)：依地區、發行時間及曲風探索近期熱門專輯。
- [MU 的專輯收藏廊](https://shyluck-l.github.io/my-album-collection/)：個人收藏、曲目資訊與聆聽心得。
- [MU 音樂知識補給站](https://shyluck-l.github.io/music-audio-wiki/)：音樂及音訊相關知識。

## 使用技術與資料來源

- Python、Flask、LINE Messaging API、Render
- HTML、CSS、JavaScript、GitHub Pages、GitHub Actions
- MusicBrainz、Gemini、Tavily、LRCLIB、Apple Music RSS

## 注意事項

- LINE Bot 若長時間未使用，Render 服務可能需要時間重新啟動，請耐心等候。
- 部分功能需查詢外部 API，可能遇到資料不足、限流、暫時錯誤或回覆延遲。
- 若查詢尚未完成，請勿連續重複發送相同指令，可稍後輸入「查看上次結果」；若想重新查詢，可輸入 `/0` 清除目前的對話狀態。
- 歌曲、專輯版本、BPM、調性及翻譯等資料僅供參考，可能因來源或錄音版本而有所差異。
- 歌詞功能依資料來源及使用權限提供；購買連結不代表實際庫存、價格或版本保證。
- 隨機專輯推薦來自公開熱門榜單，並非個人化 AI 推薦；榜單資料或網站更新可能因外部服務及部署狀態而延遲。
