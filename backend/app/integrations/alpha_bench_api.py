# ruff: noqa: E501, E701, E702, I001, B008
"""Persistent, single-worker Vibe-Trading Alpha Zoo benchmark jobs."""
from __future__ import annotations
import json
import uuid
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC,datetime
from typing import Any
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from app.auth import authenticate
from app.core.config import settings
from app.integrations.vibe_trading import (
    VibeTradingCommandError,build_alpha_bench_command,
    inspect_runtime,run_alpha_bench,
)
from app.storage import connect, is_integrity_error

router=APIRouter(prefix="/api/v1/research/alpha-bench",tags=["quant research"])
_executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix="oracle-vibe-bench")

class AlphaBenchRequest(BaseModel):
    zoo:str
    universe:str
    period:str
    top:int=Field(default=20,ge=1,le=50)
    horizon:int=Field(default=1,ge=1,le=252)
    strict:bool=True
    random_seeds:int=Field(default=5,ge=1,le=10)

def _now()->str: return datetime.now(UTC).isoformat()

def mark_interrupted_jobs()->None:
    """Mark jobs from a prior API process as interrupted rather than hanging."""
    with connect() as db:
        db.execute(
            "UPDATE vibe_research_jobs SET status='failed',stderr='Worker stopped during application restart.',completed_at=? WHERE status IN ('queued','running')",
            (_now(),),
        )

def _run_job(job_id:str,user_id:str,config:dict[str,Any])->None:
    started=_now()
    with connect() as db:
        db.execute("UPDATE vibe_research_jobs SET status='running',started_at=? WHERE id=?",(started,job_id))
    try:
        result=run_alpha_bench(
            zoo=config["zoo"],universe=config["universe"],period=config["period"],
            top=config["top"],horizon=config["horizon"],strict=config["strict"],
            random_seeds=config["random_seeds"],enabled=settings.vibe_trading_enabled,
            home=settings.vibe_trading_home,
        )
        status="completed" if result["returncode"]==0 else "failed"
        with connect() as db:
            db.execute(
                "UPDATE vibe_research_jobs SET status=?,stdout=?,stderr=?,completed_at=? WHERE id=? AND user_id=?",
                (status,str(result["stdout"]),str(result["stderr"]),_now(),job_id,user_id),
            )
    except Exception as exc:
        with connect() as db:
            db.execute(
                "UPDATE vibe_research_jobs SET status='failed',stderr=?,completed_at=? WHERE id=? AND user_id=?",
                (str(exc)[:20000],_now(),job_id,user_id),
            )

@router.post("",status_code=202)
def create_job(body:AlphaBenchRequest,user:dict[str,str]=Depends(authenticate))->dict[str,Any]:
    runtime=inspect_runtime(enabled=settings.vibe_trading_enabled,home=settings.vibe_trading_home)
    if not runtime.enabled:
        raise HTTPException(503,"Enable VIBE_TRADING_ENABLED to run upstream factor benchmarks.")
    if not runtime.installed or not runtime.executable:
        raise HTTPException(503,"Install the optional .[vibe-trading] runtime before running Alpha Zoo benchmarks.")
    if not runtime.home:
        raise HTTPException(503,"Set VIBE_TRADING_HOME to a dedicated directory outside the Trade Oracle repository.")
    home = Path(runtime.home).resolve()
    oracle_root = Path(__file__).resolve().parents[3]
    if not home.is_dir() or home.is_relative_to(oracle_root):
        raise HTTPException(503,"VIBE_TRADING_HOME must be an existing directory outside the Trade Oracle repository.")
    config=body.model_dump()
    try:
        build_alpha_bench_command(**config,executable=runtime.executable)
    except VibeTradingCommandError as exc:
        raise HTTPException(422,str(exc)) from exc
    job_id=str(uuid.uuid4()); created=_now()
    try:
        with connect() as db:
            db.execute(
                "INSERT INTO vibe_research_jobs(id,user_id,kind,config_json,status,created_at) VALUES(?,?,?,?,?,?)",
                (job_id,user["id"],"alpha_bench",json.dumps(config),"queued",created),
            )
    except Exception as exc:
        if not is_integrity_error(exc):
            raise
        raise HTTPException(409,"An Alpha Zoo benchmark is already queued or running.") from exc
    _executor.submit(_run_job,job_id,user["id"],config)
    return {"id":job_id,"status":"queued","created_at":created,"config":config}

@router.get("")
def list_jobs(user:dict[str,str]=Depends(authenticate))->dict[str,Any]:
    with connect() as db:
        rows=db.execute(
            "SELECT id,kind,config_json,status,created_at,started_at,completed_at FROM vibe_research_jobs WHERE user_id=? ORDER BY created_at DESC LIMIT 50",
            (user["id"],),
        ).fetchall()
    return {"items":[{**dict(row),"config":json.loads(row["config_json"])} for row in rows]}

@router.get("/{job_id}")
def get_job(job_id:str,user:dict[str,str]=Depends(authenticate))->dict[str,Any]:
    with connect() as db:
        row=db.execute("SELECT * FROM vibe_research_jobs WHERE id=? AND user_id=?",(job_id,user["id"])).fetchone()
    if row is None:
        raise HTTPException(404,"Research job not found.")
    result=dict(row);result["config"]=json.loads(result.pop("config_json"))
    return result
