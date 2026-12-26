import json, threading, unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from server import MCPApplication, MemoryStore, PostgresStore, make_handler, token_digest

class FakeBroker:
 def __init__(self): self.calls=[]
 def call(self,op,args):
  self.calls.append((op,args)); return [{'at':'today','portal':'p','title':'engineer alice@example.org','company':'c 555-123-4567','status':'new','detail':'x'*900,'email':'private'}]

class ApprovalStore(MemoryStore):
 def request_create(self,op,project,payload,actor):
  self.requests[7]={'_operation':op,'_payload':payload,'actor':actor,'expires':True,'used':False}; return {'request_id':7,'status':'pending'}
 def request_consume(self,rid,actor,project):
  row=self.requests[rid]
  if row['used'] or not row['expires'] or row['actor']==actor: raise PermissionError('request invalid')
  row['used']=True
  return {'_operation':row['_operation'],'_payload':row['_payload']}
 def owner_request(self,op,project,payload,actor):
  self.approvals[9]={'_operation':op,'_payload':payload,'actor':actor,'approved':False,'expires':True}; return {'approval_id':9,'status':'pending'}
 def owner_execute(self,rid,actor,project):
  row=self.approvals[rid]
  if not row['approved'] or not row['expires'] or row['actor']!=actor: raise PermissionError('approval invalid')
  return {'_operation':row['_operation'],'_payload':row['_payload']}
 def write(self,name,actor,args): return {'name':name,'actor':actor,'args':args}

class MCPTests(unittest.TestCase):
 def setUp(self):
  self.store=ApprovalStore({'ana':token_digest('ana-token'),'bea':token_digest('bea-token')},{'ana':{('kentra','fleet.read'),('kentra','fleet.set'),('kentra','mission.read'),('kentra','mission.create'),('kentra','request.confirm'),('kentra','approval.execute'),('kentra','budget.set'),('kentra','applications.read'),('postulador-mx','applications.read')},'bea':{('kentra','request.confirm'),('kentra','fleet.set')}},{'fleet_status':[{'fleet_id':'k'}]})
  self.broker=FakeBroker(); self.app=MCPApplication(self.store,broker=self.broker,approval_policy={'fleet_set':'peer','mission_create':'owner'})
  self.httpd=ThreadingHTTPServer(('127.0.0.1',0),make_handler(self.app)); self.thread=threading.Thread(target=self.httpd.serve_forever,daemon=True); self.thread.start(); self.port=self.httpd.server_address[1]
 def tearDown(self): self.httpd.shutdown(); self.httpd.server_close(); self.thread.join()
 def post(self,payload,token='ana-token'):
  c=HTTPConnection('127.0.0.1',self.port); h={'Content-Type':'application/json'}
  if token: h['Authorization']='Bearer '+token
  c.request('POST','/mcp',json.dumps(payload),h); r=c.getresponse(); out=(r.status,r.read()); c.close(); return out
 def call(self,name,args,token='ana-token',rid=1): return self.post({'jsonrpc':'2.0','id':rid,'method':'tools/call','params':{'name':name,'arguments':args}},token)
 def test_protocol_health_ping_post_only(self):
  self.assertEqual(self.post({'jsonrpc':'2.0','id':1,'method':'ping'})[0],200)
  c=HTTPConnection('127.0.0.1',self.port); c.request('GET','/healthz'); r=c.getresponse(); self.assertEqual((r.status,json.loads(r.read())),(200,{'ok':True})); c.request('GET','/mcp'); r=c.getresponse(); self.assertEqual(r.status,405); self.assertEqual(r.getheader('Allow'),'POST'); c.close()
 def test_auth_permission_unknown_invalid_and_audits(self):
  self.assertEqual(self.call('fleet_status',{'project':'kentra'},None)[0],401)
  self.assertEqual(self.call('fleet_status',{'project':'kentra'},'bea-token')[0],403)
  self.assertEqual(self.call('not_a_tool',{})[0],200)
  self.assertEqual(self.call('fleet_status',{'project':'kentra','extra':'secret'})[0],400)
  self.assertEqual([x['detail']['outcome'] for x in self.store.audit_rows],['denied','not_found','invalid'])
  self.assertNotIn('secret',json.dumps(self.store.audit_rows))
 def test_body_limit_is_enforced(self):
  c=HTTPConnection('127.0.0.1',self.port); c.request('POST','/mcp',' '*65537,{'Authorization':'Bearer ana-token','Content-Type':'application/json'}); r=c.getresponse(); self.assertEqual(r.status,400); r.read(); c.close()

 def test_fleet_read_and_broker_applications_minimization(self):
  status,body=self.call('fleet_status',{'project':'kentra'}); self.assertEqual(status,200); self.assertIn('fleet_id',body.decode())
  status,body=self.call('applications_recent',{'limit':3}); result=json.loads(body)['result']['structuredContent'][0]
  self.assertNotIn('email',result); self.assertNotIn('alice@example.org',body.decode()); self.assertNotIn('555-123-4567',body.decode()); self.assertEqual(len(result['detail']),500); self.assertEqual(self.broker.calls[-1],('applications_tail',{'limit':3}))
 def test_peer_auto_confirm_expiry_reuse_and_other_actor(self):
  self.assertEqual(self.call('fleet_set',{'project':'kentra','fleet_id':'k','enabled':True,'desired_n':1},rid=1)[0],403)
  self.assertEqual(self.call('fleet_set_request',{'project':'kentra','fleet_id':'k','enabled':True,'desired_n':1},rid=2)[0],200)
  self.assertEqual(self.call('request_confirm',{'project':'kentra','request_id':7},'ana-token',3)[0],403)
  result=self.call('request_confirm',{'project':'kentra','request_id':7},'bea-token',4); self.assertEqual(result[0],200)
  self.assertEqual(self.call('request_confirm',{'project':'kentra','request_id':7},'bea-token',5)[0],403)
  self.store.requests[8]={'_operation':'fleet_set','_payload':{},'actor':'ana','expires':False,'used':False}
  self.store.requests[7]['used']=False
  self.store.requests[7]['expires']=False
  # expired request denied
  self.assertEqual(self.call('request_confirm',{'project':'kentra','request_id':7},'bea-token',6)[0],403)
 def test_owner_policy_and_payload_bound_to_record(self):
  args={'project':'kentra','title':'safe','prompt':'do work'}
  self.assertEqual(self.call('mission_create',args,rid=10)[0],200)
  row=self.store.approvals[9]; self.assertFalse(row['approved'])
  self.assertEqual(self.call('request_execute',{'project':'kentra','approval_id':9,'payload':{'prompt':'tamper'}},rid=11)[0],400)
  row['approved']=True
  original=row['_payload']; row['_payload']={'project':'different','title':'tampered','prompt':'altered'}
  self.assertEqual(self.call('request_execute',{'project':'kentra','approval_id':9},rid=12)[0],403)
  row['_payload']=original
  self.assertEqual(self.call('request_execute',{'project':'kentra','approval_id':9},rid=13)[0],200)
 def test_none_policy_alert_and_separate_rate_limit(self):
  status,_=self.call('budget_set',{'project':'kentra','token_cap':44},rid=50)
  self.assertEqual(status,200); self.assertEqual(self.store.alert_rows[-1]['operation'],'budget_set')
  self.assertEqual(self.store.alert_rows[-1]['project'],'kentra')
  statuses=[self.call('fleet_status',{'project':'kentra'},rid=60+i)[0] for i in range(61)]
  self.assertEqual(statuses[-1],429)
  writes=[self.call('budget_set',{'project':'kentra','token_cap':44},rid=200+i)[0] for i in range(11)]
  self.assertEqual(writes[-1],429)
  deploy=[self.call('deploy_commit',{'repo':'kentra','sha':'a'*40},rid=300+i)[0] for i in range(7)]
  self.assertEqual(deploy[-1],429)

 def test_psql_fixed_argv_and_bound_variables(self):
  seen=[]
  class Result: stdout='t\n'; returncode=0; stderr=''
  def fake(argv,**kw): seen.append((argv,kw)); return Result()
  db=PostgresStore('postgresql://not-real/db',run=fake)
  db.allowed("op'; DROP TABLE x",'p','fleet.read')
  db.alert('op','fleet_set','kentra','completado',{'fleet_id':'k'})
  argv,kw=seen[0]; self.assertFalse(kw['shell']); self.assertEqual(kw['timeout'],8); self.assertEqual(kw['input'],"SELECT EXISTS(SELECT 1 FROM launch_control.mcp_grants WHERE operator_id=:'actor' AND active AND operation=:'operation' AND (project=:'project' OR project='*'))"); self.assertIn("actor=op'; DROP TABLE x",argv)
  sql_alert=seen[1][1]['input']; self.assertEqual(sql_alert,"INSERT INTO launch_control.alerts(severity,fleet_id,kind,message,delivered,acked) VALUES ('info',:'fleet_id','mcp_operation',:'message',false,false)"); self.assertIn('fleet_id=k',seen[1][0]); self.assertTrue(any(x.startswith('message=Operador op: fleet_set en proyecto kentra') for x in seen[1][0]))

 def test_psql_fixed_mission_and_request_sql(self):
  seen=[]
  class Result: stdout='{"mission_id":4}'; returncode=0; stderr=''
  def fake(argv,**kw): seen.append((argv,kw)); return Result()
  db=PostgresStore('postgresql://not-real/db',run=fake)
  args={'project':'kentra','title':'t','prompt':'p'}
  db.write('mission_create','mcp-operator',args)
  argv,kw=seen[-1]; self.assertFalse(kw['shell']); self.assertEqual(kw['input'],"SELECT launch_control.mision_crear(:'project',:'title',:'prompt',:'actor',NULLIF(:'acceptance',''),:'priority'::int,:'max_minutes'::int,:'max_attempts'::int,:'sandbox',NULL,NULLIF(:'idempotency_key',''))")
  self.assertIn('actor=mcp-operator',argv); self.assertIn('prompt=p',argv)
  db.request_consume(22,'second-operator','kentra')
  argv,kw=seen[-1]; self.assertEqual(kw['input'],"WITH expired AS (UPDATE launch_control.mcp_requests SET status='expired' WHERE id=:'id'::bigint AND project=:'project' AND status='pending' AND requested_by<>:'actor' AND expires_at<=now() RETURNING id) UPDATE launch_control.mcp_requests SET status='used',confirmed_by=:'actor',used_at=now() WHERE id=:'id'::bigint AND project=:'project' AND status='pending' AND requested_by<>:'actor' AND expires_at>now() RETURNING jsonb_build_object('_operation',operation,'_payload',payload,'_project',project)")
  self.assertIn('actor=second-operator',argv); self.assertIn('id=22',argv); self.assertIn('project=kentra',argv)
  db.read('mission_status',{'project':'kentra','mission_id':22})
  argv,kw=seen[-1]; self.assertEqual(kw['input'],"SELECT CASE WHEN EXISTS(SELECT 1 FROM launch_control.missions WHERE mission_id=:'id'::bigint AND project=:'project') THEN launch_control.mision_estado(:'id'::bigint,false) ELSE 'null'::jsonb END")
  self.assertIn('id=22',argv); self.assertIn('project=kentra',argv)
  db.owner_request('mission_create','kentra',{'project':'kentra','title':'t','prompt':'p'},'mcp-operator')
  argv,kw=seen[-1]; self.assertIn("launch_control.pedir_aprobacion(:'operation',:'summary','',:'payload'::jsonb,:'actor',:'project')",kw['input']); self.assertIn('actor=mcp-operator',argv)
  self.assertTrue(any(x.startswith('payload={"operation":"mission_create","operator":"mcp-operator"') for x in argv))

if __name__=='__main__': unittest.main()
