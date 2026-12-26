import base64, hashlib, unittest
from oauth import MemoryOAuthStore, OAuthServer

class OAuthTests(unittest.TestCase):
 def setUp(self):
  self.now=1000.; self.s=MemoryOAuthStore(); self.s.operator_check=lambda t: "alice" if t=="personal" else None
  self.s.operator_check_for_id=lambda x:x=="alice"
  self.o=OAuthServer(self.s,"https://example.test/lc-mcp",clock=lambda:self.now)
  self.client=self.o.register({"redirect_uris":["https://chatgpt.com/connector_platform_oauth_redirect"]})["client_id"]
  self.verifier="v"*43; self.challenge=base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).decode().rstrip("=")
 def start(self):
  csrf=self.o.begin({"client_id":self.client,"redirect_uri":"https://chatgpt.com/connector_platform_oauth_redirect","code_challenge":self.challenge,"code_challenge_method":"S256"},"127.0.0.1")
  return self.o.authorize_post(csrf,"personal").split("code=")[1]
 def test_flow_refresh_revoke(self):
  code=self.start(); tok=self.o.token({"grant_type":"authorization_code","code":code,"client_id":self.client,"redirect_uri":"https://chatgpt.com/connector_platform_oauth_redirect","code_verifier":self.verifier})
  self.assertEqual(self.o.authenticate(tok["access_token"]),"alice")
  nxt=self.o.token({"grant_type":"refresh_token","refresh_token":tok["refresh_token"],"client_id":self.client})
  self.assertEqual(self.o.authenticate(tok["access_token"]),"alice")
  self.o.revoke_operator("alice"); self.assertIsNone(self.o.authenticate(nxt["access_token"]))
 def test_bad_pkce_and_code_reuse(self):
  code=self.start(); data={"grant_type":"authorization_code","code":code,"client_id":self.client,"redirect_uri":"https://chatgpt.com/connector_platform_oauth_redirect","code_verifier":"bad"}
  with self.assertRaises(ValueError): self.o.token(data)
  data["code_verifier"]=self.verifier
  with self.assertRaises(ValueError): self.o.token(data)
 def test_reject_redirect_and_csrf(self):
  with self.assertRaises(ValueError): self.o.register({"redirect_uris":["https://evil.example/cb"]})
  csrf=self.o.begin({"client_id":self.client,"redirect_uri":"https://chatgpt.com/connector_platform_oauth_redirect","code_challenge":self.challenge,"code_challenge_method":"S256"},"127.0.0.2")
  with self.assertRaises(ValueError): self.o.authorize_post("", "personal")
  self.assertNotIn("personal",repr(self.s.__dict__))
 def test_expired_and_bruteforce(self):
  code=self.start(); self.now+=61
  with self.assertRaises(ValueError): self.o.token({"grant_type":"authorization_code","code":code,"client_id":self.client,"redirect_uri":"https://chatgpt.com/connector_platform_oauth_redirect","code_verifier":self.verifier})
  for _ in range(10): self.o.begin({"client_id":self.client,"redirect_uri":"https://chatgpt.com/connector_platform_oauth_redirect","code_challenge":self.challenge,"code_challenge_method":"S256"},"127.0.0.9")
  with self.assertRaises(ValueError): self.o.begin({"client_id":self.client,"redirect_uri":"https://chatgpt.com/connector_platform_oauth_redirect","code_challenge":self.challenge,"code_challenge_method":"S256"},"127.0.0.9")
 def test_csrf_is_single_use_and_operator_deactivation_revokes_refresh(self):
  csrf=self.o.begin({"client_id":self.client,"redirect_uri":"https://chatgpt.com/connector_platform_oauth_redirect","code_challenge":self.challenge,"code_challenge_method":"S256"},"127.0.0.8")
  redirect=self.o.authorize_post(csrf,"personal")
  self.assertIn("code=",redirect)
  with self.assertRaises(ValueError): self.o.authorize_post(csrf,"personal")
  code=redirect.split("code=",1)[1]
  tok=self.o.token({"grant_type":"authorization_code","code":code,"client_id":self.client,"redirect_uri":"https://chatgpt.com/connector_platform_oauth_redirect","code_verifier":self.verifier})
  self.s.operator_check_for_id=lambda _:False
  self.assertIsNone(self.o.authenticate(tok["access_token"]))
  with self.assertRaises(ValueError): self.o.token({"grant_type":"refresh_token","refresh_token":tok["refresh_token"],"client_id":self.client})
 def test_registration_limit_and_redirect_domain_allowlist(self):
  limited=OAuthServer(MemoryOAuthStore(),"https://example.test/lc-mcp",max_clients=1,clock=lambda:self.now)
  limited.register({"redirect_uris":["https://chatgpt.com/connector_platform_oauth_redirect"]})
  with self.assertRaises(ValueError): limited.register({"redirect_uris":["https://claude.ai/callback"]})
  with self.assertRaises(ValueError): self.o.register({"redirect_uris":["https://chatgpt.com.evil.test/cb"]})
 def test_errors_never_include_credentials_or_hashes(self):
  token="personal"; digest=hashlib.sha256(token.encode()).hexdigest()
  with self.assertRaises(ValueError) as caught: self.o.authorize_post("missing",token)
  self.assertNotIn(token,str(caught.exception)); self.assertNotIn(digest,str(caught.exception))
  self.assertNotIn(token,repr(self.s.__dict__)); self.assertNotIn(digest,repr(self.s.__dict__))

if __name__=="__main__": unittest.main()

class OAuthHttpAndPostgresContractTests(unittest.TestCase):
 def setUp(self):
  import threading
  from http.server import ThreadingHTTPServer
  from server import FixedExecutor, MCPApplication, MemoryStore, make_handler, token_digest
  self.personal='personal-secret'; self.appstore=MemoryStore({'alice':token_digest(self.personal)},{'alice':{('kentra','fleet.read')}},{'fleets':{'kentra':[{'fleet_id':'k'}]}})
  self.app=MCPApplication(self.appstore,FixedExecutor()); self.backend=MemoryOAuthStore(); self.backend.operator_check=self.appstore.authenticate; self.backend.operator_check_for_id=lambda op:op in self.appstore.token_hashes
  class MemoryPsql:
   def __call__(inner,argv,variables,timeout):
    import json
    sql=argv[-1]; v=variables; db=self.backend
    if 'json_agg(json_build_object' in sql:return json.dumps([{'id':k,'uris':list(c.redirect_uris)} for k,c in db.clients.items()])
    if 'mcp_oauth_register' in sql:return db.issue_client(json.loads(v['uris']),int(v['max'])) or ''
    if 'FROM launch_control.mcp_operators WHERE token_hash' in sql:return 'alice' if v['h']==hashlib.sha256(b'personal-secret').hexdigest() else ''
    if 'FROM launch_control.mcp_operators WHERE operator_id' in sql:return '1' if db.operator_check_for_id(v['op']) else ''
    if 'mcp_oauth_attempt_allowed' in sql:return 't' if db.check_attempt(v['ip'],v['cid'],float(v['now'])) else 'f'
    if 'INSERT INTO launch_control.mcp_oauth_csrf' in sql:return '1' if db.consume_csrf(v['n'],float(v['e']),float(v['now'])) else ''
    if 'INSERT INTO launch_control.mcp_oauth_codes' in sql:
     from oauth import Grant
     db.create_code(v['h'],Grant(v['cid'],v['uri'],v['challenge'],v['op'],float(v['exp'])));return ''
    if 'UPDATE launch_control.mcp_oauth_codes SET consumed_at' in sql:
     g=db.consume_code(v['h'],float(v['now']));return json.dumps({'client_id':g.client_id,'redirect_uri':g.redirect_uri,'code_challenge':g.challenge,'operator_id':g.operator,'exp':g.expires}) if g else ''
    if 'INSERT INTO launch_control.mcp_oauth_tokens' in sql:
     db.issue_tokens(v['ah'],v['rh'],v['op'],v['cid'],float(v['ae']),float(v['re']));return ''
    if 'mcp_oauth_rotate' in sql:return db.rotate_refresh(v['old'],v['ah'],v['rh'],v['cid'],float(v['now']),float(v['ae']),float(v['re'])) or ''
    if "t.kind='access'" in sql:return db.authenticate_hash(v['h'],float(v['now'])) or ''
    if sql.startswith('UPDATE launch_control.mcp_oauth_tokens SET revoked_at=coalesce'):db.revoke_operator(v['op']);return ''
    if sql.startswith('DELETE FROM launch_control.mcp_oauth_csrf'):db.clean_expired(float(v['now']));return ''
    raise AssertionError('unexpected fixed SQL query')
  from oauth_pg import PostgresOAuthStore
  self.state=PostgresOAuthStore('postgresql://simulated/only',MemoryPsql(),timeout=2)
  self.now=2000.; self.oauth=OAuthServer(self.state,'https://example.test/lc-mcp',clock=lambda:self.now,state_key='test-state-key-long-enough-123456789')
  self.httpd=ThreadingHTTPServer(('127.0.0.1',0),make_handler(self.app,self.oauth));self.thread=threading.Thread(target=self.httpd.serve_forever,daemon=True);self.thread.start();self.port=self.httpd.server_address[1]
 def tearDown(self): self.httpd.shutdown();self.httpd.server_close();self.thread.join()
 def request(self,method,path,body=None,headers=None):
  from http.client import HTTPConnection
  c=HTTPConnection('127.0.0.1',self.port); c.request(method,path,body,headers or {});r=c.getresponse();out=(r.status,dict(r.getheaders()),r.read());c.close();return out
 def test_full_http_oauth_and_mcp_flow(self):
  import base64,hashlib,json,urllib.parse
  st,h,b=self.request('GET','/lc-mcp/.well-known/oauth-authorization-server');self.assertEqual(st,200);self.assertIn(b'authorization_endpoint',b)
  self.assertEqual(self.request('GET','/lc-mcp/.well-known/oauth-protected-resource')[0],200)
  uri='https://chatgpt.com/connector_platform_oauth_redirect';st,_,b=self.request('POST','/lc-mcp/register',json.dumps({'redirect_uris':[uri]}),{'Content-Type':'application/json'});self.assertEqual(st,201);cid=json.loads(b)['client_id']
  v='v'*43;ch=base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip('=');q=urllib.parse.urlencode({'client_id':cid,'redirect_uri':uri,'code_challenge':ch,'code_challenge_method':'S256','state':'s'})
  st,headers,page=self.request('GET','/lc-mcp/authorize?'+q);self.assertEqual(st,200);csrf=page.decode().split('name="csrf" value="',1)[1].split('"',1)[0]; cookie=headers['Set-Cookie'].split(';',1)[0]
  self.assertEqual(self.request('POST','/lc-mcp/authorize','csrf=bad&operator_token='+self.personal,{'Content-Type':'application/x-www-form-urlencoded'})[0],400)
  body=urllib.parse.urlencode({'csrf':csrf,'operator_token':'wrong'});self.assertEqual(self.request('POST','/lc-mcp/authorize',body,{'Content-Type':'application/x-www-form-urlencoded'})[0],400)
  st,headers,page=self.request('GET','/lc-mcp/authorize?'+q);csrf=page.decode().split('name=\"csrf\" value=\"',1)[1].split('\"',1)[0];cookie=headers['Set-Cookie'].split(';',1)[0]
  body=urllib.parse.urlencode({'csrf':csrf,'operator_token':self.personal});st,h,_=self.request('POST','/lc-mcp/authorize',body,{'Content-Type':'application/x-www-form-urlencoded','Cookie':cookie});self.assertEqual(st,303);code=urllib.parse.parse_qs(urllib.parse.urlparse(h['Location']).query)['code'][0]
  tokdata={'grant_type':'authorization_code','code':code,'client_id':cid,'redirect_uri':uri,'code_verifier':v};st,_,b=self.request('POST','/lc-mcp/token',json.dumps(tokdata),{'Content-Type':'application/json'});self.assertEqual(st,200);tok=json.loads(b)
  self.assertEqual(self.request('POST','/lc-mcp/token',json.dumps(tokdata),{'Content-Type':'application/json'})[0],400)
  rpc={'jsonrpc':'2.0','id':1,'method':'tools/list'};st,_,b=self.request('POST','/lc-mcp/mcp',json.dumps(rpc),{'Authorization':'Bearer '+tok['access_token'],'Content-Type':'application/json'});self.assertEqual(st,200);self.assertIn(b'fleet_status',b)
  refresh={'grant_type':'refresh_token','refresh_token':tok['refresh_token'],'client_id':cid};st,_,b=self.request('POST','/lc-mcp/token',json.dumps(refresh),{'Content-Type':'application/json'});self.assertEqual(st,200);new=json.loads(b)
  st,_,err=self.request('POST','/lc-mcp/token',json.dumps(refresh),{'Content-Type':'application/json'});self.assertEqual(st,400);self.assertNotIn(tok['refresh_token'].encode(),err);self.assertNotIn(hashlib.sha256(tok['refresh_token'].encode()).hexdigest().encode(),err);self.assertIsNone(self.oauth.authenticate(new['access_token']));self.assertNotIn(tok['refresh_token'],repr(self.appstore.audit_rows));self.assertNotIn(hashlib.sha256(tok['refresh_token'].encode()).hexdigest(),repr(self.appstore.audit_rows))
 def test_csrf_signature_nonce_expiry_and_token_expiry(self):
  import base64,hashlib
  uri='https://chatgpt.com/connector_platform_oauth_redirect';v='p'*43;ch=base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip('=');p={'client_id':self.oauth.register({'redirect_uris':[uri]})['client_id'],'redirect_uri':uri,'code_challenge':ch,'code_challenge_method':'S256'}
  csrf=self.oauth.begin(p,'127.0.0.3');cookie=self.oauth.csrf_cookie_header(csrf);self.assertIn('HttpOnly',cookie);self.assertTrue(self.oauth.verify_csrf_cookie(cookie.split(';',1)[0],csrf));self.assertFalse(self.oauth.verify_csrf_cookie('lc_mcp_csrf=altered',csrf));raw,sig=csrf.split('.',1);altered=raw[:-1]+('A' if raw[-1]!='A' else 'B')+'.'+sig
  with self.assertRaises(ValueError):self.oauth.authorize_post(altered,self.personal)
  self.oauth.authorize_post(csrf,self.personal)
  with self.assertRaises(ValueError):self.oauth.authorize_post(csrf,self.personal)
  expired=self.oauth.begin(p,'127.0.0.4');self.now+=601
  with self.assertRaises(ValueError):self.oauth.authorize_post(expired,self.personal)
  self.now+=1000
  with self.assertRaises(ValueError):self.oauth.token({'grant_type':'authorization_code','code':'missing','client_id':p['client_id'],'redirect_uri':uri,'code_verifier':v})
  fresh=self.oauth.begin(p,'127.0.0.5');redirect=self.oauth.authorize_post(fresh,self.personal);code=redirect.split('code=',1)[1]
  tok=self.oauth.token({'grant_type':'authorization_code','code':code,'client_id':p['client_id'],'redirect_uri':uri,'code_verifier':v});self.now+=901
  self.assertIsNone(self.oauth.authenticate(tok['access_token']))

 def test_postgres_adapter_uses_static_argv_variables_and_timeout(self):
  import hashlib
  from oauth_pg import PostgresOAuthStore
  seen=[]
  def fake(argv,variables,timeout):seen.append((argv,variables,timeout));return 'alice\n'
  store=PostgresOAuthStore('postgresql://unused.invalid/test',fake,timeout=3)
  self.assertEqual(store.operator('no-sql\'; DROP TABLE launch_control.mcp_operators;--'),'alice')
  argv,vars_,timeout=seen[0];self.assertEqual(argv[0],'/usr/bin/psql');self.assertEqual(timeout,3);self.assertEqual(vars_['h'],hashlib.sha256(b"no-sql'; DROP TABLE launch_control.mcp_operators;--").hexdigest())
  self.assertIn("token_hash=:'h'",argv[-1]);self.assertNotIn('DROP TABLE',argv[-1]);self.assertIn('--dbname',argv);self.assertNotIn('shell',argv)
