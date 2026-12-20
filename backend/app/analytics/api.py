# ruff: noqa: E501, E701, E702, I001, B008
"""Deterministic portfolio exposure and Black-Scholes options analytics."""
from __future__ import annotations
import json
import math
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from app.auth import authenticate
from app.storage import connect

router = APIRouter(tags=["portfolio and options"])
class AnalyticsRequest(BaseModel):
    data: dict[str, Any]

def _save(table: str, user_id: str, result: dict[str, Any]) -> dict[str, Any]:
    item_id = str(uuid.uuid4())
    created = datetime.now(UTC).isoformat()
    with connect() as db:
        db.execute(f"INSERT INTO {table}(id,user_id,snapshot_json,created_at) VALUES(?,?,?,?)",
                   (item_id,user_id,json.dumps(result,default=str,allow_nan=False),created))
    return {"id":item_id,"created_at":created,"result":result}

@router.post("/api/v1/portfolio/analyze")
def analyze_portfolio(body: AnalyticsRequest, user: dict[str,str] = Depends(authenticate)) -> dict[str,Any]:
    data=body.data
    try:
        equity=Decimal(str(data["equity"]))
        currency=str(data.get("base_currency","USD")).upper()
        positions=data["positions"]
        if not equity.is_finite() or equity<=0 or not isinstance(positions,list) or len(positions)>500:
            raise ValueError("equity must be positive and positions must contain at most 500 items")
        rows=[]; gross=Decimal("0"); net=Decimal("0")
        for p in positions:
            side=str(p["side"]).upper()
            if side not in {"LONG","SHORT"}: raise ValueError("position side must be LONG or SHORT")
            qty=Decimal(str(p["quantity"])); price=Decimal(str(p["mark_price"]))
            if not qty.is_finite() or not price.is_finite() or qty<=0 or price<=0: raise ValueError("position quantity and mark_price must be positive and finite")
            value=qty*price; signed=value if side=="LONG" else -value
            gross+=value; net+=signed
            rows.append({"symbol":str(p["symbol"]),"side":side,"quantity":str(qty),"mark_price":str(price),"market_value":str(value),"net_exposure":str(signed),"weight_percent":str(signed/equity*100),"asset_class":str(p.get("asset_class","other"))})
        result={"base_currency":currency,"equity":str(equity),"gross_exposure":str(gross),"net_exposure":str(net),"gross_exposure_percent":str(gross/equity*100),"net_exposure_percent":str(net/equity*100),"position_count":len(rows),"positions":rows,"warnings":["All positions are assumed to be denominated in the base currency; no FX conversion or broker reconciliation is performed."]}
        saved=_save("portfolio_snapshots",user["id"],result)
        return saved
    except (KeyError,TypeError,ValueError,ArithmeticError) as exc:
        raise HTTPException(422,detail=f"Portfolio input rejected: {exc}") from exc

def _cdf(x:float)->float: return 0.5*(1.0+math.erf(x/math.sqrt(2.0)))
def _pdf(x:float)->float: return math.exp(-0.5*x*x)/math.sqrt(2.0*math.pi)

@router.post("/api/v1/options/analyze")
def analyze_option(body: AnalyticsRequest, user: dict[str,str] = Depends(authenticate)) -> dict[str,Any]:
    data=body.data
    try:
        spot=float(data["underlying_price"]); strike=float(data["strike"])
        days=float(data["days_to_expiry"]); vol=float(data["implied_volatility"])
        rate=float(data.get("risk_free_rate",0.0)); dividend=float(data.get("dividend_yield",0.0))
        kind=str(data["option_type"]).lower()
        if kind not in {"call","put"}: raise ValueError("option_type must be call or put")
        if min(spot,strike,days,vol)<=0 or not all(math.isfinite(x) for x in (spot,strike,days,vol,rate,dividend)):
            raise ValueError("prices, days and volatility must be positive finite numbers")
        t=days/365.0; root=math.sqrt(t); d1=(math.log(spot/strike)+(rate-dividend+0.5*vol*vol)*t)/(vol*root); d2=d1-vol*root
        disc_r=math.exp(-rate*t); disc_q=math.exp(-dividend*t); density=_pdf(d1)
        if kind=="call":
            price=spot*disc_q*_cdf(d1)-strike*disc_r*_cdf(d2)
            delta=disc_q*_cdf(d1)
            theta=(-spot*disc_q*density*vol/(2*root)-rate*strike*disc_r*_cdf(d2)+dividend*spot*disc_q*_cdf(d1))/365
        else:
            price=strike*disc_r*_cdf(-d2)-spot*disc_q*_cdf(-d1)
            delta=disc_q*(_cdf(d1)-1)
            theta=(-spot*disc_q*density*vol/(2*root)+rate*strike*disc_r*_cdf(-d2)-dividend*spot*disc_q*_cdf(-d1))/365
        gamma=disc_q*density/(spot*vol*root)
        vega=spot*disc_q*density*root/100
        result={"underlying":str(data.get("underlying","")),"option_type":kind,"underlying_price":spot,"strike":strike,"days_to_expiry":days,"implied_volatility":vol,"risk_free_rate":rate,"dividend_yield":dividend,"theoretical_price":price,"delta":delta,"gamma":gamma,"theta_per_day":theta,"vega_per_1_vol_point":vega,"model":"Black-Scholes-Merton","warnings":["European exercise assumption; theoretical value only.","No live option chain, volatility surface, dividends calendar or transaction costs are included."]}
        return _save("options_snapshots",user["id"],result)
    except (KeyError,TypeError,ValueError,ArithmeticError,OverflowError) as exc:
        raise HTTPException(422,detail=f"Options input rejected: {exc}") from exc
