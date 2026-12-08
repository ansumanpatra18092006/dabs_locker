import os,sys,tempfile,unittest
from pathlib import Path
os.environ.pop('DATABASE_URL',None);os.environ.pop('PRODUCTION',None);os.environ['ADMIN_PASSWORD']='admin-test-password';os.environ['SECRET_KEY']='test-secret-not-production';os.environ['DATABASE_PATH']=str(Path(tempfile.mkdtemp())/'test.db');os.environ['COOKIE_SECURE']='0'
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from app import app,dbcon
from fastapi.testclient import TestClient
import json
class Hunt(unittest.TestCase):
 def client(self):
  c=TestClient(app);c.headers['x-csrf-token']=c.get('/api/hello').json()['csrf'];return c
 def post(self,c,path,data,status=200):
  r=c.post('/api/'+path,json=data);self.assertEqual(r.status_code,status,r.text);d=r.json();
  if 'csrf' in d:c.headers['x-csrf-token']=d['csrf']
  return d
 def test_workflow(self):
  a=self.client();self.post(a,'admin/login',{'password':'admin-test-password'}); t=self.client();self.post(t,'register',{'name':'Black Pearl','password':'testpassword','language':'java'}); st=t.get('/api/state').json();tid=st['id'];self.assertEqual(st['digits'],[]);self.assertNotIn('question',st)
  astate=a.get('/api/admin/state').json();code=astate['teams'][0]['code'];self.assertEqual(len(code),5)
  self.post(a,'admin/action',{'action':'start'});self.post(a,'admin/action',{'action':'release','ids':[tid]});self.post(t,'answer',{'value':'1'},400)
  volunteers=[]
  for i,s in enumerate(astate['stations']):
   v=self.client();self.post(v,'volunteer/login',{'password':s['secret'],'station':i});volunteers.append(v)
  self.post(volunteers[1],'volunteer/pin',{'value':tid},400)
  for i in range(6):
   p=self.post(volunteers[i],'volunteer/pin',{'value':tid})['pin']; self.post(t,'verify',{'value':'9999' if p!='9999' else '0000'},400);s=self.post(t,'verify',{'value':p});self.assertTrue(s['verified'])
   if i<5:
    self.assertNotIn('answer',s['question']);
    with dbcon() as c: ans=json.loads(c.execute('SELECT payload FROM hunt_question WHERE team=? AND stage=?',(tid,i)).fetchone()['payload'])['answer']
    if i==0:
     self.post(t,'answer',{'value':'wrong'},400)
     for j in range(3):
      with dbcon() as c:c.execute('UPDATE hunt_team SET last_violation=0 WHERE id=?',(tid,))
      self.post(t,'violation',{'value':'hidden'})
     self.post(t,'answer',{'value':ans},423);self.post(a,'admin/action',{'action':'clear','ids':[tid]})
    s=self.post(t,'answer',{'value':ans});self.assertEqual(''.join(s['digits']),code[:i+1]);self.assertNotIn('question',s)
    s=self.post(t,'violation',{'value':'travel'});self.assertEqual(s['violations'],0)
   else:self.assertTrue(self.post(t,'finish',{'value':code})['finished'])
  self.assertEqual(a.get('/api/admin/state').json()['teams'][0]['wrong'],1);self.assertEqual(t.get('/api/admin/state').status_code,401);self.assertEqual(a.get('/api/admin/export').status_code,200)
  self.post(a,'admin/action',{'action':'end'});self.post(a,'admin/action',{'action':'reset','confirmation':'RESET'});self.assertEqual(a.get('/api/admin/state').json()['teams'],[])
if __name__=='__main__':unittest.main()
