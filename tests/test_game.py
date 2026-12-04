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
        assert submitted.json()['earned']==20
        state=submitted.json()['state']
        assert state['score']==20*(n+1)
        assert state['keys'][n]['digit']==submitted.json()['key']
        duplicate=client.post('/api/submit',json={'stage':n,'answers':answers},headers={'x-csrf-token':token})
        assert duplicate.status_code==409 if n<4 else duplicate.status_code==403
    keys=''.join(k['digit'] for k in state['keys'])
    result=client.post('/api/unlock',json={'code':keys},headers={'x-csrf-token':token})
    assert result.status_code==200,result.text
    assert result.json()['unlocked'] is True
    assert client.get('/api/leaderboard').status_code==403
    auth=client.post('/api/admin/login',json={'password':'testing-admin-password'},headers={'x-csrf-token':token})
    assert auth.status_code==200
    assert client.get('/api/leaderboard').json()[0]['score']==100
    team=client.get('/api/admin/teams').json()[0]
    assert team['stageScores']==[20]*5 and team['netScore']==100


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
        assert all(sum(q['marks'] for q in case['questions'])==20 for case in cases)
        assert all(mark(case,{q['id']:q['answer'] for q in case['questions']})==20 for case in cases)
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
    wrong='00000' if combo!='00000' else '99999'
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
        for table in ('teams','allocations','submissions'):
            assert c.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]==0
        assert c.execute('SELECT COUNT(*) FROM audit WHERE action IN (\'event_reset\',\'team_delete\')').fetchone()[0]==3
    student.close();other.close()
