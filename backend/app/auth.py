from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import secrets
from typing import Any

from fastapi import HTTPException, Request, Response, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

SESSION_COOKIE_NAME = "pustaka_session"
PBKDF2_ITERATIONS = 310_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITERATIONS
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
    except ValueError:
        return False
    salt, expected_hex = parts[2], parts[3]
    dk = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations
    )
    return hmac.compare_digest(dk.hex(), expected_hex)


def _serializer(secret: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(secret, salt="pustaka-mane-auth")


def set_session_cookie(response: Response, secret: str, ttl_days: int, secure: bool) -> None:
    token = _serializer(secret).dumps({"authenticated": True})
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=ttl_days * 86400,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")


def is_request_authenticated(request: Request) -> bool:
    config = request.app.state.config
    if not config.auth.enabled:
        return True
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        return False
    max_age = config.auth.session_ttl_days * 86400
    try:
        data: Any = _serializer(config.auth.session_secret).loads(token, max_age=max_age)
        return bool(isinstance(data, dict) and data.get("authenticated") is True)
    except (BadSignature, SignatureExpired):
        return False


def require_auth(request: Request) -> None:
    if not is_request_authenticated(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )


def _cli() -> None:
    parser = argparse.ArgumentParser(description="Pustaka Mane auth utility")
    parser.add_argument(
        "--hash-password",
        action="store_true",
        help="Prompt for a password and print a PBKDF2 hash for config.yaml",
    )
    args = parser.parse_args()
    if args.hash_password:
        pw = getpass.getpass("Password: ")
        pw2 = getpass.getpass("Confirm password: ")
        if pw != pw2:
            raise SystemExit("Passwords do not match.")
        print(hash_password(pw))


if __name__ == "__main__":
    _cli()
