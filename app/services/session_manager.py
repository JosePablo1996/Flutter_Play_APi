# backend/app/services/session_manager.py
"""
Gestor centralizado de sesiones y detección de dispositivos.
"""

from datetime import datetime, timedelta
import re
import secrets
from typing import Optional

from fastapi import Request

from ..auth import revoke_all_user_refresh_tokens
from ..database import get_supabase_admin
from ..utils.datetime_utils import utcnow
from ..utils.session_utils import revoke_all_user_sessions
from .activity_logger import log_activity

try:
    from user_agents import parse
    HAS_USER_AGENTS = True
except ImportError:
    HAS_USER_AGENTS = False
    print("⚠️ [session_manager] user-agents no instalado. Usando detección básica.")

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
    "no especificada",
    "no especificado",
}


def _clean_header(request: Request, name: str) -> Optional[str]:
    raw = (request.headers.get(name) or "").strip().strip('"')
    if raw.lower() in _INVALID_VALUES:
        return None
    return raw


def _clean_client_hint_platform(request: Request) -> Optional[str]:
    platform = _clean_header(request, "sec-ch-ua-platform")
    if not platform:
        return None
    lower = platform.lower()
    if "android" in lower:
        return "Android"
    if "ios" in lower or "iphone" in lower or "ipad" in lower:
        return "iOS"
    if "windows" in lower:
        return "Windows"
    if "mac" in lower:
        return "Apple"
    if "linux" in lower:
        return "Linux"
    return platform


def _format_os_with_version(os_name: str, os_version: Optional[str]) -> str:
    clean_os = (os_name or "").strip()
    clean_ver = (os_version or "").strip()
    if not clean_ver:
        return clean_os or "Web"
    if clean_os and clean_ver.lower().startswith(clean_os.lower()):
        return clean_ver
    return f"{clean_os} {clean_ver}".strip()


def _lookup_device_fallback_by_id(device_id: Optional[str]) -> Optional[dict]:
    """Busca marca/modelo/nombre previos por device_id si faltan en headers."""
    clean_id = (device_id or "").strip()
    if not clean_id:
        return None

    try:
        supabase_admin = get_supabase_admin()

        bio_res = (
            supabase_admin.table("biometric_credentials")
            .select("device_name")
            .eq("device_id", clean_id)
            .order("updated_at", desc=True)
            .limit(1)
            .execute()
        )
        bio_rows = bio_res.data or []
        if bio_rows:
            bio_name = (bio_rows[0].get("device_name") or "").strip()
            if bio_name and bio_name.lower() not in _INVALID_VALUES:
                return {"device_name": bio_name}

        sess_res = (
            supabase_admin.table("user_sessions")
            .select("device_brand, device_model, device_name, device_type, browser, os")
            .eq("device_fingerprint", clean_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        sess_rows = sess_res.data or []
        if sess_rows:
            return sess_rows[0]
    except Exception:
        return None

    return None


def get_device_type(user_agent: str) -> str:
    """Detecta tipo de dispositivo desde User-Agent."""
    ua = (user_agent or "").lower()
    if "tablet" in ua or "ipad" in ua:
        return "Tablet"
    if "mobile" in ua or "android" in ua or "iphone" in ua:
        return "Mobile"
    if "mac" in ua or "windows" in ua or "linux" in ua:
        return "Desktop"
    return "Web"


def get_browser(user_agent: str) -> str:
    """Detecta navegador desde User-Agent."""
    ua = (user_agent or "").lower()
    if "brave" in ua:
        return "Brave"
    if "edg" in ua or "edge" in ua:
        return "Edge"
    if "opr" in ua or "opera" in ua:
        return "Opera"
    if "firefox" in ua:
        return "Firefox"
    if "chrome" in ua and "safari" in ua:
        return "Chrome"
    if "safari" in ua and "chrome" not in ua:
        return "Safari"
    return "Navegador web"


def get_os(user_agent: str) -> str:
    """Detecta SO desde User-Agent priorizando móviles antes de Linux/Darwin."""
    ua = (user_agent or "").lower()
    if "android" in ua:
        return "Android"
    if "ios" in ua or "iphone" in ua or "ipad" in ua:
        return "iOS"
    if "windows" in ua:
        return "Windows"
    if "mac" in ua or "darwin" in ua:
        return "macOS"
    if "linux" in ua or "x11" in ua:
        return "Linux"
    return "Web"


def get_device_model(user_agent: str) -> str:
    """Detecta modelo específico del dispositivo."""
    ua = (user_agent or "").lower()

    if "thinkpad" in ua:
        return "Lenovo ThinkPad"
    if "latitude" in ua:
        return "Dell Latitude"
    if "xps" in ua:
        return "Dell XPS"
    if "macbook" in ua:
        return "Apple MacBook"
    if "surface" in ua:
        return "Microsoft Surface"
    if "spectre" in ua:
        return "HP Spectre"
    if "elitebook" in ua:
        return "HP EliteBook"
    if "precision" in ua:
        return "Dell Precision"
    if "ideapad" in ua:
        return "Lenovo IdeaPad"
    if "yoga" in ua:
        return "Lenovo Yoga"
    if "zenbook" in ua:
        return "ASUS ZenBook"
    if "rog" in ua:
        return "ASUS ROG"
    if "legion" in ua:
        return "Lenovo Legion"
    if "sm-a" in ua or "galaxy a" in ua:
        match = re.search(r"SM-A\d+", ua.upper())
        return f"Samsung Galaxy {match.group()}" if match else "Samsung Galaxy A Series"
    if "sm-s" in ua or "galaxy s" in ua:
        match = re.search(r"SM-S\d+", ua.upper())
        return f"Samsung Galaxy {match.group()}" if match else "Samsung Galaxy S Series"
    if "sm-z" in ua or "galaxy z" in ua:
        return "Samsung Galaxy Z Series"
    if "sm-n" in ua or "galaxy note" in ua:
        return "Samsung Galaxy Note"
    if "samsung" in ua:
        return "Samsung Galaxy"
    if "poco x6 pro" in ua:
        return "POCO X6 Pro"
    if "poco x7 pro" in ua:
        return "POCO X7 Pro"
    if "poco f6" in ua:
        return "POCO F6"
    if "poco m6" in ua:
        return "POCO M6"
    if "poco" in ua:
        return "POCO Phone"
    if "redmi pad" in ua:
        return "Redmi Pad SE"
    if "redmi note" in ua:
        return "Redmi Note"
    if "redmi" in ua:
        return "Redmi Phone"
    if "xiaomi 13" in ua:
        return "Xiaomi 13"
    if "xiaomi 12" in ua:
        return "Xiaomi 12"
    if "xiaomi 14" in ua:
        return "Xiaomi 14"
    if "xiaomi mix" in ua:
        return "Xiaomi Mix"
    if "xiaomi" in ua:
        return "Xiaomi Phone"
    if "oneplus" in ua:
        match = re.search(r"oneplus\s?(\d+)", ua)
        return f"OnePlus {match.group(1)}" if match else "OnePlus Phone"
    if "pixel" in ua:
        match = re.search(r"pixel\s?(\d+)", ua)
        return f"Google Pixel {match.group(1)}" if match else "Google Pixel"
    if "huawei" in ua:
        return "Huawei Phone"
    if "honor" in ua:
        return "Honor Phone"
    if "iphone" in ua:
        match = re.search(r"iphone(\d+,\d+)", ua)
        if match:
            model_map = {
                "14,2": "iPhone 13 Pro", "14,3": "iPhone 13 Pro Max",
                "14,4": "iPhone 13 mini", "14,5": "iPhone 13",
                "15,2": "iPhone 14 Pro", "15,3": "iPhone 14 Pro Max",
                "15,4": "iPhone 14", "15,5": "iPhone 14 Plus",
                "16,1": "iPhone 15 Pro", "16,2": "iPhone 15 Pro Max",
                "16,3": "iPhone 15", "16,4": "iPhone 15 Plus",
                "17,1": "iPhone 16 Pro", "17,2": "iPhone 16 Pro Max",
                "17,3": "iPhone 16", "17,4": "iPhone 16 Plus",
            }
            return model_map.get(match.group(1), "iPhone")
        return "iPhone"
    if "ipad" in ua:
        return "iPad"
    if "moto g" in ua:
        return "Motorola Moto G"
    if "moto e" in ua:
        return "Motorola Moto E"
    if "motorola" in ua:
        return "Motorola Phone"
    if "android" in ua:
        return "Navegador Android"
    if "ios" in ua:
        return "Navegador iOS"
    if "windows" in ua:
        return "PC Windows"
    if "mac" in ua or "darwin" in ua:
        return "Mac"
    if "linux" in ua or "x11" in ua:
        return "PC Linux"

    return "Navegador web"


def get_device_brand(user_agent: str) -> str:
    """Detecta marca del dispositivo o etiqueta de plataforma en web."""
    ua = (user_agent or "").lower()

    if "samsung" in ua or "sm-" in ua:
        return "Samsung"
    if "poco" in ua:
        return "POCO"
    if "xiaomi" in ua or "redmi" in ua:
        return "Xiaomi"
    if "oneplus" in ua:
        return "OnePlus"
    if "google" in ua or "pixel" in ua:
        return "Google"
    if "huawei" in ua:
        return "Huawei"
    if "honor" in ua:
        return "Honor"
    if "iphone" in ua or "ipad" in ua or "macbook" in ua or "mac" in ua or "darwin" in ua:
        return "Apple"
    if "lenovo" in ua or "thinkpad" in ua:
        return "Lenovo"
    if "dell" in ua:
        return "Dell"
    if "hp" in ua or "elitebook" in ua or "spectre" in ua:
        return "HP"
    if "asus" in ua:
        return "ASUS"
    if "microsoft" in ua or "surface" in ua:
        return "Microsoft"
    if "motorola" in ua or "moto" in ua:
        return "Motorola"
    if "nokia" in ua:
        return "Nokia"
    if "sony" in ua:
        return "Sony"
    if "android" in ua:
        return "Android"
    if "windows" in ua or "win64" in ua or "wow64" in ua:
        return "Windows"
    if "linux" in ua or "x11" in ua:
        return "Linux"
    return "Web"


def get_device_fingerprint(user_agent: str) -> str:
    """Huella digital única del dispositivo."""
    device_model = get_device_model(user_agent)
    device_brand = get_device_brand(user_agent)

    if HAS_USER_AGENTS:
        ua = parse(user_agent)
        os_family = ua.os.family if ua.os else get_os(user_agent)
        if ua.is_tablet:
            device_family = "Tablet"
        elif ua.is_mobile:
            device_family = "Mobile"
        elif ua.is_pc:
            device_family = "Desktop"
        else:
            device_family = "Web"
    else:
        device_family = get_device_type(user_agent)
        os_family = get_os(user_agent)

    return f"{device_brand}|{device_model}|{os_family}|{device_family}"


def get_client_ip(request: Request) -> str:
    """IP del cliente considerando proxies."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    real_ip = request.headers.get("x-real-ip")
    if real_ip:
        return real_ip
    return request.client.host if request.client else "unknown"


def get_client_info(request: Request) -> dict:
    """Información completa del cliente priorizando cabeceras de app/web y Client Hints."""
    user_agent = request.headers.get("user-agent", "")

    if HAS_USER_AGENTS:
        ua = parse(user_agent)
        if ua.is_tablet:
            device_type = "Tablet"
        elif ua.is_mobile:
            device_type = "Mobile"
        elif ua.is_pc:
            device_type = "Desktop"
        else:
            device_type = get_device_type(user_agent)
        browser = ua.browser.family if ua.browser else get_browser(user_agent)
        os_name = ua.os.family if ua.os else get_os(user_agent)
    else:
        device_type = get_device_type(user_agent)
        browser = get_browser(user_agent)
        os_name = get_os(user_agent)

    header_browser = _clean_header(request, "x-client-browser")
    hint_brands = (_clean_header(request, "sec-ch-ua") or "").lower()
    if header_browser:
        browser = header_browser
    elif "brave" in hint_brands:
        browser = "Brave"
    elif "microsoft edge" in hint_brands:
        browser = "Edge"
    elif browser.lower() in ("chrome", "other", "unknown"):
        detected = get_browser(user_agent)
        if detected != "Navegador web":
            browser = detected

    header_device_id = _clean_header(request, "x-device-id")
    header_brand = _clean_header(request, "x-device-brand")
    header_model = _clean_header(request, "x-device-model")
    header_os = _clean_header(request, "x-os-name")
    header_os_version = _clean_header(request, "x-os-version")
    header_app_version = _clean_header(request, "x-app-version")

    hint_platform = _clean_client_hint_platform(request)
    hint_model = _clean_header(request, "sec-ch-ua-model")

    fallback_row = None
    if (not header_brand or not header_model) and header_device_id:
        fallback_row = _lookup_device_fallback_by_id(header_device_id)

    os_final = (
        header_os
        or hint_platform
        or (fallback_row.get("os") if fallback_row else None)
        or get_os(user_agent)
        or os_name
    )
    if os_final.lower() == "linux" and "android" in (user_agent or "").lower():
        os_final = "Android"

    device_brand = (
        header_brand
        or hint_platform
        or (fallback_row.get("device_brand") if fallback_row else None)
        or get_device_brand(user_agent)
    )
    device_model = (
        header_model
        or hint_model
        or (fallback_row.get("device_model") if fallback_row else None)
        or get_device_model(user_agent)
    )
    if not header_model and not hint_model and "pc linux" in device_model.lower() and os_final == "Android":
        device_model = "Navegador Android"

    if header_model and "pad" in header_model.lower():
        device_type = "Tablet"
    elif header_model and device_type == "Web":
        device_type = "Mobile"

    is_web = not bool(header_model)
    ip_address = get_client_ip(request)

    fallback_name = (fallback_row.get("device_name") or "").strip() if fallback_row else ""
    if header_model:
        if header_brand and not header_model.lower().startswith(header_brand.lower()):
            device_name = f"{header_brand} {header_model} (Flutter App)"
        else:
            device_name = f"{header_model} (Flutter App)"
    elif fallback_name and fallback_name.lower() not in _INVALID_VALUES:
        device_name = fallback_name
    elif device_model not in ("Navegador web", "Navegador Android", "Navegador iOS"):
        if device_brand != "Web" and device_brand.lower() not in device_model.lower():
            device_name = f"{device_brand} {device_model} ({browser})"
        else:
            device_name = f"{device_model} ({browser})"
    else:
        device_name = f"{os_final} ({browser})"

    resolved_browser = (
        "Flutter App"
        if header_model
        else ((fallback_row.get("browser") if fallback_row else None) or browser)
    )

    device_fingerprint = (
        f"{device_brand}|{device_model}|{os_final}|{device_type}"
        if (header_brand or header_model or hint_platform or hint_model)
        else get_device_fingerprint(user_agent)
    )

    return {
        "device_id": header_device_id,
        "device_type": device_type,
        "browser": resolved_browser,
        "is_web": is_web,
        "os": _format_os_with_version(os_final, header_os_version),
        "device_brand": device_brand,
        "device_model": device_model,
        "device_name": device_name,
        "device_fingerprint": device_fingerprint,
        "app_version": header_app_version,
        "ip_address": ip_address,
        "user_agent": user_agent,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


async def create_user_session(
    request: Request,
    user_id: str,
    email: str,
    session_token: Optional[str] = None,
    reason: str = "new_login",
) -> Optional[dict]:
    """Crea una nueva sesión revocando las anteriores y sus refresh tokens (Single Session)."""
    try:
        supabase_admin = get_supabase_admin()
        client_info = get_client_info(request)

        if not session_token:
            session_token = secrets.token_urlsafe(64)

        revoke_reason = (
            "concurrent_login"
            if reason in ("new_login", "biometric_login", "2fa_login", "2fa_backup_code", "passkey_login")
            else reason
        )

        revoked_count = await revoke_all_user_sessions(
            user_id=user_id,
            except_token=None,
            reason=revoke_reason,
        )
        revoked_refresh_count = revoke_all_user_refresh_tokens(user_id)

        if revoked_count > 0 or revoked_refresh_count > 0:
            print(
                f"✅ [CREATE_SESSION] {revoked_count} sesiones y "
                f"{revoked_refresh_count} refresh tokens revocados ({revoke_reason})"
            )
            await log_activity(
                user_id=user_id,
                action=f"sessions_revoked_on_{reason}",
                details={
                    "revoked_count": revoked_count,
                    "revoked_refresh_count": revoked_refresh_count,
                    "new_device": client_info["device_name"],
                    "reason": revoke_reason,
                },
                ip_address=client_info["ip_address"],
                user_agent=client_info["user_agent"],
            )

        try:
            supabase_admin.table("user_sessions")\
                .delete()\
                .eq("session_token", session_token)\
                .execute()
        except Exception as e:
            print(f"⚠️ [CREATE_SESSION] Limpieza: {e}")

        session_data = {
            "user_id": user_id,
            "email": email,
            "session_token": session_token,
            "ip_address": client_info["ip_address"],
            "user_agent": client_info["user_agent"],
            "device_name": client_info["device_name"],
            "device_type": client_info["device_type"],
            "device_brand": client_info.get("device_brand"),
            "device_model": client_info.get("device_model"),
            "device_fingerprint": client_info.get("device_fingerprint"),
            "browser": client_info["browser"],
            "os": client_info["os"],
            "location": "Ubicación desconocida",
            "is_current": True,
            "last_activity": utcnow().isoformat(),
            "created_at": utcnow().isoformat(),
            "expires_at": (utcnow() + timedelta(days=30)).isoformat(),
        }

        result = supabase_admin.table("user_sessions").insert(session_data).execute()

        if result.data:
            print(f"✅ [CREATE_SESSION] Sesión creada para {email}")
            print(f"   Dispositivo: {session_data['device_name']}")
            return result.data[0]

        return None

    except Exception as e:
        print(f"❌ [CREATE_SESSION] Error: {e}")
        import traceback
        traceback.print_exc()
        return None


async def revoke_all_sessions_for_user(
    user_id: str,
    current_token: Optional[str] = None,
    include_current: bool = False,
    reason: str = "user_revoked_all",
) -> int:
    """Revoca todas las sesiones del usuario (opcionalmente incluyendo la actual)."""
    except_token = None if include_current else current_token
    return await revoke_all_user_sessions(
        user_id=user_id,
        except_token=except_token,
        reason=reason,
    )


async def purge_user_session_history(
    user_id: str,
    include_login_history: bool = True,
    include_sessions: bool = False,
) -> dict:
    """Elimina el historial de logins y, solo si se solicita, las sesiones en user_sessions."""
    supabase_admin = get_supabase_admin()

    deleted_sessions = 0
    if include_sessions:
        sessions_res = (
            supabase_admin.table("user_sessions")
            .delete()
            .eq("user_id", user_id)
            .execute()
        )
        deleted_sessions = len(sessions_res.data or [])

    deleted_logins = 0
    if include_login_history:
        logins_res = (
            supabase_admin.table("login_history")
            .delete()
            .eq("user_id", user_id)
            .execute()
        )
        deleted_logins = len(logins_res.data or [])

    return {
        "deleted_sessions": deleted_sessions,
        "deleted_login_history": deleted_logins,
    }


print("✅ [session_manager.py] Módulo cargado")
print("   - get_client_info()")
print("   - get_device_model(), get_device_brand(), get_device_fingerprint()")
print("   - create_user_session()")
print("   - revoke_all_sessions_for_user(), purge_user_session_history()")
print(f"   - user_agents disponible: {HAS_USER_AGENTS}")