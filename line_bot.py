
import os, re, json, time, threading
from urllib.parse import urlencode
import requests
from flask import Flask, request, abort
from dotenv import load_dotenv
from linebot.v3 import WebhookHandler
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.webhooks import MessageEvent, TextMessageContent, PostbackEvent
from linebot.v3.messaging import Configuration, ApiClient, MessagingApi, ReplyMessageRequest, PushMessageRequest, TextMessage, FlexMessage, FlexContainer
from app import search as music_search, parse as music_parse, album_context, bonus_result, norm, credit, mb, gemini as music_gemini, tavily_search, choose_song, format_song_candidate

load_dotenv()
SECRET, TOKEN = os.getenv('LINE_CHANNEL_SECRET'), os.getenv('LINE_CHANNEL_ACCESS_TOKEN')
if not SECRET or not TOKEN: raise ValueError('請設定 LINE_CHANNEL_SECRET 與 LINE_CHANNEL_ACCESS_TOKEN')
app = Flask(__name__)
handler, config = WebhookHandler(SECRET), Configuration(access_token=TOKEN)
http = requests.Session()
state, state_lock, locks, locks_lock = {}, threading.Lock(), {}, threading.Lock()
image_cache, image_lock = {}, threading.Lock()
FALLBACK_COVER = os.getenv('MUSIC_HUNTER_FALLBACK_COVER', 'https://placehold.co/600x600/344C70/FFFFFF.png?text=Music+Hunter%0ANO+COVER')


def user_lock(uid):
    with locks_lock:
        if uid not in locks: locks[uid] = threading.Lock()
        return locks[uid]


def save_state(uid, artist='', album='', song=''):
    if not (artist or album or song): return
    with state_lock:
        old = state.get(uid, {})
        if len(state) > 500: state.clear()
        state[uid] = {'artist':artist or old.get('artist',''), 'album':album or old.get('album',''), 'song':song or old.get('song',''), 'at':time.time()}


def get_state(uid):
    with state_lock:
        s = state.get(uid)
        return dict(s) if s and time.time()-s['at'] < 1800 else {}


def add_context(raw, uid):
    s = get_state(uid)
    if not s: return raw
    low, name = norm(raw), norm(s.get('album',''))
    refers = any(x in raw for x in ('這張','那張','這首','那首','它的','剛剛','上一張','上一首','第一個提到'))
    if name and len(name) > 4 and (name in low or (name.endswith('s') and name[:-1] in low)): refers = True
    if not refers: return raw
    return f'本次問題：{raw}\n對話參考：歌手 {s.get("artist") or "未知"}；專輯 {s.get("album") or "未知"}；歌曲 {s.get("song") or "未知"}。本次明確指定的新資料優先。'


def clean_text(text):
    text = re.sub(r'\[([^\]]+)\]\(https?://(?:musicbrainz\.org|coverartarchive\.org)/[^)]+\)', r'\1', text, flags=re.I)
    text = re.sub(r'\[([^\]]+)\]\((https?://[^)]+)\)', lambda m:f'{m.group(1)}：{m.group(2)}', text)
    text = re.sub(r'(?m)^#{1,6}\s*', '', text)
    text = re.sub(r'\*\*(.*?)\*\*', r'\1', text)
    text = re.sub(r'(?m)^\s*[-*]\s+', '• ', text)
    return re.sub(r'\n{3,}', '\n\n', text).strip()


def text_messages(text, limit=4200):
    parts, current = [], ''
    for line in text.splitlines(keepends=True):
        if len(current)+len(line)>limit and current: parts.append(current.strip()); current=''
        while len(line)>limit: parts.append(line[:limit]); line=line[limit:]
        current += line
    if current.strip(): parts.append(current.strip())
    if len(parts)>3: parts=parts[:3]; parts[-1]=parts[-1][:limit-20]+'\n（後續省略）'
    return [TextMessage(text=p) for p in parts] or [TextMessage(text='暫時沒有結果。')]


def reply(token, text):
    with ApiClient(config) as api:
        MessagingApi(api).reply_message(ReplyMessageRequest(reply_token=token, messages=[TextMessage(text=text[:5000])]))


def push(uid, messages):
    with ApiClient(config) as api:
        MessagingApi(api).push_message(PushMessageRequest(to=uid, messages=messages[:5]))


def image_url(kind, mbid):
    if not mbid: return FALLBACK_COVER, False
    key = f'{kind}:{mbid}'
    with image_lock:
        cached = image_cache.get(key)
        if cached and time.time()-cached[0]<7200: return cached[1], cached[2]
    url, real = FALLBACK_COVER, False
    try:
        with http.get(f'https://coverartarchive.org/{kind}/{mbid}/front-500', timeout=5, stream=True) as r:
            if r.ok and r.url.startswith('https://') and r.headers.get('Content-Type','').startswith('image/'):
                url, real = r.url, True
    except requests.RequestException: pass
    with image_lock:
        if len(image_cache)>400: image_cache.clear()
        image_cache[key] = (time.time(), url, real)
    return url, real


def node(value, bold=False, size='sm', color='#555555'):
    return {'type':'text','text':str(value)[:2000],'wrap':True,'size':size,'weight':'bold' if bold else 'regular','color':color}


def button(label, action, primary=False):
    return {'type':'button','height':'sm','style':'primary' if primary else 'secondary','color':'#344C70' if primary else '#E7EBF1','action':action | {'label':label[:20]}}


def uri(label, url, primary=False):
    return button(label, {'type':'uri','uri':url}, primary)


def track_button(mbid, label='查看曲目列表', primary=True):
    return button(label, {'type':'postback','data':'tracks|'+mbid,'displayText':'查看此版本曲目列表'}, primary)


def flex(payload, alt):
    return FlexMessage(alt_text=alt[:400], contents=FlexContainer.from_json(json.dumps(payload,ensure_ascii=False)))


def shop_url(title, artist, source):
    if source=='5music': return 'https://www.google.com/search?'+urlencode({'q':f'site:5music.com.tw/CDList-c.asp "{title}" "{artist}"'})
    return 'https://shopee.tw/search?'+urlencode({'keyword':f'{artist} {title}'})


def album_card(title, artist='', gid='', date='', sections=None, actions=None):
    content=[node(title,True,'xl','#202020')]
    if artist or date: content.append(node(artist+((' · '+date) if date else ''),False,'sm','#777777'))
    for heading,desc in (sections or []):
        content.extend([{'type':'separator','margin':'md'},node(heading,True,'sm','#303030'),node(desc)])
    img, real = image_url('release-group',gid)
    if not real: content.append(node('示意封面（非實際發行封面）',False,'xs','#888888'))
    bubble={'type':'bubble','size':'mega','hero':{'type':'image','url':img,'size':'full','aspectRatio':'1:1','aspectMode':'cover'},'body':{'type':'box','layout':'vertical','spacing':'sm','contents':content}}
    if actions: bubble['footer']={'type':'box','layout':'vertical','spacing':'sm','contents':actions[:4]}
    return flex(bubble,f'Music Hunter｜{title} — {artist}')


def fetch_album(album, artist, editions=True):
    result=(None,[],[],'資料暫時無法讀取',False)
    for attempt in range(2):
        result=album_context(album,artist,{'left':9},editions)
        g, releases, related, err, truncated=result
        if g and (not editions or not err): break
        if err and any(x in err for x in ('HTTP 429','HTTP 502','HTTP 503','HTTP 504','連線')) and attempt==0:
            time.sleep(2)
            continue
        break
    return result


def release_info(r):
    return norm(r.get('title','')+' '+r.get('note',''))


def is_video(r):
    return bool(re.search(r'bonus videos?|music videos?|dvd|blu.?ray|video edition|visual album',release_info(r)+' '+str(r.get('formats',[])).lower()))


def is_special(r):
    return bool(re.search(r'sped.?up|slowed|reverb|instrumental|karaoke|isolated vocals|nightcore',release_info(r)))


def is_deluxe(r):
    return bool(re.search(r'\bdeluxe\b|\bexpanded\b|special edition',release_info(r)))


def is_anniversary(r):
    return bool(re.search(r'anniversary|ten years on|\b\d+(?:st|nd|rd|th)\b|remaster|reissue',release_info(r)))


def release_rank(r):
    return (not r.get('official',False),not bool(set(r.get('media',[]))&{'CD','黑膠'}),bool(re.search(r'clean|dolby atmos|signed|exclusive|alternate cover',release_info(r))),r.get('count') or 0,r.get('date') or '9999')


def main_versions(releases,related,truncated):
    valid=[r for r in releases if r.get('count',0)>0 and not is_video(r) and not is_special(r)]
    standard=[r for r in valid if not is_deluxe(r) and not is_anniversary(r)]
    base_count=min((r['count'] for r in standard),default=0)
    base=sorted([r for r in standard if r['count']==base_count],key=release_rank)[0] if base_count else None
    deluxe=[r for r in valid if is_deluxe(r) and (not base_count or r['count']>base_count)]
    ext=sorted(deluxe,key=release_rank)[0] if deluxe else None
    rows=[
        ('Standard 一般版',f'{base_count} 首 · 代表發行紀錄' if base else '曲目數尚未確認'),
        ('Deluxe／Expanded',f'{ext["count"]} 首 · {ext["title"]}'+(f'（{ext["note"]}）' if ext.get('note') else '') if ext else '目前未找到足夠資料確認')
    ]
    anniversaries=[r for r in valid if is_anniversary(r)]
    if anniversaries:
        r=sorted(anniversaries,key=lambda x:x.get('date') or '',reverse=True)[0]
        rows.append(('紀念／再版',f'{r["title"]} · {r.get("date") or "日期未知"}'))
    elif related:
        others=[g['title'] for g in related if is_anniversary(g)]
        if others: rows.append(('其他版本線索',others[0]+'（曲目需確認）'))
    rows.append(('說明','曲目數來自代表發行紀錄；實體收藏特色將另外列出。'))
    if truncated: rows.append(('資料限制','MusicBrainz 本次可能尚未取得全部發行紀錄。'))
    return rows,base,ext


def collectible_type(r):
    t=release_info(r)
    media=set(r.get('media',[]))
    if '黑膠' in media:
        kind='黑膠／彩膠' if re.search(r'colored|coloured|color|colour|purple|pink|blue|green|red|clear|splatter|marble|彩膠',t) else '黑膠'
    elif 'CD' in media:
        kind='CD'
    else:
        return None
    tags=[]
    if re.search(r'signed|autograph|簽名',t): tags.append('簽名標記')
    if re.search(r'exclusive|target|walmart|urban outfitters|限定',t): tags.append('限定通路')
    if re.search(r'alt(?:ernate)? cover|cover no\.?\s*\d|different cover|封面',t): tags.append('特殊封面')
    if kind=='黑膠／彩膠': tags.append('特殊配色')
    if is_deluxe(r): tags.append('Deluxe')
    if is_anniversary(r): tags.append('紀念／再版')
    return kind,tags or ['一般發行']


def collectibles(releases, limit=5):
    entries=[]
    for r in releases:
        if not r.get('id') or is_video(r) or is_special(r): continue
        tagged=collectible_type(r)
        if not tagged: continue
        kind,tags=tagged
        score=len(tags)*2+sum({'簽名標記':4,'限定通路':3,'特殊封面':4,'特殊配色':4,'Deluxe':2}.get(x,0) for x in tags)
        entries.append((score,r,kind,tags))
    entries.sort(key=lambda x:(-x[0],not x[1].get('official',False),x[1].get('date') or '9999'))
    result, seen=[],set()
    for med in ('CD','黑膠'):
        for entry in entries:
            r=entry[1]
            key=(med,norm(r.get('title')),norm(r.get('note')))
            if med in r.get('media',set()) and key not in seen:
                result.append(entry)
                seen.add(key)
                break
    for entry in entries:
        if len(result)>=limit: break
        r=entry[1]
        med='黑膠' if '黑膠' in r.get('media',set()) else 'CD'
        key=(med,norm(r.get('title')),norm(r.get('note')))
        if key not in seen:
            result.append(entry)
            seen.add(key)
    return result[:limit]


def collectible_bubble(entry, album):
    _,r,kind,tags=entry
    image, real=image_url('release',r['id'])
    title=r.get('title') or album
    content=[node(kind+' · '+('／'.join(tags[:2])),True,'sm','#344C70'),node(title,True,'lg','#202020')]
    if r.get('note'): content.append(node('版本備註：'+r['note'][:110]))
    content.extend([
        {'type':'separator','margin':'md'},
        node(f'媒介：{kind}\n地區：{r.get("country") or "未註明"} · 日期：{r.get("date") or "未知"}\n曲目：{r.get("count") or "未知"} 首')
    ])
    if not real: content.append(node('此圖為 Music Hunter 預設圖片，並非商品封面。',False,'xs','#888888'))
    content.append(node('版本特徵依 MusicBrainz 標記，尚未驗證實物。',False,'xs','#888888'))
    bubble={
        'type':'bubble','size':'kilo',
        'hero':{'type':'image','url':image,'size':'full','aspectRatio':'1:1','aspectMode':'cover'},
        'body':{'type':'box','layout':'vertical','spacing':'sm','contents':content},
        'footer':{'type':'box','layout':'vertical','spacing':'sm','contents':[
            track_button(r['id']),
            uri('查看發行紀錄',f'https://musicbrainz.org/release/{r["id"]}')
        ]}
    }
    return bubble


def edition_messages(album,artist):
    group,releases,related,err,truncated=fetch_album(album,artist)
    if not group or err: return None,err or '找不到符合的專輯'
    title,singer,date=group['title'],credit(group),group.get('first-release-date','')
    rows,base,ext=main_versions(releases,related,truncated)
    actions=[]
    if base: actions.append(track_button(base['id'],'一般版曲目'))
    if ext: actions.append(track_button(ext['id'],'Deluxe 曲目'))
    actions.append(uri('專輯資料來源',f'https://musicbrainz.org/release-group/{group["id"]}'))
    main=album_card(title,singer,group['id'],date,rows,actions)
    picked=collectibles(releases)
    if picked:
        secondary=flex({'type':'carousel','contents':[collectible_bubble(x,title) for x in picked]},f'{title}｜實體收藏版本')
    else:
        secondary=album_card('實體收藏版本',singer,sections=[('結果','目前缺少可比較的 CD／黑膠發行紀錄。')])
    messages=[main,secondary]
    if truncated: messages.append(TextMessage(text='提醒：本次僅取得部分 MusicBrainz 發行紀錄。'))
    return messages,None


def bonus_card(result,album,artist,gid=''):
    text=clean_text(result)
    def match(pattern):
        m=re.search(pattern,text,re.M|re.I)
        return m.group(1).strip() if m else ''
    a=match(r'^原版\s*[：:]\s*(.+)$')
    b=match(r'^比較版本\s*[：:]\s*(.+)$')
    rows=[]
    if a and b:
        x=re.search(r'[（(]\s*(\d+)\s*首',a)
        y=re.search(r'[（(]\s*(\d+)\s*首',b)
        if x and y:
            rows=[
                ('Original 原版',f'{x.group(1)} 首 · {a.split("（")[0]}'),
                ('比較版本',f'{y.group(1)} 首 · {b.split("（")[0]}')
            ]
            patterns=[
                ('新增或不同曲目',r'^新增或不同曲目\s*[（(]\d+[）)]\s*[：:]\s*(.+)$'),
                ('Remix／特殊音軌',r'^Remix\s*[/／]\s*特殊音軌\s*[（(]\d+[）)]\s*[：:]\s*(.+)$')
            ]
            for label,pattern in patterns:
                value=match(pattern)
                if value:
                    rows.append((label,'\n'.join('• '+t.strip() for t in re.split(r'\s*[、·•]\s*',value) if t.strip())))
    if not rows:
        if '目前未找到可信' in text or '未確認有全新歌曲' in text:
            rows=[('查詢結果','目前尚無法可靠確認新增歌曲的版本。'),('提醒','這不代表官方從未推出其他版本。')]
        else:
            rows=[('查詢狀態','目前無法完整比較兩個發行版本的曲目。'),('提醒','這不是「沒有 Bonus Tracks」的結論。')]
    rows.append(('資料說明','MusicBrainz 的版本差異，不等於官方 Bonus Tracks 認證。'))
    actions=[uri('專輯資料來源',f'https://musicbrainz.org/release-group/{gid}')] if gid else None
    return album_card(album,artist,gid,sections=rows,actions=actions)


def context_from_result(p,result):
    artist,album,song=p.get('artist',''),p.get('album',''),p.get('song','')
    plain=clean_text(result)
    m=re.search(r'(?m)^所屬專輯／EP\s*[：:]\s*([^（\n]+)',plain)
    if m: album=m.group(1).strip()
    m=re.search(r'(?m)^\s*•\s*.+?\s+[—–]\s+(.+?)\s*[：:]\s*([^（\n]+)',plain)
    if m:
        artist=artist or m.group(1).strip()
        album=album or m.group(2).strip()
    m=re.search(r'(?m)^歌手\s*[：:]\s*([^\n·]+)',plain)
    if m: artist=m.group(1).strip()
    return artist,album,song


def lyrics_line_search(raw,p):
    lyrics=(p.get('lyrics') or '').strip()
    if not lyrics:
        english=re.findall(r"[A-Za-z][A-Za-z'’+-]*",raw)
        lyrics=' '.join(english) if len(english)>=4 else raw
    lyrics=lyrics[:260]
    words=re.findall(r"[A-Za-z][A-Za-z'’+-]*",lyrics)
    queries=[f'"{lyrics}" lyrics']
    if len(words)>=5:
        tail=' '.join(words[-min(6,len(words)):])
        queries.append(f'"{tail}" song lyrics')
        keywords=' '.join(w for w in words if len(w)>3)[-100:]
        if keywords: queries.append(f'{keywords} lyrics singer')
    sources,seen=[],set()
    for q in dict.fromkeys(queries[:3]):
        try: found=tavily_search(q)
        except Exception: found=[]
        for item in found:
            url=item.get('url','')
            if url.startswith('https://') and url not in seen:
                seen.add(url)
                sources.append({'title':item.get('title',''),'url':url,'snippet':item.get('content','')[:450]})
        if len(sources)>=8: break
    if sources:
        data={}
        try:
            data=music_gemini('''你是歌曲辨識助手。只依下列網頁搜尋摘要判斷，回傳 JSON：{"candidates":[{"song":"","artist":"","source_indices":[1]}]}。最多兩首。來源必須支持歌曲和歌手資訊，歌詞可能有記錯或拼字錯誤，請辨識近似詞。不能只因為歌詞中提到某個單字就猜歌曲，無足夠依據時回傳空陣列。不要複製完整歌詞。
使用者記得的片段：'''+lyrics+'\n來源：'+json.dumps([{'i':i,'title':s['title'],'snippet':s['snippet']} for i,s in enumerate(sources[:8],1)],ensure_ascii=False))
        except Exception:
            app.logger.exception('歌詞候選解析失敗')
        for cand in (data.get('candidates') or [])[:2]:
            if not isinstance(cand,dict): continue
            song=str(cand.get('song') or '').strip()
            artist=str(cand.get('artist') or '').strip()
            indices=cand.get('source_indices') or []
            verified=[sources[i-1] for i in indices if type(i)==int and 1<=i<=len(sources)]
            if not song or not artist or not verified: continue
            evidence=' '.join(s['title']+' '+s['snippet'] for s in verified).casefold()
            if norm(song) not in norm(evidence) and norm(artist) not in norm(evidence): continue
            album=''
            try:
                matches=choose_song(song,artist,{'left':4})
                if matches:
                    a=format_song_candidate(matches[0],{'left':2})
                    if a: album=a['title']
            except Exception:
                app.logger.exception('歌詞候選專輯查詢失敗')
            lines=[f'🎵 找到可能的歌曲\n\n{song} — {artist}']
            if album: lines.append(f'所屬專輯／EP：{album}')
            lines.append('資料來源：'+verified[0]['url'])
            lines.append('此為搜尋來源支持的候選結果，請再確認是否為你要找的歌曲。')
            return '\n\n'.join(lines),artist,album,song
    manual='https://www.google.com/search?'+urlencode({'q':f'{lyrics} song lyrics'})
    return '目前尚未找到足夠證據確認這段歌詞。\n\n可嘗試補上更多歌詞或歌手線索。\n搜尋參考：'+manual,'','',''


def tracklist_text(rid):
    data,err=mb('release/'+rid,{'inc':'recordings'},{'left':4})
    if err or not data: return 'MusicBrainz 暫時無法取得這個發行版本的曲目表，請稍後再試。'
    title=data.get('title') or '所選發行版本'
    artist=credit(data)
    sections=[f'🎵 {title}\n{artist}\n']
    total=0
    for i,medium in enumerate(data.get('media',[]),1):
        tracks=medium.get('tracks') or []
        if not tracks: continue
        fmt=medium.get('format') or '媒介未註明'
        heading=f'Disc {i} · {fmt}' if len(data.get('media',[]))>1 else f'曲目列表 · {fmt}'
        sections.append(heading)
        for k,t in enumerate(tracks,1):
            name=t.get('title') or (t.get('recording') or {}).get('title') or '曲目名稱未提供'
            num=t.get('number') or str(k)
            sections.append(f'{num}. {name}' if not str(num).endswith('.') else f'{num} {name}')
            total += 1
        sections.append('')
    if total==0: return f'🎵 {title}\n\n這筆發行紀錄沒有可用的曲目列表。'
    sections.append(f'總計 {total} 首（依該發行紀錄）')
    sections.append(f'https://musicbrainz.org/release/{rid}')
    return '\n'.join(sections)


def temporary_message(uid, album='', artist=''):
    push(uid,[album_card(album or 'Music Hunter',artist,sections=[('資料暫時無法取得','MusicBrainz 沒有正常回應，不代表專輯不存在。'),('建議','稍後再重新搜尋。')])])


def process(uid,raw):
    with user_lock(uid):
        try:
            query=add_context(raw,uid)
            p=music_parse(query)
            intent=p.get('intent','')
            english=len(re.findall(r"[A-Za-z][A-Za-z'’+-]*",raw))
            if intent=='lyrics_lookup' or (english>=5 and any(x in raw for x in ('歌詞','哪首歌','什麼歌','誰唱')) and not p.get('album')):
                text,artist,album,song=lyrics_line_search(raw,p)
                push(uid,text_messages(text))
                if artist and song: save_state(uid,artist,album,song)
                return
            if intent=='edition_lookup' and p.get('album'):
                result,err=edition_messages(p['album'],p.get('artist',''))
                if result:
                    push(uid,result)
                    save_state(uid,p.get('artist',''),p['album'],p.get('song',''))
                    return
                if err and any(x in err for x in ('HTTP ','連線','額度')):
                    temporary_message(uid,p['album'],p.get('artist',''))
                    return
            if intent=='bonus_lookup' and p.get('album'):
                group,releases,related,err,truncated=fetch_album(p['album'],p.get('artist',''))
                if not group or err:
                    if err and any(x in err for x in ('HTTP ','連線','額度')):
                        temporary_message(uid,p['album'],p.get('artist',''))
                    else:
                        push(uid,text_messages('目前無法確認這張專輯，請檢查名稱和歌手。'))
                    return
                result=bonus_result(group,releases,related,{'left':12})
                push(uid,[bonus_card(result,group['title'],credit(group),group['id'])])
                save_state(uid,credit(group),group['title'])
                return
            answer,debug=music_search(query)
            artist,album,song=context_from_result(p,answer)
            if not any(x in answer for x in ('找不到專輯','暫時無法確認','請提供專輯','搜尋時發生問題','HTTP 503')):
                save_state(uid,artist,album,song)
            if intent=='purchase_lookup' and album:
                group,_,_,err,_=fetch_album(album,artist,False)
                if group:
                    actions=[
                        uri('五大唱片',shop_url(group['title'],credit(group),'5music'),True),
                        uri('蝦皮搜尋',shop_url(group['title'],credit(group),'shopee')),
                        uri('專輯資料來源',f'https://musicbrainz.org/release-group/{group["id"]}')
                    ]
                    push(uid,[album_card(group['title'],credit(group),group['id'],group.get('first-release-date',''),[('購買提醒','按鈕開啟搜尋結果，不代表已確認現貨、價格或正確版本。')],actions)])
                    return
                if err and 'HTTP ' in err:
                    temporary_message(uid,album,artist)
                    return
            push(uid,text_messages('🎵 Music Hunter\n\n'+clean_text(answer)))
        except Exception:
            app.logger.exception('搜尋失敗')
            try: push(uid,[TextMessage(text='搜尋暫時發生問題，請稍後再試。')])
            except Exception: app.logger.exception('LINE 錯誤訊息傳送失敗')


def process_track(uid,rid):
    with user_lock(uid):
        try: push(uid,text_messages(tracklist_text(rid)))
        except Exception:
            app.logger.exception('曲目查詢失敗')
            try: push(uid,text_messages('曲目列表暫時無法取得，請稍後再試。'))
            except Exception: app.logger.exception('曲目錯誤訊息發送失敗')


@app.route('/',methods=['GET'])
def home():
    return 'Music Hunter LINE Bot V2.6.1 is running!'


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
        reply(event.reply_token,'請在 Music Hunter 一對一聊天室使用搜尋。')
        return
    if norm(raw) in ('help','幫助','使用說明'):
        reply(event.reply_token,'🎵 Music Hunter\n\n• 問歌曲在哪張專輯\n• 比較 Standard、Deluxe\n• 左右滑動收藏卡片\n• 點「查看曲目列表」\n• 輸入一段歌詞找歌')
        return
    reply(event.reply_token,'🎵 Music Hunter\n正在搜尋音樂資料，完成後會傳送結果。')
    threading.Thread(target=process,args=(uid,raw),daemon=True).start()


@handler.add(PostbackEvent)
def on_postback(event):
    uid=getattr(event.source,'user_id',None)
    data=getattr(event.postback,'data','') or ''
    m=re.fullmatch(r'tracks\|([0-9a-fA-F-]{36})',data)
    if not uid or not m:
        reply(event.reply_token,'無法識別這個曲目查詢。')
        return
    reply(event.reply_token,'🎵 正在讀取這個發行版本的曲目列表…')
    threading.Thread(target=process_track,args=(uid,m.group(1)),daemon=True).start()


if __name__=='__main__':
    app.run(host='0.0.0.0',port=int(os.getenv('PORT',5000)))
