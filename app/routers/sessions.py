# backend/app/routers/sessions.py
"""
Router de Sesiones.

Cambios v3.2.8:
- ✅ DELETE /sessions/history agrega include_sessions=False por defecto para no borrar la sesión activa.
- ✅ POST /sessions/revoke-all solo purga user_sessions cuando include_current=True.

Cambios v3.2.7:
- ✅ Estandariza reason="revoked_all" cuando POST /sessions/revoke-all incluye la sesión actual.
- ✅ Preserva y normaliza el motivo en GET /sessions/check-timeout (not_found, revoked_all, concurrent_login, timeout).

Cambios v3.2.6:
- ✅ Soporta `include_current` y `clear_history` en POST /sessions/revoke-all
- ✅ Agrega POST /sessions/revoke-current para cerrar manualmente la sesión actual
- ✅ Agrega DELETE /sessions/history para limpiar historial de sesiones/logins

Cambios v3.2.5:
- ✅ /security-stats consulta también `biometric_credentials` activas para `has_passkey`
- ✅ Puntaje de seguridad considera credenciales biométricas activas (tope 100)
"""

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel

from ..database import get_supabase_admin
from ..dependencies import get_current_user
from ..services.activity_logger import log_activity
from ..services.session_manager import (
    create_user_session,
    get_client_info,
    purge_user_session_history,
    revoke_all_sessions_for_user,
)
from ..utils.datetime_utils import parse_iso_datetime, utcnow
from ..utils.session_utils import (
    SESSION_TIMEOUT_MINUTES,
    check_session_timeout,
    get_active_sessions,
    get_session_config,
    revoke_expired_session,
    revoke_session,
    update_session_activity,
)

router = APIRouter(prefix="/sessions", tags=["Sesiones"])


# ============================================
# MODELOS
# ============================================

class SessionResponse(BaseModel):
    id: str
    device_name: str
    device_type: str
    browser: str
    os: str
    ip_address: str
    location: str
    is_current: bool
    last_activity: datetime
    created_at: datetime


class ActivityLogResponse(BaseModel):
    id: str
    action: str
    details: Optional[dict]
    ip_address: Optional[str]
    location: Optional[str]
    status: str
    created_at: datetime


class LoginHistoryResponse(BaseModel):
    id: str
    login_type: str
    ip_address: Optional[str]
    device_name: Optional[str]
    device_type: Optional[str]
    browser: Optional[str]
    os: Optional[str]
    location: Optional[str]
    status: str
    created_at: datetime


class SecurityChangeResponse(BaseModel):
    id: str
    change_type: str
    old_value: Optional[str]
    new_value: Optional[str]
    ip_address: Optional[str]
    location: Optional[str]
    status: str
    created_at: datetime


class TimeoutCheckResponse(BaseModel):
    is_expired: bool
    is_revoked: bool
    minutes_remaining: float
    seconds_remaining: int
    show_warning: bool
    last_activity: Optional[str]
    reason: Optional[str]


class ExtendSessionResponse(BaseModel):
    message: str
    extended: bool
    timeout_minutes: int
    new_last_activity: str


class ActiveSessionResponse(BaseModel):
    id: str
    device_name: str
    device_type: str
    browser: str
    os: str
    ip_address: str
    location: str
    is_current: bool
    last_activity: datetime
    created_at: datetime


class RevokeAllRequest(BaseModel):
    include_current: bool = False
    clear_history: bool = False


# ============================================
# HELPERS
# ============================================

def _extract_bearer_token(request: Request) -> Optional[str]:
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        return token or None
    return None


def _normalize_timeout_reason(raw_reason: Optional[str], is_revoked: bool) -> Optional[str]:
    cleaned = (raw_reason or "").strip().lower()
    if not cleaned:
        return "revoked" if is_revoked else None
    if cleaned in ("user_revoked_all", "revoked_all"):
        return "revoked_all"
    if cleaned in ("concurrent_login", "replaced", "other_device", "another_device"):
        return "concurrent_login"
    if cleaned in ("timeout", "inactivity", "expired"):
        return "timeout"
    if cleaned == "not_found":
        return "not_found"
    return cleaned


# ============================================
# ENDPOINTS DE SESIONES
# ============================================

@router.get("/", response_model=List[SessionResponse])
async def get_sessions(
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """Obtener todas las sesiones del usuario."""
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")

    print(f"🔍 [GET_SESSIONS] Usuario: {email} (ID: {user_id})")

    current_token = _extract_bearer_token(request)
    supabase = get_supabase_admin()

    try:
        response = (
            supabase.table("user_sessions")
            .select("*")
            .eq("user_id", user_id)
            .order("last_activity", desc=True)
            .execute()
        )

        print(f"📊 [GET_SESSIONS] Encontradas {len(response.data) if response.data else 0} sesiones")

        if not response.data:
            return []

        sessions = []
        for session in response.data:
            is_current = False
            if current_token and session.get("session_token"):
                is_current = session["session_token"] == current_token

            last_activity = parse_iso_datetime(session.get("last_activity")) or datetime.now()
            created_at = parse_iso_datetime(session.get("created_at")) or datetime.now()

            device_name = session.get("device_model") or session.get("device_name", "Dispositivo desconocido")
            if session.get("device_brand") and session.get("device_brand") != "Desconocido":
                if session.get("device_brand") not in device_name:
                    device_name = f"{session.get('device_brand')} {device_name}"

            sessions.append(
                SessionResponse(
                    id=session["id"],
                    device_name=device_name,
                    device_type=session.get("device_type", "Unknown"),
                    browser=session.get("browser", "Unknown"),
                    os=session.get("os", "Unknown"),
                    ip_address=session.get("ip_address", "Unknown"),
                    location=session.get("location") or "Ubicación desconocida",
                    is_current=is_current,
                    last_activity=last_activity,
                    created_at=created_at,
                )
            )

        return sessions

    except Exception as e:
        print(f"❌ [GET_SESSIONS] Error: {e}")
        return []


@router.get("/active-sessions", response_model=List[ActiveSessionResponse])
async def get_active_sessions_endpoint(
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """Obtener SOLO las sesiones activas del usuario."""
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")

    print(f"🔍 [ACTIVE_SESSIONS] Usuario: {email} (ID: {user_id})")

    current_token = _extract_bearer_token(request)

    try:
        active_sessions = await get_active_sessions(user_id)
        print(f"📊 [ACTIVE_SESSIONS] Encontradas {len(active_sessions)} sesiones activas")

        if not active_sessions:
            return []

        result = []
        for session in active_sessions:
            is_current = False
            if current_token and session.get("session_token"):
                is_current = session["session_token"] == current_token

            last_activity = parse_iso_datetime(session.get("last_activity")) or datetime.now()
            created_at = parse_iso_datetime(session.get("created_at")) or datetime.now()

            device_name = session.get("device_model") or session.get("device_name", "Dispositivo desconocido")
            if session.get("device_brand") and session.get("device_brand") != "Desconocido":
                if session.get("device_brand") not in device_name:
                    device_name = f"{session.get('device_brand')} {device_name}"

            result.append(
                ActiveSessionResponse(
                    id=session["id"],
                    device_name=device_name,
                    device_type=session.get("device_type", "Unknown"),
                    browser=session.get("browser", "Unknown"),
                    os=session.get("os", "Unknown"),
                    ip_address=session.get("ip_address", "Unknown"),
                    location=session.get("location") or "Ubicación desconocida",
                    is_current=is_current,
                    last_activity=last_activity,
                    created_at=created_at,
                )
            )

        return result

    except Exception as e:
        print(f"❌ [ACTIVE_SESSIONS] Error: {e}")
        return []


@router.post("/create")
async def create_session_endpoint(
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """Crear una nueva sesión para el usuario actual."""
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")

    session = await create_user_session(request, user_id, email)

    if not session:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al crear la sesión",
        )

    return {"message": "Sesión creada correctamente", "session": session}


@router.post("/revoke-session/{session_id}")
async def revoke_specific_session(
    session_id: str,
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """Revocar una sesión específica por ID."""
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    client_info = get_client_info(request)

    print(f"🔒 [REVOKE_SESSION] {email} → {session_id}")

    success = await revoke_session(session_id, user_id)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sesión no encontrada o no se pudo revocar",
        )

    await log_activity(
        user_id=user_id,
        action="session_revoked_remotely",
        details={
            "session_id": session_id,
            "revoked_from_device": client_info["device_name"],
        },
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    return {"message": "Sesión revocada correctamente", "session_id": session_id}


@router.post("/revoke-current")
async def revoke_current_session(
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """Revocar la sesión asociada al token actual."""
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    client_info = get_client_info(request)
    current_token = _extract_bearer_token(request)

    if not current_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se pudo identificar la sesión actual",
        )

    supabase = get_supabase_admin()
    rows = (
        supabase.table("user_sessions")
        .select("id")
        .eq("user_id", user_id)
        .eq("session_token", current_token)
        .limit(1)
        .execute()
    )

    session_id = rows.data[0]["id"] if rows.data else None
    if not session_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sesión actual no encontrada",
        )

    success = await revoke_session(session_id, user_id)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No se pudo revocar la sesión actual",
        )

    await log_activity(
        user_id=user_id,
        action="current_session_revoked",
        details={"session_id": session_id, "device": client_info["device_name"]},
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    print(f"🔒 [REVOKE_CURRENT] {email} → {session_id}")
    return {"message": "Sesión actual revocada correctamente", "session_id": session_id}


@router.post("/revoke-all")
async def revoke_all_sessions(
    request: Request,
    include_current: bool = Query(default=False),
    clear_history: bool = Query(default=False),
    payload: Optional[RevokeAllRequest] = None,
    current_user: dict = Depends(get_current_user),
):
    """Revocar todas las sesiones (por defecto excepto la actual; opcionalmente incluye la actual y limpia historial)."""
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    client_info = get_client_info(request)
    current_token = _extract_bearer_token(request)

    effective_include_current = include_current or bool(payload and payload.include_current)
    effective_clear_history = clear_history or bool(payload and payload.clear_history)
    revoke_reason = "revoked_all" if effective_include_current else "user_revoked_others"

    print(
        f"🔒 [REVOKE_ALL] {email} (include_current={effective_include_current}, "
        f"clear_history={effective_clear_history}, reason={revoke_reason})"
    )

    revoked_count = await revoke_all_sessions_for_user(
        user_id=user_id,
        current_token=current_token,
        include_current=effective_include_current,
        reason=revoke_reason,
    )

    purged = None
    if effective_clear_history:
        purged = await purge_user_session_history(
            user_id=user_id,
            include_login_history=True,
            include_sessions=effective_include_current,
        )

    await log_activity(
        user_id=user_id,
        action="all_sessions_revoked",
        details={
            "revoked_count": revoked_count,
            "include_current": effective_include_current,
            "clear_history": effective_clear_history,
            "reason": revoke_reason,
            "purged": purged,
            "current_device": client_info["device_name"],
        },
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    return {
        "message": (
            f"Se cerraron {revoked_count} sesiones"
            if effective_include_current
            else f"Se cerraron {revoked_count} sesiones en otros dispositivos"
        ),
        "revoked_count": revoked_count,
        "include_current": effective_include_current,
        "reason": revoke_reason,
        "history_cleared": purged,
    }


@router.delete("/history")
async def clear_session_history(
    include_login_history: bool = Query(default=True),
    include_sessions: bool = Query(default=False),
    current_user: dict = Depends(get_current_user),
):
    """Eliminar historial de inicios de sesión sin cerrar la sesión activa (salvo que include_sessions=True)."""
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")

    print(
        f"🗑️ [CLEAR_HISTORY] {email} "
        f"(include_login_history={include_login_history}, include_sessions={include_sessions})"
    )

    purged = await purge_user_session_history(
        user_id=user_id,
        include_login_history=include_login_history,
        include_sessions=include_sessions,
    )

    return {
        "message": "Historial eliminado correctamente",
        "deleted": purged,
    }


@router.post("/update-activity")
async def update_activity_endpoint(
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """Actualizar la última actividad de la sesión actual."""
    user_id = current_user.get("sub") or current_user.get("id")
    current_token = _extract_bearer_token(request)

    if not current_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se pudo identificar la sesión actual",
        )

    success = await update_session_activity(user_id, current_token)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sesión no encontrada",
        )

    return {
        "message": "Actividad actualizada",
        "new_last_activity": utcnow().isoformat(),
    }


@router.get("/check-timeout", response_model=TimeoutCheckResponse)
async def check_timeout_endpoint(
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """Verificar si la sesión actual ha expirado por inactividad o revocación."""
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    current_token = _extract_bearer_token(request)

    if not current_token:
        return TimeoutCheckResponse(
            is_expired=True,
            is_revoked=True,
            minutes_remaining=0,
            seconds_remaining=0,
            show_warning=False,
            last_activity=None,
            reason="not_found",
        )

    result = await check_session_timeout(user_id, current_token)
    is_expired = bool(result.get("is_expired"))
    is_revoked = bool(result.get("is_revoked"))
    normalized_reason = _normalize_timeout_reason(result.get("reason"), is_revoked)

    print(f"⏰ [CHECK_TIMEOUT] {email}")
    print(f"   - is_expired: {is_expired}")
    print(f"   - minutes_remaining: {result.get('minutes_remaining')}")
    print(f"   - show_warning: {result.get('show_warning')}")
    print(f"   - reason: {normalized_reason}")

    if is_expired and normalized_reason != "not_found":
        await revoke_expired_session(user_id, current_token)
        print(f"⚠️ [CHECK_TIMEOUT] Sesión revocada por: {normalized_reason}")

    return TimeoutCheckResponse(
        is_expired=is_expired,
        is_revoked=is_revoked,
        minutes_remaining=result.get("minutes_remaining", 0),
        seconds_remaining=result.get("seconds_remaining", 0),
        show_warning=result.get("show_warning", False),
        last_activity=result.get("last_activity"),
        reason=normalized_reason,
    )


@router.post("/extend-session", response_model=ExtendSessionResponse)
async def extend_session_endpoint(
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """Extender la sesión actual."""
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    current_token = _extract_bearer_token(request)

    if not current_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se pudo identificar la sesión actual",
        )

    success = await update_session_activity(user_id, current_token)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sesión no encontrada",
        )

    new_last_activity = utcnow().isoformat()

    print(f"✅ [EXTEND_SESSION] {email} — {new_last_activity}")

    return ExtendSessionResponse(
        message="Sesión extendida correctamente",
        extended=True,
        timeout_minutes=SESSION_TIMEOUT_MINUTES,
        new_last_activity=new_last_activity,
    )


@router.get("/config")
async def get_config_endpoint(
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """Obtener la configuración actual de sesiones."""
    return get_session_config()


# ============================================
# ENDPOINTS DE HISTORIAL
# ============================================

@router.get("/activity", response_model=List[ActivityLogResponse])
async def get_activity_log(
    limit: int = 50,
    offset: int = 0,
    action_filter: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """Historial de actividad del usuario."""
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")

    print(f"📋 [GET_ACTIVITY] {email}")

    supabase = get_supabase_admin()

    try:
        query = (
            supabase.table("activity_log")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(min(limit, 100))
            .offset(offset)
        )

        if action_filter:
            query = query.eq("action", action_filter)

        response = query.execute()

        activities = []
        for act in response.data:
            created_at = parse_iso_datetime(act.get("created_at")) or datetime.now()

            activities.append(
                ActivityLogResponse(
                    id=act["id"],
                    action=act["action"],
                    details=act.get("details"),
                    ip_address=act.get("ip_address"),
                    location=act.get("location") or "Ubicación desconocida",
                    status=act.get("status", "success"),
                    created_at=created_at,
                )
            )

        return activities

    except Exception as e:
        print(f"❌ [GET_ACTIVITY] Error: {e}")
        return []


@router.get("/login-history", response_model=List[LoginHistoryResponse])
async def get_login_history(
    limit: int = 50,
    offset: int = 0,
    current_user: dict = Depends(get_current_user),
):
    """Historial de inicios de sesión."""
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")

    print(f"📋 [GET_LOGIN_HISTORY] {email}")

    supabase = get_supabase_admin()

    try:
        response = (
            supabase.table("login_history")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(min(limit, 100))
            .offset(offset)
            .execute()
        )

        history = []
        for item in response.data:
            created_at = parse_iso_datetime(item.get("created_at")) or datetime.now()

            device_name = item.get("device_model") or item.get("device_name", "Desconocido")
            if item.get("device_brand") and item.get("device_brand") != "Desconocido":
                if item.get("device_brand") not in device_name:
                    device_name = f"{item.get('device_brand')} {device_name}"

            history.append(
                LoginHistoryResponse(
                    id=item["id"],
                    login_type=item["login_type"],
                    ip_address=item.get("ip_address"),
                    device_name=device_name,
                    device_type=item.get("device_type"),
                    browser=item.get("browser"),
                    os=item.get("os"),
                    location=item.get("location") or "Ubicación desconocida",
                    status=item.get("status", "success"),
                    created_at=created_at,
                )
            )

        print(f"✅ [GET_LOGIN_HISTORY] {len(history)} registros")
        return history

    except Exception as e:
        print(f"❌ [GET_LOGIN_HISTORY] Error: {e}")
        return []


@router.get("/security-changes", response_model=List[SecurityChangeResponse])
async def get_security_changes(
    limit: int = 50,
    offset: int = 0,
    change_type_filter: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
):
    """Historial de cambios de seguridad."""
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")

    print(f"📋 [GET_SECURITY_CHANGES] {email}")

    supabase = get_supabase_admin()

    try:
        query = (
            supabase.table("security_changes")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(min(limit, 100))
            .offset(offset)
        )

        if change_type_filter:
            query = query.eq("change_type", change_type_filter)

        response = query.execute()

        changes = []
        for item in response.data:
            created_at = parse_iso_datetime(item.get("created_at")) or datetime.now()

            changes.append(
                SecurityChangeResponse(
                    id=item["id"],
                    change_type=item["change_type"],
                    old_value=item.get("old_value"),
                    new_value=item.get("new_value"),
                    ip_address=item.get("ip_address"),
                    location=item.get("location") or "Ubicación desconocida",
                    status=item.get("status", "success"),
                    created_at=created_at,
                )
            )

        return changes

    except Exception as e:
        print(f"❌ [GET_SECURITY_CHANGES] Error: {e}")
        return []


@router.get("/security-stats")
async def get_security_stats(current_user: dict = Depends(get_current_user)):
    """Estadísticas de seguridad del usuario."""
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")

    print(f"📊 [SECURITY_STATS] {email}")

    supabase = get_supabase_admin()

    try:
        login_count = (
            supabase.table("login_history")
            .select("id", count="exact")
            .eq("user_id", user_id)
            .execute()
        )
        total_logins = login_count.count if hasattr(login_count, "count") else 0

        devices = (
            supabase.table("login_history")
            .select("device_type, os")
            .eq("user_id", user_id)
            .execute()
        )

        unique_device_keys = set()
        for d in devices.data or []:
            device_type = d.get("device_type", "unknown")
            os_name = d.get("os", "unknown")
            unique_device_keys.add(f"{device_type}|{os_name}")
        unique_devices = len(unique_device_keys)

        last_login_data = (
            supabase.table("login_history")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )

        last_login = None
        if last_login_data.data:
            last_login_item = last_login_data.data[0]
            device_name = last_login_item.get("device_model") or last_login_item.get("device_name", "Desconocido")
            device_brand = last_login_item.get("device_brand", "")
            if device_brand and device_brand != "Desconocido" and device_brand not in device_name:
                device_display = f"{device_brand} {device_name}"
            else:
                device_display = device_name

            last_login = {
                "date": last_login_item.get("created_at"),
                "device": device_display,
                "ip": last_login_item.get("ip_address"),
            }

        passkey_response = (
            supabase.table("passkeys")
            .select("id", count="exact")
            .eq("user_id", user_id)
            .execute()
        )
        has_webauthn_passkey = (
            (passkey_response.count or 0) > 0
            if hasattr(passkey_response, "count")
            else False
        )

        has_biometric_credential = False
        try:
            biometric_response = (
                supabase.table("biometric_credentials")
                .select("id")
                .eq("user_id", user_id)
                .eq("is_active", True)
                .is_("revoked_at", "null")
                .limit(1)
                .execute()
            )
            has_biometric_credential = bool(biometric_response.data)
        except Exception as bio_err:
            print(f"⚠️ [SECURITY_STATS] Biometría no consultable: {bio_err}")

        has_passkey = has_webauthn_passkey or has_biometric_credential

        profile_response = (
            supabase.table("profiles")
            .select("two_factor_enabled")
            .eq("id", user_id)
            .execute()
        )
        two_factor_enabled = False
        if profile_response.data:
            two_factor_enabled = bool(profile_response.data[0].get("two_factor_enabled", False))

        security_score = 40
        if total_logins > 0:
            security_score += 10
        if unique_devices == 1:
            security_score += 25
        elif unique_devices == 2:
            security_score += 15
        elif unique_devices <= 5:
            security_score += 5
        if two_factor_enabled:
            security_score += 30
        if has_passkey:
            security_score += 20
        security_score = min(security_score, 100)

        recommendations = []
        if not two_factor_enabled:
            recommendations.append("Activa la autenticación de dos factores (2FA) para mayor seguridad")
        if not has_passkey:
            recommendations.append("Registra una passkey para iniciar sesión sin contraseña")
        if unique_devices > 3:
            recommendations.append("Revisa tus sesiones activas y cierra las que no reconozcas")
        if total_logins == 0:
            recommendations.append("Inicia sesión para comenzar a registrar tu actividad")

        return {
            "total_logins": total_logins,
            "unique_devices": unique_devices,
            "last_login": last_login,
            "security_score": security_score,
            "recommendations": recommendations,
            "has_passkey": has_passkey,
            "has_biometric": has_biometric_credential,
        }

    except Exception as e:
        print(f"❌ [SECURITY_STATS] Error: {e}")
        return {
            "total_logins": 0,
            "unique_devices": 0,
            "last_login": None,
            "security_score": 0,
            "recommendations": ["No se pudieron cargar las estadísticas de seguridad"],
            "has_passkey": False,
            "has_biometric": False,
        }


# ============================================
# PRINT DE DEPURACIÓN
# ============================================

print(f"✅ [sessions.py] Router creado con prefix: {router.prefix}")
print(f"   Rutas definidas: {len(router.routes)}")
for route in router.routes:
    if hasattr(route, "path"):
        print(f"   - {route.path}")