"""OAuth server with durable-store interface and process-independent signed CSRF state."""
from __future__ import annotations
from urllib.parse import quote
import base64, hashlib, hmac, json, os, secrets, time
from dataclasses import dataclass
from urllib.parse import urlparse

def sha256(value: str) -> str: return hashlib.sha256(value.encode()).hexdigest()
@dataclass
class Client: redirect_uris: tuple[str, ...]
@dataclass
class Grant: client_id: str; redirect_uri: str; challenge: str; operator: str; expires: float
class MemoryOAuthStore:
    """Equivalent in-memory implementation for tests."""
    def __init__(self):
        self.clients={}; self.codes={}; self.access={}; self.refresh={}; self.attempts={}; self.csrf_nonces=set(); self.operator_check=lambda token:None; self.operator_check_for_id=lambda op:True
    def issue_client(self, redirects, max_clients=500):
        if len(self.clients)>=max_clients: return None
        cid=secrets.token_urlsafe(24); self.clients[cid]=Client(tuple(redirects)); return cid
    def operator(self, token): return self.operator_check(token)
    def create_code(self, code_hash, grant): self.codes[code_hash]=grant
    def consume_code(self, code_hash, now):
        g=self.codes.pop(code_hash,None); return g if g and g.expires>now else None
    def issue_tokens(self, ah, rh, op, cid, ae, re):
        fam=secrets.token_urlsafe(24); self.access[ah]=(op,ae,fam); self.refresh[rh]=(op,cid,re,fam,True)
    def rotate_refresh(self, old, ah, rh, cid, now, ae, re):
        v=self.refresh.get(old)
        if not v or v[1]!=cid or v[2]<=now or not v[4]:
            if v:
                fam=v[3]
                for k,x in list(self.refresh.items()):
                    if x[3]==fam:self.refresh[k]=(x[0],x[1],x[2],x[3],False)
                for k,x in list(self.access.items()):
                    if x[2]==fam:self.access.pop(k,None)
            return None
        self.refresh[old]=(v[0],v[1],v[2],v[3],False); self.access[ah]=(v[0],ae,v[3]); self.refresh[rh]=(v[0],cid,re,v[3],True); return v[0]
    def authenticate_hash(self,h,now):
        v=self.access.get(h); return v[0] if v and v[1]>now and self.operator_check_for_id(v[0]) else None
    def revoke_operator(self,op):
        self.access={k:v for k,v in self.access.items() if v[0]!=op}; self.refresh={k:v for k,v in self.refresh.items() if v[0]!=op}; self.codes={k:v for k,v in self.codes.items() if v.operator!=op}
    def consume_csrf(self,n,e,now):
        if n in self.csrf_nonces:return False
        self.csrf_nonces.add(n); return e>now
    def check_attempt(self,ip,cid,now):
        for k,lim in ((('ip',ip),10),(('client',cid),20)):
            vals=[x for x in self.attempts.get(k,[]) if now-x<300]
            if len(vals)>=lim:return False
            vals.append(now);self.attempts[k]=vals
        return True
    def clean_expired(self,now):
        self.codes={k:v for k,v in self.codes.items() if v.expires>now};self.access={k:v for k,v in self.access.items() if v[1]>now};self.refresh={k:v for k,v in self.refresh.items() if v[2]>now}
class OAuthServer:
    DEFAULT_REDIRECTS=("https://chatgpt.com/connector_platform_oauth_redirect",)
    def __init__(self,store,public_url,allowed_redirects=None,max_clients=500,clock=time.time,state_key=None):
        p=urlparse(public_url)
        if p.scheme!="https" or not p.netloc or p.query or p.fragment:raise ValueError("LC_MCP_PUBLIC_URL debe ser HTTPS")
        self.base=public_url.rstrip('/');self.origin=f'{p.scheme}://{p.netloc}';self.prefix=p.path.rstrip('/');self.store=store;self.max_clients=max_clients;self.clock=clock
        extras=allowed_redirects if allowed_redirects is not None else [x for x in os.environ.get('LC_MCP_OAUTH_REDIRECTS','').split(',') if x]
        self.allowed_redirects=set(self.DEFAULT_REDIRECTS)|set(extras);self.state_key=state_key if state_key is not None else os.environ.get('LC_MCP_STATE_KEY','')
        if not self.state_key:self.state_key=secrets.token_bytes(32)
        if len(self._key())<32:raise ValueError('LC_MCP_STATE_KEY debe tener al menos 32 bytes')
    @property
    def clients(self):return self.store.clients
    @property
    def resource_metadata(self):return {'resource':self.base+'/mcp','authorization_servers':[self.base],'bearer_methods_supported':['header']}
    @property
    def server_metadata(self):return {'issuer':self.base,'authorization_endpoint':self.base+'/authorize','token_endpoint':self.base+'/token','registration_endpoint':self.base+'/register','response_types_supported':['code'],'grant_types_supported':['authorization_code','refresh_token'],'code_challenge_methods_supported':['S256'],'authorization_response_iss_parameter_supported':True,'token_endpoint_auth_methods_supported':['none'],'client_id_metadata_document_supported':False}
    def _key(self):return self.state_key.encode() if isinstance(self.state_key,str) else self.state_key
    def register(self,data):
        redirects=data.get('redirect_uris') if isinstance(data,dict) else None
        if not isinstance(redirects,list) or not redirects or len(redirects)>10 or any(type(u)is not str or u not in self.allowed_redirects for u in redirects):raise ValueError('invalid_redirect_uri')
        if len(self.store.clients)>=self.max_clients:raise ValueError('registration_limit')
        cid=self.store.issue_client(redirects,self.max_clients)
        if not cid:raise ValueError('registration_limit')
        return {'client_id':cid,'client_id_issued_at':int(self.clock()),'redirect_uris':redirects,'token_endpoint_auth_method':'none','grant_types':['authorization_code','refresh_token'],'response_types':['code']}
    def begin(self,params,ip):
        cid,uri=params.get('client_id'),params.get('redirect_uri');client=self.store.clients.get(cid);challenge=params.get('code_challenge','')
        if not client or uri not in client.redirect_uris or params.get('code_challenge_method')!='S256' or len(challenge)!=43:raise ValueError('invalid_request')
        now=self.clock()
        if not self.store.check_attempt(ip,cid,now):raise ValueError('temporarily_unavailable')
        payload={'n':secrets.token_urlsafe(24),'e':int(now+600),'p':dict(params)};raw=base64.urlsafe_b64encode(json.dumps(payload,separators=(',',':'),sort_keys=True).encode()).decode().rstrip('=');sig=base64.urlsafe_b64encode(hmac.new(self._key(),raw.encode(),hashlib.sha256).digest()).decode().rstrip('=');return raw+'.'+sig
    def csrf_cookie_header(self,csrf):
        return 'lc_mcp_csrf='+csrf+'; Path='+((self.prefix or '')+'/authorize')+'; Max-Age=600; Secure; HttpOnly; SameSite=Strict'
    def verify_csrf_cookie(self,cookie_header,submitted):
        values={}
        for part in (cookie_header or '').split(';'):
            if '=' in part:
                k,v=part.strip().split('=',1);values[k]=v
        return hmac.compare_digest(values.get('lc_mcp_csrf',''),submitted or '')
    def authorize_post(self,csrf,operator_token):
        try:
            raw,sig=csrf.split('.',1);expected=hmac.new(self._key(),raw.encode(),hashlib.sha256).digest();got=base64.urlsafe_b64decode(sig+'='*((4-len(sig)%4)%4))
            if not hmac.compare_digest(expected,got):raise ValueError
            p=json.loads(base64.urlsafe_b64decode(raw+'='*((4-len(raw)%4)%4)));now=self.clock()
            if not self.store.consume_csrf(p['n'],p['e'],now):raise ValueError
        except Exception:raise ValueError('invalid_request') from None
        op=self.store.operator(operator_token)
        if not op:raise ValueError('access_denied')
        q=p['p'];code=secrets.token_urlsafe(32);self.store.create_code(sha256(code),Grant(q['client_id'],q['redirect_uri'],q['code_challenge'],op,now+60))
        return q['redirect_uri']+('&' if '?' in q['redirect_uri'] else '?')+'iss='+quote(self.base,safe='')+'&code='+code+('&state='+quote(q['state'],safe='') if q.get('state') else '')
    def token(self,data):
        now=self.clock();access,refresh=secrets.token_urlsafe(32),secrets.token_urlsafe(40);ah,rh=sha256(access),sha256(refresh)
        if data.get('grant_type')=='authorization_code':
            g=self.store.consume_code(sha256(data.get('code','')),now)
            if not g or g.client_id!=data.get('client_id') or g.redirect_uri!=data.get('redirect_uri'):raise ValueError('invalid_grant')
            actual=base64.urlsafe_b64encode(hashlib.sha256(data.get('code_verifier','').encode()).digest()).decode().rstrip('=')
            if not hmac.compare_digest(actual,g.challenge) or not self.store.operator_check_for_id(g.operator):raise ValueError('invalid_grant')
            self.store.issue_tokens(ah,rh,g.operator,data['client_id'],now+900,now+30*86400)
        elif data.get('grant_type')=='refresh_token':
            op=self.store.rotate_refresh(sha256(data.get('refresh_token','')),ah,rh,data.get('client_id'),now,now+900,now+30*86400)
            if not op or not self.store.operator_check_for_id(op):raise ValueError('invalid_grant')
        else:raise ValueError('unsupported_grant_type')
        return {'token_type':'Bearer','access_token':access,'expires_in':900,'refresh_token':refresh}
    def authenticate(self,token):return self.store.authenticate_hash(sha256(token),self.clock())
    def revoke_operator(self,op):self.store.revoke_operator(op)
