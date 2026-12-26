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
