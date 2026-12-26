"""Small OAuth 2.1 authorization server for the Launch Control MCP endpoint."""
from __future__ import annotations

import hashlib
import hmac
import base64
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlparse


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass
class Client:
    redirect_uris: tuple[str, ...]


@dataclass
class Grant:
    client_id: str
    redirect_uri: str
    challenge: str
    operator: str
    expires: float


class MemoryOAuthStore:
    """Test store; durable deployments should inject PostgresOAuthStore."""
    def __init__(self):
        self.clients: dict[str, Client] = {}
        self.codes: dict[str, Grant] = {}
        self.access: dict[str, tuple[str, float]] = {}
        self.refresh: dict[str, tuple[str, str, float]] = {}
        self.attempts: dict[tuple[str, str], list[float]] = {}
        self.operator_check = lambda token: None

    def issue_client(self, redirects):
        cid = secrets.token_urlsafe(24)
        self.clients[cid] = Client(tuple(redirects))
        return cid

    def operator(self, token):
        return self.operator_check(token)


class OAuthServer:
    def __init__(self, store, public_url, allowed_domains=None, max_clients=500, clock=time.time):
        p = urlparse(public_url)
        if p.scheme != "https" or not p.netloc or p.query or p.fragment:
            raise ValueError("LC_MCP_PUBLIC_URL debe ser HTTPS")
        self.base = public_url.rstrip("/")
        self.origin = f"{p.scheme}://{p.netloc}"
        self.prefix = p.path.rstrip("/")
        self.store, self.max_clients, self.clock = store, max_clients, clock
        self.domains = set(allowed_domains or ("chatgpt.com", "claude.ai"))
        self.csrf: dict[str, tuple[str, dict, float]] = {}

    @property
    def resource_metadata(self):
        return {"resource": self.base + "/mcp", "authorization_servers": [self.base],
                "bearer_methods_supported": ["header"]}

    @property
    def server_metadata(self):
        return {"issuer": self.base, "authorization_endpoint": self.base + "/authorize",
                "token_endpoint": self.base + "/token", "registration_endpoint": self.base + "/register",
                "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
                "client_id_metadata_document_supported": False}

    def register(self, data):
        redirects = data.get("redirect_uris") if isinstance(data, dict) else None
        if not isinstance(redirects, list) or not redirects or len(redirects) > 10:
            raise ValueError("invalid_client_metadata")
        for uri in redirects:
            p = urlparse(uri) if isinstance(uri, str) else None
            if not p or p.scheme != "https" or not p.hostname or p.username or p.password or p.fragment or p.hostname not in self.domains:
                raise ValueError("invalid_redirect_uri")
        if len(self.store.clients) >= self.max_clients:
            raise ValueError("registration_limit")
        cid = self.store.issue_client(redirects)
        return {"client_id": cid, "client_id_issued_at": int(self.clock()), "redirect_uris": redirects,
                "token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]}

    def begin(self, params, ip):
        cid, uri = params.get("client_id"), params.get("redirect_uri")
        client = self.store.clients.get(cid)
        if not client or uri not in client.redirect_uris: raise ValueError("invalid_request")
        challenge = params.get("code_challenge", "")
        if params.get("code_challenge_method") != "S256" or len(challenge) != 43: raise ValueError("invalid_request")
        now = self.clock()
        for key in (("ip", ip), ("client", cid)):
            events = [t for t in self.store.attempts.get(key, []) if now-t < 300]
            if len(events) >= (10 if key[0] == "ip" else 20): raise ValueError("temporarily_unavailable")
            events.append(now); self.store.attempts[key] = events
        state = params.get("state", "")
        csrf = secrets.token_urlsafe(24)
        self.csrf[csrf] = (state, dict(params), now+600)
        return csrf

    def authorize_post(self, csrf, operator_token):
        row = self.csrf.pop(csrf, None)
        if not row or row[2] < self.clock(): raise ValueError("invalid_request")
        operator = self.store.operator(operator_token)
        if not operator: raise ValueError("access_denied")
        params = row[1]
        code = secrets.token_urlsafe(32)
        self.store.codes[sha256(code)] = Grant(params["client_id"], params["redirect_uri"], params["code_challenge"], operator, self.clock()+60)
        return params["redirect_uri"] + ("&" if "?" in params["redirect_uri"] else "?") + "code=" + code + ("&state=" + params["state"] if params.get("state") else "")

    def token(self, data):
        now = self.clock()
        if data.get("grant_type") == "authorization_code":
            raw = data.get("code", ""); grant = self.store.codes.pop(sha256(raw), None)
            if not grant or grant.expires < now or grant.client_id != data.get("client_id") or grant.redirect_uri != data.get("redirect_uri"):
                raise ValueError("invalid_grant")
            verifier = data.get("code_verifier", "")
            if not hmac.compare_digest(base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("="), grant.challenge):
                raise ValueError("invalid_grant")
            operator = grant.operator
        elif data.get("grant_type") == "refresh_token":
            raw = data.get("refresh_token", ""); saved = self.store.refresh.pop(sha256(raw), None)
            if not saved or saved[1] != data.get("client_id") or saved[2] < now or not self.store.operator_check_for_id(saved[0]):
                raise ValueError("invalid_grant")
            operator = saved[0]
        else: raise ValueError("unsupported_grant_type")
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(40)
        self.store.access[sha256(access)] = (operator, now+900)
        self.store.refresh[sha256(refresh)] = (operator, data["client_id"], now+30*86400)
        return {"token_type":"Bearer", "access_token":access, "expires_in":900, "refresh_token":refresh}

    def authenticate(self, token):
        saved = self.store.access.get(sha256(token))
        if not saved or saved[1] <= self.clock() or not self.store.operator_check_for_id(saved[0]): return None
        return saved[0]

    def revoke_operator(self, operator):
        self.store.access = {k:v for k,v in self.store.access.items() if v[0] != operator}
        self.store.refresh = {k:v for k,v in self.store.refresh.items() if v[0] != operator}
        self.store.codes = {k:v for k,v in self.store.codes.items() if v.operator != operator}
