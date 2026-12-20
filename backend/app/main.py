# ruff: noqa: E401, E501, E701, E702, I001, F401, B008
"""Trade Oracle authenticated API and web entrypoint."""
from __future__ import annotations
import json
import re
import uuid
from datetime import UTC,datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from app.agents.api import router as agents_router
from app.analytics.api import router as analytics_router
from app.backtesting.api import router as backtesting_router
from app.integrations.alpha_bench_api import mark_interrupted_jobs, router as alpha_bench_router
from app.integrations.factor_portfolio_api import router as factor_portfolio_router
from app.integrations.factor_validation_api import paper_router as paper_strategy_router, router as factor_validation_router
from app.integrations.market_data_api import router as market_data_router
from app.integrations.paper_strategy_monitor_api import router as paper_strategy_monitor_router
from app.paper.api import router as paper_router
from app.auth import authenticate,create_user,issue_session,revoke_session,verify_password
from app.core.config import settings
from app.integrations.vibe_trading import VibeTradingCommandError,VibeTradingUnavailable,inspect_runtime,run_research_command
from app.storage import connect,initialize_database,is_integrity_error

app=FastAPI(title="Trade Oracle",version="0.2.0",docs_url="/api/docs")
app.include_router(backtesting_router)
app.include_router(alpha_bench_router)
app.include_router(factor_portfolio_router)
app.include_router(factor_validation_router)
app.include_router(paper_strategy_router)
app.include_router(paper_strategy_monitor_router)
app.include_router(market_data_router)
app.include_router(agents_router)
app.include_router(analytics_router)
app.include_router(paper_router)
FRONTEND=Path(__file__).resolve().parents[2]/"frontend"
def now()->str: return datetime.now(UTC).isoformat()
class Credentials(BaseModel):
    email:str=Field(min_length=5,max_length=254)
    password:str=Field(min_length=12,max_length=128)
    @field_validator("email")
    @classmethod
    def email_valid(cls,v:str)->str:
        v=v.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",v): raise ValueError("Enter a valid email.")
        return v
class ProjectInput(BaseModel):
    name:str=Field(min_length=1,max_length=100)
    description:str=Field(default="",max_length=2000)
class ArtifactInput(BaseModel):
    kind:str=Field(min_length=1,max_length=40)
    title:str=Field(min_length=1,max_length=160)
    payload:dict[str,Any]
    project_id:str|None=None
class JsonInput(BaseModel): data:dict[str,Any]
class PaperAccountInput(BaseModel):
    name:str=Field(min_length=1,max_length=80)
    currency:str=Field(default="USD",min_length=3,max_length=3)
    starting_balance:str=Field(pattern=r"^\d{1,12}(\.\d{1,4})?$")
@app.on_event("startup")
def startup()->None:
    initialize_database()
    mark_interrupted_jobs()
    if settings.vibe_trading_home:
        vibe_home = Path(settings.vibe_trading_home).expanduser().resolve()
        repository_root = Path(__file__).resolve().parents[2]
        if vibe_home.is_relative_to(repository_root):
            raise RuntimeError("VIBE_TRADING_HOME must be outside the Trade Oracle repository.")
        vibe_home.mkdir(parents=True, exist_ok=True)
@app.get("/api/v1/health")
def health()->dict[str,str]: return {"status":"ok","service":"trade-oracle"}
@app.post("/api/v1/auth/register",status_code=201)
def register(body:Credentials)->dict[str,Any]:
    if not re.search(r"[A-Za-z]",body.password) or not re.search(r"\d",body.password): raise HTTPException(422,"Password must include letters and numbers.")
    try: user=create_user(body.email,body.password)
    except Exception as exc:
        if is_integrity_error(exc): raise HTTPException(409,"Account already exists.") from exc
        raise
    token,expires=issue_session(user["id"])
    return {"user":user,"access_token":token,"token_type":"bearer","expires_at":expires}
@app.post("/api/v1/auth/login")
def login(body:Credentials)->dict[str,Any]:
    with connect() as db: row=db.execute("SELECT * FROM users WHERE email=?",(body.email,)).fetchone()
    if row is None or not verify_password(body.password,row["password_hash"]): raise HTTPException(401,"Email or password is incorrect.")
    token,expires=issue_session(row["id"])
    return {"user":{"id":row["id"],"email":row["email"]},"access_token":token,"token_type":"bearer","expires_at":expires}
@app.get("/api/v1/auth/me")
def me(user:dict[str,str]=Depends(authenticate))->dict[str,str]: return user
@app.post("/api/v1/auth/logout")
def logout(user:dict[str,str]=Depends(authenticate),authorization:str|None=Header(default=None))->dict[str,bool]:
    revoke_session(authorization.split(" ",1)[1] if authorization and " " in authorization else "")
    return {"success":True}
@app.get("/api/v1/modules")
def modules(user:dict[str,str]=Depends(authenticate))->dict[str,Any]:
    vibe=inspect_runtime(enabled=settings.vibe_trading_enabled,home=settings.vibe_trading_home)
    return {"modules":[
      {"id":"oracle","status":"available","name":"Oracle analysis"},
      {"id":"backtesting","status":"available","name":"Backtesting"},
      {"id":"research","status":"available" if vibe.installed and vibe.enabled else "not_configured","name":"Quant research"},
      {"id":"agents","status":"available" if settings.groq_api_key else "not_configured","name":"Specialist agents"},
      {"id":"paper","status":"available","name":"Paper trading"},
      {"id":"portfolio","status":"available","name":"Portfolio"},
      {"id":"options","status":"available","name":"Options analytics"}],"vibe_trading":vibe.as_dict()}
@app.get("/api/v1/research/projects")
def projects(user:dict[str,str]=Depends(authenticate))->dict[str,Any]:
    with connect() as db: rows=db.execute("SELECT * FROM research_projects WHERE user_id=? ORDER BY updated_at DESC",(user["id"],)).fetchall()
    return {"items":[dict(r) for r in rows]}
@app.post("/api/v1/research/projects",status_code=201)
def add_project(body:ProjectInput,user:dict[str,str]=Depends(authenticate))->dict[str,Any]:
    uid=str(uuid.uuid4()); ts=now()
    with connect() as db:
        db.execute("INSERT INTO research_projects VALUES(?,?,?,?,?,?)",(uid,user["id"],body.name.strip(),body.description,ts,ts))
        row=db.execute("SELECT * FROM research_projects WHERE id=?",(uid,)).fetchone()
    return dict(row)
@app.get("/api/v1/research/artifacts")
def artifacts(user:dict[str,str]=Depends(authenticate),limit:int=50)->dict[str,Any]:
    limit=max(1,min(limit,100))
    with connect() as db: rows=db.execute("SELECT * FROM research_artifacts WHERE user_id=? ORDER BY created_at DESC LIMIT ?",(user["id"],limit)).fetchall()
    return {"items":[{**dict(r),"payload":json.loads(r["payload_json"])} for r in rows]}
@app.post("/api/v1/research/artifacts",status_code=201)
def add_artifact(body:ArtifactInput,user:dict[str,str]=Depends(authenticate))->dict[str,Any]:
    uid=str(uuid.uuid4()); ts=now(); payload=json.dumps(body.payload,allow_nan=False)
    with connect() as db:
        if body.project_id and not db.execute("SELECT 1 FROM research_projects WHERE id=? AND user_id=?",(body.project_id,user["id"])).fetchone(): raise HTTPException(404,"Project not found.")
        db.execute("INSERT INTO research_artifacts VALUES(?,?,?,?,?,?,?)",(uid,user["id"],body.project_id,body.kind,body.title,payload,ts))
    return {"id":uid,"kind":body.kind,"title":body.title,"project_id":body.project_id,"payload":body.payload,"created_at":ts}
@app.get("/api/v1/research/runtime")
def research_runtime(user:dict[str,str]=Depends(authenticate))->dict[str,Any]:
    return inspect_runtime(enabled=settings.vibe_trading_enabled,home=settings.vibe_trading_home).as_dict()
@app.post("/api/v1/research/command")
def research_command(body:JsonInput,user:dict[str,str]=Depends(authenticate))->dict[str,Any]:
    args=body.data.get("arguments")
    if not isinstance(args,list) or not all(isinstance(x,str) for x in args): raise HTTPException(422,"data.arguments must be a list of strings.")
    try: return run_research_command(args,enabled=settings.vibe_trading_enabled,home=settings.vibe_trading_home)
    except VibeTradingCommandError as exc: raise HTTPException(400,str(exc)) from exc
    except VibeTradingUnavailable as exc: raise HTTPException(503,str(exc)) from exc
@app.get("/api/v1/journal")
def journal(user:dict[str,str]=Depends(authenticate))->dict[str,Any]:
    with connect() as db: rows=db.execute("SELECT * FROM journal_entries WHERE user_id=? ORDER BY created_at DESC LIMIT 200",(user["id"],)).fetchall()
    return {"items":[{**dict(r),"entry":json.loads(r["entry_json"])} for r in rows]}
@app.post("/api/v1/journal",status_code=201)
def add_journal(body:JsonInput,user:dict[str,str]=Depends(authenticate))->dict[str,Any]:
    uid=str(uuid.uuid4()); ts=now()
    with connect() as db: db.execute("INSERT INTO journal_entries VALUES(?,?,?,?)",(uid,user["id"],json.dumps(body.data,allow_nan=False),ts))
    return {"id":uid,"entry":body.data,"created_at":ts}
@app.get("/api/v1/paper/accounts")
def paper_accounts(user:dict[str,str]=Depends(authenticate))->dict[str,Any]:
    with connect() as db:
        rows=db.execute("SELECT * FROM paper_accounts WHERE user_id=? ORDER BY created_at DESC",(user["id"],)).fetchall()
        accounts=[]
        for row in rows:
            closed=db.execute("SELECT realized_pnl FROM paper_orders WHERE account_id=? AND user_id=? AND status='CLOSED'",(row["id"],user["id"])).fetchall()
            opened=db.execute("SELECT COUNT(*) AS total FROM paper_orders WHERE account_id=? AND user_id=? AND status='OPEN'",(row["id"],user["id"])).fetchone()["total"]
            realized=sum((Decimal(item["realized_pnl"]) for item in closed),__import__("decimal").Decimal("0"))
            accounts.append({**dict(row),"realized_pnl":str(realized),"current_balance":str(__import__("decimal").Decimal(row["starting_balance"])+realized),"open_positions":opened})
    return {"items":accounts}
@app.post("/api/v1/paper/accounts",status_code=201)
def create_paper_account(body:PaperAccountInput,user:dict[str,str]=Depends(authenticate))->dict[str,Any]:
    uid=str(uuid.uuid4()); ts=now(); currency=body.currency.upper()
    if currency != "USD": raise HTTPException(422,"Paper risk checks currently support USD accounts only; FX conversion is not configured.")
    with connect() as db: db.execute("INSERT INTO paper_accounts VALUES(?,?,?,?,?,?)",(uid,user["id"],body.name,currency,body.starting_balance,ts))
    return {"id":uid,"name":body.name,"currency":currency,"starting_balance":body.starting_balance,"created_at":ts}
def save_snapshot(table:str,data:dict[str,Any],user:dict[str,str])->dict[str,Any]:
    uid=str(uuid.uuid4()); ts=now()
    with connect() as db: db.execute(f"INSERT INTO {table} VALUES(?,?,?,?)",(uid,user["id"],json.dumps(data,allow_nan=False),ts))
    return {"id":uid,"snapshot":data,"created_at":ts}
@app.post("/api/v1/portfolio/snapshots",status_code=201)
def add_portfolio(body:JsonInput,user:dict[str,str]=Depends(authenticate))->dict[str,Any]: return save_snapshot("portfolio_snapshots",body.data,user)
@app.get("/api/v1/portfolio/snapshots")
def get_portfolio(user:dict[str,str]=Depends(authenticate))->dict[str,Any]:
    with connect() as db: rows=db.execute("SELECT * FROM portfolio_snapshots WHERE user_id=? ORDER BY created_at DESC LIMIT 100",(user["id"],)).fetchall()
    return {"items":[{**dict(r),"snapshot":json.loads(r["snapshot_json"])} for r in rows]}
@app.post("/api/v1/options/snapshots",status_code=201)
def add_options(body:JsonInput,user:dict[str,str]=Depends(authenticate))->dict[str,Any]: return save_snapshot("options_snapshots",body.data,user)
@app.get("/api/v1/options/snapshots")
def get_options(user:dict[str,str]=Depends(authenticate))->dict[str,Any]:
    with connect() as db: rows=db.execute("SELECT * FROM options_snapshots WHERE user_id=? ORDER BY created_at DESC LIMIT 100",(user["id"],)).fetchall()
    return {"items":[{**dict(r),"snapshot":json.loads(r["snapshot_json"])} for r in rows]}
if FRONTEND.is_dir():
    app.mount("/assets",StaticFiles(directory=FRONTEND),name="assets")
    @app.get("/",include_in_schema=False)
    def frontend()->FileResponse: return FileResponse(FRONTEND/"index.html")
