# backend/app/utils/session_utils.py
"""
Utilidades para el manejo de sesiones de usuario.

Este módulo proporciona funciones para:
1. Single Session: Asegurar que solo haya una sesión activa por usuario
2. Inactivity Timeout: Detectar y cerrar sesiones inactivas

Cambios v3.1.3 (fix datetime parsing):
- ✅ Todas las fechas se parsean con parse_iso_datetime (robusto)
- ✅ Comparaciones siempre en UTC naive (evita tz mismatch)
- ✅ Corregido bug que impedía detectar timeout por inactividad

Autor: Equipo Flutter Play
Versión: 2.8.0
"""

from datetime import datetime, timedelta
from typing import Optional, Dict, Any, List

from ..database import get_supabase_admin
from .datetime_utils import parse_iso_datetime, to_utc_naive, utcnow


# ============================================
# CONFIGURACIÓN
# ============================================

# Tiempo de inactividad en minutos antes de cerrar sesión
SESSION_TIMEOUT_MINUTES = 30

# Tiempo antes de expirar para mostrar advertencia (en minutos)
SESSION_WARNING_MINUTES = 2

# Tiempo máximo de vida de una sesión (en días)
SESSION_MAX_LIFETIME_DAYS = 30

# Intervalo de verificación recomendado para el frontend (en segundos)
SESSION_CHECK_INTERVAL_SECONDS = 60


# ============================================
# FUNCIONES DE ACTIVIDAD
# ============================================

async def update_session_activity(user_id: str, session_token: str) -> bool:
    """
    Actualiza la última actividad de una sesión.

    Llamada desde el frontend en cada interacción del usuario
    (mouse, teclado, scroll, etc.) para mantener la sesión activa.
    """
    try:
        supabase_admin = get_supabase_admin()

        result = supabase_admin.table("user_sessions")\
            .update({
                "last_activity": utcnow().isoformat(),
            })\
            .eq("user_id", user_id)\
            .eq("session_token", session_token)\
            .execute()

        if result.data:
            print(f"✅ [SESSION] Actividad actualizada para usuario {user_id[:8]}...")
            return True

        print(f"⚠️ [SESSION] No se encontró sesión para actualizar actividad")
        return False

    except Exception as e:
        print(f"❌ [SESSION] Error actualizando actividad: {e}")
        import traceback
        traceback.print_exc()
        return False


async def check_session_timeout(user_id: str, session_token: str) -> Dict[str, Any]:
    """
    Verifica si una sesión ha expirado por inactividad.

    Verifica:
    1. Si la sesión existe
    2. Si fue revocada (por otro login)
    3. Si ya no es la sesión actual
    4. Si excedió el tiempo de vida máximo
    5. Si expiró por inactividad

    Args:
        user_id: ID del usuario
        session_token: Token de la sesión actual

    Returns:
        dict: {
            "is_expired": bool,
            "is_revoked": bool,
            "minutes_remaining": float,
            "seconds_remaining": int,
            "show_warning": bool,
            "last_activity": str,
            "reason": str  # "timeout", "revoked", "not_found", "lifetime", None
        }
    """
    try:
        supabase_admin = get_supabase_admin()

        response = supabase_admin.table("user_sessions")\
            .select("last_activity, is_current, revoked_at, created_at")\
            .eq("user_id", user_id)\
            .eq("session_token", session_token)\
            .execute()

        # ✅ Si no existe la sesión, está expirada
        if not response.data:
            print(f"⚠️ [SESSION] Sesión no encontrada para usuario {user_id[:8]}...")
            return {
                "is_expired": True,
                "is_revoked": False,
                "minutes_remaining": 0,
                "seconds_remaining": 0,
                "show_warning": False,
                "last_activity": None,
                "reason": "not_found",
            }

        session = response.data[0]

        # ✅ Si la sesión fue revocada (por otro login)
        if session.get("revoked_at"):
            print(f"⚠️ [SESSION] Sesión revocada para usuario {user_id[:8]}...")
            return {
                "is_expired": True,
                "is_revoked": True,
                "minutes_remaining": 0,
                "seconds_remaining": 0,
                "show_warning": False,
                "last_activity": session.get("last_activity"),
                "reason": "revoked",
            }

        # ✅ Si la sesión ya no es la actual (fue reemplazada)
        if not session.get("is_current", True):
            print(f"⚠️ [SESSION] Sesión ya no es la actual para usuario {user_id[:8]}...")
            return {
                "is_expired": True,
                "is_revoked": True,
                "minutes_remaining": 0,
                "seconds_remaining": 0,
                "show_warning": False,
                "last_activity": session.get("last_activity"),
                "reason": "revoked",
            }

        # ✅ Verificar tiempo de vida máximo
        created_at = to_utc_naive(parse_iso_datetime(session.get("created_at")))
        if created_at:
            lifetime = (utcnow() - created_at).days
            if lifetime > SESSION_MAX_LIFETIME_DAYS:
                print(f"⚠️ [SESSION] Sesión expirada por tiempo de vida ({lifetime} días)")
                return {
                    "is_expired": True,
                    "is_revoked": False,
                    "minutes_remaining": 0,
                    "seconds_remaining": 0,
                    "show_warning": False,
                    "last_activity": session.get("last_activity"),
                    "reason": "lifetime",
                }

        # ✅ Calcular tiempo desde la última actividad
        last_activity_str = session.get("last_activity")
        last_activity = to_utc_naive(parse_iso_datetime(last_activity_str))

        if not last_activity:
            # Si no hay última actividad, usar created_at o now
            last_activity = created_at or utcnow()

        time_since_activity = (utcnow() - last_activity).total_seconds()
        minutes_since = time_since_activity / 60
        seconds_remaining = max(0, int(SESSION_TIMEOUT_MINUTES * 60 - time_since_activity))
        minutes_remaining = seconds_remaining / 60

        # ✅ Verificar si expiró por inactividad
        if minutes_since >= SESSION_TIMEOUT_MINUTES:
            print(f"⚠️ [SESSION] Sesión expirada por inactividad ({minutes_since:.1f} min)")
            return {
                "is_expired": True,
                "is_revoked": False,
                "minutes_remaining": 0,
                "seconds_remaining": 0,
                "show_warning": False,
                "last_activity": last_activity_str,
                "reason": "timeout",
            }

        # ✅ Mostrar advertencia si queda poco tiempo
        show_warning = minutes_remaining <= SESSION_WARNING_MINUTES

        return {
            "is_expired": False,
            "is_revoked": False,
            "minutes_remaining": round(minutes_remaining, 1),
            "seconds_remaining": seconds_remaining,
            "show_warning": show_warning,
            "last_activity": last_activity_str,
            "reason": None,
        }

    except Exception as e:
        print(f"❌ [SESSION] Error verificando timeout: {e}")
        import traceback
        traceback.print_exc()

        # En caso de error, NO cerrar la sesión (fail-safe)
        return {
            "is_expired": False,
            "is_revoked": False,
            "minutes_remaining": SESSION_TIMEOUT_MINUTES,
            "seconds_remaining": SESSION_TIMEOUT_MINUTES * 60,
            "show_warning": False,
            "last_activity": None,
            "reason": None,
        }


# ============================================
# FUNCIONES DE REVOCACIÓN
# ============================================

async def revoke_session(session_id: str, user_id: str) -> bool:
    """Revoca una sesión específica por su ID."""
    try:
        supabase_admin = get_supabase_admin()

        result = supabase_admin.table("user_sessions")\
            .update({
                "is_current": False,
                "revoked_at": utcnow().isoformat(),
            })\
            .eq("id", session_id)\
            .eq("user_id", user_id)\
            .execute()

        if result.data:
            print(f"✅ [SESSION] Sesión {session_id[:8]}... revocada")
            return True

        print(f"⚠️ [SESSION] No se encontró sesión para revocar")
        return False

    except Exception as e:
        print(f"❌ [SESSION] Error revocando sesión: {e}")
        return False


async def revoke_session_by_token(session_token: str, reason: str = "manual") -> bool:
    """Revoca una sesión por su token."""
    try:
        supabase_admin = get_supabase_admin()

        result = supabase_admin.table("user_sessions")\
            .update({
                "is_current": False,
                "revoked_at": utcnow().isoformat(),
            })\
            .eq("session_token", session_token)\
            .execute()

        if result.data:
            print(f"✅ [SESSION] Sesión revocada (razón: {reason})")
            return True

        return False

    except Exception as e:
        print(f"❌ [SESSION] Error revocando sesión: {e}")
        return False


async def revoke_all_user_sessions(
    user_id: str,
    except_token: Optional[str] = None,
    reason: str = "new_login",
) -> int:
    """
    Revoca TODAS las sesiones activas de un usuario.

    Usos:
    1. Single Session: al iniciar sesión en nuevo dispositivo
    2. Logout global: al cerrar sesión en todos los dispositivos

    Returns:
        int: Número de sesiones revocadas
    """
    try:
        supabase_admin = get_supabase_admin()

        query = supabase_admin.table("user_sessions")\
            .select("id, session_token, device_name")\
            .eq("user_id", user_id)\
            .eq("is_current", True)

        response = query.execute()

        if not response.data:
            print(f"ℹ️ [SESSION] No hay sesiones activas para revocar")
            return 0

        revoked_count = 0

        for session in response.data:
            if except_token and session.get("session_token") == except_token:
                continue

            result = supabase_admin.table("user_sessions")\
                .update({
                    "is_current": False,
                    "revoked_at": utcnow().isoformat(),
                })\
                .eq("id", session["id"])\
                .execute()

            if result.data:
                revoked_count += 1
                print(f"✅ [SESSION] Revocada: {session.get('device_name', 'Desconocido')}")

        print(f"✅ [SESSION] Total revocadas: {revoked_count} (razón: {reason})")
        return revoked_count

    except Exception as e:
        print(f"❌ [SESSION] Error revocando sesiones: {e}")
        import traceback
        traceback.print_exc()
        return 0


async def revoke_expired_session(user_id: str, session_token: str) -> bool:
    """Revoca una sesión por inactividad."""
    try:
        supabase_admin = get_supabase_admin()

        result = supabase_admin.table("user_sessions")\
            .update({
                "is_current": False,
                "revoked_at": utcnow().isoformat(),
            })\
            .eq("user_id", user_id)\
            .eq("session_token", session_token)\
            .execute()

        if result.data:
            print(f"✅ [SESSION] Sesión expirada revocada para usuario {user_id[:8]}...")
            return True

        return False

    except Exception as e:
        print(f"❌ [SESSION] Error revocando sesión expirada: {e}")
        return False


# ============================================
# FUNCIONES DE VERIFICACIÓN
# ============================================

async def get_active_sessions(user_id: str) -> List[Dict[str, Any]]:
    """Obtiene todas las sesiones activas de un usuario."""
    try:
        supabase_admin = get_supabase_admin()

        response = supabase_admin.table("user_sessions")\
            .select("id, device_name, device_type, device_brand, device_model, browser, os, ip_address, last_activity, created_at")\
            .eq("user_id", user_id)\
            .eq("is_current", True)\
            .order("last_activity", desc=True)\
            .execute()

        return response.data if response.data else []

    except Exception as e:
        print(f"❌ [SESSION] Error obteniendo sesiones activas: {e}")
        return []


async def has_active_sessions(user_id: str, except_token: Optional[str] = None) -> bool:
    """Verifica si un usuario tiene sesiones activas."""
    try:
        sessions = await get_active_sessions(user_id)

        if not sessions:
            return False

        if except_token:
            other_sessions = [
                s for s in sessions
                if s.get("session_token") != except_token
            ]
            return len(other_sessions) > 0

        return len(sessions) > 0

    except Exception as e:
        print(f"❌ [SESSION] Error verificando sesiones activas: {e}")
        return False


async def get_session_by_token(user_id: str, session_token: str) -> Optional[Dict[str, Any]]:
    """Obtiene una sesión específica por su token."""
    try:
        supabase_admin = get_supabase_admin()

        response = supabase_admin.table("user_sessions")\
            .select("*")\
            .eq("user_id", user_id)\
            .eq("session_token", session_token)\
            .execute()

        return response.data[0] if response.data else None

    except Exception as e:
        print(f"❌ [SESSION] Error obteniendo sesión: {e}")
        return None


# ============================================
# FUNCIONES DE UTILIDAD
# ============================================

def get_session_config() -> Dict[str, Any]:
    """Obtiene la configuración actual de sesiones."""
    return {
        "timeout_minutes": SESSION_TIMEOUT_MINUTES,
        "warning_minutes": SESSION_WARNING_MINUTES,
        "max_lifetime_days": SESSION_MAX_LIFETIME_DAYS,
        "check_interval_seconds": SESSION_CHECK_INTERVAL_SECONDS,
    }


# ============================================
# PRINT DE INICIALIZACIÓN
# ============================================

print("✅ [session_utils.py] Módulo cargado correctamente")
print(f"   - Timeout: {SESSION_TIMEOUT_MINUTES} minutos")
print(f"   - Advertencia: {SESSION_WARNING_MINUTES} minutos antes")
print(f"   - Vida máxima: {SESSION_MAX_LIFETIME_DAYS} días")
print(f"   - Intervalo de verificación: {SESSION_CHECK_INTERVAL_SECONDS}s")