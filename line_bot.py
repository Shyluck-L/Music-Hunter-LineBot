
import os, re, json, time, threading
from urllib.parse import urlencode
import requests
from flask import Flask, request, abort
from dotenv import load_dotenv
from linebot.v3 import WebhookHandler
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.webhooks import MessageEvent, TextMessageContent
from linebot.v3.messaging import Configuration, ApiClient, MessagingApi, ReplyMessageRequest, PushMessageRequest, TextMessage, FlexMessage, FlexContainer
from app import search as music_search, parse as music_parse, album_context, norm, credit

load_dotenv()
SECRET = os.getenv('LINE_CHANNEL_SECRET')
TOKEN = os.getenv('LINE_CHANNEL_ACCESS_TOKEN')
if not SECRET or not TOKEN: raise ValueError('請設定 LINE_CHANNEL_SECRET 與 LINE_CHANNEL_ACCESS_TOKEN')
app = Flask(__name__)
handler = WebhookHandler(SECRET)
config = Configuration(access_token=TOKEN)
http = requests.Session()
state, state_lock = {}, threading.Lock()


def save_state(uid, artist='', album='', song=''):
    if not artist and not album and not song: return
    with state_lock:
        old = state.get(uid, {})
        state[uid] = {'artist': artist or old.get('artist',''), 'album': album or old.get('album',''), 'song': song or old.get('song',''), 'at': time.time()}
        if len(state) > 500: state.clear()


def get_state(uid):
    with state_lock:
        s = state.get(uid)
        return dict(s) if s and time.time()-s['at'] < 1800 else {}


def with_context(text, uid):
    s = get_state(uid)
    if not s: return text
    low = norm(text)
    reference = any(x in text for x in ('這張','那張','這首','那首','它的','剛剛','上一首','上一張'))
    album = norm(s.get('album',''))
    if album and len(album) >= 5 and (album in low or (album.endswith('s') and album[:-1] in low)): reference = True
    if not reference: return text
    return f'使用者本次問題：{text}\n前一輪已查到的參考資訊：歌手 {s.get("artist") or "未知"}；專輯 {s.get("album") or "未知"}；歌曲 {s.get("song") or "未知"}。若本次有明確指定不同對象，請以本次為準。'


def clean_text(value):
    value = re.sub(r'\[([^\]]+)\]\(https?://(?:musicbrainz\.org|coverartarchive\.org)/[^)]+\)', r'\1', value, flags=re.I)
    value = re.sub(r'\[([^\]]+)\]\((https?://[^)]+)\)',lambda m:f'{m.group(1)}：{m.group(2)}',value)
    value = re.sub(r'(?m)^#{1,6}\s*','',value)
    value = re.sub(r'\*\*(.*?)\*\*',r'\1',value)
    value = re.sub(r'(?m)^\s*[-*]\s+','• ',value)
    return re.sub(r'\n{3,}','\n\n',value).strip()


def text_messages(text, limit=4300):
    chunks, current = [], ''
    for line in text.splitlines(keepends=True):
        if len(current)+len(line)>limit and current: chunks.append(current.strip()); current=''
        while len(line)>limit: chunks.append(line[:limit]); line=line[limit:]
        current += line
    if current.strip(): chunks.append(current.strip())
    if len(chunks)>3: chunks=chunks[:3]; chunks[-1]=chunks[-1][:limit-20]+'\n（部分內容省略）'
    return [TextMessage(text=x) for x in chunks] or [TextMessage(text='暫時沒有結果。')]


def reply(token, text):
    with ApiClient(config) as api:
        MessagingApi(api).reply_message(ReplyMessageRequest(reply_token=token,messages=[TextMessage(text=text[:5000])]))


def push(uid, messages):
    with ApiClient(config) as api:
        MessagingApi(api).push_message(PushMessageRequest(to=uid,messages=messages[:5]))


def shopping_url(album, artist, shop):
    key = ' '.join(x for x in (artist,album) if x)
    if shop=='5music': return 'https://www.google.com/search?'+urlencode({'q':f'site:5music.com.tw/CDList-c.asp "{album}" "{artist}"'})
    return 'https://shopee.tw/search?'+urlencode({'keyword':key})


def cover_url(gid):
    if not gid: return None
    try:
        with http.get(f'https://coverartarchive.org/release-group/{gid}/front-500',timeout=7,stream=True) as r:
            if r.ok and r.headers.get('content-type','').startswith('image/') and r.url.startswith('https://'): return r.url
    except requests.RequestException: pass
    return None


def text_node(text, size='sm', bold=False, color='#555555'):
    return {'type':'text','text':str(text)[:2500],'wrap':True,'size':size,'weight':'bold' if bold else 'regular','color':color}


def card(title, artist, gid='', date='', sections=None, purchase=False):
    content=[text_node(title,'xl',True,'#202020'),text_node(artist+((' · '+date) if date else ''),'sm',False,'#777777')]
    for heading,detail in (sections or []):
        content.extend([{'type':'separator','margin':'md'},text_node(heading,'sm',True,'#303030'),text_node(detail,'sm',False,'#555555')])
    bubble={'type':'bubble','size':'mega','body':{'type':'box','layout':'vertical','spacing':'sm','contents':content}}
    image=cover_url(gid)
    if image: bubble['hero']={'type':'image','url':image,'size':'full','aspectRatio':'1:1','aspectMode':'cover'}
    buttons=[]
    if purchase: buttons=[('五大唱片',shopping_url(title,artist,'5music')),('蝦皮搜尋',shopping_url(title,artist,'shopee'))]
    if gid: buttons.append(('專輯資料來源',f'https://musicbrainz.org/release-group/{gid}'))
    if buttons:
        bubble['footer']={'type':'box','layout':'vertical','spacing':'sm','contents':[{'type':'button','style':'primary' if i==0 else 'secondary','height':'sm','color':'#344C70' if i==0 else '#E7EBF1','action':{'type':'uri','label':name,'uri':url}} for i,(name,url) in enumerate(buttons[:3])]}
    return FlexMessage(alt_text=f'Music Hunter｜{title} — {artist}'[:400],contents=FlexContainer.from_json(json.dumps(bubble,ensure_ascii=False)))


def editions_card(album,artist):
    group,releases,related,err,truncated=album_context(album,artist,{'left':7},True)
    if not group: return None
    name,singer,date=group['title'],credit(group),group.get('first-release-date','')
    def label(r): return norm(r.get('title','')+' '+r.get('note',''))
    def video(r): return bool(re.search(r'bonus videos?|music videos?|dvd|blu.?ray|video edition|visual album',label(r)+' '+str(r.get('formats',[])).lower()))
    def strange(r): return bool(re.search(r'sped.?up|slowed|reverb|instrumental|karaoke|isolated vocals|nightcore',label(r)))
    def deluxe(r): return bool(re.search(r'\bdeluxe\b|\bexpanded\b',label(r)))
    def anniversary(r): return bool(re.search(r'anniversary|ten years on|\b\d+(?:st|nd|rd|th)\b',label(r)))
    pool=[r for r in releases if r.get('count',0)>0 and not video(r) and not strange(r)]
    standards=[r for r in pool if not deluxe(r) and not anniversary(r)]
    base=min((r['count'] for r in standards),default=0)
    deluxe_pool=[r for r in pool if deluxe(r) and (not base or r['count']>base)]
    def rank(r):
        info=label(r); media=r.get('media',set())
        return (not r.get('official',False),not bool(set(media)&{'CD','黑膠'}),bool(re.search(r'clean|dolby atmos|signed|exclusive|alternate cover|alt cover',info)),r['count'],r.get('date') or '9999')
    sections=[]
    if base: sections.append(('Standard 一般版',f'{base} 首 · 代表發行紀錄'))
    if deluxe_pool:
        pick=sorted(deluxe_pool,key=rank)[0]
        sections.append(('Deluxe／Expanded',f'{pick["count"]} 首 · {pick["title"]}'+(f'（{pick["note"]}）' if pick.get('note') else '')))
    else: sections.append(('Deluxe／Expanded','目前未確認適合比較的版本'))
    anniversaries=[r for r in pool if anniversary(r)]
    if anniversaries: sections.append(('紀念版本',sorted(anniversaries,key=lambda r:r.get('date') or '',reverse=True)[0]['title']))
    cd=sum('CD' in r.get('media',set()) for r in releases)
    vinyl=sum('黑膠' in r.get('media',set()) for r in releases)
    sections.append(('實體發行紀錄',f'CD {cd} 筆 · 黑膠 {vinyl} 筆（不是庫存數）'))
    sections.append(('版本提醒','不同封面、混音及影音版本可能有獨立紀錄，不一定增加新歌曲。'))
    if err or truncated: sections.append(('資料限制','目前讀取到的發行紀錄可能不完整。'))
    return card(name,singer,group['id'],date,sections,True)


def bonus_card(answer,album,artist):
    plain=clean_text(answer)
    def field(pattern):
        m=re.search(pattern,plain,re.I|re.M)
        return m.group(1).strip() if m else ''
    original=field(r'^原版\s*[：:]\s*(.+)$')
    extended=field(r'^比較版本\s*[：:]\s*(.+)$')
    if not original or not extended: return None
    a=re.search(r'[（(]\s*(\d+)\s*首',original)
    b=re.search(r'[（(]\s*(\d+)\s*首',extended)
    if not a or not b: return None
    new=field(r'^新增或不同曲目\s*[（(]\d+[）)]\s*[：:]\s*(.+)$')
    alt=field(r'^Remix\s*[/／]\s*特殊音軌\s*[（(]\d+[）)]\s*[：:]\s*(.+)$')
    no_new='新增歌曲： 未確認有全新歌曲' in plain
    if not new and not alt and not no_new: return None
    sections=[('Original 原版',a.group(1)+' 首 · '+original.split('（')[0].strip()),('比較版本',b.group(1)+' 首 · '+extended.split('（')[0].strip())]
    def tracks(s): return [t.strip(' `•*-') for t in re.split(r'\s*[、·•]\s*',s) if t.strip(' `•*-')]
    if new: sections.append(('新增或不同曲目','\n'.join('• '+x for x in tracks(new))))
    if alt: sections.append(('Remix／特殊音軌','\n'.join('• '+x for x in tracks(alt))))
    if no_new: sections.append(('新增歌曲','未確認有全新歌曲'))
    sections.append(('資料說明','這是 MusicBrainz 發行版本的曲目比較，不代表官方 Bonus Tracks 認證。'))
    match=re.search(r'musicbrainz\.org/release-group/([0-9a-f-]{36})',answer,re.I)
    gid=match.group(1) if match else ''
    return card(album,artist,gid,sections=sections)


def answer_context(parsed,answer):
    artist,album,song=parsed.get('artist',''),parsed.get('album',''),parsed.get('song','')
    plain=clean_text(answer)
    match=re.search(r'^所屬專輯／EP\s*[：:]\s*([^（\n]+)',plain,re.M)
    if match: album=match.group(1).strip()
    if not artist or not album:
        match=re.search(r'(?m)^\s*•\s*.+?\s+[—–]\s+(.+?)\s*[：:]\s*([^（\n]+)',plain)
        if match: artist=artist or match.group(1).strip(); album=album or match.group(2).strip()
    match=re.search(r'^歌手\s*[：:]\s*([^\n·]+)',plain,re.M)
    if match: artist=match.group(1).strip()
    return artist,album,song


def process(uid,raw):
    try:
        query=with_context(raw,uid)
        p=music_parse(query)
        if p['intent']=='edition_lookup' and p.get('album'):
            result=editions_card(p['album'],p.get('artist',''))
            if result:
                push(uid,[result]); save_state(uid,p.get('artist',''),p['album'],p.get('song','')); return
        answer,debug=music_search(query)
        artist,album,song=answer_context(p,answer)
        if not artist: artist=p.get('artist','')
        if not album: album=p.get('album','')
        unsuccessful=any(x in answer for x in ('找不到專輯','暫時無法確認','請提供專輯','搜尋時發生問題'))
        if not unsuccessful and (album or song): save_state(uid,artist,album,song)
        if p['intent']=='bonus_lookup' and album and artist:
            result=bonus_card(answer,album,artist)
            if result:
                try: push(uid,[result]); return
                except Exception: app.logger.exception('Bonus 卡片失敗，改用文字')
        if p['intent']=='purchase_lookup' and album:
            group,_,_,_,_=album_context(album,artist,{'left':3},False)
            if group:
                try:
                    push(uid,[card(group['title'],credit(group),group['id'],group.get('first-release-date',''),[('購買提醒','按鈕將開啟商店搜尋結果；不代表已確認現貨、價格或正確版本。')],True)]); return
                except Exception: app.logger.exception('購買卡片失敗，改用文字')
        push(uid,text_messages('🎵 Music Hunter\n\n'+clean_text(answer)))
    except Exception:
        app.logger.exception('Music Hunter 搜尋失敗')
        try: push(uid,[TextMessage(text='搜尋暫時發生問題，請稍後再試。')])
        except Exception: app.logger.exception('錯誤訊息也無法傳送')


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
    if not uid:
        reply(event.reply_token,'請先在 Music Hunter 的一對一聊天室使用搜尋功能。'); return
    if norm(raw) in ('help','幫助','使用說明'):
        reply(event.reply_token,'🎵 Music Hunter\n\n試著輸入：\n• 34+35 是誰的歌？\n• 那張專輯有哪些版本？\n• eternal sunshine 有 Bonus Tracks 嗎？\n• Positions CD 哪裡買？'); return
    reply(event.reply_token,'🎵 Music Hunter\n正在搜尋音樂資料，完成後會傳送結果。')
    threading.Thread(target=process,args=(uid,raw),daemon=True).start()


if __name__=='__main__': app.run(host='0.0.0.0',port=int(os.getenv('PORT',5000)))
