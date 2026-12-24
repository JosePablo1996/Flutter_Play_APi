import os

from dotenv import load_dotenv
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt

from app.database import get_supabase_admin

load_dotenv()

SECRET_KEY = (os.getenv("JWT_SECRET") or "").strip()
ALGORITHM = "HS256"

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
                "error": {
                    "code": "SESSION_REVOKED",
                    "message": "La sesión fue cerrada o no existe.",
                    "details": {"reason": "revoked_all"},
                }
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
                "error": {
                    "code": "SESSION_REVOKED",
                    "message": "La sesión fue revocada.",
                    "details": {"reason": "revoked"},
                }
            },
            headers={"WWW-Authenticate": "Bearer"},
        )


def decode_access_token(token: str):
    if not SECRET_KEY or not token:
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        # Rechazar refresh tokens usados como access
        if payload.get("type") == "refresh":
            print("❌ [AUTH_UTILS] Intento de usar refresh_token como access_token")
            return None
        return payload
    except JWTError as e:
        print(f"❌ [AUTH_UTILS] Error decodificando: {e}")
        return None


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    token = _extract_bearer_token(request, credentials)
    payload = decode_access_token(token)

    if not payload:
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

    # Usar cliente admin para evitar bloqueo de RLS al validar JWT propios
    supabase_admin = get_supabase_admin()

    result = supabase_admin.table("profiles").select("*").eq("id", user_id).execute()

    if not result.data:
        print(f"❌ [AUTH_UTILS] Usuario {user_id} no encontrado en BD")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario no encontrado",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_data = result.data[0]

    return {
        "id": user_data.get("id"),
        "sub": user_data.get("id"),
        "email": user_data.get("email"),
        "full_name": user_data.get("full_name", ""),
        "student_id": user_data.get("student_id"),
        "university": user_data.get("university"),
        "avatar_url": user_data.get("avatar_url"),
        "banner_url": user_data.get("banner_url"),
        "currency": user_data.get("currency", "USD"),
        "monthly_budget": user_data.get("monthly_budget", 1000),
        "biometric_enabled": user_data.get("biometric_enabled", False),
        "notifications_enabled": user_data.get("notifications_enabled", True),
        "two_factor_enabled": user_data.get("two_factor_enabled", False),
        "role": user_data.get("role", "user"),
        "created_at": user_data.get("created_at"),
        "updated_at": user_data.get("updated_at"),
    }