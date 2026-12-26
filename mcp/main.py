"""Environment-validated production entry point; no implicit development defaults."""
from __future__ import annotations
import os, json
from .server import MCPApplication, serve
from .store_pg import PostgresStore
from .ops import UnixBrokerClient

def main():
 listen=os.environ.get('LC_MCP_LISTEN','127.0.0.1:8765')
 if ':' not in listen: raise ValueError('LC_MCP_LISTEN debe ser host:puerto')
 host,port_text=listen.rsplit(':',1)
 try: port=int(port_text)
 except ValueError as exc: raise ValueError('puerto LC_MCP_LISTEN inválido') from exc
 if not host or not 1<=port<=65535: raise ValueError('LC_MCP_LISTEN inválido')
 for key in ('LC_MCP_PUBLIC_URL','STORE_URL','LC_MCP_STATE_KEY'):
  if not os.environ.get(key): raise RuntimeError(key+' requerido')
 socket_path=os.environ.get('LC_OPS_SOCKET','/run/lc-ops-broker.sock')
 try: policies=json.loads(os.environ.get('LC_MCP_APPROVAL_POLICY','{}'))
 except json.JSONDecodeError as exc: raise RuntimeError('LC_MCP_APPROVAL_POLICY debe ser JSON') from exc
 if not isinstance(policies,dict) or any(v not in ('none','peer','owner') for v in policies.values()): raise RuntimeError('política de aprobación inválida')
 if len(os.environ['LC_MCP_STATE_KEY'])<32: raise RuntimeError('LC_MCP_STATE_KEY debe tener al menos 32 caracteres')
 from .oauth_pg import PostgresOAuthStore
 from .oauth import OAuthServer
 store=PostgresStore(os.environ['STORE_URL'])
 oauth_store=PostgresOAuthStore(os.environ['STORE_URL'])
 app=MCPApplication(store,broker=UnixBrokerClient(socket_path),approval_policy=policies)
 redirects=tuple(x for x in os.environ.get('LC_MCP_OAUTH_REDIRECTS','').split(',') if x)
 serve(host,port,app,oauth=OAuthServer(oauth_store,os.environ['LC_MCP_PUBLIC_URL'],allowed_redirects=redirects or None,state_key=os.environ['LC_MCP_STATE_KEY']))
if __name__=='__main__': main()
