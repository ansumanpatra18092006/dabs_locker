"""Local ASGI load rehearsal, no remote traffic. Run: python tests/load_test.py 100"""
import asyncio, json, sys, tempfile, time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
import app as game
import httpx

async def rehearsal(n):
    transport=httpx.ASGITransport(app=game.app)
    students=[httpx.AsyncClient(transport=transport,base_url='http://test') for _ in range(n)]
    admin=httpx.AsyncClient(transport=transport,base_url='http://test')
    async def batch(name, calls):
        start=time.perf_counter()
        results=await asyncio.gather(*calls)
        for response in results: assert response.status_code==200,(name,response.status_code,response.text)
        print(f'{name}: {len(results)} successful, {time.perf_counter()-start:.2f}s',flush=True)
        return [r.json() for r in results]
    try:
        hello=await batch('Session creation',[c.get('/api/hello') for c in students])
        regs=await batch('Registration',[c.post('/api/register',json={'name':f'Crew {i:03d}','password':'Captain-test-123','language':('c','java','python','pseudo')[i%4]},headers={'x-csrf-token':hello[i]['csrf']}) for i,c in enumerate(students)])
        tokens=[r['csrf'] for r in regs]
        csrf=(await admin.get('/api/hello')).json()['csrf']
        r=await admin.post('/api/admin/login',json={'password':game.ADMIN_PASSWORD},headers={'x-csrf-token':csrf});assert r.status_code==200
        csrf=r.json()['csrf']
        r=await admin.post('/api/admin/event',json={'action':'start'},headers={'x-csrf-token':csrf});assert r.status_code==200
        with game.dbcon() as con:
            cases={(r['name'],r['stage']):json.loads(r['payload']) for r in con.execute('SELECT teams.name,allocations.stage,payload FROM allocations JOIN teams ON teams.id=allocations.team_id')}
            combos={r['name']:r['combo'] for r in con.execute('SELECT name,combo FROM teams')}
        for stage in range(5):
            await batch(f'Stage {stage+1}',[c.post('/api/submit',json={'stage':stage,'answers':{q['id']:q['answer'] for q in cases[(f'Crew {i:03d}',stage)]['questions']}},headers={'x-csrf-token':tokens[i]}) for i,c in enumerate(students)])
        await batch('Vault unlock',[c.post('/api/unlock',json={'code':''.join(str((int(combos[f'Crew {i:03d}'][j])+j+1)%10) for j in (2,0,4,1,3))},headers={'x-csrf-token':tokens[i]}) for i,c in enumerate(students)])
        game.init_db() # reopen storage/schema without clearing records
        r=await admin.get('/api/admin/teams');assert r.status_code==200
        rows=r.json();assert len(rows)==n and all(t['netScore']==275 and t['unlocked'] and t['stageScores']==[50]*5 for t in rows)
        with game.dbcon() as con:
            assert con.execute('SELECT COUNT(*) FROM submissions').fetchone()[0]==5*n
            assert con.execute('SELECT COUNT(DISTINCT fingerprint) FROM allocations').fetchone()[0]==5*n
            assert con.execute('SELECT COUNT(DISTINCT fingerprint) FROM question_allocations').fetchone()[0]==50*n
        print(f'PASS: {n} teams, {5*n} unique cases and stored submissions, {50*n} unique question fingerprints, all scores 275.',flush=True)
    finally:
        await asyncio.gather(*(c.aclose() for c in students),admin.aclose())

if __name__=='__main__':
    assert not game.DATABASE_URL,'Unset DATABASE_URL: this test must never target the real event database.'
    with tempfile.TemporaryDirectory() as tmp:
        game.DB=Path(tmp)/'rehearsal.db';game.ADMIN_PASSWORD='rehearsal-only-password';game.EVENT_CONTROLLED=True;game.SHOW_TEAM_SCORES=False;game.init_db()
        asyncio.run(rehearsal(int(sys.argv[1]) if len(sys.argv)>1 else 100))
