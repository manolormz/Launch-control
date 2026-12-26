"""PostgreSQL OAuth store. All values use psql variables; SQL text is fixed."""
from __future__ import annotations
import json, os, subprocess, secrets, hashlib
try:
    from .oauth import Client, Grant
except ImportError:
    from oauth import Client, Grant
class PostgresOAuthStore:
    def __init__(self,store_url=None,executor=None,timeout=5,psql=None):
        self.store_url=store_url or os.environ.get('STORE_URL')
        if not self.store_url:raise ValueError('STORE_URL requerido')
        self.psql=psql or os.environ.get('LC_MCP_PSQL_BIN','/usr/bin/psql')
        self.executor=executor or self._execute;self.timeout=timeout
    def _execute(self,argv,variables,timeout):
        sql=argv[-1];psql_argv=[self.psql]+argv[1:-2]+['--file','-']
        return subprocess.run(psql_argv,env={**os.environ,'PGOPTIONS':'-c statement_timeout=4000'},input=sql,text=True,capture_output=True,timeout=timeout,check=True,shell=False).stdout
    def _q(self,sql,**v):
        argv=[self.psql,'--no-psqlrc','--quiet','--tuples-only','--no-align']+sum((['--set',f'{k}={x}'] for k,x in v.items()),[])+['--dbname',self.store_url,'--command',sql]
        try:return self.executor(argv,v,self.timeout).strip()
        except Exception:raise RuntimeError('oauth_store_error') from None
    @property
    def clients(self):
        raw=self._q("SELECT coalesce(json_agg(json_build_object('id',client_id,'uris',redirect_uris)),'[]'::json)::text FROM launch_control.mcp_oauth_clients")
        return {r['id']:Client(tuple(r['uris'])) for r in json.loads(raw or '[]')}
    def issue_client(self,redirects,max_clients=500):return self._q("SELECT launch_control.mcp_oauth_register(:'cid',:'uris'::jsonb,:'max'::integer)",cid=secrets.token_urlsafe(24),uris=json.dumps(redirects),max=max_clients) or None
    def operator(self,token):return self._q("SELECT operator_id FROM launch_control.mcp_operators WHERE token_hash=:'h' AND active",h=hashlib.sha256(token.encode()).hexdigest()) or None
    def operator_check_for_id(self,op):return self._q("SELECT 1 FROM launch_control.mcp_operators WHERE operator_id=:'op' AND active",op=op)=='1'
    def create_code(self,h,g):self._q("INSERT INTO launch_control.mcp_oauth_codes(code_hash,client_id,redirect_uri,code_challenge,operator_id,expires_at) VALUES (:'h',:'cid',:'uri',:'challenge',:'op',to_timestamp(:'exp'::double precision))",h=h,cid=g.client_id,uri=g.redirect_uri,challenge=g.challenge,op=g.operator,exp=g.expires)
    def consume_code(self,h,now):
        raw=self._q("WITH c AS (UPDATE launch_control.mcp_oauth_codes SET consumed_at=now() WHERE code_hash=:'h' AND consumed_at IS NULL AND expires_at>to_timestamp(:'now'::double precision) RETURNING client_id,redirect_uri,code_challenge,operator_id,extract(epoch from expires_at) AS exp) SELECT row_to_json(c)::text FROM c",h=h,now=now)
        if not raw:return None
        r=json.loads(raw);return Grant(r['client_id'],r['redirect_uri'],r['code_challenge'],r['operator_id'],r['exp'])
    def issue_tokens(self,ah,rh,op,cid,ae,re):
        family=secrets.token_urlsafe(24);self._q("INSERT INTO launch_control.mcp_oauth_tokens(token_hash,operator_id,client_id,kind,family_id,expires_at) VALUES (:'ah',:'op',:'cid','access',:'family',to_timestamp(:'ae'::double precision)),(:'rh',:'op',:'cid','refresh',:'family',to_timestamp(:'re'::double precision))",ah=ah,rh=rh,op=op,cid=cid,family=family,ae=ae,re=re)
    def rotate_refresh(self,old,ah,rh,cid,now,ae,re):
        return self._q("SELECT launch_control.mcp_oauth_rotate(:'old',:'ah',:'rh',:'cid',to_timestamp(:'now'::double precision),to_timestamp(:'ae'::double precision),to_timestamp(:'re'::double precision))",old=old,ah=ah,rh=rh,cid=cid,now=now,ae=ae,re=re) or None
    def authenticate_hash(self,h,now):return self._q("SELECT t.operator_id FROM launch_control.mcp_oauth_tokens t JOIN launch_control.mcp_operators o USING(operator_id) WHERE t.token_hash=:'h' AND t.kind='access' AND t.revoked_at IS NULL AND t.expires_at>to_timestamp(:'now'::double precision) AND o.active",h=h,now=now) or None
    def revoke_operator(self,op):self._q("WITH revoked AS (UPDATE launch_control.mcp_oauth_tokens SET revoked_at=coalesce(revoked_at,now()) WHERE operator_id=:'op' RETURNING 1), codes AS (DELETE FROM launch_control.mcp_oauth_codes WHERE operator_id=:'op' RETURNING 1) SELECT 1",op=op)
    def consume_csrf(self,n,e,now):return self._q("INSERT INTO launch_control.mcp_oauth_csrf(nonce,expires_at) SELECT :'n',to_timestamp(:'e'::double precision) WHERE to_timestamp(:'e'::double precision)>to_timestamp(:'now'::double precision) ON CONFLICT DO NOTHING RETURNING 1",n=n,e=e,now=now)=='1'
    def check_attempt(self,ip,cid,now):return self._q("SELECT launch_control.mcp_oauth_attempt_allowed(:'ip',:'cid',to_timestamp(:'now'::double precision))",ip=ip,cid=cid,now=now)=='t'
    def clean_expired(self,now):self._q("DELETE FROM launch_control.mcp_oauth_csrf WHERE expires_at<=to_timestamp(:'now'::double precision); DELETE FROM launch_control.mcp_oauth_codes WHERE expires_at<=to_timestamp(:'now'::double precision); DELETE FROM launch_control.mcp_oauth_tokens WHERE expires_at<=to_timestamp(:'now'::double precision)",now=now)
