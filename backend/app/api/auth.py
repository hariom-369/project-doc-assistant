from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from ..db import get_conn
from ..security import CurrentUser, create_access_token, get_current_user, verify_password

router = APIRouter()


class LoginRequest(BaseModel):
    email: str
    password: str


@router.post("/login")
def login(body: LoginRequest):
    email = body.email.strip().lower()
    with get_conn() as conn:
        user = conn.execute(
            "SELECT id, email, name, password_hash, role FROM users WHERE lower(email) = %s",
            (email,),
        ).fetchone()
        if not user or not verify_password(body.password, user["password_hash"]):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
        pkg_rows = conn.execute(
            "SELECT package FROM user_packages WHERE user_id = %s ORDER BY package",
            (user["id"],),
        ).fetchall()

    packages = [r["package"] for r in pkg_rows]
    token = create_access_token(user["id"], user["role"])
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user["id"],
            "email": user["email"],
            "name": user["name"],
            "role": user["role"],
            "packages": packages,
        },
    }


@router.get("/me")
def me(user: CurrentUser = Depends(get_current_user)):
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "packages": list(user.packages),
    }
