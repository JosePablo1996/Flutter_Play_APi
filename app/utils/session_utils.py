# app/utils/session_utils.py
"""
Utilidades para el manejo de sesiones de usuario.

Este módulo proporciona funciones para:
1. Single Session: Asegurar que solo haya una sesión activa por usuario
2. Inactivity Timeout: Detectar y cerrar sesiones inactivas

Autor: Equipo Flutter Play
Versión: 2.7.0
"""

from datetime import datetime, timedelta
from typing import Optional, Dict, Any, List

from ..database import get_supabase_admin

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
    
    Esta función es llamada desde el frontend en cada interacción
    del usuario (mouse, teclado, scroll, etc.) para mantener la
    sesión activa.
    
    Args:
        user_id: ID del usuario
        session_token: Token de la sesión actual
        
    Returns:
        bool: True si se actualizó correctamente, False si hubo error
    """
    try:
        supabase_admin = get_supabase_admin()
        
        result = supabase_admin.table("user_sessions")\
            .update({
                "last_activity": datetime.utcnow().isoformat()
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
        print(f"❌ [SESSION] Error actualizando actividad: {str(e)}")
        import traceback
        traceback.print_exc()
        return False


async def check_session_timeout(user_id: str, session_token: str) -> Dict[str, Any]:
    """
    Verifica si una sesión ha expirado por inactividad.
    
    Esta función verifica:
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
                "reason": "not_found"
            }
        
        session = response.data[0]
        
        # ✅ Si la sesión fue revocada (por otro login), está expirada
        if session.get("revoked_at"):
            print(f"⚠️ [SESSION] Sesión revocada para usuario {user_id[:8]}...")
            return {
                "is_expired": True,
                "is_revoked": True,
                "minutes_remaining": 0,
                "seconds_remaining": 0,
                "show_warning": False,
                "last_activity": session.get("last_activity"),
                "reason": "revoked"
            }
        
        # ✅ Si la sesión ya no es la actual (fue reemplazada), está expirada
        if not session.get("is_current", True):
            print(f"⚠️ [SESSION] Sesión ya no es la actual para usuario {user_id[:8]}...")
            return {
                "is_expired": True,
                "is_revoked": True,
                "minutes_remaining": 0,
                "seconds_remaining": 0,
                "show_warning": False,
                "last_activity": session.get("last_activity"),
                "reason": "revoked"
            }
        
        # ✅ Verificar tiempo de vida máximo
        created_at_str = session.get("created_at")
        if created_at_str:
            created_at = datetime.fromisoformat(created_at_str.replace("+00", "").replace("Z", ""))
            lifetime = (datetime.utcnow() - created_at).days
            if lifetime > SESSION_MAX_LIFETIME_DAYS:
                print(f"⚠️ [SESSION] Sesión expirada por tiempo de vida ({lifetime} días)")
                return {
                    "is_expired": True,
                    "is_revoked": False,
                    "minutes_remaining": 0,
                    "seconds_remaining": 0,
                    "show_warning": False,
                    "last_activity": session.get("last_activity"),
                    "reason": "lifetime"
                }
        
        # ✅ Calcular tiempo desde la última actividad
        last_activity_str = session.get("last_activity")
        if not last_activity_str:
            # Si no hay última actividad, usar created_at
            if created_at_str:
                last_activity = datetime.fromisoformat(created_at_str.replace("+00", "").replace("Z", ""))
            else:
                last_activity = datetime.utcnow()
        else:
            last_activity = datetime.fromisoformat(last_activity_str.replace("+00", "").replace("Z", ""))
        
        time_since_activity = (datetime.utcnow() - last_activity).total_seconds()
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
                "reason": "timeout"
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
            "reason": None
        }
        
    except Exception as e:
        print(f"❌ [SESSION] Error verificando timeout: {str(e)}")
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
            "reason": None
        }


# ============================================
# FUNCIONES DE REVOCACIÓN
# ============================================

async def revoke_session(session_id: str, user_id: str) -> bool:
    """
    Revoca una sesión específica por su ID.
    
    Args:
        session_id: ID de la sesión a revocar
        user_id: ID del usuario (para verificar propiedad)
        
    Returns:
        bool: True si se revocó correctamente
    """
    try:
        supabase_admin = get_supabase_admin()
        
        result = supabase_admin.table("user_sessions")\
            .update({
                "is_current": False,
                "revoked_at": datetime.utcnow().isoformat()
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
        print(f"❌ [SESSION] Error revocando sesión: {str(e)}")
        return False


async def revoke_session_by_token(session_token: str, reason: str = "manual") -> bool:
    """
    Revoca una sesión por su token.
    
    Args:
        session_token: Token de la sesión
        reason: Razón de la revocación (manual, new_login, expired, etc.)
        
    Returns:
        bool: True si se revocó correctamente
    """
    try:
        supabase_admin = get_supabase_admin()
        
        result = supabase_admin.table("user_sessions")\
            .update({
                "is_current": False,
                "revoked_at": datetime.utcnow().isoformat()
            })\
            .eq("session_token", session_token)\
            .execute()
        
        if result.data:
            print(f"✅ [SESSION] Sesión revocada (razón: {reason})")
            return True
        
        return False
        
    except Exception as e:
        print(f"❌ [SESSION] Error revocando sesión: {str(e)}")
        return False


async def revoke_all_user_sessions(
    user_id: str, 
    except_token: Optional[str] = None,
    reason: str = "new_login"
) -> int:
    """
    Revoca TODAS las sesiones activas de un usuario.
    
    Esta función se usa para:
    1. Single Session: Al iniciar sesión en un nuevo dispositivo
    2. Logout global: Al cerrar sesión en todos los dispositivos
    
    Args:
        user_id: ID del usuario
        except_token: Token de sesión a EXCLUIR (ej: la sesión actual)
        reason: Razón de la revocación
        
    Returns:
        int: Número de sesiones revocadas
    """
    try:
        supabase_admin = get_supabase_admin()
        
        # Obtener todas las sesiones activas del usuario
        query = supabase_admin.table("user_sessions")\
            .select("id, session_token, device_name")\
            .eq("user_id", user_id)\
            .eq("is_current", True)
        
        response = query.execute()
        
        if not response.data:
            print(f"ℹ️ [SESSION] No hay sesiones activas para revocar")
            return 0
        
        revoked_count = 0
        revoked_devices = []
        
        for session in response.data:
            # ✅ Saltar la sesión actual si se especificó
            if except_token and session.get("session_token") == except_token:
                continue
            
            # Revocar sesión
            result = supabase_admin.table("user_sessions")\
                .update({
                    "is_current": False,
                    "revoked_at": datetime.utcnow().isoformat()
                })\
                .eq("id", session["id"])\
                .execute()
            
            if result.data:
                revoked_count += 1
                revoked_devices.append(session.get("device_name", "Dispositivo desconocido"))
                print(f"✅ [SESSION] Revocada: {session.get('device_name', 'Desconocido')}")
        
        print(f"✅ [SESSION] Total revocadas: {revoked_count} (razón: {reason})")
        return revoked_count
        
    except Exception as e:
        print(f"❌ [SESSION] Error revocando sesiones: {str(e)}")
        import traceback
        traceback.print_exc()
        return 0


async def revoke_expired_session(user_id: str, session_token: str) -> bool:
    """
    Revoca una sesión por inactividad.
    
    Args:
        user_id: ID del usuario
        session_token: Token de la sesión
        
    Returns:
        bool: True si se revocó correctamente
    """
    try:
        supabase_admin = get_supabase_admin()
        
        result = supabase_admin.table("user_sessions")\
            .update({
                "is_current": False,
                "revoked_at": datetime.utcnow().isoformat()
            })\
            .eq("user_id", user_id)\
            .eq("session_token", session_token)\
            .execute()
        
        if result.data:
            print(f"✅ [SESSION] Sesión expirada revocada para usuario {user_id[:8]}...")
            return True
        
        return False
        
    except Exception as e:
        print(f"❌ [SESSION] Error revocando sesión expirada: {str(e)}")
        return False


# ============================================
# FUNCIONES DE VERIFICACIÓN
# ============================================

async def get_active_sessions(user_id: str) -> List[Dict[str, Any]]:
    """
    Obtiene todas las sesiones activas de un usuario.
    
    Args:
        user_id: ID del usuario
        
    Returns:
        list: Lista de sesiones activas
    """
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
        print(f"❌ [SESSION] Error obteniendo sesiones activas: {str(e)}")
        return []


async def has_active_sessions(user_id: str, except_token: Optional[str] = None) -> bool:
    """
    Verifica si un usuario tiene sesiones activas.
    
    Args:
        user_id: ID del usuario
        except_token: Token a excluir de la verificación
        
    Returns:
        bool: True si hay sesiones activas (excluyendo el token)
    """
    try:
        sessions = await get_active_sessions(user_id)
        
        if not sessions:
            return False
        
        if except_token:
            # Contar sesiones activas que NO sean el token actual
            other_sessions = [
                s for s in sessions 
                if s.get("session_token") != except_token
            ]
            return len(other_sessions) > 0
        
        return len(sessions) > 0
        
    except Exception as e:
        print(f"❌ [SESSION] Error verificando sesiones activas: {str(e)}")
        return False


async def get_session_by_token(user_id: str, session_token: str) -> Optional[Dict[str, Any]]:
    """
    Obtiene una sesión específica por su token.
    
    Args:
        user_id: ID del usuario
        session_token: Token de la sesión
        
    Returns:
        dict: Datos de la sesión o None
    """
    try:
        supabase_admin = get_supabase_admin()
        
        response = supabase_admin.table("user_sessions")\
            .select("*")\
            .eq("user_id", user_id)\
            .eq("session_token", session_token)\
            .execute()
        
        return response.data[0] if response.data else None
        
    except Exception as e:
        print(f"❌ [SESSION] Error obteniendo sesión: {str(e)}")
        return None


# ============================================
# FUNCIONES DE UTILIDAD
# ============================================

def get_session_config() -> Dict[str, Any]:
    """
    Obtiene la configuración actual de sesiones.
    
    Returns:
        dict: Configuración de sesiones
    """
    return {
        "timeout_minutes": SESSION_TIMEOUT_MINUTES,
        "warning_minutes": SESSION_WARNING_MINUTES,
        "max_lifetime_days": SESSION_MAX_LIFETIME_DAYS,
        "check_interval_seconds": SESSION_CHECK_INTERVAL_SECONDS
    }


# ============================================
# PRINT DE INICIALIZACIÓN
# ============================================

print("✅ [session_utils.py] Módulo cargado correctamente")
print(f"   - Timeout: {SESSION_TIMEOUT_MINUTES} minutos")
print(f"   - Advertencia: {SESSION_WARNING_MINUTES} minutos antes")
print(f"   - Vida máxima: {SESSION_MAX_LIFETIME_DAYS} días")
print(f"   - Intervalo de verificación: {SESSION_CHECK_INTERVAL_SECONDS}s")