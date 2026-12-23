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
Versión: 1.0.2
"""

from datetime import datetime
import os
import re
from typing import Optional

from ..database import get_supabase_admin
from ..services.email_service import EmailService
from ..utils.datetime_utils import utcnow

BRAND_LOGO_BASE_URL = os.getenv("BRAND_LOGO_BASE_URL", "").strip().rstrip("/")

_BRAND_ALIASES: dict[str, str] = {
    "xiaomi": "Xiaomi",
    "redmi": "Xiaomi",
    "poco": "POCO",
    "samsung": "Samsung",
    "lg": "LG",
    "motorola": "Motorola",
    "moto": "Motorola",
    "apple": "Apple",
    "huawei": "Huawei",
    "honor": "Honor",
    "google": "Google",
    "oneplus": "OnePlus",
    "oppo": "OPPO",
    "vivo": "Vivo",
    "realme": "Realme",
    "sony": "Sony",
    "nokia": "Nokia",
    "lenovo": "Lenovo",
}

_MODEL_ALIASES: dict[str, tuple[str, str]] = {
    "2412dpc0ag": ("POCO", "POCO X7 Pro"),
    "2412dpc0ai": ("POCO", "POCO X7 Pro"),
    "2311drk48g": ("POCO", "POCO X6 Pro 5G"),
    "23122pcd1g": ("POCO", "POCO X6 Pro 5G"),
    "23073rpbfg": ("Xiaomi", "Redmi Pad SE"),
    "23073rpbfi": ("Xiaomi", "Redmi Pad SE"),
    "sm-a356e": ("Samsung", "Galaxy A35"),
    "sm-a356b": ("Samsung", "Galaxy A35"),
}

_BRAND_LOGO_FILES: dict[str, str] = {
    "poco": "poco.png",
    "xiaomi": "xiaomi.png",
    "samsung": "samsung.png",
    "motorola": "motorola.png",
    "lg": "lg.png",
    "nokia": "nokia.png",
    "google": "google.png",
    "apple": "apple.png",
}


def _clean_optional(value: Optional[str]) -> str:
    cleaned = (value or "").strip()
    if not cleaned or cleaned.lower() in (
        "unknown",
        "null",
        "none",
        "other",
        "n/a",
        "ubicación desconocida",
        "ubicacion desconocida",
        "desconocida",
    ):
        return ""
    return cleaned


def _resolve_brand_model_and_logo(
    *,
    details: Optional[dict] = None,
    user_agent: Optional[str] = None,
) -> tuple[str, str, Optional[str]]:
    data = details or {}
    raw_brand = _clean_optional(str(data.get("device_brand") or data.get("brand") or ""))
    raw_model = _clean_optional(
        str(data.get("device_model") or data.get("model") or data.get("device_name") or "")
    )
    ua_lower = (user_agent or "").lower()

    model_key = raw_model.lower()
    if model_key in _MODEL_ALIASES:
        brand, model = _MODEL_ALIASES[model_key]
    else:
        brand = _BRAND_ALIASES.get(raw_brand.lower(), raw_brand)
        model = raw_model

        model_lower = model.lower()
        if "poco" in model_lower:
            brand = "POCO"
        elif "redmi" in model_lower or "xiaomi" in model_lower:
            brand = "Xiaomi"
        elif not brand:
            for token, canonical in _BRAND_ALIASES.items():
                if re.search(rf"\b{re.escape(token)}\b", model_lower) or re.search(
                    rf"\b{re.escape(token)}\b", ua_lower
                ):
                    brand = canonical
                    break

    brand_resolved = brand or "No especificada"
    model_resolved = model or "No especificado"

    logo_file = _BRAND_LOGO_FILES.get(brand_resolved.lower())
    logo_url = (
        f"{BRAND_LOGO_BASE_URL}/{logo_file}"
        if (BRAND_LOGO_BASE_URL and logo_file)
        else None
    )

    return brand_resolved, model_resolved, logo_url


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
        clean_location = _clean_optional(location) or None
        result = supabase_admin.table("activity_log").insert({
            "user_id": user_id,
            "action": action,
            "details": details or {},
            "ip_address": ip_address,
            "user_agent": user_agent,
            "location": clean_location,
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
        clean_location = _clean_optional(location) or None

        row = {
            "user_id": user_id,
            "email": email,
            "login_type": login_type,
            "ip_address": ip_address,
            "user_agent": user_agent,
            "location": clean_location,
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
        clean_location = _clean_optional(location) or None

        result = supabase_admin.table("security_changes").insert({
            "user_id": user_id,
            "change_type": change_type,
            "old_value": old_value,
            "new_value": new_value,
            "ip_address": ip_address,
            "user_agent": user_agent,
            "location": clean_location,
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
                        brand, model, brand_logo_url = _resolve_brand_model_and_logo(
                            details=details,
                            user_agent=user_agent,
                        )
                        alert_details = {
                            "change_type": change_type,
                            "device_brand": brand,
                            "device_model": model,
                            "brand_logo_url": brand_logo_url,
                            "ip_address": ip_address or "Desconocida",
                            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            "app_name": "Flutter Play",
                            "copyright_year": 2026,
                        }
                        if details:
                            for k, v in details.items():
                                if k != "location":
                                    alert_details[k] = v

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