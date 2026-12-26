"""Launch Control MCP HTTP transport and typed tool dispatch (stdlib only)."""
from __future__ import annotations
import sys
import hashlib,hmac,json,time,re
from collections import defaultdict,deque
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse,parse_qs
from html import escape
try:
 from .ops import register_tools
 from .store_pg import PostgresStore
except ImportError:
 from ops import register_tools
 from store_pg import PostgresStore

PsqlStore = PostgresStore
class FixedExecutor:
 def postulador_status(self): raise NotImplementedError

def token_digest(token): return hashlib.sha256(token.encode()).hexdigest()
class MemoryStore:
 def __init__(self, token_hashes=None, grants=None, data=None):
  self.token_hashes=token_hashes or {}; self.grants=grants or {}; self.data=data or {}; self.audit_rows=[]; self.alert_rows=[]; self.requests={}; self.approvals={}
 def authenticate(self,t):
  d=token_digest(t); return next((o for o,h in self.token_hashes.items() if hmac.compare_digest(d,h)),None)
 def allowed(self,o,p,op): return (p,op) in self.grants.get(o,set()) or ('*',op) in self.grants.get(o,set())
 def audit(self,a,action,scope,detail): self.audit_rows.append(dict(actor=a,action=action,scope=scope,detail=detail))
 def alert(self,a,op,p,outcome,args=None): self.alert_rows.append(dict(operator=a,operation=op,project=p,outcome=outcome))
 def read(self,name,args): return self.data.get(name,[])
 def write(self,name,actor,args): return {"ok":True,"operation":name,"actor":actor}

# Args are exact-key schemas; project/operation authorization is independent.
P={"type":"string","minLength":1,"maxLength":64,"pattern":r"^[a-z][a-z0-9_-]{0,63}$"}
I={"type":"integer","minimum":1,"maximum":200}
def tool(name, fields, perm, ro=False, required=None):
 return {"name":name,"description":name.replace('_',' '),"inputSchema":{"type":"object","properties":fields,"required":list(fields) if required is None else required,"additionalProperties":False},"annotations":{"readOnlyHint":ro},"_permission":perm}
TOOLS=[
 tool("fleet_status",{"project":P},"fleet.read",True), tool("fleet_set",{"project":P,"fleet_id":P,"enabled":{"type":"boolean"},"desired_n":{"type":"integer","minimum":0,"maximum":100}},"fleet.set"),
 tool("budget_status",{"project":P},"budget.read",True),tool("budget_set",{"project":P,"token_cap":{"type":"integer","minimum":0,"maximum":1000000000}},"budget.set"),
 tool("flags",{"scope":{"type":"string","minLength":1,"maxLength":72,"pattern":r"^(global|project:[a-z][a-z0-9_-]{0,63})$"},"kill":{"type":"boolean"},"pause":{"type":"boolean"},"reason":{"type":"string","maxLength":300}},"flags.set",required=["scope","kill","pause"]),
 tool("missions_list",{"project":P,"status":{"type":"string","maxLength":20},"limit":I},"mission.read",True,["project"]), tool("mission_status",{"project":P,"mission_id":{"type":"integer","minimum":1}},"mission.read",True),
 tool("mission_create",{"project":P,"title":{"type":"string","minLength":1,"maxLength":200},"prompt":{"type":"string","minLength":1,"maxLength":20000},"acceptance":{"type":"string","maxLength":4000},"priority":{"type":"integer","minimum":1,"maximum":9},"max_minutes":{"type":"integer","minimum":5,"maximum":180},"max_attempts":{"type":"integer","minimum":1,"maximum":4},"sandbox":{"type":"string","enum":["read-only","workspace-write"]},"idempotency_key":{"type":"string","minLength":1,"maxLength":120}},"mission.create",required=["project","title","prompt"]),
 tool("mission_cancel",{"project":P,"mission_id":{"type":"integer","minimum":1}},"mission.cancel"),tool("mission_approve",{"project":P,"mission_id":{"type":"integer","minimum":1}},"mission.review"),tool("mission_reject",{"project":P,"mission_id":{"type":"integer","minimum":1},"reason":{"type":"string","minLength":1,"maxLength":1000}},"mission.review"),tool("mission_retry",{"project":P,"mission_id":{"type":"integer","minimum":1},"note":{"type":"string","maxLength":1000}},"mission.retry",required=["project","mission_id"]),
 tool("applications_recent",{"limit":{"type":"integer","minimum":1,"maximum":100}},"applications.read",True),tool("applications_stats",{},"applications.read",True),
 tool("request_confirm",{"project":P,"request_id":{"type":"integer","minimum":1}},"request.confirm"),tool("request_execute",{"project":P,"approval_id":{"type":"integer","minimum":1}},"approval.execute",required=["project","approval_id"]),
]
for _n in ("mission_create","mission_cancel","mission_approve","mission_reject","mission_retry","fleet_set","budget_set","flags"):
 _t=next(t for t in TOOLS if t["name"]==_n); _copy=dict(_t); _copy["name"]=_n+"_request"; _copy["_permission"]=_t["_permission"]; TOOLS.append(_copy)
CORE={t['name']:t['_permission'] for t in TOOLS}; PUBLIC=[{k:v for k,v in t.items() if not k.startswith('_')} for t in TOOLS]

class MCPApplication:
 def __init__(self,store,executor=None,broker=None,approval_policy=None,clock=time.monotonic):
  self.store=store; self.executor=executor; self.broker=broker; self.approval_policy=approval_policy or {}; self.clock=clock
 def dispatch(self,operator,method,params):
  if method=='initialize': return {"protocolVersion":"2025-03-26","capabilities":{"tools":{}},"serverInfo":{"name":"launch-control","version":"1.0"}}
  if method in ('notifications/initialized',): return {}
  if method=='ping': return {}
  if method=='tools/list': return {"tools":PUBLIC}
  if method!='tools/call': raise LookupError('método MCP desconocido')
  if not isinstance(params,dict): self._audit(operator,'unknown','unknown','invalid'); raise ValueError('params inválidos')
  name=params.get('name'); args=params.get('arguments',{})
  spec=next((x for x in TOOLS if x['name']==name),None)
  if spec is None:
   self._audit(operator,name,'unknown','not_found'); raise LookupError('herramienta inexistente')
  project=args.get('project',args.get('fleet_id','postulador-mx')) if isinstance(args,dict) else 'unknown'
  if isinstance(args,dict) and 'scope' in args:
   scope=args['scope']; project=scope[8:] if scope.startswith('project:') else scope
  try: self._validate(spec,args)
  except ValueError:
   self._audit(operator,name,project,'invalid'); raise
  perm=spec['_permission']
  try:
   if not self.store.allowed(operator,project,perm): raise PermissionError('operador sin permiso')
   policy=self.approval_policy.get(name.removesuffix('_request'),'none')
   if policy=='peer' and name in CORE and not name.endswith('_request'):
    raise PermissionError('esta operación requiere su herramienta _request')
   if name.endswith('_request') and policy=='peer':
    result=self.store.request_create(name[:-8],project,args,operator); self._audit(operator,name,project,'pending'); return self._result(result)
   if policy=='owner' and name not in ('request_execute',):
    result=self.store.owner_request(name,project,args,operator); self._audit(operator,name,project,'pending'); return self._result(result)
   if name=='request_confirm':
    result=self.store.request_consume(args['request_id'],operator,project)
    if not result: raise PermissionError('solicitud vencida, usada o no autorizada')
    op=result.pop('_operation'); data=result.pop('_payload'); project=result.pop('_project',project)
    if not self.store.allowed(operator,project,CORE.get(op,'')): raise PermissionError('sin permiso para ejecutar la operación solicitada')
    result=self._execute_approved(op,operator,data,project)
   elif name=='request_execute':
    result=self.store.owner_execute(args['approval_id'],operator,project)
    if not result: raise PermissionError('aprobación vencida, alterada o no aprobada')
    op=result.pop('_operation'); data=result.pop('_payload'); project=result.pop('_project',project)
    if not self.store.allowed(operator,project,CORE.get(op,'')): raise PermissionError('sin permiso para ejecutar la operación aprobada')
    result=self._execute_approved(op,operator,data,project)
   elif name in CORE and (name.endswith('_request') or policy=='none'): result=self._execute(name.removesuffix('_request'),operator,args)
   else: result=self._execute(name,operator,args)
   outcome='ok'; self._audit(operator,name,project,outcome)
   if not name.startswith('request_') and not spec['annotations']['readOnlyHint'] and policy=='none': self.store.alert(operator,name.removesuffix('_request'),project,'completado',args)
   return self._result(result)
  except PermissionError:
   self._audit(operator,name,project,'denied'); raise
  except Exception as e:
   self._audit(operator,name,project,'error',type(e).__name__); raise
 def _validate(self,spec,args):
  required=set(spec['inputSchema'].get('required',[])); props=spec['inputSchema']['properties']
  if not isinstance(args,dict) or not required<=set(args) or not set(args)<=set(props): raise ValueError('argumentos inválidos')
  for k,v in args.items():
   r=props[k]; typ=r['type']
   if typ=='string': ok=isinstance(v,str) and r.get('minLength',0)<=len(v)<=r.get('maxLength',999999)
   elif typ=='integer': ok=isinstance(v,int) and not isinstance(v,bool) and r.get('minimum',-10**20)<=v<=r.get('maximum',10**20)
   else: ok=typ=='boolean' and isinstance(v,bool)
   if not ok or ('enum' in r and v not in r['enum']) or (typ=='string' and 'pattern' in r and not re.fullmatch(r['pattern'],v)): raise ValueError('argumentos inválidos')
 def _execute(self,name,actor,args):
  if name in ('fleet_status','budget_status','missions_list','mission_status'): return self.store.read(name,args)
  if name=='applications_stats': return self.broker.call('applications_stats',{})
  if name=='applications_recent':
   rows=self.broker.call('applications_tail',{'limit':args['limit']})
   allowed={'at','portal','title','company','status','detail'}
   def scrub(value,key):
    if not isinstance(value,str): return value
    value=re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}","[redacted]",value)
    value=re.sub(r"(?<!\w)\+?\d[\d ().-]{7,}\d(?!\w)","[redacted]",value)
    return value[:500] if key=='detail' else value[:300]
   return [{k:scrub(v,k) for k,v in row.items() if k in allowed} for row in rows if isinstance(row,dict)]
  if name.startswith('mission_') or name in ('fleet_set','budget_set','flags'): return self.store.write(name,actor,args)
  raise LookupError('herramienta inexistente')
 def _execute_approved(self,name,actor,args,project):
  spec=next((x for x in TOOLS if x['name']==name),None)
  if spec is None or name.endswith('_request'): raise PermissionError('operación aprobada inválida')
  self._validate(spec,args)
  payload_project=args.get('project',args.get('scope',project))
  if payload_project!=project: raise PermissionError('el proyecto del payload no coincide')
  return self._execute(name,actor,args)
 def _audit(self,a,n,p,outcome,error=None):
  safe_project=p if isinstance(p,str) and re.fullmatch(r"(?:project:)?[a-z][a-z0-9_-]{0,63}|global|unknown",p) else 'unknown'
  safe_name=n if isinstance(n,str) and n in CORE else 'unknown'
  d={'tool':safe_name,'outcome':outcome}
  if error:d['error']=error
  self.store.audit(a,'mcp.'+safe_name,'project:'+safe_project,d)
 @staticmethod
 def _result(value): return {'content':[{'type':'text','text':json.dumps(value,ensure_ascii=False,default=str)}],'structuredContent':value}

def make_handler(app,oauth=None,allow_static=False,clock=None,body_limit=65536):
 clock=clock or time.monotonic; by_operator=defaultdict(deque); by_ip=defaultdict(deque)
 class Handler(BaseHTTPRequestHandler):
  server_version='lc-mcp/1.0'
  def _local(self):
   path=urlparse(self.path).path
   return path[len(oauth.prefix):] if oauth and oauth.prefix and path.startswith(oauth.prefix+'/') else path
  def do_POST(self):
   self.connection.settimeout(12)
   path=self._local()
   if oauth and path in ('/register','/token','/authorize'):
    try:
     body=self._body(form=path=='/authorize' or 'application/x-www-form-urlencoded' in self.headers.get('Content-Type','').lower())
     if path=='/register': self._json(201,oauth.register(body))
     elif path=='/token': self._json(200,oauth.token(body))
     else:
      if not oauth.verify_csrf_cookie(self.headers.get('Cookie',''),body.get('csrf','')): raise ValueError('invalid_request')
      dest=oauth.authorize_post(body.get('csrf',''),body.get('operator_token','')); self.send_response(303); self.send_header('Location',dest); self.end_headers()
    except ValueError as exc: self._json(400,{'error':str(exc) if str(exc) in ('invalid_grant','invalid_client_metadata','invalid_redirect_uri','registration_limit','temporarily_unavailable','unsupported_grant_type','invalid_request','access_denied') else 'invalid_request'})
    return
   if path!='/mcp': self.send_error(404); return
   auth=self.headers.get('Authorization',''); bearer=auth[7:] if auth.startswith('Bearer ') else ''
   operator=oauth.authenticate(bearer) if oauth and bearer else (app.store.authenticate(bearer) if bearer else None)
   if operator is None: self.send_response(401); self.send_header('WWW-Authenticate',('Bearer resource_metadata="'+oauth.origin+'/.well-known/oauth-protected-resource'+oauth.prefix+'"') if oauth else 'Bearer'); self.end_headers(); return
   try:
    n=int(self.headers.get('Content-Length','0'))
    if n<1 or n>body_limit: raise ValueError('tamaño JSON inválido')
    req=json.loads(self.rfile.read(n));
    if not isinstance(req,dict) or req.get('jsonrpc')!='2.0' or not isinstance(req.get('method'),str): raise ValueError('JSON-RPC inválido')
   except Exception:
    app.store.audit(operator,'mcp.request','route:/mcp',{'outcome':'invalid'}); self._rpc(400,None,error=(-32600,'solicitud inválida')); return
   method=req['method']; rid=req.get('id'); write=method=='tools/call' and isinstance(req.get('params'),dict) and req['params'].get('name') in CORE and not next((t['annotations']['readOnlyHint'] for t in TOOLS if t['name']==req['params'].get('name')),True)
   category='deploy' if method=='tools/call' and isinstance(req.get('params'),dict) and str(req['params'].get('name','')).startswith(('deploy','service_restart')) else ('write' if write else 'read')
   cap={'read':60,'write':10,'deploy':6}[category]
   now=clock(); retry=0
   for table,key in ((by_operator,(operator,category)),(by_ip,(self.client_address[0],category))):
    q=table[key]
    while q and now-q[0]>=60:q.popleft()
    if len(q)>=cap: retry=max(retry,int(60-(now-q[0])))
   if retry:
    app.store.audit(operator,'mcp.rate_limit','route:/mcp',{'outcome':'denied'}); self.send_response(429); self.send_header('Retry-After',str(max(1,retry))); self.end_headers(); return
   by_operator[(operator,category)].append(now); by_ip[(self.client_address[0],category)].append(now)
   try:
    result=app.dispatch(operator,method,req.get('params',{}))
    if rid is None: self.send_response(202); self.end_headers(); return
    self._rpc(200,rid,result=result)
   except PermissionError as e:self._rpc(403,rid,error=(-32003,str(e)))
   except LookupError as e:self._rpc(200,rid,error=(-32601,str(e)))
   except (ValueError,TypeError,KeyError) as e:self._rpc(400,rid,error=(-32602,str(e)))
   except Exception:self._rpc(500,rid,error=(-32603,'error interno'))
  def _rpc(self,status,rid,result=None,error=None): self._json(status,{'jsonrpc':'2.0','id':rid,**({'error':{'code':error[0],'message':error[1]}} if error else {'result':result})})
  def _json(self,status,obj):
   b=json.dumps(obj,ensure_ascii=False).encode(); self.send_response(status); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
  def _body(self,form=False):
   n=int(self.headers.get('Content-Length','0'))
   if n>16384: raise ValueError('invalid_request')
   raw=self.rfile.read(n).decode()
   if form:return {k:v[0] for k,v in parse_qs(raw).items()}
   value=json.loads(raw)
   if not isinstance(value,dict):raise ValueError('invalid_request')
   return value
  def _security(self):
   self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"); self.send_header('X-Frame-Options','DENY'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Referrer-Policy','no-referrer'); self.send_header('Cache-Control','no-store')
  def do_GET(self):
   path=self._local()
   if path=='/healthz':self._json(200,{'ok':True});return
   if oauth and (path=='/.well-known/oauth-protected-resource' or path.startswith('/.well-known/oauth-protected-resource/') or path=='/mcp/.well-known/oauth-protected-resource'):self._json(200,oauth.resource_metadata);return
   if oauth and (path in ('/.well-known/oauth-authorization-server','/.well-known/openid-configuration') or path.startswith(('/.well-known/oauth-authorization-server/','/.well-known/openid-configuration/'))):self._json(200,oauth.server_metadata);return
   if oauth and path=='/authorize':
    try:
     params={k:v[0] for k,v in parse_qs(urlparse(self.path).query).items()}; csrf=oauth.begin(params,self.client_address[0])
     body=('<!doctype html><meta charset=utf-8><title>Launch Control MCP</title><h1>Autorizar Launch Control MCP</h1><p>Servidor MCP remoto de Launch Control.</p><form method="post" action="'+oauth.prefix+'/authorize"><input type="hidden" name="csrf" value="'+escape(csrf,quote=True)+'"><label>Token personal <input type="password" name="operator_token" required autocomplete="off"></label><button>Autorizar</button></form>').encode()
     self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(body)));self.send_header('Set-Cookie',oauth.csrf_cookie_header(csrf));self._security();self.end_headers();self.wfile.write(body)
    except ValueError:self.send_response(400);self.end_headers()
    return
   if path=='/mcp':self.send_response(405);self.send_header('Allow','POST');self.end_headers();return
   self.send_error(404)
  def log_message(self,fmt,*a):
   # Solo método, ruta sin query y estado; nunca cabeceras ni cuerpos.
   try: sys.stderr.write('acceso %s %s %s\n'%(self.command,urlparse(self.path).path[:120],a[1] if len(a)>1 else '-')); sys.stderr.flush()
   except Exception: pass
 return Handler

def serve(host,port,app,oauth=None): ThreadingHTTPServer((host,port),make_handler(app,oauth)).serve_forever()

register_tools(MCPApplication,TOOLS)
