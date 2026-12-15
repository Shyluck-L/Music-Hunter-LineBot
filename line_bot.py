
import os, re, json, time, threading
from urllib.parse import urlencode
import requests
from flask import Flask, request, abort
from dotenv import load_dotenv
from linebot.v3 import WebhookHandler
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.webhooks import MessageEvent, TextMessageContent
from linebot.v3.messaging import Configuration, ApiClient, MessagingApi, ReplyMessageRequest, PushMessageRequest, TextMessage, FlexMessage, FlexContainer
from app import search as music_search, parse as music_parse, album_context, bonus_result, norm, credit

load_dotenv()
SECRET, TOKEN = os.getenv('LINE_CHANNEL_SECRET'), os.getenv('LINE_CHANNEL_ACCESS_TOKEN')
if not SECRET or not TOKEN: raise ValueError('請設定 LINE_CHANNEL_SECRET 和 LINE_CHANNEL_ACCESS_TOKEN')
app = Flask(__name__)
handler = WebhookHandler(SECRET)
config = Configuration(access_token=TOKEN)
http = requests.Session()
state, state_lock, user_locks, user_locks_lock = {}, threading.Lock(), {}, threading.Lock()
cover_cache, cover_lock = {}, threading.Lock()


def user_lock(uid):
    with user_locks_lock:
        if uid not in user_locks: user_locks[uid] = threading.Lock()
        return user_locks[uid]


def save_state(uid, artist='', album='', song=''):
    if not (artist or album or song): return
    with state_lock:
        old = state.get(uid, {})
        state[uid] = {'artist': artist or old.get('artist',''), 'album': album or old.get('album',''), 'song': song or old.get('song',''), 'time': time.time()}
        if len(state) > 500: state.clear()


def get_state(uid):
    with state_lock:
        s = state.get(uid)
        return dict(s) if s and time.time()-s['time'] < 1800 else {}


def with_context(text, uid):
    s = get_state(uid)
    if not s: return text
    lower, album = norm(text), norm(s.get('album',''))
    refer = any(x in text for x in ('這張','那張','這首','那首','它的','剛剛','上一首','上一張','第一個提到'))
    if album and len(album) >= 5 and (album in lower or (album.endswith('s') and album[:-1] in lower)): refer = True
    if not refer: return text
    return f'使用者問題：{text}\n對話參考：上一輪歌手 {s.get("artist") or "未指定"}，專輯 {s.get("album") or "未指定"}，歌曲 {s.get("song") or "未指定"}。若本次明確指定新歌手或新專輯，以本次為準。'


def clean_text(text):
    text = re.sub(r'\[([^\]]+)\]\(https?://(?:musicbrainz\.org|coverartarchive\.org)/[^)]+\)', r'\1', text, flags=re.I)
    text = re.sub(r'\[([^\]]+)\]\((https?://[^)]+)\)', lambda m: f'{m.group(1)}：{m.group(2)}', text)
    text = re.sub(r'(?m)^#{1,6}\s*', '', text)
    text = re.sub(r'\*\*(.*?)\*\*', r'\1', text)
    text = re.sub(r'(?m)^\s*[-*]\s+', '• ', text)
    return re.sub(r'\n{3,}', '\n\n', text).strip()


def text_messages(text, limit=4300):
    chunks, current = [], ''
    for line in text.splitlines(keepends=True):
        if len(current)+len(line)>limit and current: chunks.append(current.strip()); current=''
        while len(line)>limit: chunks.append(line[:limit]); line=line[limit:]
        current += line
    if current.strip(): chunks.append(current.strip())
    if len(chunks)>3: chunks=chunks[:3]; chunks[-1]=chunks[-1][:limit-20]+'\n（後續省略）'
    return [TextMessage(text=c) for c in chunks] or [TextMessage(text='暫時沒有結果。')]


def reply(token, text):
    with ApiClient(config) as api:
        MessagingApi(api).reply_message(ReplyMessageRequest(reply_token=token, messages=[TextMessage(text=text[:5000])]))


def push(uid, messages):
    with ApiClient(config) as api:
        MessagingApi(api).push_message(PushMessageRequest(to=uid, messages=messages[:5]))


def shop_url(album, artist, name):
    if name == '5music': return 'https://www.google.com/search?' + urlencode({'q':f'site:5music.com.tw/CDList-c.asp "{album}" "{artist}"'})
    return 'https://shopee.tw/search?' + urlencode({'keyword':' '.join(x for x in (artist,album) if x)})


def cover_url(gid):
    if not gid: return None
    with cover_lock:
        item = cover_cache.get(gid)
        if item and time.time()-item[0] < 7200: return item[1]
    result = None
    try:
        with http.get(f'https://coverartarchive.org/release-group/{gid}/front-500', timeout=7, stream=True) as r:
            if r.ok and r.url.startswith('https://') and r.headers.get('Content-Type','').startswith('image/'):
                result = r.url
    except requests.RequestException: pass
    with cover_lock: cover_cache[gid]=(time.time(),result)
    return result


def node(text, bold=False, size='sm', color='#555555'):
    return {'type':'text','text':str(text)[:2500],'wrap':True,'size':size,'weight':'bold' if bold else 'regular','color':color}


def card(title, artist='', gid='', date='', sections=None, purchase=False):
    contents=[node(title,True,'xl','#202020')]
    if artist or date: contents.append(node(artist+((' · '+date) if date else ''),False,'sm','#777777'))
    for heading,detail in (sections or []):
        contents.extend([{'type':'separator','margin':'md'},node(heading,True,'sm','#303030'),node(detail)])
    bubble={'type':'bubble','size':'mega','body':{'type':'box','layout':'vertical','spacing':'sm','contents':contents}}
    image=cover_url(gid)
    if image: bubble['hero']={'type':'image','url':image,'size':'full','aspectRatio':'1:1','aspectMode':'cover'}
    buttons=[]
    if purchase: buttons=[('五大唱片',shop_url(title,artist,'5music')),('蝦皮搜尋',shop_url(title,artist,'shopee'))]
    if gid: buttons.append(('專輯資料來源',f'https://musicbrainz.org/release-group/{gid}'))
    if buttons:
        bubble['footer']={'type':'box','layout':'vertical','spacing':'sm','contents':[
            {'type':'button','style':'primary' if i==0 else 'secondary','height':'sm','color':'#344C70' if i==0 else '#E7EBF1','action':{'type':'uri','label':name,'uri':url}}
            for i,(name,url) in enumerate(buttons[:3])]}
    return FlexMessage(alt_text=f'Music Hunter｜{title} — {artist}'[:400], contents=FlexContainer.from_json(json.dumps(bubble,ensure_ascii=False)))


def fetch_album(album, artist, want_editions=True):
    last=(None,[],[],'資料暫時無法讀取',False)
    for attempt in range(2):
        result=album_context(album,artist,{'left':9},want_editions)
        group,releases,related,err,truncated=result
        last=result
        if group and (not want_editions or not err): return result
        if err and ('HTTP 503' in err or 'HTTP 429' in err or 'HTTP 502' in err or 'HTTP 504' in err):
            if attempt==0: time.sleep(2); continue
        break
    return last


def edition_card(album, artist):
    group,releases,related,err,truncated=fetch_album(album,artist)
    if not group or err: return None, err or '找不到符合的專輯'
    name,singer,date=group['title'],credit(group),group.get('first-release-date','')
    def info(r): return norm(r.get('title','')+' '+r.get('note',''))
    def video(r): return bool(re.search(r'bonus videos?|music videos?|dvd|blu.?ray|video edition|visual album',info(r)+' '+str(r.get('formats',[])).lower()))
    def special(r): return bool(re.search(r'sped.?up|slowed|reverb|instrumental|karaoke|isolated vocals|nightcore',info(r)))
    def deluxe(r): return bool(re.search(r'\bdeluxe\b|\bexpanded\b',info(r)))
    def anniversary(r): return bool(re.search(r'anniversary|ten years on|\b\d+(?:st|nd|rd|th)\b',info(r)))
    pool=[r for r in releases if r.get('count',0)>0 and not video(r) and not special(r)]
    standards=[r for r in pool if not deluxe(r) and not anniversary(r)]
    base=min((r['count'] for r in standards),default=0)
    dels=[r for r in pool if deluxe(r) and (not base or r['count']>base)]
    def rank(r):
        return (not r.get('official',False),not bool(set(r.get('media',set()))&{'CD','黑膠'}),bool(re.search(r'clean|dolby atmos|signed|exclusive|alternate cover',info(r))),r['count'],r.get('date') or '9999')
    rows=[]
    if base: rows.append(('Standard 一般版',f'{base} 首 · 代表發行紀錄'))
    if dels:
        pick=sorted(dels,key=rank)[0]
        rows.append(('Deluxe／Expanded',f'{pick["count"]} 首 · {pick["title"]}'+(f'（{pick["note"]}）' if pick.get('note') else '')))
    else: rows.append(('Deluxe／Expanded','目前未確認可比較的延伸版本'))
    ann=[r for r in pool if anniversary(r)]
    if ann: rows.append(('紀念版本',sorted(ann,key=lambda r:r.get('date') or '',reverse=True)[0]['title']))
    cd=sum('CD' in r.get('media',set()) for r in releases)
    vinyl=sum('黑膠' in r.get('media',set()) for r in releases)
    rows.append(('實體發行紀錄',f'CD {cd} 筆 · 黑膠 {vinyl} 筆（不是庫存數）'))
    rows.append(('版本提醒','封面、混音與影音版本可能有獨立紀錄，不一定增加新歌曲。'))
    if truncated: rows.append(('資料限制','MusicBrainz 的發行紀錄可能尚未完整載入。'))
    return card(name,singer,group['id'],date,rows,True),None


def bonus_card_from_result(answer, album, artist, gid=''):
    text=clean_text(answer)
    def field(pattern):
        m=re.search(pattern,text,re.I|re.M)
        return m.group(1).strip() if m else ''
    base=field(r'^原版\s*[：:]\s*(.+)$')
    extended=field(r'^比較版本\s*[：:]\s*(.+)$')
    if base and extended:
        x=re.search(r'[（(]\s*(\d+)\s*首',base)
        y=re.search(r'[（(]\s*(\d+)\s*首',extended)
        if x and y:
            added=field(r'^新增或不同曲目\s*[（(]\d+[）)]\s*[：:]\s*(.+)$')
            remix=field(r'^Remix\s*[/／]\s*特殊音軌\s*[（(]\d+[）)]\s*[：:]\s*(.+)$')
            rows=[('Original 原版',f'{x.group(1)} 首 · {base.split("（")[0].strip()}'),('比較版本',f'{y.group(1)} 首 · {extended.split("（")[0].strip()}')]
            def tracks(v): return [t.strip(' `•*-') for t in re.split(r'\s*[、·•]\s*',v) if t.strip(' `•*-')]
            if added: rows.append(('新增或不同曲目','\n'.join('• '+t for t in tracks(added))))
            if remix: rows.append(('Remix／特殊音軌','\n'.join('• '+t for t in tracks(remix))))
            if added or remix:
                rows.append(('資料說明','MusicBrainz 版本曲目差異，不等於官方 Bonus Tracks 認證。'))
                return card(album,artist,gid,sections=rows)
    if '目前未找到可信' in text or '未確認有全新歌曲' in text:
        rows=[('查詢結果','目前沒有找到可以可靠確認的新增歌曲版本。'),('提醒','這不代表官方從未推出其他版本；請以實際發行曲目表為準。')]
        return card(album,artist,gid,sections=rows)
    rows=[('查詢狀態','已找到專輯，但暫時無法可靠取得或比對版本曲目。'),('提醒','這不是「沒有 Bonus Tracks」的結論，請稍後重新查詢。')]
    return card(album,artist,gid,sections=rows)


def answer_context(parsed, answer):
    singer,album,song=parsed.get('artist',''),parsed.get('album',''),parsed.get('song','')
    plain=clean_text(answer)
    m=re.search(r'^所屬專輯／EP\s*[：:]\s*([^（\n]+)',plain,re.M)
    if m: album=m.group(1).strip()
    m=re.search(r'(?m)^\s*•\s*.+?\s+[—–]\s+(.+?)\s*[：:]\s*([^（\n]+)',plain)
    if m: singer=singer or m.group(1).strip(); album=album or m.group(2).strip()
    m=re.search(r'^歌手\s*[：:]\s*([^\n·]+)',plain,re.M)
    if m: singer=m.group(1).strip()
    return singer,album,song


def temporary_error(uid, album='', artist='', gid=''):
    push(uid,[card(album or 'Music Hunter',artist,gid,sections=[('資料來源暫時無法回應','MusicBrainz 目前沒有成功回傳資料，並不代表專輯不存在。'),('建議','稍後重新送出同一個問題即可。')])])


def process(uid, raw):
    with user_lock(uid):
        try:
            query=with_context(raw,uid)
            p=music_parse(query)
            intent=p.get('intent','')
            if intent=='edition_lookup' and p.get('album'):
                result,err=edition_card(p['album'],p.get('artist',''))
                if result:
                    push(uid,[result]); save_state(uid,p.get('artist',''),p['album'],p.get('song','')); return
                if err and ('HTTP ' in err or '連線' in err or '額度' in err):
                    temporary_error(uid,p['album'],p.get('artist','')); return
            if intent=='bonus_lookup' and p.get('album'):
                group,releases,related,err,truncated=fetch_album(p['album'],p.get('artist',''))
                if not group or err:
                    if err and ('HTTP ' in err or '連線' in err or '額度' in err): temporary_error(uid,p['album'],p.get('artist',''),group['id'] if group else '')
                    else: push(uid,text_messages('目前無法確認這張專輯，請檢查歌手及專輯名稱。'))
                    return
                result=bonus_result(group,releases,related,{'left':12})
                message=bonus_card_from_result(result,group['title'],credit(group),group['id'])
                push(uid,[message]); save_state(uid,credit(group),group['title']); return
            answer,debug=music_search(query)
            singer,album,song=answer_context(p,answer)
            bad=any(x in answer for x in ('找不到專輯','暫時無法確認','請提供專輯','搜尋時發生問題','HTTP 503'))
            if not bad and (album or song): save_state(uid,singer,album,song)
            if intent=='purchase_lookup' and album:
                group,_,_,err,_=fetch_album(album,singer,False)
                if group:
                    push(uid,[card(group['title'],credit(group),group['id'],group.get('first-release-date',''),[('購買提醒','按鈕開啟商店搜尋結果，不代表已確認價格、版本或現貨。')],True)]); return
                if err and 'HTTP ' in err:
                    temporary_error(uid,album,singer); return
            push(uid,text_messages('🎵 Music Hunter\n\n'+clean_text(answer)))
        except Exception:
            app.logger.exception('Music Hunter 搜尋失敗')
            try: push(uid,[TextMessage(text='搜尋暫時發生問題，請稍後再試。')])
            except Exception: app.logger.exception('無法傳送錯誤訊息')


@app.route('/',methods=['GET'])
def home(): return 'Music Hunter LINE Bot is running!'


@app.route('/callback',methods=['POST'])
def callback():
    try: handler.handle(request.get_data(as_text=True),request.headers.get('X-Line-Signature',''))
    except InvalidSignatureError: abort(400)
    return 'OK',200


@handler.add(MessageEvent,message=TextMessageContent)
def on_message(event):
    raw=(event.message.text or '').strip()
    if not raw: return
    uid=getattr(event.source,'user_id',None)
    if not uid: reply(event.reply_token,'請在與 Music Hunter 的一對一聊天室查詢。'); return
    if norm(raw) in ('help','幫助','使用說明'):
        reply(event.reply_token,'🎵 Music Hunter\n\n試著輸入：\n• 34+35 是誰的歌？\n• 那張專輯有哪些版本？\n• eternal sunshine 有 Bonus Tracks 嗎？\n• Positions CD 哪裡買？'); return
    reply(event.reply_token,'🎵 Music Hunter\n正在搜尋音樂資料，完成後會傳送結果。')
    threading.Thread(target=process,args=(uid,raw),daemon=True).start()


if __name__=='__main__': app.run(host='0.0.0.0',port=int(os.getenv('PORT',5000)))
