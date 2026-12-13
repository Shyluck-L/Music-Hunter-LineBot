
import os, re, json, time, threading
from urllib.parse import urlencode
import requests
from flask import Flask, request, abort
from dotenv import load_dotenv
from linebot.v3 import WebhookHandler
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.webhooks import MessageEvent, TextMessageContent
from linebot.v3.messaging import Configuration, ApiClient, MessagingApi, ReplyMessageRequest, PushMessageRequest, TextMessage, FlexMessage, FlexContainer
from app import search as music_search, parse as music_parse, album_context, norm

load_dotenv()
SECRET, TOKEN = os.getenv('LINE_CHANNEL_SECRET'), os.getenv('LINE_CHANNEL_ACCESS_TOKEN')
if not SECRET or not TOKEN: raise ValueError('請在環境變數設定 LINE_CHANNEL_SECRET 和 LINE_CHANNEL_ACCESS_TOKEN')
app = Flask(__name__)
handler = WebhookHandler(SECRET)
config = Configuration(access_token=TOKEN)
http = requests.Session()
state, state_lock = {}, threading.Lock()
STATE_TTL = 1800


def save_state(uid, artist='', album='', song=''):
    if not (album or song): return
    with state_lock:
        old = state.get(uid, {})
        state[uid] = {'artist': artist or old.get('artist',''), 'album': album or old.get('album',''), 'song': song or old.get('song',''), 'time': time.time()}
        if len(state)>500: state.clear()


def last_state(uid):
    with state_lock:
        s = state.get(uid)
        return dict(s) if s and time.time()-s['time']<STATE_TTL else {}


def followup_query(text, uid):
    s = last_state(uid)
    if not s: return text
    lower = norm(text)
    # 明確出現新歌手時不沿用舊專輯；只補充指代與近似專輯名稱。
    references = ('這張', '那張', '這首', '那首', '它的', '這個專輯', '那個專輯', '這專輯')
    related = any(x in text for x in references)
    album = norm(s.get('album',''))
    if album and len(album)>=5 and (album in lower or album.rstrip('s') in lower): related = True
    if not related: return text
    # 如上一輪是 Positions，本輪寫 Position，可優先沿用已確認的完整專輯名。
    if album.endswith('s') and album not in lower and album[:-1] in lower:
        text = re.sub(re.escape(album[:-1]), s['album'], text, count=1, flags=re.I)
    artist = s.get('artist','')
    if artist and norm(artist) not in lower and re.search(r'\b(?:billie eilish|ariana grande|troye sivan|lorde|addison rae)\b',lower): return text
    return f'{text}\n參考前一輪對話：歌手 {artist or "未指定"}，專輯 {s.get("album") or "未指定"}，歌曲 {s.get("song") or "未指定"}。請以本輪明確提到的資訊為優先。'


def clean_text(text):
    text = re.sub(r'\[([^\]]+)\]\(https?://(?:musicbrainz\.org|coverartarchive\.org)/[^)]+\)', '', text, flags=re.I)
    text = re.sub(r'\[([^\]]+)\]\((https?://[^)]+)\)',lambda m: f'{m.group(1)}：{m.group(2)}',text)
    text = re.sub(r'(?m)^#{1,6}\s*','',text)
    text = re.sub(r'\*\*(.*?)\*\*',r'\1',text)
    text = re.sub(r'(?m)^\s*[-*]\s+','• ',text)
    text = re.sub(r'(?m)^---+\s*$','',text)
    text = re.sub(r'\n{3,}','\n\n',text)
    return text.strip()


def text_parts(text, limit=4500):
    lines, parts, cur = text.splitlines(keepends=True), [], ''
    for line in lines:
        if len(cur)+len(line)>limit and cur: parts.append(cur.strip()); cur=''
        while len(line)>limit: parts.append(line[:limit]); line=line[limit:]
        cur += line
    if cur.strip(): parts.append(cur.strip())
    if len(parts)>3: parts=parts[:3]; parts[-1]=parts[-1][:limit-30]+'\n（後續內容省略）'
    return [TextMessage(text=p) for p in parts] or [TextMessage(text='暫時沒有結果')]


def line_reply(token, message):
    with ApiClient(config) as api:
        MessagingApi(api).reply_message(ReplyMessageRequest(reply_token=token,messages=[TextMessage(text=message[:5000])]))


def line_push(uid, messages):
    with ApiClient(config) as api:
        MessagingApi(api).push_message(PushMessageRequest(to=uid,messages=messages[:5]))


def url_shop(album, artist, shop):
    key = ' '.join(x for x in (artist, album) if x)
    if shop=='5music': return 'https://www.google.com/search?'+urlencode({'q':f'site:5music.com.tw/CDList-c.asp "{album}" "{artist}"'})
    return 'https://shopee.tw/search?'+urlencode({'keyword':key})


def image_for(gid):
    if not gid: return None
    url=f'https://coverartarchive.org/release-group/{gid}/front-500'
    try:
        with http.get(url,timeout=7,stream=True,allow_redirects=True) as r:
            if r.status_code==200 and r.headers.get('content-type','').startswith('image/') and r.url.startswith('https://'):
                return r.url
    except requests.RequestException: pass
    return None


def detail_line(text, weight='regular', color='#555555', size='sm'):
    return {'type':'text','text':str(text)[:450],'wrap':True,'size':size,'weight':weight,'color':color}


def album_card(title, artist, date='', gid='', body=None, purchase=False):
    elements=[detail_line(title,'bold','#202020','xl'),detail_line(artist+((' · '+date) if date else ''),'regular','#777777','sm')]
    for heading, detail in (body or []):
        elements.append({'type':'separator','margin':'md'})
        elements.append(detail_line(heading,'bold','#333333'))
        elements.append(detail_line(detail,'regular','#666666'))
    bubble={'type':'bubble','size':'mega','body':{'type':'box','layout':'vertical','spacing':'sm','contents':elements}}
    img=image_for(gid)
    if img: bubble['hero']={'type':'image','url':img,'size':'full','aspectRatio':'1:1','aspectMode':'cover'}
    actions=[]
    if purchase:
        actions=[('五大唱片',url_shop(title,artist,'5music')),('蝦皮搜尋',url_shop(title,artist,'shopee'))]
    if gid: actions.append(('專輯資料來源',f'https://musicbrainz.org/release-group/{gid}'))
    if actions:
        bubble['footer']={'type':'box','layout':'vertical','spacing':'sm','contents':[
            {'type':'button','height':'sm','style':'primary' if i==0 else 'secondary','color':'#334B6E' if i==0 else '#E9EDF3','action':{'type':'uri','label':name,'uri':url}}
            for i,(name,url) in enumerate(actions[:3])
        ]}
    return FlexMessage(alt_text=f'Music Hunter｜{title} — {artist}',contents=FlexContainer.from_json(json.dumps(bubble,ensure_ascii=False)))


def edition_summary(album, artist, kind='general'):
    budget={'left':5}
    g, releases, related, err, truncated=album_context(album,artist,budget,True)
    if not g: return None, f'目前無法確認《{album}》的發行版本。'
    title, singer=g['title'],artist or g.get('artist-credit',[{}])[0].get('name','')
    date=g.get('first-release-date','')
    standard=[r for r in releases if r.get('count',0)>0 and not re.search(r'deluxe|expanded|anniversary|sped.up|slowed|reverb',r['title']+' '+r['note'],re.I)]
    deluxe=[r for r in releases if re.search(r'\bdeluxe\b|\bexpanded\b',r['title']+' '+r['note'],re.I) and not re.search(r'sped.up|slowed|reverb|isolated|instrumental',r['title']+' '+r['note'],re.I)]
    anniversaries=[r for r in releases if re.search(r'anniversary|ten years on|\b\d+(?:st|nd|rd|th)\b',r['title']+' '+r['note'],re.I)]
    cds=[r for r in releases if 'CD' in r['media']]
    vinyls=[r for r in releases if '黑膠' in r['media']]
    body=[]
    if standard:
        n=min(r['count'] for r in standard)
        body.append(('Standard 一般版',f'{n} 首曲目（代表發行版本）'))
    if deluxe:
        r=sorted(deluxe,key=lambda r:(-r['count'],r['date'] or '9999'))[0]
        body.append(('Deluxe／Expanded',f"{r['count']} 首 · {r['title']}"))
    if anniversaries:
        r=sorted(anniversaries,key=lambda r:r['date'] or '',reverse=True)[0]
        body.append(('紀念版本',f"{r['title']}（{r['note'] or r['date'] or '日期未註明'}）"))
    body.append(('實體發行紀錄',f'CD {len(cds)} 筆 · 黑膠 {len(vinyls)} 筆（非庫存數）'))
    if kind=='general':
        body.append(('收藏提醒','不同封面、顏色及混音可能形成多筆資料，不代表每筆都有不同歌曲。'))
    if truncated: body.append(('資料限制','MusicBrainz 此次結果可能未包含所有發行版本。'))
    if err: body.append(('資料限制','部分發行資料暫時無法讀取。'))
    return album_card(title,singer,date,g['id'],body,True),None


def context_from_answer(parsed, answer):
    artist=parsed.get('artist','')
    album=parsed.get('album','')
    song=parsed.get('song','')
    # 歌詞或歌曲搜尋時，從已驗證的回覆選取專輯；不從使用者原始猜測中推定。
    match=re.search(r'(?:所屬專輯／EP：|所屬專輯：)\s*([^\n（]+)',answer)
    if match: album=match.group(1).strip(' *')
    if not album:
        m=re.search(r'(?m)^\s*(?:\d+\.|[-•])?\s*(?:\*\*)?[^\n—]+\s+[—–-]\s+([^：\n]+)：([^（\n]+)',answer)
        if m: artist=artist or m.group(1).strip(' *'); album=m.group(2).strip(' *')
    if not artist:
        m=re.search(r'歌手：\s*([^\n·]+)',answer)
        if m: artist=m.group(1).strip()
        else:
            m=re.search(r'\*\*([^\n*]+)\s+[—–]\s+([^\n*]+)\*\*',answer)
            if m: artist=m.group(2).strip(); song=song or m.group(1).strip()
    return artist,album,song


def process(uid, raw):
    try:
        query=followup_query(raw,uid)
        p=music_parse(query)
        if p['intent']=='edition_lookup' and p.get('album'):
            card,err=edition_summary(p['album'],p.get('artist',''))
            if card:
                try: line_push(uid,[card])
                except Exception:
                    app.logger.exception('版本卡片傳送失敗，改用純文字')
                    line_push(uid,text_parts(f'🎵 {p["album"]} — {p.get("artist","")}\n發行版本請參考 MusicBrainz： https://musicbrainz.org/search?query='+p['album']+'&type=releasegroup'))
                save_state(uid,p.get('artist',''),p['album'],p.get('song','')); return
            line_push(uid,text_parts(err)); return
        answer,debug=music_search(query)
        artist,album,song=context_from_answer(p,answer)
        # 不用解析得到的錯誤專輯更新短期記憶。
        if album and ('暫時無法' not in answer or '### ' in answer): save_state(uid,artist,album,song)
        clean=clean_text(answer)
        if p['intent']=='purchase_lookup' and album:
            budget={'left':2}
            group,_,_,_,_=album_context(album,artist,budget,False)
            if group:
                b=[('首次發行',group.get('first-release-date') or '未知'),('購買資訊','以下連結為搜尋結果，尚未核實商品庫存及新舊狀態。')]
                try:
                    line_push(uid,[album_card(group['title'],artist or group.get('artist-credit',[{}])[0].get('name',''),group.get('first-release-date',''),group['id'],b,True)])
                    return
                except Exception: app.logger.exception('購買卡片傳送失敗，改用文字結果')
        line_push(uid,text_parts('🎵 Music Hunter\n\n'+clean))
    except Exception as e:
        app.logger.exception('搜尋或 Flex 回覆失敗：%s',e)
        try: line_push(uid,[TextMessage(text='這次搜尋暫時失敗，請稍後再試。')])
        except Exception: app.logger.exception('錯誤訊息傳送失敗')


@app.route('/',methods=['GET'])
def home(): return 'Music Hunter LINE Bot is running!'


@app.route('/callback',methods=['POST'])
def callback():
    signature=request.headers.get('X-Line-Signature','')
    try: handler.handle(request.get_data(as_text=True),signature)
    except InvalidSignatureError: abort(400)
    return 'OK',200


@handler.add(MessageEvent,message=TextMessageContent)
def on_text(event):
    raw=(event.message.text or '').strip()
    if not raw: return
    uid=getattr(event.source,'user_id',None)
    if not uid:
        line_reply(event.reply_token,'目前請在與 Music Hunter 的一對一聊天室使用搜尋。'); return
    if norm(raw) in ('help','幫助','使用說明'):
        line_reply(event.reply_token,'🎵 Music Hunter\n\n可以問：\n• 34+35 是誰的歌？\n• 那張專輯有哪些版本？\n• eternal sunshine 有 Bonus Tracks 嗎？\n• Pure Heroine CD 哪裡買？\n• 輸入一句歌詞找歌'); return
    line_reply(event.reply_token,'🎵 Music Hunter\n正在搜尋音樂資料，完成後會傳送結果。')
    threading.Thread(target=process,args=(uid,raw),daemon=True).start()


if __name__=='__main__': app.run(host='0.0.0.0',port=int(os.getenv('PORT',5000)))
