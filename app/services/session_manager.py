# backend/app/services/session_manager.py
"""
Gestor centralizado de sesiones y detección de dispositivos.

Antes:
- `get_client_info`, `get_device_model`, `get_device_brand`,
  `get_device_fingerprint`, `create_user_session` estaban DUPLICADOS
  en auth.py, sessions.py, two_factor.py y webauthn.py.
- El detector de POCO/Samsung/Xiaomi solo vivía en sessions.py.

Ahora:
- Todo consolidado aquí. Los 4 routers importan de este módulo.

Uso:
    from ..services.session_manager import (
        get_client_info,
        create_user_session,
    )

    client_info = get_client_info(request)
    await create_user_session(request, user_id, email, access_token)

Autor: Equipo Flutter Play
Versión: 1.0.0 (Script #1 bloque 2)
"""

import re
import secrets
from datetime import datetime, timedelta
from typing import Optional

from fastapi import Request

from ..database import get_supabase_admin
from ..utils.datetime_utils import utcnow
from ..utils.session_utils import revoke_all_user_sessions
from .activity_logger import log_activity

# Import opcional de user_agents (detección avanzada)
try:
    from user_agents import parse
    HAS_USER_AGENTS = True
except ImportError:
    HAS_USER_AGENTS = False
    print("⚠️ [session_manager] user-agents no instalado. Usando detección básica.")


# ============================================
# DETECCIÓN DE DISPOSITIVO
# ============================================

def get_device_type(user_agent: str) -> str:
    """Detecta tipo de dispositivo desde User-Agent."""
    ua = user_agent.lower()
    if 'mobile' in ua or 'android' in ua or 'iphone' in ua:
        return 'Mobile'
    if 'tablet' in ua or 'ipad' in ua:
        return 'Tablet'
    if 'mac' in ua or 'windows' in ua or 'linux' in ua:
        return 'Desktop'
    return 'Unknown'


def get_browser(user_agent: str) -> str:
    """Detecta navegador desde User-Agent."""
    ua = user_agent.lower()
    if 'chrome' in ua and 'edg' not in ua and 'opr' not in ua:
        return 'Chrome'
    if 'firefox' in ua:
        return 'Firefox'
    if 'safari' in ua and 'chrome' not in ua:
        return 'Safari'
    if 'edg' in ua:
        return 'Edge'
    if 'opr' in ua or 'opera' in ua:
        return 'Opera'
    return 'Unknown'


def get_os(user_agent: str) -> str:
    """Detecta SO desde User-Agent."""
    ua = user_agent.lower()
    if 'windows' in ua:
        return 'Windows'
    if 'mac' in ua:
        return 'macOS'
    if 'linux' in ua:
        return 'Linux'
    if 'android' in ua:
        return 'Android'
    if 'ios' in ua or 'iphone' in ua or 'ipad' in ua:
        return 'iOS'
    return 'Unknown'


def get_device_model(user_agent: str) -> str:
    """Detecta modelo específico del dispositivo."""
    ua = user_agent.lower()

    # Laptops / PCs
    if 'thinkpad' in ua:
        return "Lenovo ThinkPad"
    elif 'latitude' in ua:
        return "Dell Latitude"
    elif 'xps' in ua:
        return "Dell XPS"
    elif 'macbook' in ua:
        return "Apple MacBook"
    elif 'surface' in ua:
        return "Microsoft Surface"
    elif 'spectre' in ua:
        return "HP Spectre"
    elif 'elitebook' in ua:
        return "HP EliteBook"
    elif 'precision' in ua:
        return "Dell Precision"
    elif 'ideapad' in ua:
        return "Lenovo IdeaPad"
    elif 'yoga' in ua:
        return "Lenovo Yoga"
    elif 'zenbook' in ua:
        return "ASUS ZenBook"
    elif 'rog' in ua:
        return "ASUS ROG"
    elif 'legion' in ua:
        return "Lenovo Legion"
    # Samsung
    elif 'sm-a' in ua or 'galaxy a' in ua:
        match = re.search(r'SM-A\d+', ua.upper())
        return f"Samsung Galaxy {match.group()}" if match else "Samsung Galaxy A Series"
    elif 'sm-s' in ua or 'galaxy s' in ua:
        match = re.search(r'SM-S\d+', ua.upper())
        return f"Samsung Galaxy {match.group()}" if match else "Samsung Galaxy S Series"
    elif 'sm-z' in ua or 'galaxy z' in ua:
        return "Samsung Galaxy Z Series"
    elif 'sm-n' in ua or 'galaxy note' in ua:
        return "Samsung Galaxy Note"
    elif 'samsung' in ua:
        return "Samsung Galaxy"
    # POCO / Xiaomi
    elif 'poco x6 pro' in ua:
        return "POCO X6 Pro"
    elif 'poco x7 pro' in ua:
        return "POCO X7 Pro"
    elif 'poco f6' in ua:
        return "POCO F6"
    elif 'poco m6' in ua:
        return "POCO M6"
    elif 'poco' in ua:
        return "POCO Phone"
    elif 'redmi pad' in ua:
        return "Redmi Pad SE"
    elif 'redmi note' in ua:
        return "Redmi Note"
    elif 'redmi' in ua:
        return "Redmi Phone"
    elif 'xiaomi 13' in ua:
        return "Xiaomi 13"
    elif 'xiaomi 12' in ua:
        return "Xiaomi 12"
    elif 'xiaomi 14' in ua:
        return "Xiaomi 14"
    elif 'xiaomi mix' in ua:
        return "Xiaomi Mix"
    elif 'xiaomi' in ua:
        return "Xiaomi Phone"
    # OnePlus
    elif 'oneplus' in ua:
        match = re.search(r'oneplus\s?(\d+)', ua)
        return f"OnePlus {match.group(1)}" if match else "OnePlus Phone"
    # Google Pixel
    elif 'pixel' in ua:
        match = re.search(r'pixel\s?(\d+)', ua)
        return f"Google Pixel {match.group(1)}" if match else "Google Pixel"
    # Huawei / Honor
    elif 'huawei' in ua:
        return "Huawei Phone"
    elif 'honor' in ua:
        return "Honor Phone"
    # Apple
    elif 'iphone' in ua:
        match = re.search(r'iphone(\d+,\d+)', ua)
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
    elif 'ipad' in ua:
        return "iPad"
    # Motorola
    elif 'moto g' in ua:
        return "Motorola Moto G"
    elif 'moto e' in ua:
        return "Motorola Moto E"
    elif 'motorola' in ua:
        return "Motorola Phone"
    # Fallback
    elif 'windows' in ua:
        return "PC Windows"
    elif 'mac' in ua:
        return "Mac"
    elif 'linux' in ua:
        return "PC Linux"
    elif 'android' in ua:
        return "Dispositivo Android"
    elif 'ios' in ua:
        return "Dispositivo iOS"

    return "Dispositivo Desconocido"


def get_device_brand(user_agent: str) -> str:
    """Detecta marca del dispositivo."""
    ua = user_agent.lower()

    if 'samsung' in ua or 'sm-' in ua:
        return "Samsung"
    elif 'poco' in ua:
        return "POCO"
    elif 'xiaomi' in ua or 'redmi' in ua:
        return "Xiaomi"
    elif 'oneplus' in ua:
        return "OnePlus"
    elif 'google' in ua or 'pixel' in ua:
        return "Google"
    elif 'huawei' in ua:
        return "Huawei"
    elif 'honor' in ua:
        return "Honor"
    elif 'iphone' in ua or 'ipad' in ua:
        return "Apple"
    elif 'macbook' in ua or 'mac' in ua:
        return "Apple"
    elif 'lenovo' in ua or 'thinkpad' in ua:
        return "Lenovo"
    elif 'dell' in ua:
        return "Dell"
    elif 'hp' in ua or 'elitebook' in ua or 'spectre' in ua:
        return "HP"
    elif 'asus' in ua:
        return "ASUS"
    elif 'microsoft' in ua or 'surface' in ua:
        return "Microsoft"
    elif 'motorola' in ua or 'moto' in ua:
        return "Motorola"
    elif 'nokia' in ua:
        return "Nokia"
    elif 'sony' in ua:
        return "Sony"
    return "Desconocido"


def get_device_fingerprint(user_agent: str) -> str:
    """Huella digital única del dispositivo."""
    device_model = get_device_model(user_agent)
    device_brand = get_device_brand(user_agent)

    if HAS_USER_AGENTS:
        ua = parse(user_agent)
        os_family = ua.os.family if ua.os else "Unknown"
        if ua.is_mobile:
            device_family = "Mobile"
        elif ua.is_tablet:
            device_family = "Tablet"
        elif ua.is_pc:
            device_family = "Desktop"
        else:
            device_family = "Unknown"
    else:
        # Fallback sin user_agents
        device_type = get_device_type(user_agent)
        os_family = get_os(user_agent)
        device_family = device_type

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
    """
    Información completa del cliente para almacenar en `user_sessions`.

    Retorna:
        dict con device_type, browser, os, device_brand, device_model,
             device_name, device_fingerprint, ip_address, user_agent, timestamp
    """
    user_agent = request.headers.get("user-agent", "")

    if HAS_USER_AGENTS:
        ua = parse(user_agent)
        if ua.is_mobile:
            device_type = "Mobile"
        elif ua.is_tablet:
            device_type = "Tablet"
        elif ua.is_pc:
            device_type = "Desktop"
        else:
            device_type = "Unknown"
        browser = ua.browser.family if ua.browser else "Unknown"
        os_name = ua.os.family if ua.os else "Unknown"
    else:
        device_type = get_device_type(user_agent)
        browser = get_browser(user_agent)
        os_name = get_os(user_agent)

    device_model = get_device_model(user_agent)
    device_brand = get_device_brand(user_agent)

    ip_address = get_client_ip(request)

    if device_model != "Dispositivo Desconocido":
        if device_brand != "Desconocido" and device_brand not in device_model:
            device_name = f"{device_brand} {device_model} ({browser})"
        else:
            device_name = f"{device_model} ({browser})"
    else:
        device_name = f"{device_type} - {os_name} ({browser})"

    device_fingerprint = get_device_fingerprint(user_agent)

    return {
        "device_type": device_type,
        "browser": browser,
        "os": os_name,
        "device_brand": device_brand,
        "device_model": device_model,
        "device_name": device_name,
        "device_fingerprint": device_fingerprint,
        "ip_address": ip_address,
        "user_agent": user_agent,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


# ============================================
# CREACIÓN DE SESIÓN (SINGLE SESSION)
# ============================================

async def create_user_session(
    request: Request,
    user_id: str,
    email: str,
    session_token: Optional[str] = None,
    reason: str = "new_login",
) -> Optional[dict]:
    """
    Crea una nueva sesión revocando las anteriores (Single Session).

    Args:
        request: Request de FastAPI (para extraer client_info)
        user_id: ID del usuario
        email: Email del usuario
        session_token: Token de la sesión (por defecto = access_token)
        reason: Razón de la rotación (new_login, 2fa_login, passkey_login)

    Returns:
        El registro de sesión creado, o None si falla
    """
    try:
        supabase_admin = get_supabase_admin()
        client_info = get_client_info(request)

        if not session_token:
            session_token = secrets.token_urlsafe(64)

        # 1) Revocar sesiones anteriores
        revoked_count = await revoke_all_user_sessions(
            user_id=user_id,
            except_token=None,
            reason=reason,
        )
        if revoked_count > 0:
            print(f"✅ [CREATE_SESSION] {revoked_count} sesiones revocadas")
            await log_activity(
                user_id=user_id,
                action=f"sessions_revoked_on_{reason}",
                details={
                    "revoked_count": revoked_count,
                    "new_device": client_info["device_name"],
                    "reason": "single_session",
                },
                ip_address=client_info["ip_address"],
                user_agent=client_info["user_agent"],
            )

        # 2) Limpieza de token duplicado (idempotente)
        try:
            supabase_admin.table("user_sessions")\
                .delete()\
                .eq("session_token", session_token)\
                .execute()
        except Exception as e:
            print(f"⚠️ [CREATE_SESSION] Limpieza: {e}")

        # 3) Crear nueva sesión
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


# ============================================
# PRINT DE INICIALIZACIÓN
# ============================================

print("✅ [session_manager.py] Módulo cargado")
print("   - get_client_info()")
print("   - get_device_model(), get_device_brand(), get_device_fingerprint()")
print("   - create_user_session()")
print(f"   - user_agents disponible: {HAS_USER_AGENTS}")