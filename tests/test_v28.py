import os, json, tempfile, time, threading, unittest
from unittest.mock import patch, Mock
from test_fixture import bot,core,Response,wait_for
import mh_service as v
import mh_router as r
import mh_rights as rights
import mh_budget as budget
import app as music

A='aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
R='bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb'
T='cccccccc-cccc-cccc-cccc-cccccccccccc'
G={'id':A,'title':'Positions','first-release-date':'2020-10-30','primary-type':'Album','artist-credit':[{'name':'Ariana Grande','artist':{'name':'Ariana Grande'}}]}
S={'id':T,'song':'34+35','artist':'Ariana Grande','date':'2020-10-30','albums':[{'id':A,'title':'Positions','date':'2020-10-30'}]}
RELEASE={'id':R,'title':'Positions','count':2,'date':'2020-10-30','country':'US','official':True,'media':{'CD'},'note':'','formats':['CD']}
TRACK={'id':R,'title':'Positions','release-group':{'id':A,'title':'Positions'},'artist-credit':G['artist-credit'],'media':[{'tracks':[{'title':'safety net','recording':{'id':T,'title':'safety net','artist-credit':G['artist-credit']}}]}]}
class RouterTests(unittest.TestCase):
    def test_cases(self):
        cases=[
            ('有叫 BPM 的歌嗎',{},'search','song','BPM'),
            ('有BPM這個歌名的歌嗎',{},'search','song','BPM'),
            ('歌名叫 Key',{},'search','song','Key'),
            ('Tempo by Artist',{},'search','song','Tempo'),
            ('BPM',{},'clarify_keyword','song','BPM'),
            ('BPM',{'search_mode':'song'},'search','song','BPM'),
            ('BPM',{'search_mode':'album'},'search','album','BPM'),
            ('BPM',{'entity_type':'song'},'current','song',''),
            ('歌名叫做 /0',{},'search','song','/0'),
            ('/0',{},'reset','',''),
            ('Positions',{},'search','song','Positions'),
            ('Positions 專輯',{},'album_info','album','Positions'),
            ('Positions 的 BPM',{},'features','song','Positions'),
            ('Positions 在哪買',{},'buy','album','Positions'),
            ('Positions 有幾個版本',{},'clarify_version','','Positions'),
            ('34+35',{},'search','song','34+35'),
            ('第三首歌詞',{},'select','lyrics',''),
            ('第二個版本',{},'select','',''),
            ('第三首 Key',{},'select','features',''),
            ('Perfect 的 BPM',{},'features','song','Perfect'),
            ('Positions 有 Bonus Tracks 嗎',{},'bonus','album','Positions'),
            ('日版加收哪些',{'entity_type':'album'},'current','album',''),
            ('想買 CD',{'entity_type':'album'},'current','album',''),
            ('歌詞解讀',{},'current','song',''),
            ('原文歌詞',{},'current','song',''),
            ('返回專輯',{},'back_album','',''),
            ('這首歌的BPM',{},'current','song',''),
            ('翻譯：hello\nworld',{},'translate','text','hello\nworld'),
            ('找 BPM 這首歌',{'entity_type':'song'},'search','song','BPM'),
        ]
        for raw,state,action,target,title in cases:
            with self.subTest(raw=raw):
                i=r.route(raw,state); self.assertEqual((i.action,i.target,i.title),(action,target,title))
    def test_long_lyric(self):
        self.assertEqual(r.route('music dancing in the night we could be so high for no reason',{}).action,'identify')
    def test_named_album_artist(self):
        x=r.route('glass animal的I Love You So F***ing Much. 專輯版本',{})
        self.assertEqual((x.action,x.artist,x.title),('versions','glass animal','I Love You So F***ing Much.'))

class Integration(unittest.TestCase):
    def setUp(self):
        self.api=[]; bot.jobs.clear(); core.state.clear(); core.seen.clear(); v.VIEWS.clear()
        budget.counts.clear(); budget.cooldown.clear()
        self.patchers=[patch.object(bot,'line_post',side_effect=self.post),patch.object(core,'cover',return_value=None),patch.object(v.lyrics,'song_candidates',return_value=([S],[],True)),patch.object(bot,'album_matches',return_value=([G],[])),patch.object(music,'editions_for',return_value=([RELEASE],None,False)),patch.object(music,'mb',side_effect=self.mb),patch.object(core,'search_sources',return_value=[{'title':'34+35 Ariana Grande 110 BPM','summary':'Ariana Grande 34+35 BPM: 110; C major; time signature 4/4','url':'https://example.com'}])]
        self.mocks=[p.start() for p in self.patchers]
        self.addCleanup(lambda:[p.stop() for p in self.patchers])
    def post(self,path,payload,*a):
        self.api.append((path,payload)); return Response()
    def mb(self,path,*args):
        if path.startswith('release-group/'): return G,None
        if path.startswith('release/'): return TRACK,None
        return {},None
    def submit(self,text,uid='U1',private=True,actor='U1',kind='message'):
        self.api.clear()
        bot.submit(uid,'token',kind,text,private,time.monotonic(),actor)
        self.assertTrue(wait_for(lambda:uid in bot.jobs and bot.jobs[uid].done and not bot.jobs[uid].sending,timeout=3))
        return bot.jobs[uid]
    def messages(self): return [m for path,p in self.api if path=='/message/reply' for m in p['messages']]
    def text(self): return '\n'.join(m.get('text','') for m in self.messages())
    def test_pending_action_bpm(self):
        self.mocks[2].return_value=([S,{**S,'id':'other','artist':'Other'}],[],True)
        self.submit('Perfect 的 BPM')
        self.assertEqual(core.get_state('U1')['pending_action'],'features')
        self.submit('第一首')
        self.assertIn('BPM',self.text()); self.assertNotIn('調性（Key）',self.text())
    def test_bpm_no_llm(self):
        with patch.object(core,'safe_parse') as llm:
            self.submit('BPM'); self.assertIn('你想搜尋',self.text())
            llm.assert_not_called()
    def test_search_mode_short(self):
        self.submit('搜尋歌曲'); self.submit('BPM')
        self.mocks[2].assert_called_with('BPM','',{'left':12},pages=2)
    def test_album_and_song_navigation(self):
        self.submit('34+35 by Ariana Grande'); self.assertEqual(core.get_state('U1')['entity_type'],'song')
        self.submit('所屬專輯'); self.assertEqual(core.get_state('U1')['entity_type'],'album')
        self.submit('BPM'); self.assertIn('未選定歌曲',self.text())
        self.submit('曲目列表'); self.assertIn('safety net',self.text())
        self.submit('safety net'); self.assertEqual(core.get_state('U1')['selected_song']['song'],'safety net')
        self.submit('返回專輯'); self.assertEqual(core.get_state('U1')['album_id'],A)
    def test_album_basic_does_not_fetch_editions(self):
        self.submit('Positions 專輯'); self.mocks[4].assert_not_called()
    def test_direct_album_bonus(self):
        with patch.object(bot,'show_bonus') as b:
            self.submit('Positions Bonus Tracks'); b.assert_called_once_with('U1',False)
    def test_version_selection_and_purchase(self):
        self.submit('Positions 專輯版本')
        self.assertEqual(core.get_state('U1')['active_list'],'release')
        self.submit('第一個版本')
        self.assertIn('safety net',self.text())
        self.submit('想買彩膠')
        from urllib.parse import unquote_plus
        self.assertIn('彩膠',unquote_plus(json.dumps(self.messages(),ensure_ascii=False)))
        self.assertTrue(any(m['type']=='flex' for m in self.messages()))
    def test_ordinal_paging_stable(self):
        items=[{**S,'id':f'id{i}','artist':f'Singer{i}','date':str(2000+i)} for i in range(12)]
        self.mocks[2].return_value=(items,[],True)
        self.submit('34+35')
        first=core.get_state('U1')['candidates'][0]['id']
        self.submit('查看更多'); self.assertEqual(core.get_state('U1')['candidates'][0]['id'],first)
        self.submit('第一首'); self.assertEqual(core.get_state('U1')['selected_song']['id'],first)
    def test_out_of_range_hidden(self):
        self.mocks[2].return_value=([{**S,'id':f'id{i}','artist':f'Artist {i}'} for i in range(12)],[],True)
        self.submit('34+35'); self.submit('第十一首'); self.assertIn('沒有這個編號',self.text())
    def test_lyrics_candidate_direct(self):
        core.update_state('U1',active_list='lyric',lyric_shown=[['34+35','ariana grande']],lyric_candidates=[S])
        with patch.object(v.lyrics,'show_lyrics') as show:
            self.submit('第一首的歌詞'); show.assert_called_once_with('U1')
    def test_unlicensed_lyrics_no_network(self):
        self.submit('34+35 by Ariana Grande')
        with patch.dict(os.environ,{'LINE_LYRICS_ACCESS':'public'}),patch.object(rights,'records',return_value=[]),patch.object(v.lyrics.requests,'get') as get:
            self.submit('歌詞'); self.assertIn('授權',self.text()); get.assert_not_called()
    def test_authorized_original_and_translation_cache(self):
        self.submit('34+35 by Ariana Grande')
        rec={'recording_id':T,'source':'lrclib','source_id':'1','verified':True,'evidence':'test license','rights_version':'1','territory':'worldwide','expires_at':'2099-01-01T00:00:00Z','permissions':['reproduce','provide_original','translate','provide_translation','send_to_translation_service','cache']}
        source={'id':1,'trackName':'34+35','artistName':'Ariana Grande','albumName':'Positions','plainLyrics':'Original test line\nAnother test line\nOriginal test line'}
        rights.CACHE.clear()
        with patch.dict(os.environ,{'LINE_LYRICS_ACCESS':'public'}),patch.object(rights,'records',return_value=[rec]),patch.object(v.lyrics.requests,'get',return_value=Response(data=source)),patch.object(bot,'bounded_gemini',return_value={'translations':[{'i':1,'zh':'測試一'},{'i':2,'zh':'測試二'}]}) as gem:
            self.submit('原文歌詞'); self.assertIn('Original test line',self.text()); gem.assert_not_called()
            self.submit('歌詞'); self.assertEqual(self.text().count('測試一'),2)
            self.submit('歌詞'); self.assertEqual(gem.call_count,1)
    def test_stale_postback(self):
        self.submit('Positions 專輯'); actions=self.messages()[-1]['quickReply']['items']
        data=next(x['action']['data'] for x in actions if 'data' in x['action'])
        self.assertIsNotNone(v.resolve_postback('U1',data))
        self.submit('34+35'); self.assertIsNone(v.resolve_postback('U1',data))
        self.assertIsNone(v.resolve_postback('U2',data))
    def test_help_keeps_entity(self):
        self.submit('34+35'); self.submit('使用說明')
        self.assertEqual(core.get_state('U1')['selected_song']['id'],T)
    def test_new_search_failure_no_old_song(self):
        self.submit('34+35'); self.mocks[2].return_value=([],[],True)
        self.submit('歌名叫做BPM'); self.assertFalse(core.get_state('U1').get('selected_song'))
    def test_reset_cancels(self):
        self.submit('34+35'); bot.reset_chat('U1','t',time.monotonic())
        self.assertFalse(core.get_state('U1')); self.assertNotIn('U1',bot.jobs)
    def test_group_isolation(self):
        from types import SimpleNamespace as N
        one=N(source=N(group_id='G',user_id='U1')); two=N(source=N(group_id='G',user_id='U2'))
        self.assertNotEqual(bot.chat_id(one)[0],bot.chat_id(two)[0]); self.assertFalse(bot.chat_id(one)[1])
    def test_long_result(self):
        with patch.object(core,'process',side_effect=lambda uid,raw:core.push_text(uid,'🎵'*13000)):
            j=self.submit('x')
        self.assertEqual(len(j.pages),2); self.assertTrue(all(bot.units(m.get('text',''))<=4000 for page in j.pages for m in page))
    def test_background_result(self):
        go=threading.Event()
        def work(uid,raw): go.wait(1); core.push_text(uid,'完成結果')
        with patch.object(core,'process',side_effect=work),patch.object(bot,'REPLY_WAIT',.01):
            bot.submit('U1','token','message','x',True,time.monotonic())
            self.assertTrue(wait_for(lambda:bool(self.messages())))
            self.assertIn('背景處理',self.text()); go.set(); self.assertTrue(wait_for(lambda:bot.jobs['U1'].done))
            self.api.clear(); bot.get_result('U1','token2',time.monotonic()); self.assertTrue(wait_for(lambda:bool(self.messages())))
            self.assertIn('完成結果',self.text())

    def test_invalid_flex_fallback(self):
        def bad(path,payload,*args):
            self.api.append((path,payload))
            return Response(400 if 'validate' in path else 200)
        with patch.object(bot,'line_post',side_effect=bad):
            self.submit('Positions 專輯')
        self.assertTrue(all(m['type']=='text' for m in self.messages()))
        self.assertIn('Positions',self.text())
    def test_duplicate_webhook(self):
        from types import SimpleNamespace as N
        event=N(webhook_event_id='unique',source=N(user_id='U1'),message=N(text='34+35'),reply_token='tok')
        bot.on_message(event); bot.on_message(event)
        self.assertTrue(wait_for(lambda:'U1' in bot.jobs and bot.jobs['U1'].done))
        self.assertEqual(self.mocks[2].call_count,1)
    def test_reset_blocks_old_write(self):
        began=threading.Event(); go=threading.Event()
        def work(uid,raw):
            began.set(); go.wait(1)
            core.update_state(uid,song='OLD')
        with patch.object(core,'process',side_effect=work):
            bot.submit('U1','one','message','x',True,time.monotonic())
            self.assertTrue(began.wait(.5)); j=bot.jobs['U1']
            bot.reset_chat('U1','two',time.monotonic()); go.set()
            self.assertTrue(wait_for(lambda: j.cancelled))
            time.sleep(.03)
            self.assertFalse(core.get_state('U1'))
    def test_pasted_translation(self):
        raw='\n'.join(f'Original test {i}' for i in range(40))
        def translate(prompt):
            return {'translations':[{'zh':'中譯'} for _ in json.loads(prompt.split('原文行：')[-1])]}
        with patch.object(bot,'bounded_gemini',side_effect=translate):
            self.submit('翻譯：'+raw)
        self.assertEqual(self.text().count('中譯'),40)
        self.assertIn('Original test 39',self.text())
    def test_title_with_de(self):
        self.assertEqual(r.route('歌名叫做我的歌',{}).title,'我的歌')
        self.assertEqual(r.route('我的歌',{}).title,'我的歌')
    def test_reply_failure_retrievable(self):
        def broke(path,payload,*args):
            self.api.append((path,payload))
            if path=='/message/reply' and payload['replyToken']=='token': raise bot.requests.Timeout()
            return Response()
        with patch.object(bot,'line_post',side_effect=broke):
            j=self.submit('34+35')
            self.assertEqual(j.next_page,0); self.api.clear()
            bot.get_result('U1','recovery',time.monotonic())
            self.assertTrue(wait_for(lambda:j.next_page==1))
    def test_album_artist_does_not_replace_song(self):
        self.submit('34+35'); self.submit('所屬專輯')
        self.assertEqual(core.get_state('U1')['selected_song']['artist'],'Ariana Grande')
        self.assertEqual(core.get_state('U1')['selected_album']['artist'],'Ariana Grande')
    def test_rights_group_block(self):
        self.submit('34+35',uid='G|U1',private=False)
        with patch.dict(os.environ,{'LINE_LYRICS_ACCESS':'public','LINE_LYRICS_ALLOW_GROUP':'false'}),patch.object(v.lyrics.requests,'get') as get:
            self.submit('歌詞',uid='G|U1',private=False); self.assertIn('未開放',self.text()); get.assert_not_called()

class Policies(unittest.TestCase):
    def test_rights_fail_closed(self):
        rec={'recording_id':T,'source':'lrclib','source_id':'1','verified':True,'evidence':'test','rights_version':'1','territory':'worldwide','expires_at':'2099-01-01T00:00:00Z','permissions':['reproduce','provide_original']}
        self.assertTrue(rights.valid(rec,T,'original','1'))
        self.assertFalse(rights.valid(rec,T,'translate','1'))
        self.assertFalse(rights.valid(rec,T,'original','2'))
        self.assertFalse(rights.valid({**rec,'expires_at':'2020-01-01T00:00:00Z'},T,'original'))
        self.assertFalse(rights.valid({**rec,'verified':False},T,'original'))
    def test_access(self):
        with patch.dict(os.environ,{'LINE_LYRICS_ACCESS':'public','LINE_LYRICS_ALLOW_GROUP':'false'}):
            self.assertTrue(rights.uid_allowed('U1',True)); self.assertFalse(rights.uid_allowed('U1',False))
        with patch.dict(os.environ,{'LINE_LYRICS_ACCESS':'private','LINE_LYRICS_USER_IDS':'U1'}):
            self.assertTrue(rights.uid_allowed('U1',True)); self.assertFalse(rights.uid_allowed('U2',True))
    def test_bonus_actual_track_comparison(self):
        original={**RELEASE,'count':3}
        deluxe={**RELEASE,'id':'deluxe','title':'Positions (deluxe)','count':4,'date':'2021-02-01'}
        tracks=[{'title':x,'id':x} for x in ('A','B','C')]
        with patch.object(music,'tracklist',side_effect=lambda rid,b: (tracks if rid==R else tracks+[{'title':'Extra','id':'extra'}],None)):
            text=music.bonus_result(G,[original,deluxe],[],{'left':10})
        self.assertIn('Extra',text); self.assertIn('發行紀錄',text)
    def test_no_verified_standard(self):
        deluxe={**RELEASE,'title':'Positions deluxe','count':19}
        self.assertIn('無法可靠比較',music.bonus_result(G,[deluxe],[],{'left':4}))
    def test_budget_and_429(self):
        budget.counts.clear(); budget.cooldown.clear()
        token=budget.bind('u',lambda:None)
        try:
            with patch.dict(os.environ,{'MH_GEMINI_JOB':'1'}):
                self.assertTrue(budget.permit('gemini')); self.assertFalse(budget.permit('gemini'))
                self.assertEqual(budget.snapshot()['gemini'],1)
            budget.rate_limited('lrclib'); self.assertFalse(budget.permit('lrclib'))
        finally: budget.unbind(token); budget.cooldown.clear()
if __name__=='__main__': unittest.main(verbosity=2)
