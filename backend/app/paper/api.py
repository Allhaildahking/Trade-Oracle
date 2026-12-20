# ruff: noqa: E501, E701, E702, I001, B008
"""Manual-fill paper trading ledger with a strict per-trade risk cap."""
from __future__ import annotations
import uuid
from datetime import UTC,datetime
from decimal import Decimal
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from app.auth import authenticate
from app.storage import connect

router=APIRouter(prefix="/api/v1/paper",tags=["paper trading"])
class PaperOrderInput(BaseModel):
    account_id:str
    symbol:str=Field(min_length=1,max_length=32)
    side:str
    quantity:str
    multiplier:str="1"
    entry_price:str
    stop_loss:str
    take_profit:str
class CloseOrderInput(BaseModel):
    exit_price:str

@router.get("/orders")
def list_orders(user:dict[str,str]=Depends(authenticate))->dict:
    with connect() as db:
        rows=db.execute("SELECT * FROM paper_orders WHERE user_id=? ORDER BY opened_at DESC LIMIT 200",(user["id"],)).fetchall()
    return {"items":[dict(r) for r in rows]}

@router.post("/orders",status_code=201)
def create_order(body:PaperOrderInput,user:dict[str,str]=Depends(authenticate))->dict:
    side=body.side.upper()
    try:
        qty=Decimal(body.quantity); mult=Decimal(body.multiplier); entry=Decimal(body.entry_price)
        stop=Decimal(body.stop_loss); target=Decimal(body.take_profit)
        if side not in {"BUY","SELL"}: raise ValueError("side must be BUY or SELL")
        if not all(value.is_finite() and value > 0 for value in (qty,mult,entry,stop,target)): raise ValueError("quantity, multiplier and prices must be positive finite numbers")
        if side=="BUY" and not stop<entry<target: raise ValueError("BUY requires stop < entry < target")
        if side=="SELL" and not target<entry<stop: raise ValueError("SELL requires target < entry < stop")
        risk=abs(entry-stop)*qty*mult
        with connect() as db:
            account=db.execute("SELECT * FROM paper_accounts WHERE id=? AND user_id=?",(body.account_id,user["id"])).fetchone()
            if account is None: raise HTTPException(404,"Paper account not found.")
            closed_rows=db.execute("SELECT realized_pnl FROM paper_orders WHERE account_id=? AND user_id=? AND status='CLOSED'",(body.account_id,user["id"])).fetchall()
            realized=sum((Decimal(row["realized_pnl"]) for row in closed_rows),Decimal("0"))
            balance=Decimal(account["starting_balance"])+realized
            if balance<=0 or risk>balance*Decimal("0.01"): raise ValueError("paper order risk exceeds the 1% account-equity limit")
            opened=datetime.now(UTC).isoformat(); order_id=str(uuid.uuid4())
            db.execute("INSERT INTO paper_orders(id,user_id,account_id,symbol,side,quantity,multiplier,entry_price,stop_loss,take_profit,status,opened_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (order_id,user["id"],body.account_id,body.symbol.upper(),side,str(qty),str(mult),str(entry),str(stop),str(target),"OPEN",opened))
        return {"id":order_id,"status":"OPEN","risk_amount":str(risk),"risk_percent":str(risk/balance*100),"fill_type":"manual_simulated_fill","opened_at":opened}
    except (ArithmeticError,ValueError) as exc:
        raise HTTPException(422,detail=f"Paper order rejected: {exc}") from exc

@router.post("/orders/{order_id}/close")
def close_order(order_id:str,body:CloseOrderInput,user:dict[str,str]=Depends(authenticate))->dict:
    try: exit_price=Decimal(body.exit_price)
    except ArithmeticError as exc: raise HTTPException(422,"Invalid exit price.") from exc
    if not exit_price.is_finite() or exit_price<=0: raise HTTPException(422,"Exit price must be positive and finite.")
    with connect() as db:
        row=db.execute("SELECT * FROM paper_orders WHERE id=? AND user_id=?",(order_id,user["id"])).fetchone()
        if row is None: raise HTTPException(404,"Paper order not found.")
        if row["status"]!="OPEN": raise HTTPException(409,"Paper order is already closed.")
        entry=Decimal(row["entry_price"]); qty=Decimal(row["quantity"]); mult=Decimal(row["multiplier"])
        pnl=(exit_price-entry)*qty*mult*(Decimal("1") if row["side"]=="BUY" else Decimal("-1"))
        closed=datetime.now(UTC).isoformat()
        updated = db.execute("UPDATE paper_orders SET exit_price=?,realized_pnl=?,status='CLOSED',closed_at=? WHERE id=? AND user_id=? AND status='OPEN'",
                   (str(exit_price),str(pnl),closed,order_id,user["id"]))
        if updated.rowcount != 1:
            raise HTTPException(409,"Paper order was already closed.")
    return {"id":order_id,"status":"CLOSED","exit_price":str(exit_price),"realized_pnl":str(pnl),"closed_at":closed}
