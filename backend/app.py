"""DABS Data Locker — server-authoritative game API.
PostgreSQL production storage; SQLite for local development.
"""
import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from threading import Lock
from pathlib import Path
from typing import Any, Literal
from fastapi import FastAPI, HTTPException, Request, Depends
from fastapi.responses import JSONResponse, StreamingResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from hunt_questions import question

ROOT=Path(__file__).resolve().parent
DB=Path(os.environ.get('DATABASE_PATH',str(ROOT/'dabs_game.db')))
DATABASE_URL=os.environ.get('DATABASE_URL','').strip()
if os.environ.get('PRODUCTION') and (not DATABASE_URL or not os.environ.get('SECRET_KEY') or not os.environ.get('ADMIN_PASSWORD')):
    raise RuntimeError('Production requires DATABASE_URL, SECRET_KEY and ADMIN_PASSWORD')
DURATION=int(os.environ.get('EVENT_MINUTES','150'))*60
SECRET=os.environ.get('SECRET_KEY',secrets.token_hex(32))
ADMIN_PASSWORD=os.environ.get('ADMIN_PASSWORD','')
SECURE=os.environ.get('COOKIE_SECURE','0')=='1'
EVENT_CONTROLLED=os.environ.get('EVENT_CONTROLLED','1' if os.environ.get('PRODUCTION') else '0')=='1'
SHOW_TEAM_SCORES=os.environ.get('SHOW_TEAM_SCORES','1' if not os.environ.get('PRODUCTION') else '0')=='1'
app=FastAPI(title='DABS Treasure Hunt', version='4.0', docs_url=None if os.environ.get('PRODUCTION') else '/docs')
app.add_middleware(SessionMiddleware,secret_key=SECRET,https_only=SECURE,same_site='lax',max_age=60*60*12)

_pool=None
_pool_lock=Lock()

class PostgresConnection:
    def __init__(self, conn): self.conn=conn
    def execute(self, sql, args=()):
        if sql=='BEGIN IMMEDIATE': return None
        sql=sql.replace('?', '%s')
        return self.conn.execute(sql,args)
    def commit(self): self.conn.commit()

@contextmanager
def dbcon():
    global _pool
    if DATABASE_URL:
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool
        with _pool_lock:
            if _pool is None:
                _pool=ConnectionPool(DATABASE_URL,min_size=0,max_size=8,timeout=30,
                    kwargs={'row_factory':dict_row,'prepare_threshold':None,'connect_timeout':10,'sslmode':'require'},open=True)
        with _pool.connection() as conn:
            yield PostgresConnection(conn)
    else:
        DB.parent.mkdir(parents=True,exist_ok=True)
        c=sqlite3.connect(DB,timeout=15)
        c.row_factory=sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        c.execute('PRAGMA busy_timeout=15000')
        try:
            with c: yield c
        finally: c.close()

# Independent v4 tables preserve previous tournament records.
SCHEMA='''
CREATE TABLE IF NOT EXISTS hunt_event(id INTEGER PRIMARY KEY, opened INTEGER NOT NULL, started DOUBLE PRECISION, ended DOUBLE PRECISION);
CREATE TABLE IF NOT EXISTS hunt_station(stage INTEGER PRIMARY KEY, label TEXT NOT NULL, clue TEXT NOT NULL, secret TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS hunt_team(id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, password TEXT NOT NULL, language TEXT NOT NULL, code TEXT NOT NULL UNIQUE, token TEXT NOT NULL, started DOUBLE PRECISION, finished DOUBLE PRECISION, stage INTEGER NOT NULL DEFAULT 0, verified INTEGER NOT NULL DEFAULT 0, wrong INTEGER NOT NULL DEFAULT 0, violations INTEGER NOT NULL DEFAULT 0, locked INTEGER NOT NULL DEFAULT 0, last_violation DOUBLE PRECISION NOT NULL DEFAULT 0, pin TEXT, pin_until DOUBLE PRECISION, pin_attempts INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS hunt_question(team TEXT NOT NULL REFERENCES hunt_team(id) ON DELETE CASCADE, stage INTEGER NOT NULL, fingerprint TEXT NOT NULL UNIQUE, payload TEXT NOT NULL, PRIMARY KEY(team,stage));
CREATE TABLE IF NOT EXISTS hunt_log(id TEXT PRIMARY KEY, team TEXT, action TEXT NOT NULL, at DOUBLE PRECISION NOT NULL, detail TEXT NOT NULL);
'''
with dbcon() as c:
    for stmt in SCHEMA.split(';'):
        if stmt.strip(): c.execute(stmt)
    c.execute('INSERT INTO hunt_event VALUES(1,1,NULL,NULL) ON CONFLICT DO NOTHING')
    for i in range(6): c.execute('INSERT INTO hunt_station VALUES(?,?,?,?) ON CONFLICT DO NOTHING',(i,f'Checkpoint {i+1}' if i<5 else 'Final destination','Location clue not configured',secrets.token_urlsafe(18)))
    if DATABASE_URL:
        for t in ['hunt_event','hunt_station','hunt_team','hunt_question','hunt_log']:
            c.execute(f'ALTER TABLE {t} ENABLE ROW LEVEL SECURITY'); c.execute(f'REVOKE ALL ON TABLE {t} FROM PUBLIC, anon, authenticated')

def fail(msg,status=400): raise HTTPException(status,msg)
def log(c,team,action,detail=''):
    c.execute('INSERT INTO hunt_log VALUES(?,?,?,?,?)',(secrets.token_hex(16),team,action,time.time(),detail))
def event(c,lock=False):
    if lock: c.execute('BEGIN IMMEDIATE')
    return c.execute('SELECT * FROM hunt_event WHERE id=1'+(' FOR UPDATE' if lock and DATABASE_URL else '' )).fetchone()
def running(e): return e['started'] is not None and e['ended'] is None and time.time()<e['started']+10800

def csrf(req):
    if not req.session.get('csrf') or not secrets.compare_digest(req.session['csrf'],req.headers.get('x-csrf-token','')):fail('Refresh and try again.',403)
def role(req,kind):
    if req.session.get('role')!=kind:fail('Unauthorized',401)
def team(c,req):
    role(req,'team'); t=c.execute('SELECT * FROM hunt_team WHERE id=?',(req.session.get('id',''),)).fetchone()
    if not t or not secrets.compare_digest(t['token'],req.session.get('token','')):fail('Sign in again.',401)
    return t
def active(t,e):
    if t['locked']:fail('Team locked. Contact organizer.',423)
    if not running(e) or t['started'] is None or t['finished'] is not None or time.time()>=min(t['started']+900,e['started']+10800):fail('Hunt not active or time expired.',403)
def public(t,c,e):
    stage=t['stage']; now=time.time(); live=running(e) and t['started'] is not None and t['finished'] is None and not t['locked'] and now<t['started']+900
    out=dict(id=t['id'],name=t['name'],language=t['language'],digits=list(t['code'][:stage]),stage=stage,verified=bool(t['verified']),locked=bool(t['locked']),violations=t['violations'],wrong=t['wrong'],started=t['started'],finished=t['finished'],remaining=max(0,int(min(t['started']+900,(e['started'] or now)+10800)-now)) if t['started'] else 900,live=live,eventRunning=running(e))
    if live:
        out['clue']=c.execute('SELECT clue FROM hunt_station WHERE stage=?',(stage,)).fetchone()['clue']
        if stage<5 and t['verified']:
            q=json.loads(c.execute('SELECT payload FROM hunt_question WHERE team=? AND stage=?',(t['id'],stage)).fetchone()['payload']);out['question']={k:v for k,v in q.items() if k!='answer'}
    return out

def pw_hash(p):
    salt=secrets.token_hex(16);return salt+':'+hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(salt),250000).hex()
def pw_ok(p,h):
    salt,digest=h.split(':');return secrets.compare_digest(digest,hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(salt),250000).hex())
def session(req,**kw):
    req.session.clear(); req.session.update(csrf=secrets.token_urlsafe(24),**kw);return {'csrf':req.session['csrf'],'role':kw['role']}
class Login(BaseModel):
    name:str=Field(default='',max_length=60); password:str=Field(min_length=1,max_length=128); language:Literal['c','java','python','pseudo']='python'; station:int=Field(default=0,ge=0,le=5)
class Input(BaseModel):
    value:str=Field(max_length=200)
class Action(BaseModel):
    action:str=Field(max_length=30); ids:list[str]=Field(default_factory=list,max_length=200); stage:int=Field(default=0,ge=0,le=5); label:str=Field(default='',max_length=100); clue:str=Field(default='',max_length=500); confirmation:str=''
@app.get('/api/hello')
def hello(req:Request):
    if not req.session.get('csrf'):req.session['csrf']=secrets.token_urlsafe(24)
    return {'csrf':req.session['csrf'],'role':req.session.get('role','')}
@app.post('/api/register')
def register(x:Login,req:Request):
    csrf(req); name=x.name.strip();
    if len(name)<2 or len(x.password)<8:fail('Team name and password (8 characters minimum) required.')
    hashed=pw_hash(x.password)
    with dbcon() as c:
        e=event(c,True)
        if not e['opened'] or e['ended'] is not None or (e['started'] is not None and not running(e)):fail('Registration closed.')
        if c.execute('SELECT id FROM hunt_team WHERE lower(name)=lower(?)',(name,)).fetchone():fail('Team name already exists.')
        tid=secrets.token_hex(5);token=secrets.token_urlsafe(32)
        while True:
            code=str(10000+secrets.randbelow(90000))
            if not c.execute('SELECT id FROM hunt_team WHERE code=?',(code,)).fetchone():break
        c.execute('INSERT INTO hunt_team(id,name,password,language,code,token) VALUES(?,?,?,?,?,?)',(tid,name,hashed,x.language,code,token))
        for st in range(5):
            for _ in range(3000):
                seed=secrets.randbits(64); q=question(st,seed,x.language); canonical=question(st,seed,'pseudo'); canonical.pop('options',None); fp=hashlib.sha256(json.dumps(canonical,sort_keys=True).encode()).hexdigest()
                if not c.execute('SELECT fingerprint FROM hunt_question WHERE fingerprint=?',(fp,)).fetchone():break
            else:fail('Question capacity exhausted.',503)
            c.execute('INSERT INTO hunt_question VALUES(?,?,?,?)',(tid,st,fp,json.dumps(q)))
        log(c,tid,'register');return session(req,role='team',id=tid,token=token)
@app.post('/api/login')
def login(x:Login,req:Request):
    csrf(req)
    with dbcon() as c:
        event(c,True);t=c.execute('SELECT * FROM hunt_team WHERE lower(name)=lower(?)',(x.name.strip(),)).fetchone()
        if not t or not pw_ok(x.password,t['password']):fail('Invalid credentials.',401)
        token=secrets.token_urlsafe(32);c.execute('UPDATE hunt_team SET token=? WHERE id=?',(token,t['id']));return session(req,role='team',id=t['id'],token=token)
@app.post('/api/admin/login')
def admin_login(x:Login,req:Request):
    csrf(req)
    if not ADMIN_PASSWORD or not secrets.compare_digest(x.password,ADMIN_PASSWORD):fail('Invalid credentials.',401)
    return session(req,role='admin')
@app.post('/api/volunteer/login')
def volunteer_login(x:Login,req:Request):
    csrf(req)
    with dbcon() as c:
        s=c.execute('SELECT secret FROM hunt_station WHERE stage=?',(x.station,)).fetchone()
        if not secrets.compare_digest(s['secret'],x.password):fail('Invalid station credentials.',401)
        return session(req,role='volunteer',station=x.station,credential=hashlib.sha256(x.password.encode()).hexdigest())
def station_role(c,req):
    role(req,'volunteer'); st=req.session['station'];s=c.execute('SELECT * FROM hunt_station WHERE stage=?',(st,)).fetchone()
    if not secrets.compare_digest(hashlib.sha256(s['secret'].encode()).hexdigest(),req.session.get('credential','')):fail('Station session expired.',401)
    return st
@app.post('/api/logout')
def logout(req:Request):
    csrf(req);req.session.clear();req.session['csrf']=secrets.token_urlsafe(24);return {'csrf':req.session['csrf'],'role':''}
@app.get('/api/state')
def state(req:Request):
    with dbcon() as c:return public(team(c,req),c,event(c))
@app.post('/api/verify')
def verify(x:Input,req:Request):
    csrf(req)
    with dbcon() as c:
        e=event(c,True);t=team(c,req);active(t,e)
        if t['verified']:return public(t,c,e)
        if not t['pin'] or t['pin_until']<time.time() or t['pin_attempts']>=5:fail('Ask volunteer for a fresh PIN.')
        if not secrets.compare_digest(t['pin'],x.value.strip()):
            c.execute('UPDATE hunt_team SET pin_attempts=pin_attempts+1 WHERE id=?',(t['id'],));c.commit();fail('Incorrect PIN.')
        c.execute('UPDATE hunt_team SET verified=1,pin=NULL,pin_until=NULL WHERE id=?',(t['id'],));log(c,t['id'],'arrival',str(t['stage']));return public(team(c,req),c,e)
@app.post('/api/answer')
def answer(x:Input,req:Request):
    csrf(req)
    with dbcon() as c:
        e=event(c,True);t=team(c,req);active(t,e)
        if not t['verified'] or t['stage']>=5:fail('Verify current checkpoint first.')
        q=json.loads(c.execute('SELECT payload FROM hunt_question WHERE team=? AND stage=?',(t['id'],t['stage'])).fetchone()['payload'])
        if x.value.strip().casefold()!=q['answer'].casefold():
            c.execute('UPDATE hunt_team SET wrong=wrong+1 WHERE id=?',(t['id'],));log(c,t['id'],'wrong',str(t['stage']));c.commit();fail('Incorrect answer. 15-second penalty applied.')
        c.execute('UPDATE hunt_team SET stage=stage+1,verified=0,pin=NULL,pin_until=NULL WHERE id=?',(t['id'],));log(c,t['id'],'correct',str(t['stage']));return public(team(c,req),c,e)
@app.post('/api/finish')
def finish(x:Input,req:Request):
    csrf(req)
    with dbcon() as c:
        e=event(c,True);t=team(c,req);active(t,e)
        if t['stage']!=5 or not t['verified']:fail('Complete all checkpoints and verify final arrival.')
        if not secrets.compare_digest(t['code'],x.value.strip()):fail('Incorrect treasure code.')
        c.execute('UPDATE hunt_team SET finished=? WHERE id=?',(time.time(),t['id']));log(c,t['id'],'finish');return public(team(c,req),c,e)
@app.post('/api/violation')
def violation(x:Input,req:Request):
    csrf(req)
    with dbcon() as c:
        e=event(c,True);t=team(c,req)
        if running(e) and t['started'] and time.time()<t['started']+900 and t['verified'] and t['stage']<5 and not t['finished'] and not t['locked'] and time.time()-t['last_violation']>=3:
            count=t['violations']+1;c.execute('UPDATE hunt_team SET violations=?,locked=?,last_violation=? WHERE id=?',(count,int(count>=3),time.time(),t['id']));log(c,t['id'],'violation',x.value)
        return public(team(c,req),c,e)
@app.get('/api/volunteer/teams')
def volunteer_teams(req:Request):
    with dbcon() as c:
        st=station_role(c,req);e=event(c);return {'stage':st,'teams':[dict(id=t['id'],name=t['name']) for t in c.execute('SELECT * FROM hunt_team WHERE stage=? AND verified=0 AND locked=0 AND finished IS NULL AND started IS NOT NULL',(st,)).fetchall() if running(e) and time.time()<t['started']+900]}
@app.post('/api/volunteer/pin')
def pin(x:Input,req:Request):
    csrf(req)
    with dbcon() as c:
        e=event(c,True);st=station_role(c,req);t=c.execute('SELECT * FROM hunt_team WHERE id=?',(x.value,)).fetchone()
        if not t or t['stage']!=st or t['verified']:fail('Team not eligible here.')
        active(t,e);p=f'{secrets.randbelow(10000):04d}';c.execute('UPDATE hunt_team SET pin=?,pin_until=?,pin_attempts=0 WHERE id=?',(p,time.time()+90,t['id']));log(c,t['id'],'pin issued',str(st));return {'pin':p,'expiresIn':90}
@app.get('/api/admin/state')
def admin_state(req:Request):
    role(req,'admin')
    with dbcon() as c:
        e=event(c); rows=[]
        for t in c.execute('SELECT * FROM hunt_team').fetchall():
            d={k:t[k] for k in ('id','name','language','code','stage','started','finished','wrong','violations','locked','verified')};d['adjusted']=round(t['finished']-t['started']+15*t['wrong'],2) if t['finished'] else None;rows.append(d)
        rows.sort(key=lambda t:(t['finished'] is None,-t['stage'],t['adjusted'] if t['adjusted'] is not None else float('inf'),t['name']))
        return {'event':dict(e),'running':running(e),'teams':rows,'stations':[dict(s) for s in c.execute('SELECT * FROM hunt_station ORDER BY stage').fetchall()]}
@app.post('/api/admin/action')
def admin_action(x:Action,req:Request):
    csrf(req);role(req,'admin')
    with dbcon() as c:
        e=event(c,True); a=x.action
        if a=='start':
            if e['started'] is not None:fail('Reset first.')
            c.execute('UPDATE hunt_event SET started=?,opened=0 WHERE id=1',(time.time(),))
        elif a=='end':c.execute('UPDATE hunt_event SET ended=?,opened=0 WHERE id=1',(time.time(),))
        elif a=='release':
            if not running(e):fail('Start event first.')
            for tid in x.ids:c.execute('UPDATE hunt_team SET started=? WHERE id=? AND started IS NULL',(time.time(),tid))
        elif a=='station':
            if running(e):fail('Configure clues before starting.')
            if not x.label.strip() or not x.clue.strip():fail('Location and clue required.')
            c.execute('UPDATE hunt_station SET label=?,clue=? WHERE stage=?',(x.label,x.clue,x.stage))
        elif a=='rotate':c.execute('UPDATE hunt_station SET secret=? WHERE stage=?',(secrets.token_urlsafe(18),x.stage))
        elif a in ('unlock','clear','lock'):
            for tid in x.ids:
                if a=='unlock':c.execute('UPDATE hunt_team SET locked=0,violations=2 WHERE id=?',(tid,))
                elif a=='clear':c.execute('UPDATE hunt_team SET locked=0,violations=0 WHERE id=?',(tid,))
                else:c.execute('UPDATE hunt_team SET locked=1 WHERE id=?',(tid,))
        elif a=='registration':c.execute('UPDATE hunt_event SET opened=? WHERE id=1',(0 if e['opened'] else 1,))
        elif a=='reset':
            if running(e) or x.confirmation!='RESET':fail('End event and confirm RESET.')
            c.execute('DELETE FROM hunt_team');c.execute('DELETE FROM hunt_log');c.execute('UPDATE hunt_event SET opened=1,started=NULL,ended=NULL WHERE id=1')
        else:fail('Unknown action.')
        log(c,None,'admin '+a,json.dumps(x.ids));return {'ok':True}
@app.get('/api/admin/export')
def export(req:Request):
    d=admin_state(req); out=io.StringIO();fields=['id','name','language','code','stage','started','finished','wrong','violations','locked','verified','adjusted'];w=csv.DictWriter(out,fieldnames=fields);w.writeheader()
    for t in d['teams']:
        if t['name'].startswith(('=','+','-','@','\t','\r')):t['name']="'"+t['name']
        w.writerow(t)
    return StreamingResponse(iter([out.getvalue()]),media_type='text/csv',headers={'Content-Disposition':'attachment; filename=hunt-results.csv'})
@app.get('/api/admin/log')
def audit(req:Request):
    role(req,'admin')
    with dbcon() as c:return [dict(r) for r in c.execute('SELECT * FROM hunt_log ORDER BY at DESC LIMIT 1000').fetchall()]
@app.get('/health')
def health():
    with dbcon() as c:c.execute('SELECT 1');return {'ok':True,'database':'postgres' if DATABASE_URL else 'sqlite','version':'4.0'}
