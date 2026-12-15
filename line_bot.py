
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
        MessagingApi(api).reply_message(ReplyMessageRequest(reply_token=token,messages=[TextMessage(text=text[:5000])]))


def push(uid, messages):
    with ApiClient(config) as api:
        MessagingApi(api).push_message(PushMessageRequest(to=uid,messages=messages[:5]))


def shop_url(album, artist, name):
    if name == '5music': return 'https://www.google.com/search?' + urlencode({'q':f'site:5music.com.tw/CDList-c.asp "{album}" "{artist}"'})
    return 'https://shopee.tw/search?' + urlencode({'keyword':' '.join(x for x in (artist,album) if x)})


def cover_url(kind, item_id):
    if not item_id: return None
    key = f'{kind}:{item_id}'
    with cover_lock:
        cached = cover_cache.get(key)
        if cached and time.time()-cached[0] < 7200: return cached[1]
    result = None
    try:
        url = f'https://coverartarchive.org/{kind}/{item_id}/front-500'
        with http.get(url,timeout=4,stream=True) as r:
            if r.ok and r.url.startswith('https://') and r.headers.get('Content-Type','').startswith('image/'):
                result = r.url
    except requests.RequestException: pass
    with cover_lock:
        if len(cover_cache)>400: cover_cache.clear()
        cover_cache[key]=(time.time(),result)
    return result


def node(text, bold=False, size='sm', color='#555555'):
    return {'type':'text','text':str(text)[:2400],'wrap':True,'size':size,'weight':'bold' if bold else 'regular','color':color}


def uri_button(label, url, primary=False):
    return {'type':'button','style':'primary' if primary else 'secondary','height':'sm','color':'#344C70' if primary else '#E7EBF1','action':{'type':'uri','label':label[:20],'uri':url}}


def flex(payload, alt):
    return FlexMessage(alt_text=alt[:400],contents=FlexContainer.from_json(json.dumps(payload,ensure_ascii=False)))


def card(title, artist='', gid='', date='', sections=None, purchase=False):
    contents=[node(title,True,'xl','#202020')]
    if artist or date: contents.append(node(artist+((' · '+date) if date else ''),False,'sm','#777777'))
    for heading,detail in (sections or []):
        contents.extend([{'type':'separator','margin':'md'},node(heading,True,'sm','#303030'),node(detail)])
    bubble={'type':'bubble','size':'mega','body':{'type':'box','layout':'vertical','spacing':'sm','contents':contents}}
    image=cover_url('release-group',gid)
    if image: bubble['hero']={'type':'image','url':image,'size':'full','aspectRatio':'1:1','aspectMode':'cover'}
    buttons=[]
    if purchase: buttons=[uri_button('五大唱片',shop_url(title,artist,'5music'),True),uri_button('蝦皮搜尋',shop_url(title,artist,'shopee'))]
    if gid: buttons.append(uri_button('專輯資料來源',f'https://musicbrainz.org/release-group/{gid}'))
    if buttons: bubble['footer']={'type':'box','layout':'vertical','spacing':'sm','contents':buttons[:3]}
    return flex(bubble,f'Music Hunter｜{title} — {artist}')


def fetch_album(album, artist, want_editions=True):
    last=(None,[],[],'資料暫時無法讀取',False)
    for attempt in range(2):
        last=album_context(album,artist,{'left':9},want_editions)
        group,releases,related,err,truncated=last
        if group and (not want_editions or not err): return last
        if err and any(x in err for x in ('HTTP 503','HTTP 429','HTTP 502','HTTP 504','連線')) and attempt==0:
            time.sleep(2); continue
        break
    return last


def info(r): return norm(r.get('title','')+' '+r.get('note',''))


def is_video(r): return bool(re.search(r'bonus videos?|music videos?|dvd|blu.?ray|video edition|visual album',info(r)+' '+str(r.get('formats',[])).lower()))


def is_special(r): return bool(re.search(r'sped.?up|slowed|reverb|instrumental|karaoke|isolated vocals|nightcore',info(r)))


def is_deluxe(r): return bool(re.search(r'\bdeluxe\b|\bexpanded\b|special edition',info(r)))


def is_anniversary(r): return bool(re.search(r'anniversary|ten years on|\b\d+(?:st|nd|rd|th)\b|remaster|reissue',info(r)))


def edition_rank(r):
    media=set(r.get('media',set()))
    return (not r.get('official',False),not bool(media&{'CD','黑膠'}),bool(re.search(r'clean|dolby atmos|signed|exclusive|alternate cover',info(r))),r.get('count') or 0,r.get('date') or '9999')


def music_sections(releases, related, truncated=False):
    usable=[r for r in releases if r.get('count',0)>0 and not is_video(r) and not is_special(r)]
    standard=[r for r in usable if not is_deluxe(r) and not is_anniversary(r)]
    base=min((r['count'] for r in standard),default=0)
    deluxe=[r for r in usable if is_deluxe(r) and (not base or r['count']>base)]
    anniversaries=[r for r in usable if is_anniversary(r)]
    rows=[]
    if base: rows.append(('Standard 一般版',f'{base} 首 · 代表發行紀錄'))
    else: rows.append(('Standard 一般版','曲目數暫時無法確認'))
    if deluxe:
        r=sorted(deluxe,key=edition_rank)[0]
        rows.append(('Deluxe／Expanded',f'{r["count"]} 首 · {r["title"]}'+(f'（{r["note"]}）' if r.get('note') else '')))
    else: rows.append(('Deluxe／Expanded','目前沒有足夠的版本紀錄可比較'))
    if anniversaries:
        r=sorted(anniversaries,key=lambda x:x.get('date') or '',reverse=True)[0]
        rows.append(('紀念／再版',f'{r["title"]} · {r.get("date") or "日期未知"}'))
    elif related:
        names=[g.get('title','') for g in related if is_anniversary(g)]
        if names: rows.append(('其他版本線索',names[0]+'（實際曲目需另行確認）'))
    rows.append(('說明','以上比較音樂內容，非全部實體收藏品項；曲目數是代表發行紀錄，並非官方版本認證。'))
    if truncated: rows.append(('資料限制','MusicBrainz 可能還有未載入的發行資料。'))
    return rows


def collectible_type(r):
    t=info(r)
    media=set(r.get('media',set()))
    if '黑膠' in media:
        kind='黑膠／彩膠' if re.search(r'colored|coloured|color|colour|purple|pink|blue|green|red|clear|splatter|marble|透明|彩膠|彩色',t) else '黑膠'
    elif 'CD' in media: kind='CD'
    else: return None
    tags=[]
    if re.search(r'signed|autograph|簽名',t): tags.append('簽名標記')
    if re.search(r'exclusive|target|walmart|urban outfitters|限定',t): tags.append('限定通路標記')
    if re.search(r'alt(?:ernate)? cover|cover no\.?\s*\d|different cover|封面',t): tags.append('特殊封面標記')
    if kind=='黑膠／彩膠': tags.append('特殊配色標記')
    if is_deluxe(r): tags.append('Deluxe')
    if is_anniversary(r): tags.append('紀念／再版')
    if not tags: tags.append('一般發行紀錄')
    return kind,tags


def collectible_candidates(releases, limit=5):
    found=[]
    for r in releases:
        if not r.get('id') or is_video(r) or is_special(r): continue
        classified=collectible_type(r)
        if not classified: continue
        kind,tags=classified
        score=(len(tags)-1)*3+(4 if '特殊封面標記' in tags else 0)+(4 if '特殊配色標記' in tags else 0)+(3 if '簽名標記' in tags else 0)+(2 if '限定通路標記' in tags else 0)+(2 if 'Deluxe' in tags else 0)+(1 if r.get('official') else 0)
        found.append((score,r,kind,tags))
    found.sort(key=lambda x:(-x[0],not x[1].get('official',False),x[1].get('date') or '9999'))
    output,seen=[],set()
    # 先保留 CD 與黑膠各一張（若有），再加入差異明顯的版本。
    for medium in ('CD','黑膠'):
        for item in found:
            r=item[1]
            if medium not in r.get('media',set()): continue
            key=(medium,norm(r.get('title')),norm(r.get('note')))
            if key in seen: continue
            output.append(item); seen.add(key); break
    for item in found:
        if len(output)>=limit: break
        r=item[1]; med='黑膠' if '黑膠' in r.get('media',set()) else 'CD'
        key=(med,norm(r.get('title')),norm(r.get('note')))
        if key in seen: continue
        output.append(item); seen.add(key)
    return output[:limit]


def collectible_bubble(item, artist, album):
    _,r,kind,tags=item
    heading=kind+' · '+ ('／'.join(tags[:2]) if tags!=['一般發行紀錄'] else '代表發行')
    contents=[node(heading,True,'md','#303030'),node(r.get('title') or album,True,'lg','#202020')]
    if r.get('note'): contents.append(node('紀錄備註：'+r['note'],'sm'))
    contents.extend([{'type':'separator','margin':'md'},node('收藏特徵：'+'、'.join(tags),'sm'),node('媒介：'+'／'.join(sorted(r.get('media') or []))+'\n發行日期：'+(r.get('date') or '未註明')+'\n發行地區：'+(r.get('country') or '未註明')+'\n曲目數：'+(str(r['count']) if r.get('count') else '未確認'),'sm')])
    contents.append(node('特徵來自 MusicBrainz 標記，尚未核對商品實物或庫存。',False,'xs','#888888'))
    bubble={'type':'bubble','size':'kilo','body':{'type':'box','layout':'vertical','spacing':'sm','contents':contents},'footer':{'type':'box','layout':'vertical','contents':[uri_button('查看此發行版本',f'https://musicbrainz.org/release/{r["id"]}',True)]}}
    image=cover_url('release',r['id'])
    if image: bubble['hero']={'type':'image','url':image,'size':'full','aspectRatio':'1:1','aspectMode':'cover'}
    return bubble


def edition_messages(album,artist):
    group,releases,related,err,truncated=fetch_album(album,artist)
    if not group or err: return None,err or '找不到符合的專輯'
    title,singer,date=group['title'],credit(group),group.get('first-release-date','')
    main=card(title,singer,group['id'],date,[('音樂內容版本','Standard、Deluxe、紀念版等曲目內容請見下方整理。')]+music_sections(releases,related,truncated),False)
    picks=collectible_candidates(releases)
    if not picks:
        second=card('實體收藏版本',singer,sections=[('查詢結果','目前沒有足夠的 CD／黑膠發行資料可做收藏版本比較。'),('資料來源','這不代表實體版本不存在。')])
    else:
        slides=[collectible_bubble(item,singer,title) for item in picks]
        second=flex({'type':'carousel','contents':slides},f'Music Hunter｜{title} 實體收藏版本（{len(slides)} 張）')
    messages=[main,second]
    if truncated: messages.append(TextMessage(text='提醒：MusicBrainz 本次只取得部分發行紀錄，橫向卡片不是完整版本清單。'))
    return messages,None


def bonus_card_from_result(answer, album, artist, gid=''):
    text=clean_text(answer)
    def field(pattern):
        m=re.search(pattern,text,re.I|re.M)
        return m.group(1).strip() if m else ''
    base=field(r'^原版\s*[：:]\s*(.+)$')
    extended=field(r'^比較版本\s*[：:]\s*(.+)$')
    if base and extended:
        x=re.search(r'[（(]\s*(\d+)\s*首',base); y=re.search(r'[（(]\s*(\d+)\s*首',extended)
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
        return card(album,artist,gid,sections=[('查詢結果','目前沒有找到可以可靠確認的新增歌曲版本。'),('提醒','不代表官方從未推出其他版本；請以發行曲目表為準。')])
    return card(album,artist,gid,sections=[('查詢狀態','已找到專輯，但暫時無法可靠取得或比對版本曲目。'),('提醒','這不代表沒有 Bonus Tracks。')])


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
    push(uid,[card(album or 'Music Hunter',artist,gid,sections=[('資料來源暫時無法回應','MusicBrainz 目前沒有成功回傳資料，不代表專輯不存在。'),('建議','稍後再重新查詢即可。')])])


def process(uid, raw):
    with user_lock(uid):
        try:
            query=with_context(raw,uid)
            p=music_parse(query)
            intent=p.get('intent','')
            if intent=='edition_lookup' and p.get('album'):
                messages,err=edition_messages(p['album'],p.get('artist',''))
                if messages:
                    push(uid,messages); save_state(uid,p.get('artist',''),p['album'],p.get('song','')); return
                if err and any(x in err for x in ('HTTP ','連線','額度')):
                    temporary_error(uid,p['album'],p.get('artist','')); return
            if intent=='bonus_lookup' and p.get('album'):
                group,releases,related,err,truncated=fetch_album(p['album'],p.get('artist',''))
                if not group or err:
                    if err and any(x in err for x in ('HTTP ','連線','額度')): temporary_error(uid,p['album'],p.get('artist',''),group['id'] if group else '')
                    else: push(uid,text_messages('目前無法確認這張專輯，請檢查歌手及專輯名稱。'))
                    return
                result=bonus_result(group,releases,related,{'left':12})
                push(uid,[bonus_card_from_result(result,group['title'],credit(group),group['id'])])
                save_state(uid,credit(group),group['title']); return
            answer,debug=music_search(query)
            singer,album,song=answer_context(p,answer)
            bad=any(x in answer for x in ('找不到專輯','暫時無法確認','請提供專輯','搜尋時發生問題','HTTP 503'))
            if not bad and (album or song): save_state(uid,singer,album,song)
            if intent=='purchase_lookup' and album:
                group,_,_,err,_=fetch_album(album,singer,False)
                if group:
                    push(uid,[card(group['title'],credit(group),group['id'],group.get('first-release-date',''),[('購買提醒','按鈕開啟商店搜尋結果，不代表已確認價格、版本或現貨。')],True)]); return
                if err and 'HTTP ' in err: temporary_error(uid,album,singer); return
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
