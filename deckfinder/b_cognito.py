"""Accounts and sign-in through Amazon Cognito, and the permission checks."""

import os

import jwt
from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from .b_aws_clients import REGION, SESSION

POOL = os.environ["COGNITO_POOL"]
CLIENT = os.environ["COGNITO_CLIENT"]
ISSUER = f"https://cognito-idp.{REGION}.amazonaws.com/{POOL}"
# Only local testing overrides where Cognito's public keys are read from.
jwks = jwt.PyJWKClient(os.getenv("COGNITO_JWKS_URL") or f"{ISSUER}/.well-known/jwks.json", timeout=5)

router = APIRouter()
cognito = SESSION.client("cognito-idp")


def read_token(token: str) -> dict:
    """Check that a Cognito access token is genuine, unexpired and issued for this app."""
    try:
        key = jwks.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token, key.key, algorithms=["RS256"], issuer=ISSUER,
            options={"require": ["exp", "sub", "iss"]},
        )
        if claims.get("token_use") != "access" or claims.get("client_id") != CLIENT:
            raise jwt.InvalidTokenError("Unexpected token audience or type")
    except jwt.PyJWTError as exc:
        raise HTTPException(401, "Your sign-in has expired. Sign in again.") from exc
    groups = claims.get("cognito:groups", [])
    return {"id": claims["sub"], "username": claims.get("username", ""),
            "teacher": "teachers" in groups, "student": "students" in groups}


def current_user(authorization: str = Header(default="")) -> dict:
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Sign in to continue.")
    return read_token(token)


def teacher(user=Depends(current_user)):
    if not user["teacher"]:
        raise HTTPException(403, "A teacher account is required.")
    return user


def member(user=Depends(current_user)):
    if not (user["teacher"] or user["student"]):
        raise HTTPException(403, "A teacher or student account is required.")
    return user


def session(result: dict, refresh: str = "") -> dict:
    """Turn a Cognito sign-in result into what the browser keeps."""
    if "AuthenticationResult" not in result:
        # For example a forced password change, which accounts made on the website never need.
        raise HTTPException(400, "This account cannot sign in here. Create a new account.")
    tokens = result["AuthenticationResult"]
    access = tokens["AccessToken"]
    return {"access": access, "refresh": tokens.get("RefreshToken", refresh), **read_token(access)}


def password_sign_in(username: str, password: str) -> dict:
    try:
        result = cognito.admin_initiate_auth(
            UserPoolId=POOL, ClientId=CLIENT, AuthFlow="ADMIN_USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": username, "PASSWORD": password},
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] in ("NotAuthorizedException", "UserNotFoundException"):
            # 400 rather than 401, so the browser shows the message instead of signing out.
            raise HTTPException(400, "Wrong username or password.") from exc
        raise
    return session(result)


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class Signup(BaseModel):
    username: str = Field(pattern="^[a-z0-9_.-]{3,32}$")
    password: str = Field(min_length=8, max_length=99)
    role: str = Field(pattern="^(student|teacher)$")


class Refresh(BaseModel):
    refresh: str = Field(min_length=1, max_length=8000)


@router.post("/api/signup", status_code=201)
def signup(account: Signup):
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
            raise HTTPException(409, "That username is taken. Choose another.") from exc
        if error in ("InvalidPasswordException", "InvalidParameterException"):
            raise HTTPException(422, exc.response["Error"]["Message"]) from exc
        raise
    # Sign the new user in straight away.
    return password_sign_in(account.username, account.password)


@router.post("/api/login")
def login(credentials: Credentials):
    return password_sign_in(credentials.username.strip().lower(), credentials.password)


@router.post("/api/refresh")
def refresh(body: Refresh):
    try:
        result = cognito.admin_initiate_auth(
            UserPoolId=POOL, ClientId=CLIENT, AuthFlow="REFRESH_TOKEN_AUTH",
            AuthParameters={"REFRESH_TOKEN": body.refresh},
        )
    except ClientError as exc:
        raise HTTPException(401, "Your sign-in has expired. Sign in again.") from exc
    return session(result, body.refresh)


@router.get("/api/me")
def me(user=Depends(current_user)):
    return {key: user[key] for key in ("username", "teacher", "student")}
