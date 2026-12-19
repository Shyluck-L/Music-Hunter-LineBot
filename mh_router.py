"""Pure intent router: no API, no I/O, no state mutation."""
from dataclasses import dataclass
import re, unicodedata

@dataclass(frozen=True)
class Intent:
    action: str
    target: str = ''
    title: str = ''
    artist: str = ''
    detail: str = ''
    number: int = 0
    raw: str = ''

def tidy(s):
    return unicodedata.normalize('NFKC',str(s or '')).strip()

def title(s):
    return s.strip(' 「」『』"\'：:，,。')

def named(s,possessive=True):
    for pat,reverse in [(r'^(.+?)\s+(?:by|[—–-])\s+(.+)$',False),(r'^(.+?)\s*的\s*(.+)$',True)]:
        m=re.fullmatch(pat,s,re.I)
        if m and (possessive or not reverse): return (title(m[2]),title(m[1])) if reverse else (title(m[1]),title(m[2]))
    return title(s),''

def make(action,target='',t='',artist='',detail='',number=0,raw=''):
    return Intent(action,target,t,artist,detail,number,raw)

AMBIGUOUS={'bpm','key','tempo'}
SYSTEM={'/0':'reset','重新查詢':'reset','重新開始':'reset','重置對話':'reset','清空對話':'reset',
        'help':'help','幫助':'help','使用說明':'help','查看上次結果':'result','上次結果':'result','查看結果':'result',
        '下一頁結果':'result_next','返回':'back','返回專輯':'back_album','返回歌曲':'back_song'}
MODES={'/1':'song','/2':'album','/3':'lyric','搜尋歌曲':'song','搜尋專輯':'album','歌詞尋歌':'lyric'}
ACTIONS=[
    ('lyrics_meaning','song',r'歌詞(?:解讀|含義|意涵|意思)|歌曲(?:含義|意涵|意義)'),
    ('lyrics_original','song',r'原文歌詞|歌詞原文'),
    ('lyrics','song',r'歌詞翻譯|中文歌詞|逐句中譯|歌詞中譯|查看歌詞|歌詞|lyrics'),
    ('story','song',r'歌曲(?:背景|故事)|創作背景|歌曲的故事|背後故事|故事'),
    ('features','song',r'(?:bpm|tempo|key|調性|拍號|time\s*signature)(?:\s*[/／、,，與和及+]\s*(?:bpm|tempo|key|調性|拍號|time\s*signature))+|bpm|tempo|key|調性|拍號|節拍|歌曲速度|節奏|time\s*signature'),
    ('song_versions','song',r'歌曲版本|錄音版本|歌曲有哪些版本'),
    ('song_info','song',r'歌曲資訊|發行日期|首次發行'),
    ('related_album','song',r'所屬專輯|收錄專輯|哪張專輯|是哪張專輯'),
    ('album_story','album',r'專輯背景|專輯故事'),
    ('bonus_detail','album',r'詳細版本|版本明細|詳細比較'),
    ('bonus','album',r'bonus\s*tracks?|額外曲目|加收(?:曲目|哪些|歌曲)?|新增曲目|多收錄哪些歌|deluxe\s*比(?:原版|standard)多哪些'),
    ('tracks','album',r'專輯曲目|曲目列表|查看專輯曲目|查看曲目|tracklist|曲目|有哪些歌'),
    ('buy','album',r'(?:在哪(?:裡)?|哪裡)(?:可以)?買|購買(?:連結|點)?|買得到|入手|哪裡有賣'),
    ('versions','album',r'專輯版本|實體版本|收藏版本|查看版本|deluxe|standard|(?:cd|黑膠|彩膠|vinyl)(?:版本)?'),
    ('ambiguous_versions','',r'有幾個版本|有哪些版本|有什麼版本|版本|editions?'),
    ('album_info','album',r'專輯資訊|專輯介紹|專輯|album'),
]
CURRENT = re.compile(r'^(?:(?:這|那|目前|剛剛|當前)(?:首歌|首歌曲|首|張專輯|張|歌曲|專輯)?|它|此|本首|本張)(?:的)?$',re.I)
NUM = r'(?:(?:第\s*)?(\d{1,3}|[一二三四五六七八九十兩]{1,3})\s*(?:首|個(?:版本)?|項|張|版)|([1-9]\d{0,2}))'
DIGITS={'一':1,'二':2,'兩':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9}
def number(s):
    if s.isdigit(): return int(s)
    if '十' in s:
        a,b=s.split('十',1); return (DIGITS.get(a,1))*10+DIGITS.get(b,0)
    return DIGITS.get(s,0)

def literal(s):
    pats=[
        r'^(?:有沒有|有|是否有)\s*(?:一首|首)?\s*(?:叫做|叫作|叫|名為)\s*(.+?)(?:的歌(?:曲)?)?(?:嗎|呢)?[?。]*$',
        r'^(?:有沒有|有|是否有)\s*(.+?)\s*(?:這個|這樣的|這首)?\s*(?:歌名|曲名|歌曲名稱)(?:的歌(?:曲)?)?(?:嗎|呢)?[?。]*$',
        r'^(?:歌名|曲名|歌曲名稱)\s*(?:叫做|叫作|叫|是|為|名為)\s*(.+?)[?。]*$',
        r'^(?:找歌|查歌|搜尋歌曲|查詢歌曲|/1)\s*[:：]?\s+(.+)$',
        r'^(?:找|查|搜尋)\s*(.+?)\s*(?:這首歌|這首歌曲)$',
        r'^(.+?)\s*(?:是誰的歌|是哪位歌手的歌|誰唱的歌)[?。]*$',
    ]
    for p in pats:
        m=re.fullmatch(p,s,re.I)
        if m and title(m[1]): return title(m[1])
    if len(s)>2 and s[0] in '「『"\'' and s[-1] in '」』"\'': return title(s)
    return ''

def suffix(s):
    q=re.sub(r'[?？!！。]+$','',s.strip())
    m=re.fullmatch(r'(.+?)\s*(?:是|收錄於|收錄在|出自|來自)\s*(.*?)\s*哪(?:一)?(?:張|個)?(?:專輯|EP)(?:裡面|裡|中)?(?:的)?(?:收錄曲|收錄歌曲|歌曲|歌|曲目|一首歌)?(?:嗎|呢)?',q,re.I)
    if m:
        t=title(re.sub(r'^(?:請問|幫我查|我想知道)\s*','',m[1]))
        a=title(re.sub(r'的\s*$','',m[2]))
        if CURRENT.fullmatch(t): return 'related_album','song','','所屬專輯'
        if t: return 'related_album','song',t+(' by '+a if a else ''),'所屬專輯'
    for act,kind,pat in ACTIONS:
        m=re.search(r'(?:(?:的|有沒有|是否有|有)\s*)?(?P<op>'+pat+r')\s*(?:是多少|是什麼|多少|嗎|呢|有哪些|有什麼)?$',q,re.I)
        if not m: continue
        target=q[:m.start()].strip()
        target=re.sub(r'^(?:請問|請幫我查|幫我查|請查|查詢|我想知道|查|搜尋)\s*','',target)
        target=re.sub(r'(?:的|有沒有|是否有|有)\s*$','',target).strip()
        if CURRENT.fullmatch(target): target=''
        if act=='bonus': target=re.sub(r'\s*(?:日版|日本版|日本發行版)$','',target).strip()
        # Avoid treating "Monkey"/"Album" within an English title as a suffix.
        if target and target[-1].isascii() and target[-1].isalnum() and m.start('op')>0 and q[m.start('op')-1].isascii() and q[m.start('op')-1].isalnum(): continue
        return act,kind,target,m['op']
    return None

def route(raw,s):
    x=tidy(raw); lower=x.casefold()
    if lower in SYSTEM: return make(SYSTEM[lower],raw=x)
    if lower in MODES: return make('mode',MODES[lower],raw=x)
    m=re.match(r'^/([123])\s+(.+)$',x,re.S)
    if m:
        k={'1':'song','2':'album','3':'lyric'}[m[1]]
        return make('search',k,*named(m[2]),raw=x) if k!='lyric' else make('identify','lyric',m[2],raw=x)
    lit=literal(x)
    if lit: return make('search','song',*named(lit,False),raw=x)
    m=re.match(r'^(?:搜尋專輯|查詢專輯|找專輯)\s*[:：]?\s+(.+)$',x)
    if m: return make('search','album',*named(m[1]),raw=x)
    m=re.match(r'^(?:歌詞尋歌|用歌詞找歌|歌詞片段|找這段歌詞|歌詞好像有|歌詞是)\s*[:：]?\s*(.+)$',x,re.S)
    if m: return make('identify','lyric',m[1],raw=x)
    m=re.match(r'^(?:(?:請|幫我|請幫我)?(?:逐句)?(?:翻譯|譯成中文|翻成中文|中文對照))\s*[:：]?\s*(.*)$',x,re.S)
    if m: return make('translate','text',m[1],raw=x)
    # Selection is only interpreted against the active visible list.
    m=re.match(r'^'+NUM+r'\s*(?:的)?\s*(.*)$',x,re.I)
    if m:
        n=number(m[1] or m[2])
        tail=m[3].strip()
        if n and (m[1] or s.get('active_list')) and (not tail or suffix(tail) or tail in ('版本','專輯','歌曲')):
            op=suffix(tail) if tail else None
            return make('select',op[0] if op else '',detail=op[3] if op else '',number=n,raw=x)
    m=re.fullmatch(r'(?:查看更多|更多|下一頁|下一批|more|next|還有嗎|還有呢|其他候選|換一首|不是這首|猜錯|再找|繼續找)',x,re.I)
    if m: return make('more',raw=x)
    # Explicit identifiers or actions override waiting state.
    version_choice=re.fullmatch(r'(?:歌曲|專輯)(?:的)?版本',x)
    mode=s.get('search_mode','idle')
    active=s.get('entity_type','')
    # One-shot search mode gives literal priority to bare function words.
    if mode in ('song','album') and lower in AMBIGUOUS: return make('search',mode,x,raw=x)
    purchase=re.match(r'^(?:哪裡(?:可以)?買|我?(?:想|要)(?:購)?買)\s*(.*)$',x,re.I)
    if purchase:
        body=re.sub(r'\s*(?:cd|黑膠|彩膠|vinyl|專輯)\s*$','',purchase[1],flags=re.I).strip()
        return make('buy','album',*named(body),raw=x) if body else make('current','album',detail='buy',raw=x)
    op=suffix(x)
    if op:
        act,kind,t,d=op
        if lower in AMBIGUOUS and not active: return make('clarify_keyword','song',x,detail=d,raw=x)
        if act=='ambiguous_versions':
            if not t and active: return make('current',active,detail='versions' if active=='album' else 'song_versions',raw=x)
            return make('clarify_version','',title(t),raw=x)
        if not t: return make('current',kind,detail=act,raw=x)
        # "這首歌的 ..." handled above; named target is parsed separately.
        if act=='album_info' and re.fullmatch(r'(?:這首歌|那首歌|這首|那首)(?:的)?',t): return make('current','song',detail='related_album',raw=x)
        t,a=named(t,kind=='album' or bool(re.search(r'\s的\s|[A-Za-z]的',t)))
        return make(act,kind,t,a,d,raw=x)
    m=re.match(r'^(?:哪裡(?:可以)?買|我(?:想|要)(?:購)?買)\s*(.*)$',x)
    if m:
        body=re.sub(r'\s*(?:cd|黑膠|彩膠|vinyl|專輯)\s*$','',m[1],flags=re.I).strip()
        return make('buy','album',*named(body),raw=x) if body else make('current','album',detail='buy',raw=x)
    if s.get('awaiting_translation') and ('\n' in x or len(x.split())>=8): return make('translate','text',x,raw=x)
    if mode=='lyric': return make('identify','lyric',x,raw=x)
    if mode=='pasted-lyrics': return make('translate','text',x,raw=x)
    if mode in ('song','album'): return make('search',mode,*named(x,mode=='album' or bool(re.search(r'\s的\s|[A-Za-z]的\s*|\s*的[A-Za-z]',x))),raw=x)
    if '\n' in x or len(x.split())>=9 or re.search(r'有一首.*歌詞|歌詞.*好像',x): return make('identify','lyric',x,raw=x)
    # Direct track selection by title is executed only if it matches visible track list.
    if s.get('active_list')=='tracklist' and any(str(t.get('song','')).casefold()==lower for t in s.get('tracklist',[])):
        return make('select_track_name','song',x,raw=x)
    if re.search(r'^(?:歌手|藝人)\s*[:：]|(?:的)?(?:所有|全部)歌曲$',x):
        return make('clarify_artist','',re.sub(r'^(?:歌手|藝人)\s*[:：]\s*','',x),raw=x)
    t,a=named(x,bool(re.search(r'\s的\s|[A-Za-z]的\s*|\s*的[A-Za-z]',x)))
    if a: return make('search','song',t,a,raw=x)
    if re.search(r'請問|幫我|我想|這首歌|那首歌|是什麼|是哪一首|你知道',x) or len(x)>100:
        return make('fallback','',x,raw=x)
    return make('search','song',title(x),raw=x)
