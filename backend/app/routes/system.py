from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from ..auth import (
    clear_session_cookie,
    is_request_authenticated,
    require_auth,
    set_session_cookie,
    verify_password,
)
from ..config import detect_cbr_tool, detect_colab_binary
from ..schemas import (
    AppSettings,
    AuthStatusResponse,
    Capabilities,
    HealthResponse,
    LoginRequest,
)

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health", response_model=HealthResponse)
def health(request: Request) -> HealthResponse:
    config = request.app.state.config
    cbr_tool = detect_cbr_tool()
    colab_bin = detect_colab_binary(config.colab.cli_binary) if config.colab.enabled else None
    return HealthResponse(
        auth_enabled=config.auth.enabled,
        capabilities=Capabilities(
            markdown=True,
            txt=True,
            mermaid=True,
            epub=True,
            mobi=True,
            azw3=True,
            fb2=True,
            pdf=True,
            cbz=True,
            cb7=True,
            cbr_available=cbr_tool is not None,
            cbr_tool=cbr_tool,
            colab_enabled=config.colab.enabled,
            colab_available=colab_bin is not None,
            colab_default_gpu=config.colab.default_gpu,
        ),
    )


@router.get("/auth/status", response_model=AuthStatusResponse)
def auth_status(request: Request) -> AuthStatusResponse:
    config = request.app.state.config
    return AuthStatusResponse(
        auth_enabled=config.auth.enabled,
        authenticated=is_request_authenticated(request),
    )


@router.post("/auth/login", response_model=AuthStatusResponse)
def auth_login(payload: LoginRequest, request: Request, response: Response) -> AuthStatusResponse:
    config = request.app.state.config
    if not config.auth.enabled:
        return AuthStatusResponse(auth_enabled=False, authenticated=True)
    if not verify_password(payload.password, config.auth.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid password",
        )
    secure = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https"
    )
    set_session_cookie(
        response=response,
        secret=config.auth.session_secret,
        ttl_days=config.auth.session_ttl_days,
        secure=secure,
    )
    return AuthStatusResponse(auth_enabled=True, authenticated=True)


@router.post("/auth/logout", response_model=AuthStatusResponse)
def auth_logout(request: Request, response: Response) -> AuthStatusResponse:
    config = request.app.state.config
    clear_session_cookie(response)
    return AuthStatusResponse(
        auth_enabled=config.auth.enabled,
        authenticated=not config.auth.enabled,
    )


@router.get("/settings", response_model=AppSettings, dependencies=[Depends(require_auth)])
def get_settings(request: Request) -> AppSettings:
    return request.app.state.db.get_settings()


@router.put("/settings", response_model=AppSettings, dependencies=[Depends(require_auth)])
def update_settings(payload: AppSettings, request: Request) -> AppSettings:
    return request.app.state.db.update_settings(payload)
