# ruff: noqa: E401, E501, E701, E702, I001, F401, B008
"""PBKDF2 password hashes and persisted opaque bearer sessions."""
from __future__ import annotations
import hashlib
import hmac
import secrets
import uuid
from datetime import UTC,datetime,timedelta
from fastapi import Depends,HTTPException
from fastapi.security import HTTPAuthorizationCredentials,HTTPBearer
from app.storage import connect

bearer=HTTPBearer(auto_error=False)
ITERATIONS=310_000
def stamp(dt:datetime)->str: return dt.isoformat()
def hash_password(password:str)->str:
    salt=secrets.token_bytes(16)
    digest=hashlib.pbkdf2_hmac("sha256",password.encode(),salt,ITERATIONS)
    return "pbkdf2_sha256$"+str(ITERATIONS)+"$"+salt.hex()+"$"+digest.hex()
def verify_password(password:str,encoded:str)->bool:
    try:
        scheme,rounds,salt,expected=encoded.split("$")
        if scheme!="pbkdf2_sha256" or int(rounds)<100_000: return False
        actual=hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),int(rounds))
        return hmac.compare_digest(actual.hex(),expected)
    except (ValueError,TypeError): return False
def create_user(email:str,password:str)->dict[str,str]:
    now=stamp(datetime.now(UTC)); uid=str(uuid.uuid4())
    with connect() as db: db.execute("INSERT INTO users VALUES(?,?,?,?)",(uid,email.lower(),hash_password(password),now))
    return {"id":uid,"email":email.lower(),"created_at":now}
def issue_session(uid:str)->tuple[str,str]:
    token=secrets.token_urlsafe(40); now=datetime.now(UTC); expires=now+timedelta(days=14)
    with connect() as db: db.execute("INSERT INTO sessions VALUES(?,?,?,?)",(hashlib.sha256(token.encode()).hexdigest(),uid,stamp(expires),stamp(now)))
    return token,stamp(expires)
def authenticate(credentials:HTTPAuthorizationCredentials|None=Depends(bearer))->dict[str,str]:
    if credentials is None or credentials.scheme.lower()!="bearer": raise HTTPException(401,"Authentication required.")
    digest=hashlib.sha256(credentials.credentials.encode()).hexdigest()
    expired = False
    with connect() as db:
        row=db.execute("SELECT u.id,u.email,s.expires_at FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?",(digest,)).fetchone()
        if row is None: raise HTTPException(401,"Invalid session.")
        if datetime.fromisoformat(row["expires_at"])<=datetime.now(UTC):
            db.execute("DELETE FROM sessions WHERE token_hash=?",(digest,))
            expired = True
    if expired:
        raise HTTPException(401,"Session expired.")
    return {"id":row["id"],"email":row["email"]}
def revoke_session(token:str)->None:
    with connect() as db: db.execute("DELETE FROM sessions WHERE token_hash=?",(hashlib.sha256(token.encode()).hexdigest(),))
