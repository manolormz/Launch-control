"""PostgreSQL store. SQL text is constant; user values only use psql :'name' variables."""
from __future__ import annotations
import hashlib, json, os, subprocess
from typing import Any, Callable

class PostgresStore:
    def __init__(self, store_url: str | None = None, run: Callable[..., Any] = subprocess.run, psql: str | None = None):
        self.store_url = store_url or os.environ.get("STORE_URL", "")
        if not self.store_url: raise ValueError("STORE_URL requerido")
        if not self.store_url.startswith(("postgres://", "postgresql://")): raise ValueError("STORE_URL debe ser una URL PostgreSQL")
        self.run, self.psql = run, psql or os.environ.get("LC_MCP_PSQL_BIN", "/usr/bin/psql")
    def query(self, sql: str, **vars: str) -> str:
        if not sql.startswith(("SELECT ", "INSERT ", "UPDATE ", "WITH ")): raise ValueError("SQL no permitido")
        argv=[self.psql,self.store_url,"-X","-qAt","-v","ON_ERROR_STOP=1"]
        for k,v in vars.items():
            if not k.isidentifier(): raise ValueError("variable SQL inválida")
            argv += ["-v", k+"="+str(v)]
        argv += ["--file","-"]  # psql no interpola variables con -c
        return self.run(argv,input=sql,check=True,capture_output=True,text=True,timeout=8,shell=False).stdout.strip()
    def _json(self, sql: str, **v: str):
        raw=self.query(sql,**v); return json.loads(raw or "null")
    def authenticate(self, token: str): return self.query("SELECT operator_id FROM launch_control.mcp_operators WHERE active AND token_hash=:'digest' LIMIT 1",digest=hashlib.sha256(token.encode()).hexdigest()) or None
    def allowed(self, actor, project, operation): return self.query("SELECT EXISTS(SELECT 1 FROM launch_control.mcp_grants WHERE operator_id=:'actor' AND active AND operation=:'operation' AND (project=:'project' OR project='*'))",actor=actor,project=project,operation=operation)=="t"
    def audit(self, actor, action, scope, detail): self.query("INSERT INTO launch_control.audit(actor,action,scope,detail) VALUES (:'actor',:'action',:'scope',:'detail'::jsonb)",actor=actor,action=action,scope=scope,detail=json.dumps(detail,separators=(",",":")))
    def alert(self, actor, operation, project, outcome, args=None):
        args=args or {}; fleet=args.get('fleet_id',project)
        message=f"Operador {actor}: {operation} en proyecto {project}; resultado {outcome}. Revertir restaurando el valor anterior con la herramienta Launch Control correspondiente."
        self.query("INSERT INTO launch_control.alerts(severity,fleet_id,kind,message,delivered,acked) VALUES ('info',:'fleet_id','mcp_operation',:'message',false,false)",fleet_id=fleet,message=message)
    def read(self, name, args):
        if name == "fleet_status":
            sql="SELECT coalesce(jsonb_agg(to_jsonb(f) ORDER BY fleet_id),'[]'::jsonb) FROM launch_control.fleets f WHERE project=:'project'"
            v={"project":args["project"]}
        elif name == "budget_status":
            sql="SELECT coalesce((SELECT to_jsonb(b) FROM launch_control.budgets b WHERE project=:'project'),'{}'::jsonb)"
            v={"project":args["project"]}
        elif name == "missions_list":
            sql="SELECT launch_control.misiones_listar(NULLIF(:'project',''),NULLIF(:'status',''),:'limit'::int)"
            v={"project":args.get("project", ""),"status":args.get("status") or "", "limit":str(args.get("limit",50))}
        elif name == "mission_status":
            sql="SELECT CASE WHEN EXISTS(SELECT 1 FROM launch_control.missions WHERE mission_id=:'id'::bigint AND project=:'project') THEN launch_control.mision_estado(:'id'::bigint,false) ELSE 'null'::jsonb END"
            v={"id":str(args["mission_id"]),"project":args["project"]}
        else: raise ValueError("operación de lectura no permitida")
        return self._json(sql,**v)
    def write(self, name, actor, args):
        if name == "fleet_set":
            sql="UPDATE launch_control.fleets AS f SET enabled=:'enabled'::boolean,desired_n=:'desired_n'::int,updated_at=now() WHERE fleet_id=:'fleet_id' AND project=:'project' AND :'desired_n'::int<=max_n RETURNING to_jsonb(f)"
            v={"enabled":str(args["enabled"]).lower(),"desired_n":str(args["desired_n"]),"fleet_id":args["fleet_id"],"project":args["project"]}
        elif name == "budget_set":
            sql="INSERT INTO launch_control.budgets(project,token_cap) VALUES(:'project',:'token_cap'::bigint) ON CONFLICT(project) DO UPDATE SET token_cap=EXCLUDED.token_cap RETURNING to_jsonb(budgets)"
            v={"project":args["project"],"token_cap":str(args["token_cap"])}
        elif name == "flags":
            sql="INSERT INTO launch_control.flags(scope,kill,pause,set_by,reason,set_at) VALUES(:'scope',:'kill'::boolean,:'pause'::boolean,:'actor',:'reason',now()) ON CONFLICT(scope) DO UPDATE SET kill=EXCLUDED.kill,pause=EXCLUDED.pause,set_by=EXCLUDED.set_by,reason=EXCLUDED.reason,set_at=now() RETURNING to_jsonb(flags)"
            v={"scope":args["scope"],"kill":str(args["kill"]).lower(),"pause":str(args["pause"]).lower(),"actor":actor,"reason":args.get("reason","")}
        elif name == "mission_create":
            sql="SELECT launch_control.mision_crear(:'project',:'title',:'prompt',:'actor',NULLIF(:'acceptance',''),:'priority'::int,:'max_minutes'::int,:'max_attempts'::int,:'sandbox',NULL,NULLIF(:'idempotency_key',''))"
            v={**args,"acceptance":args.get("acceptance") or "","priority":str(args.get("priority",5)),"max_minutes":str(args.get("max_minutes",60)),"max_attempts":str(args.get("max_attempts",2)),"sandbox":args.get("sandbox","workspace-write"),"idempotency_key":args.get("idempotency_key", ""),"actor":actor}
        elif name in ("mission_cancel","mission_approve","mission_reject","mission_retry"):
            fn={"mission_cancel":"mision_cancelar","mission_approve":"mision_aprobar","mission_reject":"mision_rechazar","mission_retry":"mision_reintentar"}[name]
            extra=",:'reason'" if name=="mission_reject" else (",:'note'" if name=="mission_retry" else "")
            sql=f"SELECT CASE WHEN EXISTS(SELECT 1 FROM launch_control.missions WHERE mission_id=:'id'::bigint AND project=:'project') THEN launch_control.{fn}(:'id'::bigint,:'actor'{extra}) ELSE NULL END"
            v={"id":str(args["mission_id"]),"project":args["project"],"actor":actor}
            if name=="mission_reject": v["reason"]=args["reason"]
            if name=="mission_retry": v["note"]=args.get("note","")
        else: raise ValueError("operación de escritura no permitida")
        result=self._json(sql,**v)
        if result is None: raise LookupError("objeto inexistente o fuera del proyecto autorizado")
        return result
    def request_create(self, operation, project, payload, actor):
        return self._json("INSERT INTO launch_control.mcp_requests(operation,project,payload,requested_by,status,expires_at) VALUES(:'operation',:'project',:'payload'::jsonb,:'actor','pending',now()+interval '15 minutes') RETURNING jsonb_build_object('request_id',id,'status',status,'expires_at',expires_at)",operation=operation,project=project,payload=json.dumps(payload,separators=(',',':')),actor=actor)
    def request_consume(self, request_id, actor, project):
        sql="WITH expired AS (UPDATE launch_control.mcp_requests SET status='expired' WHERE id=:'id'::bigint AND project=:'project' AND status='pending' AND requested_by<>:'actor' AND expires_at<=now() RETURNING id) UPDATE launch_control.mcp_requests SET status='used',confirmed_by=:'actor',used_at=now() WHERE id=:'id'::bigint AND project=:'project' AND status='pending' AND requested_by<>:'actor' AND expires_at>now() RETURNING jsonb_build_object('_operation',operation,'_payload',payload,'_project',project)"
        return self._json(sql,id=str(request_id),actor=actor,project=project)
    def owner_request(self, operation, project, payload, actor):
        base_operation=operation.removesuffix('_request')
        return self._json("SELECT jsonb_build_object('approval_id',launch_control.pedir_aprobacion(:'operation',:'summary','',:'payload'::jsonb,:'actor',:'project'))",operation=base_operation,summary='MCP '+base_operation,payload=json.dumps({'operation':base_operation,'operator':actor,'arguments':payload},separators=(',',':')),actor=actor,project=project)
    def owner_execute(self, approval_id, actor, project):
        return self._json("SELECT coalesce((SELECT CASE WHEN status='approved' AND expires_at>now() AND decided_by IS NOT NULL AND decided_by<>requested_by AND requested_by=:'actor' AND payload->>'operator'=:'actor' AND kind=payload->>'operation' AND jsonb_typeof(payload->'arguments')='object' THEN jsonb_build_object('_operation',payload->>'operation','_payload',payload->'arguments','_project',project) END FROM launch_control.approvals WHERE approval_id=:'id'::bigint AND project=:'project'),'null'::jsonb)",id=str(approval_id),actor=actor,project=project)
