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
from challenges import generate, public_case, fingerprint, question_fingerprints, mark, SCENES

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
app=FastAPI(title='DABS Data Locker', version='3.1', docs_url=None if os.environ.get('PRODUCTION') else '/docs')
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

def lock_team(c, tid):
    return c.execute('SELECT * FROM teams WHERE id=?'+(' FOR UPDATE' if DATABASE_URL else ''),(tid,)).fetchone()

def init_db():
    schema='''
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
        CREATE TABLE IF NOT EXISTS question_allocations(
          fingerprint TEXT PRIMARY KEY, team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
          stage INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS submissions(
          team_id INTEGER NOT NULL REFERENCES teams(id), stage INTEGER NOT NULL,
          answers TEXT NOT NULL, points INTEGER NOT NULL, at REAL NOT NULL,
          PRIMARY KEY(team_id,stage)
        );
        CREATE TABLE IF NOT EXISTS drafts(team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE, stage INTEGER NOT NULL, answers TEXT NOT NULL, PRIMARY KEY(team_id,stage));
        CREATE TABLE IF NOT EXISTS proctor_state(team_id INTEGER PRIMARY KEY REFERENCES teams(id) ON DELETE CASCADE, session_token TEXT NOT NULL DEFAULT '', violations INTEGER NOT NULL DEFAULT 0, locked INTEGER NOT NULL DEFAULT 0, auto_penalty INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS proctor_events(team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE, event_id TEXT NOT NULL, reason TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY(team_id,event_id));
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, at REAL NOT NULL, action TEXT NOT NULL, target TEXT);
        CREATE TABLE IF NOT EXISTS event_settings(id INTEGER PRIMARY KEY, registration_open INTEGER NOT NULL DEFAULT 1,
          duration INTEGER NOT NULL, start_at REAL, end_at REAL, published INTEGER NOT NULL DEFAULT 0);
        '''
    with dbcon() as c:
        if DATABASE_URL:
            schema=schema.replace('INTEGER PRIMARY KEY','BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY').replace('COLLATE NOCASE UNIQUE','').replace('team_id INTEGER','team_id BIGINT').replace('team_id BIGINT GENERATED BY DEFAULT AS IDENTITY','team_id BIGINT').replace(' REAL',' DOUBLE PRECISION')
            for statement in schema.split(';'):
                if statement.strip(): c.execute(statement)
            c.execute('CREATE UNIQUE INDEX IF NOT EXISTS teams_name_ci ON teams (lower(name))')
            for table in ('teams','allocations','submissions','audit','event_settings','question_allocations','drafts','proctor_state','proctor_events'):
                c.execute(f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY')
                c.execute(f'REVOKE ALL ON TABLE {table} FROM PUBLIC, anon, authenticated')
        else:
            c.executescript('PRAGMA journal_mode=WAL;'+schema)
        c.execute('CREATE INDEX IF NOT EXISTS question_allocations_team_stage ON question_allocations(team_id,stage)')
        c.execute('INSERT INTO event_settings(id,duration) VALUES(1,?) ON CONFLICT DO NOTHING',(DURATION,))
init_db()

def event_row(c, lock=''):
    return c.execute('SELECT * FROM event_settings WHERE id=1'+(lock if DATABASE_URL else '')).fetchone()

def event_view(row):
    now=time.time()
    deadline=(row['start_at']+row['duration']) if row['start_at'] is not None else None
    ended=row['end_at'] is not None or (deadline is not None and now>=deadline)
    return {'controlled':EVENT_CONTROLLED,'registrationOpen':bool(row['registration_open']) and (not EVENT_CONTROLLED or row['start_at'] is None),
        'phase':('ended' if ended else 'waiting' if row['start_at'] is None else 'running') if EVENT_CONTROLLED else 'individual',
        'duration':row['duration'] if EVENT_CONTROLLED else DURATION,'startAt':row['start_at'],'deadline':min(deadline,row['end_at']) if deadline is not None and row['end_at'] is not None else deadline,'published':bool(row['published']) and EVENT_CONTROLLED and ended}

def proctor(c, tid):
    return c.execute('SELECT * FROM proctor_state WHERE team_id=?',(tid,)).fetchone()

def valid_session(c, team, req):
    ps=proctor(c,team['id'])
    return bool(ps and ps['session_token'] and secrets.compare_digest(ps['session_token'],req.session.get('play_token','')))

def issue_session(c, tid):
    token=secrets.token_urlsafe(32)
    c.execute("INSERT INTO proctor_state(team_id,session_token) VALUES(?,?) ON CONFLICT(team_id) DO UPDATE SET session_token=excluded.session_token",(tid,token))
    return token

def require_running(c, team):
    ps=proctor(c,team['id'])
    if ps and ps['locked']:raise HTTPException(423,'Crew locked after three violations. Contact an organizer.')
    event=event_view(event_row(c,' FOR SHARE'))
    if EVENT_CONTROLLED and event['phase']!='running':raise HTTPException(403,'The competition is not running.')
    if time.time()>=team['started']+event['duration']:raise HTTPException(403,'The voyage timer has expired.')
    return event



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
    with dbcon() as c:
        t=c.execute('SELECT * FROM teams WHERE id=?',(tid,)).fetchone()
        valid=bool(t and valid_session(c,t,req))
    if not valid or req.session.get('team_created') != t['created']:raise HTTPException(401,'This crew session is no longer valid. Sign in again.')
    return t

def need_admin(req:Request):
    if not req.session.get('admin'):raise HTTPException(403,'Organizer access required.')

class Creds(BaseModel):
    name:str=Field(min_length=3,max_length=40)
    password:str=Field(min_length=8,max_length=100)
    language:Literal["c","java","python","pseudo"]="python"
class Submit(BaseModel):
    stage:int=Field(ge=0,le=4)
    answers:dict[str,Any]
class Unlock(BaseModel):
    code:str=Field(min_length=5,max_length=5)
class AdminAuth(BaseModel):
    password:str
class EventAction(BaseModel):
    action:str
    minutes:int|None=Field(default=None,ge=1,le=180)

class ResetEvent(BaseModel):
    delete_teams:bool=False
    confirmation:str

class DeleteTeam(BaseModel):
    team_id:int
    confirmation:str

class Violation(BaseModel):
    event_id:str=Field(min_length=8,max_length=80)
    reason:Literal['hidden','focus','fullscreen']

class ProctorReview(BaseModel):
    team_id:int
    action:Literal['clear','unlock']

class AdminEdit(BaseModel):
    team_id:int
    penalty:int=Field(ge=0,le=275)
    disqualified:bool=False

@app.middleware('http')
async def secure_headers(request,call_next):
    response=await call_next(request)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['X-Frame-Options']='DENY'
    response.headers['Referrer-Policy']='same-origin'
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control']='no-store'
        # Read-only polls must not overwrite a newer login/logout cookie.
        if request.url.path not in ('/api/hello','/api/login','/api/register','/api/logout','/api/admin/login') and 'set-cookie' in response.headers:
            del response.headers['set-cookie']
    return response

@app.get('/api/hello')
def hello(req:Request):
    if 'csrf' not in req.session:req.session['csrf']=secrets.token_urlsafe(24)
    return {'csrf':req.session['csrf'],'serverTime':time.time()}


def state(req):
    tid=req.session.get('team')
    with dbcon() as c:
        event=event_view(event_row(c))
        if not tid:return {'signedIn':False,'admin':bool(req.session.get('admin')),'scenes':SCENES,'duration':event['duration'],'event':event}
        t=c.execute('SELECT * FROM teams WHERE id=?',(tid,)).fetchone()
        if not t or req.session.get('team_created') != t['created'] or not valid_session(c,t,req):return {'signedIn':False,'admin':bool(req.session.get('admin')),'scenes':SCENES,'duration':event['duration'],'event':event}
        ps=proctor(c,tid)
        done=c.execute('SELECT stage,points FROM submissions WHERE team_id=? ORDER BY stage',(tid,)).fetchall()
        first=c.execute('SELECT payload FROM allocations WHERE team_id=? AND stage=0',(tid,)).fetchone()
        current=c.execute('SELECT payload FROM allocations WHERE team_id=? AND stage=?',(tid,t['stage'])).fetchone()
        draft=c.execute('SELECT answers FROM drafts WHERE team_id=? AND stage=?',(tid,t['stage'])).fetchone()
    keys=[{'stage':v['stage'],'digit':t['combo'][v['stage']],**({'points':v['points']} if SHOW_TEAM_SCORES else {})} for v in done]
    challenge=public_case(json.loads(current['payload'])) if current and not t['disqualified'] and not ps['locked'] and event['phase'] in ('individual','running') and time.time()<t['started']+event['duration'] else None
    return {'signedIn':True,'violations':ps['violations'],'locked':bool(ps['locked']),'autoPenalty':ps['auto_penalty'],'draft':json.loads(draft['answers']) if draft else {},'language':json.loads(first['payload']).get('language','python') if first else 'python','name':t['name'],'admin':bool(req.session.get('admin')),'stage':t['stage'],
      **({'score':t['score'],'penalty':t['penalty'],'netScore':max(0,t['score']-t['penalty'])} if SHOW_TEAM_SCORES else {}),
      'disqualified':bool(t['disqualified']),'unlocked':bool(t['unlocked']),
      'started':None if event['phase']=='waiting' else t['started'],'finished':t['finished'],'duration':event['duration'],'event':event,
      'vaultPuzzle':bool(first and json.loads(first['payload']).get('version')==3),'vaultReverse':bool(first and json.loads(first['payload']).get('version') in (2,3)),'serverTime':time.time(),'keys':keys,'challenge':challenge,'scenes':SCENES,
      'expired':event['phase']=='ended' or (event['phase']!='waiting' and time.time()>=t['started']+event['duration'])}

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
            event=event_view(event_row(c,' FOR SHARE'))
            if not event['registrationOpen']:raise HTTPException(403,'Registration is closed.')
            cur=c.execute('INSERT INTO teams(name,password_hash,created,started,combo) VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING RETURNING id',(name,password_hash,now,now,combo))
            row=cur.fetchone()
            if not row: raise HTTPException(409,'Crew name already taken. Try signing in.')
            tid=row['id']
            # Unique visible-case fingerprint, not just a random opaque ID.
            for stage in range(5):
                for retry in range(200):
                    seed=secrets.randbits(60)
                    case=generate(stage,seed,body.language)
                    result=c.execute('INSERT INTO allocations(team_id,stage,fingerprint,payload) VALUES(?,?,?,?) ON CONFLICT DO NOTHING',(tid,stage,fingerprint(case),json.dumps(case)))
                    if not result.rowcount: continue
                    hashes=question_fingerprints(case)
                    inserted=0
                    for digest in sorted(hashes):
                        inserted+=c.execute('INSERT INTO question_allocations(fingerprint,team_id,stage) VALUES(?,?,?) ON CONFLICT DO NOTHING',(digest,tid,stage)).rowcount
                    if inserted==10: break
                    c.execute('DELETE FROM question_allocations WHERE team_id=? AND stage=?',(tid,stage))
                    c.execute('DELETE FROM allocations WHERE team_id=? AND stage=?',(tid,stage))
                else:raise ValueError('Unique question supply is exhausted.')
            play_token=issue_session(c,tid)
            c.commit()
        except sqlite3.IntegrityError:raise HTTPException(409,'Crew name already taken. Try signing in.')
        except ValueError:raise HTTPException(503,'Could not allocate unique cases. Contact the organizers.')
    req.session.clear()
    req.session.update({'team':tid,'team_created':now,'play_token':play_token,'csrf':secrets.token_urlsafe(24)})
    return {'state':state(req),'csrf':req.session['csrf']}

@app.post('/api/login',dependencies=[Depends(csrf)])
def login(body:Creds,req:Request):
    with dbcon() as c:t=c.execute('SELECT * FROM teams WHERE lower(name)=lower(?)',(body.name.strip(),)).fetchone()
    if not t or not check_password(body.password,t['password_hash']):raise HTTPException(401,'Invalid crew name or password.')
    with dbcon() as c:
        c.execute('BEGIN IMMEDIATE'); current=lock_team(c,t['id'])
        if not current or current['created']!=t['created']:raise HTTPException(401,'Crew account no longer exists.')
        play_token=issue_session(c,t['id'])
    req.session.clear();req.session.update({'team':t['id'],'team_created':t['created'],'play_token':play_token,'csrf':secrets.token_urlsafe(24)})
    return {'state':state(req),'csrf':req.session['csrf']}

@app.post('/api/logout',dependencies=[Depends(csrf)])
def logout(req:Request):
    if req.session.get('team') and req.session.get('play_token'):
        with dbcon() as c:c.execute("UPDATE proctor_state SET session_token='' WHERE team_id=? AND session_token=?",(req.session['team'],req.session['play_token']))
    req.session.clear();req.session['csrf']=secrets.token_urlsafe(24)
    return {'ok':True,'csrf':req.session['csrf']}

@app.post('/api/proctor/report',dependencies=[Depends(csrf)])
def report_violation(body:Violation,req:Request,t=Depends(need_team)):
    with dbcon() as c:
        c.execute('BEGIN IMMEDIATE');event=event_view(event_row(c,' FOR SHARE'));team=lock_team(c,t['id'])
        if not team or not valid_session(c,team,req):raise HTTPException(401,'Session replaced.')
        ps=proctor(c,team['id'])
        if event['phase'] in ('running','individual') and time.time()<team['started']+event['duration'] and not team['unlocked'] and not team['disqualified'] and not ps['locked']:
            now=time.time()
            latest=c.execute('SELECT MAX(at) AS last_at FROM proctor_events WHERE team_id=?',(team['id'],)).fetchone()['last_at']
            if latest is None or now-latest>=3:
                inserted=c.execute('INSERT INTO proctor_events(team_id,event_id,reason,at) VALUES(?,?,?,?) ON CONFLICT DO NOTHING',(team['id'],body.event_id,body.reason,now)).rowcount
                if inserted:
                    count=ps['violations']+1; penalty=5 if count==2 else 0
                    c.execute('UPDATE proctor_state SET violations=?,locked=?,auto_penalty=auto_penalty+? WHERE team_id=?',(count,int(count>=3),penalty,team['id']))
                    c.execute('UPDATE teams SET penalty=penalty+? WHERE id=?',(penalty,team['id']))
        ps=proctor(c,team['id'])
        return {'violations':ps['violations'],'locked':bool(ps['locked']),'autoPenalty':ps['auto_penalty']}

@app.get('/api/admin/proctor/{team_id}',dependencies=[Depends(need_admin)])
def proctor_history(team_id:int):
    with dbcon() as c:return [dict(r) for r in c.execute('SELECT event_id,reason,at FROM proctor_events WHERE team_id=? ORDER BY at',(team_id,)).fetchall()]

@app.post('/api/admin/proctor',dependencies=[Depends(csrf),Depends(need_admin)])
def review_proctor(body:ProctorReview):
    with dbcon() as c:
        c.execute('BEGIN IMMEDIATE');event_row(c,' FOR SHARE');team=lock_team(c,body.team_id)
        if not team:raise HTTPException(404,'Crew not found.')
        ps=proctor(c,body.team_id)
        if not ps:return {'ok':True}
        if body.action=='clear':
            c.execute('UPDATE teams SET penalty=CASE WHEN penalty>=? THEN penalty-? ELSE 0 END WHERE id=?',(ps['auto_penalty'],ps['auto_penalty'],body.team_id))
            c.execute('UPDATE proctor_state SET violations=0,locked=0,auto_penalty=0 WHERE team_id=?',(body.team_id,))
        else:c.execute('UPDATE proctor_state SET violations=CASE WHEN violations>=3 THEN 2 ELSE violations END,locked=0 WHERE team_id=?',(body.team_id,))
        c.execute('INSERT INTO audit(at,action,target) VALUES(?,?,?)',(time.time(),'proctor_'+body.action,str(body.team_id)))
    return {'ok':True}

@app.post('/api/draft',dependencies=[Depends(csrf)])
def save_draft(body:Submit,req:Request,t=Depends(need_team)):
    with dbcon() as c:
        c.execute('BEGIN IMMEDIATE');event_row(c,' FOR SHARE');team=lock_team(c,t['id'])
        if not team or team['created']!=req.session.get('team_created') or not valid_session(c,team,req) or team['stage']!=body.stage or team['disqualified']:raise HTTPException(409,'No active trial.')
        require_running(c,team)
        case=json.loads(c.execute('SELECT payload FROM allocations WHERE team_id=? AND stage=?',(team['id'],body.stage)).fetchone()['payload'])
        answers={q['id']:str(body.answers[q['id']])[:150] for q in case['questions'] if q['id'] in body.answers}
        c.execute('INSERT INTO drafts(team_id,stage,answers) VALUES(?,?,?) ON CONFLICT(team_id,stage) DO UPDATE SET answers=excluded.answers',(team['id'],body.stage,json.dumps(answers)))
    return {'ok':True}

def finalize_drafts(c,event):
    if event['phase']!='ended':return
    rows=c.execute('SELECT d.team_id,d.stage,d.answers,a.payload FROM drafts d JOIN teams t ON t.id=d.team_id AND t.stage=d.stage JOIN allocations a ON a.team_id=d.team_id AND a.stage=d.stage WHERE t.disqualified=0').fetchall()
    for r in rows:
        points=mark(json.loads(r['payload']),json.loads(r['answers']))
        cur=c.execute('INSERT INTO submissions(team_id,stage,answers,points,at) VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING',(r['team_id'],r['stage'],r['answers'],points,event['deadline'] or time.time()))
        if cur.rowcount:c.execute('UPDATE teams SET score=score+?,stage=stage+1 WHERE id=?',(points,r['team_id']))
    c.execute('DELETE FROM drafts')

@app.post('/api/submit',dependencies=[Depends(csrf)])
def submit(body:Submit,req:Request,t=Depends(need_team)):
    now=time.time()
    with dbcon() as c:
        c.execute('BEGIN IMMEDIATE')
        event_row(c,' FOR SHARE')
        current=lock_team(c,t['id'])
        now=time.time()
        if not current or current['created'] != req.session.get('team_created') or not valid_session(c,current,req):raise HTTPException(401,'Crew session no longer valid.')
        if current['disqualified'] or current['stage']>=5:raise HTTPException(403,'No active stage.')
        require_running(c,current)
        if body.stage!=current['stage']:raise HTTPException(409,'This stage was already completed. Refresh the page.')
        allocated=c.execute('SELECT payload FROM allocations WHERE team_id=? AND stage=?',(t['id'],body.stage)).fetchone()
        if not allocated:raise HTTPException(404,'No assigned case found.')
        case=json.loads(allocated['payload']);earned=mark(case,body.answers)
        c.execute('INSERT INTO submissions(team_id,stage,answers,points,at) VALUES(?,?,?,?,?)',(t['id'],body.stage,json.dumps({k:str(v)[:150] for k,v in body.answers.items()}),earned,now))
        c.execute('DELETE FROM drafts WHERE team_id=? AND stage=?',(t['id'],body.stage))
        c.execute('UPDATE teams SET stage=stage+1,score=score+?, finished=CASE WHEN stage=4 THEN ? ELSE finished END WHERE id=?',(earned,now,t['id']))
        c.commit()
    return {**({'earned':earned} if SHOW_TEAM_SCORES else {}),'key':t['combo'][body.stage],'state':state(req)}

@app.post('/api/unlock',dependencies=[Depends(csrf)])
def unlock(body:Unlock,req:Request,t=Depends(need_team)):
    with dbcon() as c:
        c.execute('BEGIN IMMEDIATE')
        event_row(c,' FOR SHARE')
        t=lock_team(c,t['id'])
        if not t or t['created'] != req.session.get('team_created') or not valid_session(c,t,req):raise HTTPException(401,'Crew session no longer valid.')
        if t['disqualified'] or t['stage']!=5:raise HTTPException(403,'Complete all five trials first.')
        if not t['unlocked']:
            require_running(c,t)
            if t['unlock_failures']>=5:raise HTTPException(429,'Too many incorrect combinations. Ask an organizer.')
            first=c.execute('SELECT payload FROM allocations WHERE team_id=? AND stage=0',(t['id'],)).fetchone()
            reverse=bool(first and json.loads(first['payload']).get('version') in (2,3))
            version=json.loads(first['payload']).get('version',1) if first else 1
            expected=''.join(str((int(t['combo'][i])+i+1)%10) for i in (2,0,4,1,3)) if version==3 else t['combo'][::-1] if reverse else t['combo']
            if not hmac.compare_digest(body.code,expected):
                c.execute('UPDATE teams SET unlock_failures=unlock_failures+1 WHERE id=?',(t['id'],));c.commit()
                raise HTTPException(400,'Wrong combination. Follow the vault inscription.')
            c.execute('UPDATE teams SET unlocked=1,score=score+?,finished=? WHERE id=?',(25 if version==3 else 0,time.time(),t['id']));c.commit()
    return state(req)

@app.get('/api/leaderboard')
def leaderboard(req:Request):
    with dbcon() as c:
        if not req.session.get('admin') and not event_view(event_row(c))['published']:raise HTTPException(403,'Organizer access required until results are published.')
        rows=c.execute('''SELECT name,score,stage,penalty,started,finished,unlocked FROM teams WHERE disqualified=0
          ORDER BY CASE WHEN score-penalty<0 THEN 0 ELSE score-penalty END DESC, CASE WHEN finished IS NULL THEN 1 ELSE 0 END, (finished-started) ASC,created ASC,id ASC''').fetchall()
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
    with dbcon() as c:
        c.execute('BEGIN IMMEDIATE')
        finalize_drafts(c,event_view(event_row(c,' FOR UPDATE')))
        rows=c.execute('SELECT id,name,score,stage,penalty,started,finished,disqualified,unlocked FROM teams ORDER BY disqualified ASC, CASE WHEN score-penalty<0 THEN 0 ELSE score-penalty END DESC, CASE WHEN finished IS NULL THEN 1 ELSE 0 END, finished-started ASC,created ASC,id ASC').fetchall()
        marks=c.execute('SELECT team_id,stage,points FROM submissions ORDER BY stage').fetchall()
        languages={r['team_id']:json.loads(r['payload']).get('language','python') for r in c.execute('SELECT team_id,payload FROM allocations WHERE stage=0').fetchall()}
        event=event_view(event_row(c))
        security={r['team_id']:dict(r) for r in c.execute('SELECT * FROM proctor_state').fetchall()}
    by_team={}
    for m in marks: by_team.setdefault(m['team_id'],{})[m['stage']]=m['points']
    now=time.time();rank=0;result=[]
    for r in rows:
        t=dict(r)
        ps=security.get(t['id'],{})
        t.update(violations=ps.get('violations',0),locked=bool(ps.get('locked',0)),autoPenalty=ps.get('auto_penalty',0))
        if not t['disqualified']: rank+=1
        t.update(language=languages.get(t['id'],'python'),rank=None if t['disqualified'] else rank,netScore=max(0,t['score']-t['penalty']),
            stageScores=[by_team.get(t['id'],{}).get(i) for i in range(5)],
            remaining=event['duration'] if event['phase']=='waiting' else 0 if event['phase']=='ended' else max(0,round(t['started']+event['duration']-now)),
            seconds=round(t['finished']-t['started']) if t['finished'] is not None else None)
        result.append(t)
    return result

@app.get('/api/admin/questions/{team_id}',dependencies=[Depends(need_admin)])
def admin_questions(team_id:int):
    with dbcon() as c:
        team=c.execute('SELECT name FROM teams WHERE id=?',(team_id,)).fetchone()
        if not team:raise HTTPException(404,'Crew not found.')
        rows=c.execute('SELECT payload FROM allocations WHERE team_id=? ORDER BY stage',(team_id,)).fetchall()
    return JSONResponse({'team':team['name'],'cases':[json.loads(r['payload']) for r in rows]},headers={'Cache-Control':'no-store'})

@app.get('/api/admin/event',dependencies=[Depends(need_admin)])
def get_event():
    with dbcon() as c:return event_view(event_row(c))

@app.post('/api/admin/event',dependencies=[Depends(csrf),Depends(need_admin)])
def update_event(body:EventAction):
    if not EVENT_CONTROLLED:raise HTTPException(409,'Enable EVENT_CONTROLLED=1 before using event controls.')
    with dbcon() as c:
        c.execute('BEGIN IMMEDIATE')
        row=event_row(c,' FOR UPDATE');event=event_view(row);action=body.action
        if action=='duration' and event['phase']=='waiting' and body.minutes is not None:
            c.execute('UPDATE event_settings SET duration=? WHERE id=1',(body.minutes*60,))
        elif action in ('open','close') and event['phase']=='waiting':
            c.execute('UPDATE event_settings SET registration_open=? WHERE id=1',(int(action=='open'),))
        elif action=='start' and event['phase']=='waiting':
            if c.execute('SELECT id FROM teams WHERE stage>0 LIMIT 1').fetchone():raise HTTPException(409,'Existing gameplay found. Use a fresh event database.')
            if c.execute('SELECT team_id FROM allocations WHERE team_id NOT IN (SELECT team_id FROM question_allocations GROUP BY team_id HAVING COUNT(*)=50) LIMIT 1').fetchone():raise HTTPException(409,'Legacy question sets detected. Export results and reset with DELETE ALL CREWS before starting the upgraded event.')
            now=time.time();c.execute('UPDATE teams SET started=?',(now,))
            c.execute('UPDATE event_settings SET start_at=?,registration_open=0 WHERE id=1',(now,))
        elif action=='end' and event['phase']=='running':
            c.execute('UPDATE event_settings SET end_at=? WHERE id=1',(time.time(),))
        elif action in ('publish','unpublish') and event['phase']=='ended':
            finalize_drafts(c,event)
            c.execute('UPDATE event_settings SET published=? WHERE id=1',(int(action=='publish'),))
        else:raise HTTPException(409,'This action is not available in the current event phase.')
        if action=='end':finalize_drafts(c,event_view(event_row(c)))
        c.execute('INSERT INTO audit(at,action,target) VALUES(?,?,?)',(time.time(),'event_'+action,json.dumps(body.model_dump())))
        return event_view(event_row(c))

@app.post('/api/admin/reset',dependencies=[Depends(csrf),Depends(need_admin)])
def reset_event(body:ResetEvent):
    if not EVENT_CONTROLLED:raise HTTPException(409,'Controlled event mode is required.')
    if body.confirmation != 'RESET':raise HTTPException(400,'Type RESET to confirm.')
    with dbcon() as c:
        c.execute('BEGIN IMMEDIATE')
        row=event_row(c,' FOR UPDATE')
        if event_view(row)['phase']=='running':raise HTTPException(409,'End the competition before resetting.')
        c.execute('DELETE FROM proctor_events')
        c.execute('UPDATE proctor_state SET violations=0,locked=0,auto_penalty=0')
        c.execute('DELETE FROM drafts')
        c.execute('DELETE FROM submissions')
        if body.delete_teams:
            c.execute('DELETE FROM allocations')
            c.execute('DELETE FROM teams')
        else:
            c.execute('UPDATE teams SET stage=0,score=0,penalty=0,finished=NULL,unlocked=0,disqualified=0,unlock_failures=0,started=?',(time.time(),))
        c.execute('UPDATE event_settings SET registration_open=1,start_at=NULL,end_at=NULL,published=0 WHERE id=1')
        c.execute('INSERT INTO audit(at,action,target) VALUES(?,?,?)',(time.time(),'event_reset',json.dumps({'delete_teams':body.delete_teams})))
        return event_view(event_row(c))

@app.post('/api/admin/delete-team',dependencies=[Depends(csrf),Depends(need_admin)])
def delete_team(body:DeleteTeam):
    if body.confirmation != 'DELETE':raise HTTPException(400,'Type DELETE to confirm.')
    with dbcon() as c:
        c.execute('BEGIN IMMEDIATE')
        event=event_view(event_row(c,' FOR UPDATE'))
        if event['phase'] not in ('waiting','ended'):raise HTTPException(409,'End the competition before deleting crews.')
        team=lock_team(c,body.team_id)
        if not team:raise HTTPException(404,'Crew not found.')
        c.execute('DELETE FROM drafts WHERE team_id=?',(body.team_id,))
        c.execute('DELETE FROM submissions WHERE team_id=?',(body.team_id,))
        c.execute('DELETE FROM allocations WHERE team_id=?',(body.team_id,))
        c.execute('DELETE FROM teams WHERE id=?',(body.team_id,))
        c.execute('INSERT INTO audit(at,action,target) VALUES(?,?,?)',(time.time(),'team_delete',json.dumps({'team_id':body.team_id,'name':team['name']})))
    return {'ok':True}

@app.post('/api/admin/update',dependencies=[Depends(csrf),Depends(need_admin)])
def admin_update(body:AdminEdit):
    with dbcon() as c:
        change=c.execute('UPDATE teams SET penalty=?,disqualified=? WHERE id=?',(body.penalty,int(body.disqualified),body.team_id))
        if change.rowcount==0:raise HTTPException(404,'Crew not found.')
        c.execute('INSERT INTO audit(at,action,target) VALUES(?,?,?)',(time.time(),'team_edit',json.dumps(body.model_dump())))
    return {'ok':True}

@app.get('/api/admin/export',dependencies=[Depends(need_admin)])
def export():
    rows=admin_teams()
    out=io.StringIO();w=csv.writer(out)
    w.writerow(['Rank','Crew','Language','Raw score','Penalty','Net score','Stages','Trial 1','Trial 2','Trial 3','Trial 4','Trial 5','Seconds','Disqualified','Unlocked','Violations','Locked','Automatic penalty'])
    for t in rows:
        w.writerow([t['rank'],t['name'],t['language'],t['score'],t['penalty'],t['netScore'],t['stage'],*t['stageScores'],t['seconds'],t['disqualified'],t['unlocked'],t['violations'],t['locked'],t['autoPenalty']])
    return StreamingResponse(iter([out.getvalue()]),headers={'Content-Disposition':'attachment; filename=dabs_scores.csv'},media_type='text/csv')

@app.get('/health')
def health():
    try:
        with dbcon() as c:c.execute('SELECT 1').fetchone()
    except Exception:raise HTTPException(503,'Database unavailable.')
    return {'status':'ok','database':'postgresql' if DATABASE_URL else 'sqlite','serverTime':time.time()}

FRONT=ROOT.parent/'frontend'/'dist'
if FRONT.exists():
    app.mount('/assets',StaticFiles(directory=str(FRONT/'assets')),name='assets')
    @app.get('/{path:path}',include_in_schema=False)
    def frontend(path:str):
        if path.startswith('api/'):raise HTTPException(404)
        file=FRONT/path
        if file.exists() and file.is_file() and FRONT in file.resolve().parents:return FileResponse(file)
        return FileResponse(FRONT/'index.html')
