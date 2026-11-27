import hmac
import os

import jwt
from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from .b_aws_clients import REGION, SESSION

POOL = os.environ["COGNITO_POOL"]
CLIENT = os.environ["COGNITO_CLIENT"]
DOMAIN = os.environ["COGNITO_DOMAIN"].rstrip("/")
ISSUER = f"https://cognito-idp.{REGION}.amazonaws.com/{POOL}"
jwks = jwt.PyJWKClient(f"{ISSUER}/.well-known/jwks.json", timeout=5)

router = APIRouter()
# Teacher sign-up is refused while this is unset.
TEACHER_SIGNUP_CODE = os.getenv("TEACHER_SIGNUP_CODE", "")
cognito = SESSION.client("cognito-idp")


def current_user(authorization: str = Header(default="")) -> dict:
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Sign in to continue.")
    try:
        key = jwks.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token, key.key, algorithms=["RS256"], issuer=ISSUER,
            options={"require": ["exp", "sub", "iss"]},
        )
        if claims.get("token_use") != "access" or claims.get("client_id") != CLIENT:
            raise jwt.InvalidTokenError("Unexpected token audience or type")
    except jwt.PyJWTError as exc:
        raise HTTPException(401, "Your sign-in has expired or is invalid.") from exc
    groups = claims.get("cognito:groups", [])
    return {"id": claims["sub"], "teacher": "teachers" in groups, "student": "students" in groups}


def teacher(user=Depends(current_user)):
    if not user["teacher"]:
        raise HTTPException(403, "A teacher account is required.")
    return user


def member(user=Depends(current_user)):
    if not (user["teacher"] or user["student"]):
        raise HTTPException(403, "A teacher or student account is required.")
    return user


@router.get("/api/config")
def config():
    return {"domain": DOMAIN, "client": CLIENT}


class Signup(BaseModel):
    username: str = Field(pattern="^[a-z0-9_.-]{3,32}$")
    password: str = Field(min_length=8, max_length=99)
    role: str = Field(pattern="^(student|teacher)$")
    code: str = Field(default="", max_length=100)


@router.post("/api/signup", status_code=201)
def signup(account: Signup):
    if account.role == "teacher" and not (
        TEACHER_SIGNUP_CODE
        and hmac.compare_digest(account.code.encode(), TEACHER_SIGNUP_CODE.encode())
    ):
        raise HTTPException(403, "The teacher code is not correct.")
    user = {"UserPoolId": POOL, "Username": account.username}
    created = False
    try:
        cognito.admin_create_user(**user, TemporaryPassword=account.password, MessageAction="SUPPRESS")
        created = True
        # A permanent password lets the user sign in without being asked to change it.
        cognito.admin_set_user_password(**user, Password=account.password, Permanent=True)
        cognito.admin_add_user_to_group(**user, GroupName=account.role + "s")
    except ClientError as exc:
        if created:
            # Don't leave a half-made account holding the username.
            cognito.admin_delete_user(**user)
        error = exc.response["Error"]["Code"]
        if error == "UsernameExistsException":
            raise HTTPException(409, "That username is taken.") from exc
        if error in ("InvalidPasswordException", "InvalidParameterException"):
            raise HTTPException(422, exc.response["Error"]["Message"]) from exc
        raise
    return {"username": account.username}


@router.get("/api/me")
def me(user=Depends(current_user)):
    return {"teacher": user["teacher"], "student": user["student"]}
