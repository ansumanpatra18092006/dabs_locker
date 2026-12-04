"""DABS Data Locker — server-authoritative game API.
SQLite local single-instance prototype; PostgreSQL and distributed throttling required at scale.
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
from pathlib import Path
from typing import Any
from fastapi import FastAPI, HTTPException, Request, Depends
from fastapi.responses import JSONResponse, StreamingResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from challenges import generate, public_case, fingerprint, mark, SCENES

ROOT=Path(__file__).resolve().parent
DB=Path(os.environ.get('DATABASE_PATH',str(ROOT/'dabs_game.db')))
DURATION=int(os.environ.get('EVENT_MINUTES','40'))*60
SECRET=os.environ.get('SECRET_KEY',secrets.token_hex(32))
ADMIN_PASSWORD=os.environ.get('ADMIN_PASSWORD','')
SECURE=os.environ.get('COOKIE_SECURE','0')=='1'
app=FastAPI(title='DABS Data Locker', version='2.0', docs_url=None if os.environ.get('PRODUCTION') else '/docs')
app.add_middleware(SessionMiddleware,secret_key=SECRET,https_only=SECURE,same_site='lax',max_age=60*60*12)

def dbcon():
    DB.parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(DB,timeout=15)
    c.row_factory=sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    c.execute('PRAGMA busy_timeout=15000')
    return c

def init_db():
    with dbcon() as c:
        c.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS teams(
          id INTEGER PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE, password_hash TEXT NOT NULL,
          created REAL NOT NULL, started REAL NOT NULL, stage INTEGER NOT NULL DEFAULT 0,
          score INTEGER NOT NULL DEFAULT 0, penalty INTEGER NOT NULL DEFAULT 0,
          finished REAL, unlocked INTEGER NOT NULL DEFAULT 0, disqualified INTEGER NOT NULL DEFAULT 0,
          combo TEXT NOT NULL, unlock_failures INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS allocations(
          team_id INTEGER NOT NULL REFERENCES teams(id), stage INTEGER NOT NULL,
          fingerprint TEXT NOT NULL UNIQUE, payload TEXT NOT NULL,
          PRIMARY KEY(team_id,stage)
        );
        CREATE TABLE IF NOT EXISTS submissions(
          team_id INTEGER NOT NULL REFERENCES teams(id), stage INTEGER NOT NULL,
          answers TEXT NOT NULL, points INTEGER NOT NULL, at REAL NOT NULL,
          PRIMARY KEY(team_id,stage)
        );
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, at REAL NOT NULL, action TEXT NOT NULL, target TEXT);
        ''')
init_db()


def hash_password(pw):
    salt=secrets.token_bytes(16)
    digest=hashlib.pbkdf2_hmac('sha256',pw.encode(),salt,250_000)
    return f'{salt.hex()}:{digest.hex()}'

def check_password(pw,encoded):
    try:
        salt,expected=encoded.split(':')
        got=hashlib.pbkdf2_hmac('sha256',pw.encode(),bytes.fromhex(salt),250_000)
        return hmac.compare_digest(got,bytes.fromhex(expected))
    except (ValueError,TypeError):return False

def csrf(req:Request):
    if req.method not in ('GET','HEAD','OPTIONS'):
        expected=req.session.get('csrf')
        if not expected or not hmac.compare_digest(req.headers.get('x-csrf-token',''),expected):
            raise HTTPException(403,'Session verification failed. Refresh and try again.')

def need_team(req:Request):
    tid=req.session.get('team')
    if not tid:raise HTTPException(401,'Sign in as a crew first.')
    with dbcon() as c:t=c.execute('SELECT * FROM teams WHERE id=?',(tid,)).fetchone()
    if not t:raise HTTPException(401,'This crew no longer exists.')
    return t

def need_admin(req:Request):
    if not req.session.get('admin'):raise HTTPException(403,'Organizer access required.')

class Creds(BaseModel):
    name:str=Field(min_length=3,max_length=40)
    password:str=Field(min_length=8,max_length=100)
class Submit(BaseModel):
    stage:int=Field(ge=0,le=4)
    answers:dict[str,Any]
class Unlock(BaseModel):
    code:str=Field(min_length=5,max_length=5)
class AdminAuth(BaseModel):
    password:str
class AdminEdit(BaseModel):
    team_id:int
    penalty:int=Field(ge=0,le=100)
    disqualified:bool=False

@app.middleware('http')
async def secure_headers(request,call_next):
    response=await call_next(request)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['X-Frame-Options']='DENY'
    response.headers['Referrer-Policy']='same-origin'
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control']='no-store'
    return response

@app.get('/api/hello')
def hello(req:Request):
    if 'csrf' not in req.session:req.session['csrf']=secrets.token_urlsafe(24)
    return {'csrf':req.session['csrf'],'serverTime':time.time()}


def state(req):
    tid=req.session.get('team')
    if not tid:return {'signedIn':False,'admin':bool(req.session.get('admin')),'scenes':SCENES,'duration':DURATION}
    with dbcon() as c:
        t=c.execute('SELECT * FROM teams WHERE id=?',(tid,)).fetchone()
        if not t:return {'signedIn':False}
        done=c.execute('SELECT stage,points FROM submissions WHERE team_id=? ORDER BY stage',(tid,)).fetchall()
        current=c.execute('SELECT payload FROM allocations WHERE team_id=? AND stage=?',(tid,t['stage'])).fetchone()
    keys=[{'stage':v['stage'],'digit':t['combo'][v['stage']],'points':v['points']} for v in done]
    challenge=public_case(json.loads(current['payload'])) if current and not t['disqualified'] else None
    return {'signedIn':True,'name':t['name'],'admin':bool(req.session.get('admin')),'stage':t['stage'],
      'score':t['score'],'penalty':t['penalty'],'netScore':max(0,t['score']-t['penalty']),
      'disqualified':bool(t['disqualified']),'unlocked':bool(t['unlocked']),
      'started':t['started'],'finished':t['finished'],'duration':DURATION,
      'serverTime':time.time(),'keys':keys,'challenge':challenge,'scenes':SCENES,
      'expired':time.time()>t['started']+DURATION}

@app.get('/api/state')
def read_state(req:Request):return state(req)

@app.post('/api/register',dependencies=[Depends(csrf)])
def register(body:Creds,req:Request):
    name=body.name.strip()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 ._\-]{2,39}',name):raise HTTPException(400,'Team name: 3–40 letters, numbers, spaces, dots, underscores or hyphens.')
    password_hash=hash_password(body.password)
    now=time.time()
    combo=''.join(str(secrets.randbelow(10)) for _ in range(5))
    with dbcon() as c:
        try:
            c.execute('BEGIN IMMEDIATE')
            cur=c.execute('INSERT INTO teams(name,password_hash,created,started,combo) VALUES(?,?,?,?,?)',(name,password_hash,now,now,combo))
            tid=cur.lastrowid
            # Unique visible-case fingerprint, not just a random opaque ID.
            for stage in range(5):
                for retry in range(200):
                    seed=secrets.randbits(60)
                    case=generate(stage,seed)
                    try:
                        c.execute('INSERT INTO allocations(team_id,stage,fingerprint,payload) VALUES(?,?,?,?)',(tid,stage,fingerprint(case),json.dumps(case)))
                        break
                    except sqlite3.IntegrityError:
                        continue
                else:raise ValueError('Unique question supply is exhausted.')
            c.commit()
        except sqlite3.IntegrityError:raise HTTPException(409,'Crew name already taken. Try signing in.')
        except ValueError:raise HTTPException(503,'Could not allocate unique cases. Contact the organizers.')
    req.session.clear()
    req.session.update({'team':tid,'csrf':secrets.token_urlsafe(24)})
    return {'state':state(req),'csrf':req.session['csrf']}

@app.post('/api/login',dependencies=[Depends(csrf)])
def login(body:Creds,req:Request):
    with dbcon() as c:t=c.execute('SELECT * FROM teams WHERE name=?',(body.name.strip(),)).fetchone()
    if not t or not check_password(body.password,t['password_hash']):raise HTTPException(401,'Invalid crew name or password.')
    req.session.clear();req.session.update({'team':t['id'],'csrf':secrets.token_urlsafe(24)})
    return {'state':state(req),'csrf':req.session['csrf']}

@app.post('/api/logout',dependencies=[Depends(csrf)])
def logout(req:Request):
    req.session.clear();req.session['csrf']=secrets.token_urlsafe(24)
    return {'ok':True,'csrf':req.session['csrf']}

@app.post('/api/submit',dependencies=[Depends(csrf)])
def submit(body:Submit,req:Request,t=Depends(need_team)):
    now=time.time()
    with dbcon() as c:
        c.execute('BEGIN IMMEDIATE')
        current=c.execute('SELECT * FROM teams WHERE id=?',(t['id'],)).fetchone()
        if current['disqualified'] or current['stage']>=5:raise HTTPException(403,'No active stage.')
        if current['started']+DURATION<now:raise HTTPException(403,'The voyage timer has expired.')
        if body.stage!=current['stage']:raise HTTPException(409,'This stage was already completed. Refresh the page.')
        allocated=c.execute('SELECT payload FROM allocations WHERE team_id=? AND stage=?',(t['id'],body.stage)).fetchone()
        if not allocated:raise HTTPException(404,'No assigned case found.')
        case=json.loads(allocated['payload']);earned=mark(case,body.answers)
        c.execute('INSERT INTO submissions(team_id,stage,answers,points,at) VALUES(?,?,?,?,?)',(t['id'],body.stage,json.dumps({k:str(v)[:150] for k,v in body.answers.items()}),earned,now))
        c.execute('UPDATE teams SET stage=stage+1,score=score+?, finished=CASE WHEN stage=4 THEN ? ELSE finished END WHERE id=?',(earned,now,t['id']))
        c.commit()
    return {'earned':earned,'key':t['combo'][body.stage],'state':state(req)}

@app.post('/api/unlock',dependencies=[Depends(csrf)])
def unlock(body:Unlock,req:Request,t=Depends(need_team)):
    with dbcon() as c:
        c.execute('BEGIN IMMEDIATE')
        t=c.execute('SELECT * FROM teams WHERE id=?',(t['id'],)).fetchone()
        if t['disqualified'] or t['stage']!=5:raise HTTPException(403,'Complete all five trials first.')
        if t['unlock_failures']>=5:raise HTTPException(429,'Too many incorrect combinations. Ask an organizer.')
        if not hmac.compare_digest(body.code,t['combo']):
            c.execute('UPDATE teams SET unlock_failures=unlock_failures+1 WHERE id=?',(t['id'],));c.commit()
            raise HTTPException(400,'Wrong combination. Arrange your keys in stage order.')
        c.execute('UPDATE teams SET unlocked=1 WHERE id=?',(t['id'],));c.commit()
    return state(req)

@app.get('/api/leaderboard')
def leaderboard():
    with dbcon() as c:
        rows=c.execute('''SELECT name,score,stage,penalty,started,finished,unlocked FROM teams WHERE disqualified=0
          ORDER BY (score-penalty) DESC, CASE WHEN finished IS NULL THEN 1 ELSE 0 END, (finished-started) ASC,created ASC LIMIT 100''').fetchall()
    return [{'rank':i+1,'name':t['name'],'score':max(0,t['score']-t['penalty']),'stage':t['stage'],
             'unlocked':bool(t['unlocked']),'seconds':round(t['finished']-t['started']) if t['finished'] else None} for i,t in enumerate(rows)]

@app.post('/api/admin/login',dependencies=[Depends(csrf)])
def admin_login(body:AdminAuth,req:Request):
    if not ADMIN_PASSWORD:raise HTTPException(503,'Set ADMIN_PASSWORD on the server first.')
    if not secrets.compare_digest(body.password,ADMIN_PASSWORD):raise HTTPException(401,'Incorrect password.')
    req.session.clear();req.session.update({'admin':True,'csrf':secrets.token_urlsafe(24)})
    return {'ok':True,'csrf':req.session['csrf']}

@app.get('/api/admin/teams',dependencies=[Depends(need_admin)])
def admin_teams():
    with dbcon() as c:rows=c.execute('SELECT id,name,score,stage,penalty,finished,disqualified,unlocked FROM teams ORDER BY created DESC').fetchall()
    return [dict(r) for r in rows]

@app.post('/api/admin/update',dependencies=[Depends(csrf),Depends(need_admin)])
def admin_update(body:AdminEdit):
    with dbcon() as c:
        change=c.execute('UPDATE teams SET penalty=?,disqualified=? WHERE id=?',(body.penalty,int(body.disqualified),body.team_id))
        if change.rowcount==0:raise HTTPException(404,'Crew not found.')
        c.execute('INSERT INTO audit(at,action,target) VALUES(?,?,?)',(time.time(),'team_edit',json.dumps(body.model_dump())))
    return {'ok':True}

@app.get('/api/admin/export',dependencies=[Depends(need_admin)])
def export():
    with dbcon() as c:rows=c.execute('SELECT name,score,penalty,stage,finished,started,disqualified,unlocked FROM teams ORDER BY score-penalty DESC').fetchall()
    out=io.StringIO();w=csv.writer(out);w.writerow(['Crew','Raw score','Penalty','Net score','Stages','Seconds','Disqualified','Unlocked'])
    for t in rows:w.writerow([t['name'],t['score'],t['penalty'],max(0,t['score']-t['penalty']),t['stage'],round(t['finished']-t['started']) if t['finished'] else '',t['disqualified'],t['unlocked']])
    return StreamingResponse(iter([out.getvalue()]),headers={'Content-Disposition':'attachment; filename=dabs_scores.csv'},media_type='text/csv')

@app.get('/health')
def health():return {'status':'ok','serverTime':time.time()}

FRONT=ROOT.parent/'frontend'/'dist'
if FRONT.exists():
    app.mount('/assets',StaticFiles(directory=str(FRONT/'assets')),name='assets')
    @app.get('/{path:path}',include_in_schema=False)
    def frontend(path:str):
        if path.startswith('api/'):raise HTTPException(404)
        file=FRONT/path
        if file.exists() and file.is_file() and FRONT in file.resolve().parents:return FileResponse(file)
        return FileResponse(FRONT/'index.html')
