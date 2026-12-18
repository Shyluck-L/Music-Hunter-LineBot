import os, sys, types, logging, time, unittest, threading, json
from unittest.mock import Mock, patch
os.environ.update(LINE_CHANNEL_SECRET='test',LINE_CHANNEL_ACCESS_TOKEN='test',GEMINI_API_KEY='test',TAVILY_API_KEY='test')
# The execution sandbox lacks deployment packages. Stub their initialization,
# but import both real uploaded application modules and exercise real routing.
def module(name,**fields):
    m = types.ModuleType(name)
    for k,v in fields.items(): setattr(m,k,v)
    sys.modules[name] = m
    return m
class Flask:
    def __init__(self,*a): self.logger=logging.getLogger('test'); self.view_functions={}
    def route(self,*a,**k):
        def wrap(f): self.view_functions[f.__name__]=f; return f
        return wrap
class Handler:
    def __init__(self,*a): pass
    def add(self,*a,**kw): return lambda f:f
class Dummy:
    def __init__(self,*a,**kw): pass
    def __enter__(self): return self
    def __exit__(self,*a): pass
    def __getattr__(self,name): return lambda *a,**kw:None
module('flask',Flask=Flask,request=Dummy(),abort=Mock(),send_file=Mock())
module('linebot')
module('linebot.v3',WebhookHandler=Handler)
module('linebot.v3.exceptions',InvalidSignatureError=type('InvalidSignatureError',(Exception,),{}))
module('linebot.v3.webhooks',MessageEvent=Dummy,TextMessageContent=Dummy,PostbackEvent=Dummy)
module('linebot.v3.messaging',**{x:Dummy for x in ('Configuration','ApiClient','MessagingApi','ReplyMessageRequest','PushMessageRequest','TextMessage','FlexMessage','FlexContainer')})
class RequestException(Exception): pass
class Timeout(RequestException): pass
class Session:
    def __init__(self): self.headers={}
module('requests',Session=Session,RequestException=RequestException,Timeout=Timeout,post=Mock(),get=Mock())
module('gradio',**{x:Dummy for x in ('Blocks','Markdown','Textbox','Button','Accordion','Examples')})
g=module('google'); g.genai=module('google.genai',Client=lambda **kwargs:types.SimpleNamespace(models=types.SimpleNamespace(generate_content=Mock())))
import line_bot as bot
import music_hunter_core as core

class Response:
    def __init__(self,status=200,data=None): self.status_code=status; self.ok=status<400; self.data=data if data is not None else {}; self.headers={}
    def json(self): return self.data

def wait_for(cond,timeout=2):
    stop=time.monotonic()+timeout
    while time.monotonic()<stop:
        if cond(): return True
        time.sleep(.005)
    return False

