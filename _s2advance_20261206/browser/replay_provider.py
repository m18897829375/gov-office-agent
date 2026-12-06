"""Loopback-only streamed OpenAI transcript responder. No upstream forwarding or model."""
from collections import Counter
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import re
import threading
import time

def read(path):
    return json.loads(path.read_bytes())

def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()

def frames(path):
    result=[]
    for row in map(json.loads,path.read_text('utf8').splitlines()):
        data=row.get('data',{})
        if row['type']=='assistant/message':
            result.append(data['message']['content'])
        elif row['type']=='assistant/attempt':
            blocks=[{'type':'tool-call','id':s['id'],'name':s['name'],'arguments':''.join(s['args'])}
                    for s in data['stream'] if s['type']=='tool-call-chunks']
            if blocks:
                result.append(blocks)
    return result

class Responder(ThreadingHTTPServer):
    def __init__(self, log):
        super().__init__(('127.0.0.1',0), Handler)
        self.log=log
        self.case=None
        self.counts=Counter()
        self.peer_thread=threading.Thread(target=self.serve_forever,daemon=True)

    def activate(self, case, source):
        self.case=case
        meta=read(source.parent/'meta.json')
        self.original_task=meta['business_task_id']
        self.original_token=meta['_dsh']['session_id']
        self.recorded=frames(source)
        self.source=source
        self.counts.clear()

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        if self.path!='/v1/chat/completions':
            self.send_error(404)
            return
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        msgs=body['messages']
        texts='\n'.join(str(m.get('content','')) for m in msgs if m['role']=='user')
        task=re.search(r'task_id\s*=\s*"(task-\d+)"',texts)
        session=re.search(r'dshtok-[a-zA-Z0-9_-]+',texts)
        if not (task and session and self.server.case):
            self.send_error(400,'No replay binding')
            return
        sid=session[0]
        i=self.server.counts[sid]
        self.server.counts[sid]+=1
        use_source=('initial' in sid and i<len(self.server.recorded))
        blocks=self.server.recorded[i] if use_source else [{'type':'text','text':'DONE'}]
        calls=[]
        words=[]
        for b in blocks:
            if b['type']=='tool-call':
                arguments=b['arguments'].replace(self.server.original_task,task[1]).replace(self.server.original_token,sid)
                calls.append(dict(index=len(calls),id=b['id'],type='function',function=dict(name=b['name'],arguments=arguments)))
            elif b['type']=='text':
                words.append(b['text'])
        log={'case':self.server.case,'task':task[1],'session_binding':sid,'step':i+1,
             'source':str(self.server.source),'recorded_step':use_source,
             'tools':[c['function']['name'] for c in calls],'stream':body.get('stream')}
        with self.server.log.open('a',encoding='utf8') as f:
            f.write(json.dumps(log,ensure_ascii=False)+'\n')
        delta={'role':'assistant'}
        if calls: delta['tool_calls']=calls
        if words: delta['content']=''.join(words)
        def chunk(d,reason=None):
            return {'id':'replay-'+str(i),'object':'chat.completion.chunk','created':int(time.time()),'model':body['model'],
                    'choices':[{'index':0,'delta':d,'finish_reason':reason}]}
        wire=''.join('data: '+json.dumps(o,ensure_ascii=False)+'\n\n' for o in (chunk(delta),chunk({},'tool_calls' if calls else 'stop')))+'data: [DONE]\n\n'
        payload=wire.encode()
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.send_header('Content-Length',str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
