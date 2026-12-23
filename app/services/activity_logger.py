# backend/app/services/activity_logger.py
"""
Logger centralizado de actividad, historial de login y cambios de seguridad.

Antes:
- `log_activity`, `log_login_history`, `log_security_change` estaban DUPLICADOS
  en auth.py, sessions.py, two_factor.py y webauthn.py (~300 líneas x 4 = 1200).

Ahora:
- Un solo módulo. Cambios en un solo lugar.

Uso:
    from ..services.activity_logger import (
        log_activity,
        log_login_history,
        log_security_change,
    )

    await log_activity(user_id=..., action="login", ...)
    await log_login_history(user_id=..., email=..., login_type="password", ...)
    await log_security_change(user_id=..., change_type="2fa_enable", ...)

Autor: Equipo Flutter Play
Versión: 1.0.1
"""

from datetime import datetime
import os
from typing import Optional

from ..database import get_supabase_admin
from ..services.email_service import EmailService
from ..utils.datetime_utils import utcnow


# ============================================
# LOG DE ACTIVIDAD GENERAL
# ============================================

async def log_activity(
    user_id: str,
    action: str,
    details: Optional[dict] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    location: Optional[str] = None,
    status: str = "success",
) -> Optional[dict]:
    """
    Registra una actividad del usuario en `activity_log`.
    """
    try:
        supabase_admin = get_supabase_admin()
        result = supabase_admin.table("activity_log").insert({
            "user_id": user_id,
            "action": action,
            "details": details or {},
            "ip_address": ip_address,
            "user_agent": user_agent,
            "location": location or "Ubicación desconocida",
            "status": status,
            "created_at": utcnow().isoformat(),
        }).execute()

        print(f"✅ [ACTIVITY] {action} para {user_id[:8]}...")
        return result.data[0] if result.data else None

    except Exception as e:
        print(f"⚠️ [ACTIVITY] Error: {e}")
        return None


# ============================================
# HISTORIAL DE LOGIN
# ============================================

async def log_login_history(
    user_id: str,
    email: str,
    login_type: str,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    device_info: Optional[dict] = None,
    location: Optional[str] = None,
    status: str = "success",
) -> Optional[dict]:
    """
    Registra un intento de login en `login_history`.
    """
    try:
        supabase_admin = get_supabase_admin()

        row = {
            "user_id": user_id,
            "email": email,
            "login_type": login_type,
            "ip_address": ip_address,
            "user_agent": user_agent,
            "location": location or "Ubicación desconocida",
            "status": status,
            "created_at": utcnow().isoformat(),
        }

        if device_info:
            row["device_name"] = device_info.get("device_name")
            row["device_type"] = device_info.get("device_type")
            row["browser"] = device_info.get("browser")
            row["os"] = device_info.get("os")
            row["device_brand"] = device_info.get("device_brand")
            row["device_model"] = device_info.get("device_model")
            row["device_fingerprint"] = device_info.get("device_fingerprint")

        result = supabase_admin.table("login_history").insert(row).execute()

        print(f"✅ [LOGIN_HISTORY] {login_type} para {email}")
        return result.data[0] if result.data else None

    except Exception as e:
        print(f"⚠️ [LOGIN_HISTORY] Error: {e}")
        return None


# ============================================
# CAMBIOS DE SEGURIDAD
# ============================================

async def log_security_change(
    user_id: str,
    change_type: str,
    old_value: Optional[str] = None,
    new_value: Optional[str] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    location: Optional[str] = None,
    status: str = "success",
    details: Optional[dict] = None,
    send_email_alert: bool = True,
) -> Optional[dict]:
    """
    Registra un cambio de seguridad en `security_changes` y opcionalmente
    envía un email al usuario.
    """
    try:
        supabase_admin = get_supabase_admin()

        result = supabase_admin.table("security_changes").insert({
            "user_id": user_id,
            "change_type": change_type,
            "old_value": old_value,
            "new_value": new_value,
            "ip_address": ip_address,
            "user_agent": user_agent,
            "location": location or "Ubicación desconocida",
            "status": status,
            "created_at": utcnow().isoformat(),
        }).execute()

        print(f"✅ [SECURITY] {change_type} para {user_id[:8]}...")

        if send_email_alert and status == "success":
            if not (os.getenv("SENDGRID_API_KEY") or "").strip():
                print("⚠️ [SECURITY] SENDGRID_API_KEY no configurada; se omite alerta por correo.")
            else:
                try:
                    user_res = (
                        supabase_admin.table("profiles")
                        .select("email, full_name")
                        .eq("id", user_id)
                        .execute()
                    )
                    profile_row = user_res.data[0] if user_res.data else {}
                    user_email = (profile_row.get("email") or "").strip().lower()
                    display_name = profile_row.get("full_name") or user_id[:8]

                    if user_email:
                        alert_details = {
                            "change_type": change_type,
                            "ip_address": ip_address or "Desconocida",
                            "location": location or "Ubicación desconocida",
                            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        }
                        if details:
                            alert_details.update(details)

                        alert_type = (
                            "password_change"
                            if change_type in ("password_change", "password_reset")
                            else change_type
                        )

                        await EmailService.send_security_alert_email(
                            to_email=user_email,
                            alert_type=alert_type,
                            details=alert_details,
                            name=display_name,
                        )
                except Exception as email_err:
                    print(f"⚠️ [SECURITY] Error email alerta: {email_err}")

        return result.data[0] if result.data else None

    except Exception as e:
        print(f"⚠️ [SECURITY] Error: {e}")
        return None


# ============================================
# PRINT DE INICIALIZACIÓN
# ============================================

print("✅ [activity_logger.py] Módulo cargado")
print("   - log_activity()")
print("   - log_login_history()")
print("   - log_security_change()")