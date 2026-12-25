# backend/app/services/activity_logger.py
"""
Logger centralizado de actividad, historial de login y cambios de seguridad.

Uso:
    from ..services.activity_logger import (
        build_security_push_payload,
        log_activity,
        log_login_history,
        log_security_change,
    )

Autor: Equipo Flutter Play
Versión: 1.0.4
"""

from datetime import datetime
import re
from typing import Optional

from ..database import get_supabase_admin
from ..services.email_service import EmailService
from ..utils.datetime_utils import utcnow

_INVALID_VALUES = {
    "",
    "unknown",
    "null",
    "none",
    "other",
    "n/a",
    "desconocido",
    "desconocida",
    "dispositivo desconocido",
    "ubicación desconocida",
    "ubicacion desconocida",
    "no especificada",
    "no especificado",
}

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
    "2412dpc0ag": ("POCO", "X7 Pro"),
    "2412dpc0ai": ("POCO", "X7 Pro"),
    "poco x7 pro": ("POCO", "X7 Pro"),
    "2311drk48g": ("POCO", "X6 Pro 5G"),
    "23122pcd1g": ("POCO", "X6 Pro 5G"),
    "poco x6 pro": ("POCO", "X6 Pro"),
    "23073rpbfg": ("Xiaomi", "Redmi Pad SE"),
    "23073rpbfi": ("Xiaomi", "Redmi Pad SE"),
    "redmi pad se": ("Xiaomi", "Redmi Pad SE"),
    "sm-a356e": ("Samsung", "Galaxy A35"),
    "sm-a356b": ("Samsung", "Galaxy A35"),
}


def _clean_optional(value: Optional[str]) -> str:
    cleaned = (value or "").strip()
    if not cleaned or cleaned.lower() in _INVALID_VALUES:
        return ""
    return cleaned


def _normalize_brand_and_model(
    *,
    raw_brand: str = "",
    raw_model: str = "",
    raw_device_name: str = "",
    user_agent: Optional[str] = None,
) -> tuple[str, str]:
    brand = _clean_optional(raw_brand)
    model = _clean_optional(raw_model)
    device_name = _clean_optional(raw_device_name)
    ua_lower = (user_agent or "").lower()

    source_for_lookup = (model or device_name).lower()
    if source_for_lookup in _MODEL_ALIASES:
        return _MODEL_ALIASES[source_for_lookup]

    brand_lower = brand.lower()
    if brand_lower in _BRAND_ALIASES:
        brand = _BRAND_ALIASES[brand_lower]

    candidate_model = model or device_name
    candidate_lower = candidate_model.lower()

    if "poco" in candidate_lower:
        brand = "POCO"
        candidate_model = re.sub(
            r"^\s*poco\s+", "", candidate_model, flags=re.IGNORECASE
        ).strip()
    elif "redmi" in candidate_lower or "xiaomi" in candidate_lower:
        brand = "Xiaomi"
        if candidate_lower.startswith("xiaomi "):
            candidate_model = candidate_model[7:].strip()
    elif not brand:
        for token, canonical in _BRAND_ALIASES.items():
            if re.search(rf"\b{re.escape(token)}\b", candidate_lower) or re.search(
                rf"\b{re.escape(token)}\b", ua_lower
            ):
                brand = canonical
                break

    candidate_model = re.sub(
        r"\s*\(Flutter App\)\s*$", "", candidate_model, flags=re.IGNORECASE
    ).strip()

    if brand and candidate_model.lower().startswith(brand.lower() + " "):
        candidate_model = candidate_model[len(brand) + 1 :].strip()

    return brand or "No especificada", candidate_model or "No especificado"


def _normalize_os_label(raw_os: Optional[str], user_agent: Optional[str] = None) -> str:
    clean_os = _clean_optional(raw_os)
    if clean_os:
        clean_os = re.sub(r"\bAndroid\s+Android\b", "Android", clean_os, flags=re.IGNORECASE)
        return clean_os.strip()

    ua_lower = (user_agent or "").lower()
    if "android" in ua_lower:
        return "Android"
    if "iphone" in ua_lower or "ipad" in ua_lower or "ios" in ua_lower:
        return "iOS"
    if "windows" in ua_lower:
        return "Windows"
    if "mac" in ua_lower or "darwin" in ua_lower:
        return "macOS"
    if "linux" in ua_lower:
        return "Linux"
    return "Web"


def _fetch_device_from_device_id(
    supabase_admin,
    user_id: str,
    device_id: Optional[str],
) -> tuple[str, str]:
    """Busca marca y modelo asociados a un device_id en credenciales o sesiones."""
    clean_id = _clean_optional(device_id)
    if not clean_id:
        return "No especificada", "No especificado"

    try:
        bio_res = (
            supabase_admin.table("biometric_credentials")
            .select("device_name")
            .eq("user_id", user_id)
            .eq("device_id", clean_id)
            .order("updated_at", desc=True)
            .limit(1)
            .execute()
        )
        bio_rows = bio_res.data or []
        if bio_rows:
            brand, model = _normalize_brand_and_model(
                raw_device_name=bio_rows[0].get("device_name") or ""
            )
            if brand != "No especificada" or model != "No especificado":
                return brand, model
    except Exception:
        pass

    try:
        sess_res = (
            supabase_admin.table("user_sessions")
            .select("device_brand, device_model, device_name, user_agent")
            .eq("user_id", user_id)
            .eq("device_fingerprint", clean_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        sess_rows = sess_res.data or []
        if sess_rows:
            row = sess_rows[0]
            brand, model = _normalize_brand_and_model(
                raw_brand=row.get("device_brand") or "",
                raw_model=row.get("device_model") or "",
                raw_device_name=row.get("device_name") or "",
                user_agent=row.get("user_agent"),
            )
            if brand != "No especificada" or model != "No especificado":
                return brand, model
    except Exception:
        pass

    return "No especificada", "No especificado"


def _fetch_latest_device_from_history(supabase_admin, user_id: str) -> tuple[str, str]:
    """Respaldo cuando un cambio de seguridad no envía marca/modelo en la petición."""
    try:
        res = (
            supabase_admin.table("login_history")
            .select("device_brand, device_model, device_name, user_agent")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(5)
            .execute()
        )
        for row in res.data or []:
            brand, model = _normalize_brand_and_model(
                raw_brand=row.get("device_brand") or "",
                raw_model=row.get("device_model") or "",
                raw_device_name=row.get("device_name") or "",
                user_agent=row.get("user_agent"),
            )
            if brand != "No especificada" or model != "No especificado":
                return brand, model
        return "No especificada", "No especificado"
    except Exception:
        return "No especificada", "No especificado"


def build_security_push_payload(
    *,
    brand: Optional[str],
    model: Optional[str],
    event_type: str = "new_login",
) -> dict:
    """Construye el payload estándar de notificación para alertas de seguridad."""
    clean_brand, clean_model = _normalize_brand_and_model(
        raw_brand=brand or "",
        raw_model=model or "",
    )
    device_label = (
        f"{clean_brand} {clean_model}".strip()
        if clean_brand != "No especificada" and clean_model != "No especificado"
        else (clean_model if clean_model != "No especificado" else clean_brand)
    )
    if device_label in ("No especificada", "No especificado", ""):
        device_label = "Dispositivo"

    messages = {
        "new_login": "Se detectó un nuevo inicio de sesión en tu cuenta",
        "biometric_disabled": "Se desactivó la autenticación biométrica en tu cuenta",
        "password_change": "Se cambió la contraseña de tu cuenta",
        "2fa_enable": "Se activó la autenticación en dos pasos en tu cuenta",
        "2fa_disable": "Se desactivó la autenticación en dos pasos en tu cuenta",
        "session_revoked": "Se cerró una sesión de forma remota en tu cuenta",
    }

    return {
        "notification": {
            "title": f"{device_label} · Alerta de seguridad",
            "body": messages.get(
                event_type, "Se detectó un cambio de seguridad en tu cuenta"
            ),
        }
    }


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
    """Registra una actividad del usuario en `activity_log`."""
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
    """Registra un intento de login en `login_history` con metadatos normalizados."""
    try:
        supabase_admin = get_supabase_admin()
        clean_location = _clean_optional(location) or None

        info = device_info or {}
        brand, model = _normalize_brand_and_model(
            raw_brand=str(info.get("device_brand") or ""),
            raw_model=str(info.get("device_model") or ""),
            raw_device_name=str(info.get("device_name") or ""),
            user_agent=user_agent,
        )

        if brand == "No especificada" or model == "No especificado":
            fb_brand, fb_model = _fetch_device_from_device_id(
                supabase_admin,
                user_id,
                info.get("device_id") or info.get("device_fingerprint"),
            )
            if brand == "No especificada" and fb_brand != "No especificada":
                brand = fb_brand
            if model == "No especificado" and fb_model != "No especificado":
                model = fb_model

        if brand == "No especificada" or model == "No especificado":
            hist_brand, hist_model = _fetch_latest_device_from_history(
                supabase_admin, user_id
            )
            if brand == "No especificada" and hist_brand != "No especificada":
                brand = hist_brand
            if model == "No especificado" and hist_model != "No especificado":
                model = hist_model

        raw_browser = _clean_optional(info.get("browser"))
        browser = raw_browser or ("Flutter App" if model != "No especificado" else "Navegador web")
        os_label = _normalize_os_label(info.get("os"), user_agent)
        device_type = _clean_optional(info.get("device_type")) or (
            "Tablet" if "pad" in model.lower() else "Mobile"
        )

        raw_device_name = _clean_optional(info.get("device_name"))
        if raw_device_name:
            device_name = raw_device_name
        elif brand != "No especificada" and model != "No especificado":
            device_name = (
                f"{brand} {model} ({browser})"
                if not model.lower().startswith(brand.lower())
                else f"{model} ({browser})"
            )
        else:
            device_name = f"{os_label} ({browser})"

        fingerprint = _clean_optional(info.get("device_fingerprint")) or (
            f"{brand}|{model}|{os_label}|{device_type}"
        )

        row = {
            "user_id": user_id,
            "email": email,
            "login_type": login_type,
            "ip_address": ip_address,
            "user_agent": user_agent,
            "location": clean_location,
            "status": status,
            "created_at": utcnow().isoformat(),
            "device_name": device_name,
            "device_type": device_type,
            "browser": browser,
            "os": os_label,
            "device_brand": None if brand == "No especificada" else brand,
            "device_model": None if model == "No especificado" else model,
            "device_fingerprint": fingerprint,
        }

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
    envía un email al usuario con marca y modelo normalizados.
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
                    data = details or {}
                    candidate_device_id = _clean_optional(
                        str(data.get("device_id") or new_value or "")
                    )

                    brand, model = _normalize_brand_and_model(
                        raw_brand=str(
                            data.get("device_brand") or data.get("brand") or ""
                        ),
                        raw_model=str(
                            data.get("device_model") or data.get("model") or ""
                        ),
                        raw_device_name=str(data.get("device_name") or ""),
                        user_agent=user_agent,
                    )

                    if (
                        brand == "No especificada" or model == "No especificado"
                    ) and candidate_device_id:
                        id_brand, id_model = _fetch_device_from_device_id(
                            supabase_admin, user_id, candidate_device_id
                        )
                        if brand == "No especificada" and id_brand != "No especificada":
                            brand = id_brand
                        if model == "No especificado" and id_model != "No especificado":
                            model = id_model

                    if brand == "No especificada" or model == "No especificado":
                        hist_brand, hist_model = _fetch_latest_device_from_history(
                            supabase_admin, user_id
                        )
                        if brand == "No especificada" and hist_brand != "No especificada":
                            brand = hist_brand
                        if model == "No especificado" and hist_model != "No especificado":
                            model = hist_model

                    alert_details = {
                        "change_type": change_type,
                        "device_brand": brand,
                        "device_model": model,
                        "ip_address": ip_address or "Desconocida",
                        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    }
                    if candidate_device_id:
                        alert_details["device_id"] = candidate_device_id

                    for k, v in data.items():
                        if k not in (
                            "location",
                            "device",
                            "device_name",
                            "brand_logo_url",
                            "app_name",
                            "copyright_year",
                        ):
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


print("✅ [activity_logger.py] Módulo cargado")
print("   - log_activity()")
print("   - log_login_history()")
print("   - log_security_change()")
print("   - build_security_push_payload()")