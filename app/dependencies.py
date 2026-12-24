from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .auth import decode_access_token
from .database import get_supabase_admin

security = HTTPBearer()


def _extract_bearer_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials,
) -> str:
    header_token = request.headers.get("authorization", "")
    if header_token.lower().startswith("bearer "):
        cleaned = header_token[7:].strip()
        if cleaned:
            return cleaned
    return (credentials.credentials or "").strip()


def _validate_active_session(user_id: str, token: str) -> None:
    """Verifica que el token tenga una sesión vigente en user_sessions."""
    supabase_admin = get_supabase_admin()
    try:
        result = (
            supabase_admin.table("user_sessions")
            .select("id, is_current, revoked_at")
            .eq("user_id", user_id)
            .eq("session_token", token)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error": {
                    "code": "SESSION_CHECK_FAILED",
                    "message": "No se pudo verificar el estado de la sesión.",
                    "details": {"reason": str(exc)},
                }
            },
        ) from exc

    rows = result.data or []
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "SESSION_REVOKED",
                "reason": "revoked_all",
                "message": "La sesión fue cerrada o no existe.",
            },
            headers={"WWW-Authenticate": "Bearer"},
        )

    session_row = rows[0]
    if session_row.get("revoked_at") is not None or not bool(
        session_row.get("is_current", False)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "SESSION_REVOKED",
                "reason": "revoked",
                "message": "La sesión fue revocada.",
            },
            headers={"WWW-Authenticate": "Bearer"},
        )


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """Obtener usuario actual desde el token y validar vigencia de sesión."""
    token = _extract_bearer_token(request, credentials)
    payload = decode_access_token(token)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token inválido o expirado",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id = payload.get("sub") or payload.get("id")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token inválido: no user_id",
            headers={"WWW-Authenticate": "Bearer"},
        )

    _validate_active_session(str(user_id), token)
    return payload