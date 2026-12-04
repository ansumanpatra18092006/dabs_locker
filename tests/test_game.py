import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
import app as game_app
from challenges import generate, mark, fingerprint, public_case
from fastapi.testclient import TestClient
import pytest

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setattr(game_app,'DB',tmp_path/'test.db')
    monkeypatch.setattr(game_app,'ADMIN_PASSWORD','testing-admin-password')
    game_app.init_db()
    with TestClient(game_app.app) as c:yield c


def setup_team(c,name):
    token=c.get('/api/hello').json()['csrf']
    resp=c.post('/api/register',json={'name':name,'password':'Captain-12345'},headers={'x-csrf-token':token})
    assert resp.status_code==200,resp.text
    return resp.json()


def test_unique_cases_answers_and_full_voyage(client):
    response=setup_team(client,'The Data Buccaneers')
    token=response['csrf'];state=response['state']
    assert state['stage']==0
    for n in range(5):
        case=state['challenge']
        assert case['stage']==n
        assert all('answer' not in q for q in case['questions'])
        with game_app.dbcon() as con:
            raw=con.execute('SELECT payload FROM allocations WHERE team_id=1 AND stage=?',(n,)).fetchone()
        actual=json.loads(raw['payload'])
        answers={q['id']:q['answer'] for q in actual['questions']}
        bad=client.post('/api/submit',json={'stage':n,'answers':{}},headers={'x-csrf-token':'WRONG'})
        assert bad.status_code==403
        submitted=client.post('/api/submit',json={'stage':n,'answers':answers},headers={'x-csrf-token':token})
        assert submitted.status_code==200,submitted.text
        assert submitted.json()['earned']==50
        state=submitted.json()['state']
        assert state['score']==50*(n+1)
        assert state['keys'][n]['digit']==submitted.json()['key']
        duplicate=client.post('/api/submit',json={'stage':n,'answers':answers},headers={'x-csrf-token':token})
        assert duplicate.status_code==409 if n<4 else duplicate.status_code==403
    digits=''.join(k['digit'] for k in state['keys']);keys=''.join(str((int(digits[i])+i+1)%10) for i in (2,0,4,1,3))
    result=client.post('/api/unlock',json={'code':keys},headers={'x-csrf-token':token})
    assert result.status_code==200,result.text
    assert result.json()['unlocked'] is True
    assert client.get('/api/leaderboard').status_code==403
    auth=client.post('/api/admin/login',json={'password':'testing-admin-password'},headers={'x-csrf-token':token})
    assert auth.status_code==200
    assert client.get('/api/leaderboard').json()[0]['score']==275
    team=client.get('/api/admin/teams').json()[0]
    assert team['stageScores']==[50]*5 and team['netScore']==275


def test_unique_allocation_for_multiple_teams(client):
    fingerprints=[]
    for n in range(28):
        setup_team(client,f'Crew {n:03d}')
        with game_app.dbcon() as con:
            fingerprints.extend(row['fingerprint'] for row in con.execute('SELECT fingerprint FROM allocations'))
            stored_count=con.execute('SELECT COUNT(*) FROM allocations').fetchone()[0]
        assert stored_count==5*(n+1)
    with game_app.dbcon() as con:
        assert con.execute('SELECT COUNT(*) FROM allocations').fetchone()[0]==140
        assert con.execute('SELECT COUNT(DISTINCT fingerprint) FROM allocations').fetchone()[0]==140


def test_invalid_login_and_admin(client):
    setup_team(client,'The Kraken Keepers')
    client.get('/api/hello')
    token=client.get('/api/hello').json()['csrf']
    wrong=client.post('/api/admin/login',json={'password':'wrong'},headers={'x-csrf-token':token})
    assert wrong.status_code==401
    right=client.post('/api/admin/login',json={'password':'testing-admin-password'},headers={'x-csrf-token':token})
    assert right.status_code==200
    token=right.json()['csrf']
    assert len(client.get('/api/admin/teams').json())==1
    result=client.post('/api/admin/update',json={'team_id':1,'penalty':10,'disqualified':False},headers={'x-csrf-token':token})
    assert result.status_code==200
    assert client.get('/api/admin/export').status_code==200


def test_generator_properties():
    for stage in range(5):
        cases=[generate(stage,seed) for seed in range(250)]
        assert all(sum(q['marks'] for q in case['questions'])==50 for case in cases)
        assert all(mark(case,{q['id']:q['answer'] for q in case['questions']})==50 for case in cases)
        assert all(mark(case,{})==0 for case in cases)
        assert all('answer' not in q for case in cases for q in public_case(case)['questions'])
        assert len(set(fingerprint(case) for case in cases)) >= 200


def test_timer_expiration_and_lock_guess_limit(client,monkeypatch):
    registration=setup_team(client,'Frozen Compass')
    token=registration['csrf']
    with game_app.dbcon() as con:
        con.execute('UPDATE teams SET started=? WHERE id=1',(0,))
    timed_out=client.post('/api/submit',json={'stage':0,'answers':{}},headers={'x-csrf-token':token})
    assert timed_out.status_code==403
    with game_app.dbcon() as con:
        con.execute('UPDATE teams SET stage=5,started=? WHERE id=1',(game_app.time.time(),))
        combo=con.execute('SELECT combo FROM teams WHERE id=1').fetchone()['combo']
    expected=''.join(str((int(combo[i])+i+1)%10) for i in (2,0,4,1,3));wrong='00000' if expected!='00000' else '99999'
    for _ in range(5):
        response=client.post('/api/unlock',json={'code':wrong},headers={'x-csrf-token':token})
        assert response.status_code==400
    limited=client.post('/api/unlock',json={'code':combo},headers={'x-csrf-token':token})
    assert limited.status_code==429


def test_login_resumes_persisted_allocation(client):
    registered=setup_team(client,'Persistent Pirates')
    original=registered['state']['challenge']['context']
    token=registered['csrf']
    token=client.post('/api/logout',json={},headers={'x-csrf-token':token}).json()['csrf']
    assert client.get('/api/state').json()['signedIn'] is False
    response=client.post('/api/login',json={'name':'Persistent Pirates','password':'Captain-12345'},headers={'x-csrf-token':token})
    assert response.status_code==200
    assert response.json()['state']['challenge']['context']==original


def test_private_scores_and_duplicate_names(client):
    assert client.get('/api/leaderboard').status_code==403
    assert client.get('/api/admin/teams').status_code==403
    assert client.get('/api/admin/export').status_code==403
    registration=setup_team(client,'Private Crew')
    assert client.get('/api/leaderboard').status_code==403
    assert client.get('/api/admin/teams').status_code==403
    assert client.post('/api/register',json={'name':'private crew','password':'Captain-12345'},headers={'x-csrf-token':registration['csrf']}).status_code==409


def test_final_unlock_deadline(client):
    registration=setup_team(client,'Late Crew')
    with game_app.dbcon() as c:
        c.execute('UPDATE teams SET stage=5,started=0 WHERE id=1')
        combo=c.execute('SELECT combo FROM teams WHERE id=1').fetchone()['combo']
    assert client.post('/api/unlock',json={'code':combo},headers={'x-csrf-token':registration['csrf']}).status_code==403


def test_hidden_own_marks(client,monkeypatch):
    monkeypatch.setattr(game_app,'SHOW_TEAM_SCORES',False)
    registration=setup_team(client,'Secret Scores')
    assert 'score' not in registration['state'] and 'netScore' not in registration['state']
    result=client.post('/api/submit',json={'stage':0,'answers':{}},headers={'x-csrf-token':registration['csrf']})
    assert result.status_code==200
    assert 'earned' not in result.json()
    assert 'points' not in result.json()['state']['keys'][0]
    admin=client.post('/api/admin/login',json={'password':'testing-admin-password'},headers={'x-csrf-token':registration['csrf']})
    assert admin.status_code==200
    assert client.get('/api/admin/teams').json()[0]['stageScores']==[0,None,None,None,None]


def test_shared_event_and_publish(client,monkeypatch):
    monkeypatch.setattr(game_app,'EVENT_CONTROLLED',True)
    student=TestClient(game_app.app)
    reg=setup_team(student,'Waiting Crew')
    token=reg['csrf']
    assert reg['state']['event']['phase']=='waiting'
    assert reg['state']['challenge'] is None
    assert student.post('/api/submit',json={'stage':0,'answers':{}},headers={'x-csrf-token':token}).status_code==403
    csrf=client.get('/api/hello').json()['csrf']
    csrf=client.post('/api/admin/login',json={'password':'testing-admin-password'},headers={'x-csrf-token':csrf}).json()['csrf']
    def action(name,**kw):return client.post('/api/admin/event',json={'action':name,**kw},headers={'x-csrf-token':csrf})
    assert action('duration',minutes=30).json()['duration']==1800
    assert action('publish').status_code==409
    assert action('start').json()['phase']=='running'
    state=student.get('/api/state').json()
    assert state['challenge'] is not None and state['duration']==1800
    assert state['started']==state['event']['startAt']
    assert student.post('/api/register',json={'name':'Late Crew','password':'Captain-12345'},headers={'x-csrf-token':token}).status_code==403
    assert student.post('/api/submit',json={'stage':0,'answers':{}},headers={'x-csrf-token':token}).status_code==200
    assert action('end').json()['phase']=='ended'
    assert student.post('/api/submit',json={'stage':1,'answers':{}},headers={'x-csrf-token':token}).status_code==403
    assert student.get('/api/leaderboard').status_code==403
    assert action('publish').json()['published'] is True
    assert student.get('/api/leaderboard').status_code==200
    assert action('unpublish').json()['published'] is False
    assert student.get('/api/leaderboard').status_code==403
    student.close()


def test_admin_reset_and_delete(client,monkeypatch):
    monkeypatch.setattr(game_app,'EVENT_CONTROLLED',True)
    student=TestClient(game_app.app)
    reg=setup_team(student,'Reset Crew')
    st=reg['csrf']; token=client.get('/api/hello').json()['csrf']
    token=client.post('/api/admin/login',json={'password':'testing-admin-password'},headers={'x-csrf-token':token}).json()['csrf']
    h={'x-csrf-token':token}
    def action(name):return client.post('/api/admin/event',json={'action':name},headers=h)
    def reset(remove=False,confirmation='RESET'):return client.post('/api/admin/reset',json={'delete_teams':remove,'confirmation':confirmation},headers=h)
    def delete(tid):return client.post('/api/admin/delete-team',json={'team_id':tid,'confirmation':'DELETE'},headers=h)
    assert student.post('/api/admin/reset',json={'confirmation':'RESET'},headers={'x-csrf-token':st}).status_code==403
    assert student.post('/api/admin/delete-team',json={'team_id':1,'confirmation':'DELETE'},headers={'x-csrf-token':st}).status_code==403
    assert reset(confirmation='wrong').status_code==400
    assert client.post('/api/admin/reset',json={'confirmation':'RESET'}).status_code==403
    assert action('start').status_code==200
    assert reset().status_code==409 and delete(1).status_code==409
    assert student.post('/api/submit',json={'stage':0,'answers':{}},headers={'x-csrf-token':st}).status_code==200
    assert action('end').status_code==200 and action('publish').status_code==200
    event=reset().json();assert event['phase']=='waiting' and event['registrationOpen'] and not event['published']
    rows=client.get('/api/admin/teams').json();assert len(rows)==1 and rows[0]['stage']==0 and rows[0]['stageScores']==[None]*5
    assert student.get('/api/state').json()['signedIn']
    assert delete(1).status_code==200
    assert not student.get('/api/state').json()['signedIn']
    other=TestClient(game_app.app);setup_team(other,'New Crew')
    assert not student.get('/api/state').json()['signedIn']  # SQLite may reuse ID
    assert student.post('/api/submit',json={'stage':0,'answers':{}},headers={'x-csrf-token':st}).status_code==401
    assert reset(True).status_code==200
    assert client.get('/api/admin/teams').json()==[]
    with game_app.dbcon() as c:
        for table in ('teams','allocations','submissions','question_allocations'):
            assert c.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]==0
        assert c.execute('SELECT COUNT(*) FROM audit WHERE action IN (\'event_reset\',\'team_delete\')').fetchone()[0]==3
    student.close();other.close()


def test_question_registry_and_admin_preview(client):
    from challenges import question_fingerprints
    from collections import Counter
    for i in range(10):
        setup_team(client,f'Unique Crew {i}')
    assert client.get('/api/admin/questions/1').status_code==403
    with game_app.dbcon() as c:
        rows=c.execute('SELECT payload FROM allocations').fetchall()
        all_hashes=[h for row in rows for h in question_fingerprints(json.loads(row['payload']))]
        assert len(all_hashes)==len(set(all_hashes))==500
        assert c.execute('SELECT COUNT(*) FROM question_allocations').fetchone()[0]==500
        levels=Counter(q['difficulty'] for row in rows for q in json.loads(row['payload'])['questions'])
        assert levels=={'easy':150,'moderate':250,'hard':100}
    token=client.get('/api/hello').json()['csrf']
    assert client.post('/api/admin/login',json={'password':'testing-admin-password'},headers={'x-csrf-token':token}).status_code==200
    r=client.get('/api/admin/questions/1')
    assert r.status_code==200 and r.headers['cache-control']=='no-store'
    assert len(r.json()['cases'])==5 and all('answer' in q for c in r.json()['cases'] for q in c['questions'])


def test_fingerprint_ignores_option_order():
    from challenges import question_fingerprints
    c=generate(4,17); before=question_fingerprints(c)
    c['questions'][6]['options'].reverse()
    assert question_fingerprints(c)==before


def test_generated_python_and_debug_outputs():
    import contextlib,io
    from challenges import question_fingerprints
    for seed in range(50):
        for stage in (0,2):
            case=generate(stage,seed,'python')
            for i,q in enumerate(case['questions']):
                output=io.StringIO()
                with contextlib.redirect_stdout(output):exec(q['code'],{})
                actual=int(output.getvalue())
                if stage==0 or 3<=i<8:assert actual==int(q['answer'])
            assert all(question_fingerprints(generate(stage,seed,l))==question_fingerprints(case) for l in ('c','java','pseudo'))

def test_draft_and_deadline(client,monkeypatch):
    monkeypatch.setattr(game_app,'EVENT_CONTROLLED',True)
    student=TestClient(game_app.app);reg=setup_team(student,'Draft Crew');token=reg['csrf']
    admin=client;csrf=admin.get('/api/hello').json()['csrf'];csrf=admin.post('/api/admin/login',json={'password':'testing-admin-password'},headers={'x-csrf-token':csrf}).json()['csrf']
    assert admin.post('/api/admin/event',json={'action':'start'},headers={'x-csrf-token':csrf}).status_code==200
    with game_app.dbcon() as c:case=json.loads(c.execute('SELECT payload FROM allocations WHERE stage=0').fetchone()['payload'])
    q=case['questions'][0];answers={q['id']:q['answer']}
    assert student.post('/api/draft',json={'stage':0,'answers':answers},headers={'x-csrf-token':token}).status_code==200
    assert student.get('/api/state').json()['draft']==answers
    assert admin.post('/api/admin/event',json={'action':'end'},headers={'x-csrf-token':csrf}).status_code==200
    assert admin.get('/api/admin/teams').json()[0]['score']==5
    assert admin.get('/api/admin/teams').json()[0]['score']==5
    assert student.post('/api/draft',json={'stage':0,'answers':answers},headers={'x-csrf-token':token}).status_code>=400


def test_three_strike_proctor(client):
    from fastapi.testclient import TestClient
    crew=setup_team(client,'Proctor Crew'); h={'x-csrf-token':crew['csrf']}
    def report(n):
        return client.post('/api/proctor/report',headers=h,json={'event_id':f'event-id-{n}','reason':'hidden'})
    assert report(1).json()['violations']==1
    assert report(1).json()['violations']==1
    for n in (2,3):
        with game_app.dbcon() as c:c.execute('UPDATE proctor_events SET at=at-4')
        r=report(n);assert r.status_code==200,r.text;assert r.json()['violations']==n
    assert r.json()['locked'] and r.json()['autoPenalty']==5
    assert client.get('/api/state').json()['challenge'] is None
    assert client.post('/api/submit',headers=h,json={'stage':0,'answers':{}}).status_code==423
    assert client.post('/api/draft',headers=h,json={'stage':0,'answers':{}}).status_code==423
    assert client.post('/api/admin/proctor',headers=h,json={'team_id':1,'action':'clear'}).status_code==403
    with TestClient(game_app.app) as second:
        token=second.get('/api/hello').json()['csrf']
        r=second.post('/api/login',headers={'x-csrf-token':token},json={'name':'Proctor Crew','password':'Captain-12345'})
        assert r.json()['state']['locked']
        assert not client.get('/api/state').json()['signedIn']
        with TestClient(game_app.app) as admin:
            token=admin.get('/api/hello').json()['csrf']
            token=admin.post('/api/admin/login',headers={'x-csrf-token':token},json={'password':'testing-admin-password'}).json()['csrf']
            assert len(admin.get('/api/admin/proctor/1').json())==3
            assert admin.post('/api/admin/proctor',headers={'x-csrf-token':token},json={'team_id':1,'action':'clear'}).status_code==200
            row=admin.get('/api/admin/teams').json()[0];assert row['violations']==0 and row['penalty']==0 and not row['locked']
        assert second.get('/api/state').json()['challenge'] is not None


def test_expired_individual_questions_hidden(client,monkeypatch):
    monkeypatch.setattr(game_app,'EVENT_CONTROLLED',False)
    setup_team(client,'Expired Questions')
    with game_app.dbcon() as c:
        c.execute('UPDATE teams SET started=?',(game_app.time.time()-game_app.DURATION-5,))
    state=client.get('/api/state').json()
    assert state['expired'] and state['challenge'] is None


def test_manual_end_deadline_uses_actual_end(client,monkeypatch):
    monkeypatch.setattr(game_app,'EVENT_CONTROLLED',True)
    now=game_app.time.time()
    with game_app.dbcon() as c:
        c.execute('UPDATE event_settings SET start_at=?,end_at=?,duration=9000 WHERE id=1',(now-60,now-10))
        event=game_app.event_view(game_app.event_row(c))
    assert event['phase']=='ended' and event['deadline']==now-10
