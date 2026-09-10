# backend/app/routers/sessions.py
from fastapi import APIRouter, HTTPException, status, Depends, Request
from datetime import datetime, timedelta
from typing import List, Optional
from pydantic import BaseModel
from ..database import get_supabase_client, get_supabase_admin
from ..dependencies import get_current_user
from ..services.email_service import EmailService
from ..services.device_alert import send_new_device_alert

# ✅ NUEVO: Importar utilidades de sesión
from ..utils.session_utils import (
    update_session_activity,
    check_session_timeout,
    revoke_session,
    revoke_session_by_token,
    revoke_all_user_sessions,
    revoke_expired_session,
    get_active_sessions,
    has_active_sessions,
    get_session_by_token,
    get_session_config,
    SESSION_TIMEOUT_MINUTES,
    SESSION_WARNING_MINUTES,
    SESSION_MAX_LIFETIME_DAYS,
    SESSION_CHECK_INTERVAL_SECONDS
)

import secrets
import re

# Intentar importar user_agents
try:
    from user_agents import parse
    HAS_USER_AGENTS = True
except ImportError:
    HAS_USER_AGENTS = False
    print("⚠️ [WARNING] user-agents no instalado. Usando detección básica de dispositivos.")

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

# ✅ NUEVOS MODELOS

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


# ============================================
# FUNCIONES AUXILIARES DE DETECCIÓN
# ============================================

def parse_user_agent_fallback(user_agent: str):
    """Parseo básico de User-Agent cuando user-agents no está instalado"""
    ua = user_agent.lower()
    
    if 'chrome' in ua and 'edg' not in ua and 'opr' not in ua:
        browser = "Chrome"
    elif 'firefox' in ua:
        browser = "Firefox"
    elif 'safari' in ua and 'chrome' not in ua:
        browser = "Safari"
    elif 'edg' in ua:
        browser = "Edge"
    elif 'opr' in ua or 'opera' in ua:
        browser = "Opera"
    else:
        browser = "Unknown"
    
    if 'windows' in ua:
        os_family = "Windows"
    elif 'mac' in ua:
        os_family = "macOS"
    elif 'linux' in ua:
        os_family = "Linux"
    elif 'android' in ua:
        os_family = "Android"
    elif 'ios' in ua or 'iphone' in ua or 'ipad' in ua:
        os_family = "iOS"
    else:
        os_family = "Unknown"
    
    if 'mobile' in ua or 'android' in ua:
        is_mobile, is_tablet, is_pc = True, False, False
    elif 'tablet' in ua or 'ipad' in ua:
        is_mobile, is_tablet, is_pc = False, True, False
    elif 'windows' in ua or 'mac' in ua or 'linux' in ua:
        is_mobile, is_tablet, is_pc = False, False, True
    else:
        is_mobile, is_tablet, is_pc = False, False, False
    
    return type('obj', (object,), {
        'browser': type('obj', (object,), {'family': browser})(),
        'os': type('obj', (object,), {'family': os_family})(),
        'is_mobile': is_mobile,
        'is_tablet': is_tablet,
        'is_pc': is_pc
    })()


def get_device_model(user_agent: str) -> str:
    """Detectar modelo específico del dispositivo desde el User-Agent"""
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
    # Por defecto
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
    """Detectar la marca del dispositivo"""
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
    else:
        return "Desconocido"


def get_device_fingerprint(user_agent: str) -> str:
    """Genera una huella digital única del dispositivo"""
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
        ua_parsed = parse_user_agent_fallback(user_agent)
        os_family = ua_parsed.os.family
        if ua_parsed.is_mobile:
            device_family = "Mobile"
        elif ua_parsed.is_tablet:
            device_family = "Tablet"
        elif ua_parsed.is_pc:
            device_family = "Desktop"
        else:
            device_family = "Unknown"
    
    return f"{device_brand}|{device_model}|{os_family}|{device_family}"


def get_client_info(request: Request) -> dict:
    """Extraer información avanzada del cliente desde la request"""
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
        ua_parsed = parse_user_agent_fallback(user_agent)
        if ua_parsed.is_mobile:
            device_type = "Mobile"
        elif ua_parsed.is_tablet:
            device_type = "Tablet"
        elif ua_parsed.is_pc:
            device_type = "Desktop"
        else:
            device_type = "Unknown"
        browser = ua_parsed.browser.family
        os_name = ua_parsed.os.family
    
    device_model = get_device_model(user_agent)
    device_brand = get_device_brand(user_agent)
    
    ip_address = request.headers.get("x-forwarded-for")
    if not ip_address:
        ip_address = request.headers.get("x-real-ip")
    if not ip_address and request.client:
        ip_address = request.client.host
    if ip_address and "," in ip_address:
        ip_address = ip_address.split(",")[0].strip()
    if not ip_address:
        ip_address = "Unknown"
    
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
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }


async def log_activity(
    user_id: str, 
    action: str, 
    details: dict = None, 
    ip_address: str = None, 
    user_agent: str = None,
    location: str = None,
    status: str = "success"
):
    """Registrar actividad del usuario"""
    try:
        supabase_admin = get_supabase_admin()
        
        activity_data = {
            "user_id": user_id,
            "action": action,
            "details": details or {},
            "ip_address": ip_address,
            "user_agent": user_agent,
            "location": location or "Ubicación desconocida",
            "status": status,
            "created_at": datetime.utcnow().isoformat()
        }
        
        result = supabase_admin.table("activity_log").insert(activity_data).execute()
        print(f"✅ [ACTIVITY] Registrada: {action} para {user_id}")
        return result.data[0] if result.data else None
    except Exception as e:
        print(f"⚠️ [ACTIVITY] Error: {str(e)}")
        return None


async def log_login_history(
    user_id: str, 
    email: str, 
    login_type: str, 
    ip_address: str = None, 
    user_agent: str = None,
    device_info: dict = None,
    location: str = None,
    status: str = "success"
):
    """Registrar historial de inicio de sesión"""
    try:
        supabase_admin = get_supabase_admin()
        
        login_data = {
            "user_id": user_id,
            "email": email,
            "login_type": login_type,
            "ip_address": ip_address,
            "user_agent": user_agent,
            "device_name": device_info.get("device_name") if device_info else None,
            "device_type": device_info.get("device_type") if device_info else None,
            "device_brand": device_info.get("device_brand") if device_info else None,
            "device_model": device_info.get("device_model") if device_info else None,
            "browser": device_info.get("browser") if device_info else None,
            "os": device_info.get("os") if device_info else None,
            "device_fingerprint": device_info.get("device_fingerprint") if device_info else None,
            "location": location or "Ubicación desconocida",
            "status": status,
            "created_at": datetime.utcnow().isoformat()
        }
        
        result = supabase_admin.table("login_history").insert(login_data).execute()
        print(f"✅ [LOGIN_HISTORY] Registrado: {login_type} para {email}")
        return result.data[0] if result.data else None
    except Exception as e:
        print(f"⚠️ [LOGIN_HISTORY] Error: {str(e)}")
        return None


# ============================================
# ✅ ENDPOINTS DE SESIONES
# ============================================

@router.get("/", response_model=List[SessionResponse])
async def get_sessions(request: Request, current_user: dict = Depends(get_current_user)):
    """
    Obtener todas las sesiones del usuario.
    
    Retorna todas las sesiones (activas y revocadas) con su estado.
    """
    
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    
    print(f"🔍 [GET_SESSIONS] Usuario: {email} (ID: {user_id})")
    
    auth_header = request.headers.get("authorization", "")
    current_token = None
    if auth_header.startswith("Bearer "):
        current_token = auth_header.replace("Bearer ", "")
    
    supabase = get_supabase_admin()
    
    try:
        response = supabase.table("user_sessions").select("*")\
            .eq("user_id", user_id)\
            .order("last_activity", desc=True)\
            .execute()
        
        print(f"📊 [GET_SESSIONS] Encontradas {len(response.data) if response.data else 0} sesiones")
        
        if not response.data:
            return []
        
        sessions = []
        for session in response.data:
            is_current = False
            if current_token and session.get("session_token"):
                is_current = (session["session_token"] == current_token)
            
            last_activity = session.get("last_activity")
            if isinstance(last_activity, str):
                last_activity = datetime.fromisoformat(last_activity.replace('Z', '+00:00').replace('+00', ''))
            elif not last_activity:
                last_activity = datetime.now()
            
            created_at = session.get("created_at")
            if isinstance(created_at, str):
                created_at = datetime.fromisoformat(created_at.replace('Z', '+00:00').replace('+00', ''))
            elif not created_at:
                created_at = datetime.now()
            
            device_name = session.get("device_model") or session.get("device_name", "Dispositivo desconocido")
            if session.get("device_brand") and session.get("device_brand") != "Desconocido":
                if session.get("device_brand") not in device_name:
                    device_name = f"{session.get('device_brand')} {device_name}"
            
            sessions.append(SessionResponse(
                id=session["id"],
                device_name=device_name,
                device_type=session.get("device_type", "Unknown"),
                browser=session.get("browser", "Unknown"),
                os=session.get("os", "Unknown"),
                ip_address=session.get("ip_address", "Unknown"),
                location=session.get("location") or "Ubicación desconocida",
                is_current=is_current,
                last_activity=last_activity,
                created_at=created_at
            ))
        
        return sessions
        
    except Exception as e:
        print(f"❌ [GET_SESSIONS] Error: {str(e)}")
        import traceback
        traceback.print_exc()
        return []


# ✅ NUEVO: GET /sessions/active-sessions
@router.get("/active-sessions", response_model=List[ActiveSessionResponse])
async def get_active_sessions_endpoint(
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """
    Obtener SOLO las sesiones activas del usuario.
    
    Las sesiones activas son aquellas que:
    - Tienen is_current=True
    - No fueron revocadas
    - No expiraron por inactividad
    
    Usado por el frontend para mostrar dispositivos conectados.
    """
    
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    
    print(f"🔍 [ACTIVE_SESSIONS] Usuario: {email} (ID: {user_id})")
    
    auth_header = request.headers.get("authorization", "")
    current_token = None
    if auth_header.startswith("Bearer "):
        current_token = auth_header.replace("Bearer ", "")
    
    try:
        # Usar la utilidad de session_utils
        active_sessions = await get_active_sessions(user_id)
        
        print(f"📊 [ACTIVE_SESSIONS] Encontradas {len(active_sessions)} sesiones activas")
        
        if not active_sessions:
            return []
        
        result = []
        for session in active_sessions:
            is_current = False
            if current_token and session.get("session_token"):
                is_current = (session["session_token"] == current_token)
            
            last_activity = session.get("last_activity")
            if isinstance(last_activity, str):
                last_activity = datetime.fromisoformat(last_activity.replace('Z', '+00:00').replace('+00', ''))
            elif not last_activity:
                last_activity = datetime.now()
            
            created_at = session.get("created_at")
            if isinstance(created_at, str):
                created_at = datetime.fromisoformat(created_at.replace('Z', '+00:00').replace('+00', ''))
            elif not created_at:
                created_at = datetime.now()
            
            device_name = session.get("device_model") or session.get("device_name", "Dispositivo desconocido")
            if session.get("device_brand") and session.get("device_brand") != "Desconocido":
                if session.get("device_brand") not in device_name:
                    device_name = f"{session.get('device_brand')} {device_name}"
            
            result.append(ActiveSessionResponse(
                id=session["id"],
                device_name=device_name,
                device_type=session.get("device_type", "Unknown"),
                browser=session.get("browser", "Unknown"),
                os=session.get("os", "Unknown"),
                ip_address=session.get("ip_address", "Unknown"),
                location=session.get("location") or "Ubicación desconocida",
                is_current=is_current,
                last_activity=last_activity,
                created_at=created_at
            ))
        
        return result
        
    except Exception as e:
        print(f"❌ [ACTIVE_SESSIONS] Error: {str(e)}")
        import traceback
        traceback.print_exc()
        return []


# ✅ NUEVO: POST /sessions/create
@router.post("/create")
async def create_session_endpoint(request: Request, current_user: dict = Depends(get_current_user)):
    """Crear una nueva sesión para el usuario actual"""
    
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    
    # Usar create_user_session de auth.py
    from .auth import create_user_session
    
    session = await create_user_session(request, user_id, email)
    
    if not session:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al crear la sesión"
        )
    
    return {"message": "Sesión creada correctamente", "session": session}


# ✅ MEJORADO: POST /sessions/revoke-session/{session_id}
@router.post("/revoke-session/{session_id}")
async def revoke_specific_session(
    session_id: str,
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """
    Revocar una sesión específica (por ID).
    
    Usado cuando el usuario quiere cerrar sesión en OTRO dispositivo
    desde su dispositivo actual.
    """
    
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    client_info = get_client_info(request)
    
    print(f"🔒 [REVOKE_SESSION] Usuario: {email} - Revocando sesión: {session_id}")
    
    # Verificar que la sesión pertenece al usuario
    session_info = await get_session_by_token(user_id, session_id)
    
    # Usar la utilidad de session_utils
    success = await revoke_session(session_id, user_id)
    
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sesión no encontrada o no se pudo revocar"
        )
    
    # Registrar actividad
    await log_activity(
        user_id=user_id,
        action="session_revoked_remotely",
        details={
            "session_id": session_id,
            "revoked_from_device": client_info["device_name"]
        },
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"]
    )
    
    print(f"✅ [REVOKE_SESSION] Sesión revocada: {session_id}")
    
    return {"message": "Sesión revocada correctamente", "session_id": session_id}


# ✅ MEJORADO: POST /sessions/revoke-all
@router.post("/revoke-all")
async def revoke_all_sessions(
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """
    Revocar todas las sesiones EXCEPTO la actual.
    
    Usado cuando el usuario quiere cerrar sesión en todos los demás
    dispositivos excepto en el que está usando.
    """
    
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    client_info = get_client_info(request)
    
    auth_header = request.headers.get("authorization", "")
    current_token = None
    if auth_header.startswith("Bearer "):
        current_token = auth_header.replace("Bearer ", "")
    
    print(f"🔒 [REVOKE_ALL] Usuario: {email} - Revocando todas las demás sesiones")
    
    # Usar la utilidad de session_utils
    revoked_count = await revoke_all_user_sessions(
        user_id=user_id,
        except_token=current_token,
        reason="user_revoked_all"
    )
    
    # Registrar actividad
    await log_activity(
        user_id=user_id,
        action="all_sessions_revoked",
        details={
            "revoked_count": revoked_count,
            "current_device": client_info["device_name"]
        },
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"]
    )
    
    print(f"✅ [REVOKE_ALL] Se revocaron {revoked_count} sesiones")
    
    return {
        "message": f"Se cerraron {revoked_count} sesiones en otros dispositivos",
        "revoked_count": revoked_count
    }


# ✅ MEJORADO: POST /sessions/update-activity
@router.post("/update-activity")
async def update_activity_endpoint(
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """
    Actualizar la última actividad de la sesión actual.
    
    Llamado desde el frontend en cada interacción del usuario
    (mouse, teclado, scroll, etc.) para mantener la sesión activa.
    """
    
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    
    auth_header = request.headers.get("authorization", "")
    current_token = None
    if auth_header.startswith("Bearer "):
        current_token = auth_header.replace("Bearer ", "")
    
    if not current_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se pudo identificar la sesión actual"
        )
    
    # Usar la utilidad de session_utils
    success = await update_session_activity(user_id, current_token)
    
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sesión no encontrada"
        )
    
    return {
        "message": "Actividad actualizada",
        "new_last_activity": datetime.utcnow().isoformat()
    }


# ✅ NUEVO: GET /sessions/check-timeout
@router.get("/check-timeout", response_model=TimeoutCheckResponse)
async def check_timeout_endpoint(
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """
    Verificar si la sesión actual ha expirado por inactividad.
    
    Usado por el frontend cada 60 segundos para:
    - Detectar si la sesión expiró
    - Mostrar advertencia si queda poco tiempo
    - Forzar logout si expiró
    """
    
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    
    auth_header = request.headers.get("authorization", "")
    current_token = None
    if auth_header.startswith("Bearer "):
        current_token = auth_header.replace("Bearer ", "")
    
    if not current_token:
        return TimeoutCheckResponse(
            is_expired=True,
            is_revoked=False,
            minutes_remaining=0,
            seconds_remaining=0,
            show_warning=False,
            last_activity=None,
            reason="not_found"
        )
    
    # Usar la utilidad de session_utils
    result = await check_session_timeout(user_id, current_token)
    
    print(f"⏰ [CHECK_TIMEOUT] Usuario: {email}")
    print(f"   - is_expired: {result['is_expired']}")
    print(f"   - minutes_remaining: {result['minutes_remaining']}")
    print(f"   - show_warning: {result['show_warning']}")
    print(f"   - reason: {result.get('reason')}")
    
    # Si expiró, revocar la sesión
    if result["is_expired"]:
        await revoke_expired_session(user_id, current_token)
        print(f"⚠️ [CHECK_TIMEOUT] Sesión revocada por: {result.get('reason')}")
    
    return TimeoutCheckResponse(
        is_expired=result["is_expired"],
        is_revoked=result["is_revoked"],
        minutes_remaining=result["minutes_remaining"],
        seconds_remaining=result["seconds_remaining"],
        show_warning=result["show_warning"],
        last_activity=result.get("last_activity"),
        reason=result.get("reason")
    )


# ✅ NUEVO: POST /sessions/extend-session
@router.post("/extend-session", response_model=ExtendSessionResponse)
async def extend_session_endpoint(
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """
    Extender la sesión actual actualizando la última actividad.
    
    Usado por el frontend cuando el usuario hace clic en
    "Continuar sesión" en el modal de advertencia.
    """
    
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    
    auth_header = request.headers.get("authorization", "")
    current_token = None
    if auth_header.startswith("Bearer "):
        current_token = auth_header.replace("Bearer ", "")
    
    if not current_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se pudo identificar la sesión actual"
        )
    
    # Usar la utilidad de session_utils
    success = await update_session_activity(user_id, current_token)
    
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sesión no encontrada"
        )
    
    new_last_activity = datetime.utcnow().isoformat()
    
    print(f"✅ [EXTEND_SESSION] Sesión extendida para {email}")
    print(f"   Nueva última actividad: {new_last_activity}")
    
    return ExtendSessionResponse(
        message="Sesión extendida correctamente",
        extended=True,
        timeout_minutes=SESSION_TIMEOUT_MINUTES,
        new_last_activity=new_last_activity
    )


# ✅ NUEVO: GET /sessions/config
@router.get("/config")
async def get_config_endpoint(
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """
    Obtener la configuración actual de sesiones.
    
    Usado por el frontend para saber:
    - Timeout en minutos
    - Tiempo de advertencia
    - Intervalo de verificación
    """
    
    config = get_session_config()
    
    return config


# ============================================
# ENDPOINTS DE HISTORIAL
# ============================================

@router.get("/activity", response_model=List[ActivityLogResponse])
async def get_activity_log(
    limit: int = 50,
    offset: int = 0,
    action_filter: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Obtener historial de actividad del usuario"""
    
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    
    print(f"📋 [GET_ACTIVITY] Usuario: {email}")
    
    supabase = get_supabase_admin()
    
    try:
        query = supabase.table("activity_log").select("*")\
            .eq("user_id", user_id)\
            .order("created_at", desc=True)\
            .limit(min(limit, 100))\
            .offset(offset)
        
        if action_filter:
            query = query.eq("action", action_filter)
        
        response = query.execute()
        
        activities = []
        for act in response.data:
            created_at = act.get("created_at")
            if isinstance(created_at, str):
                created_at = datetime.fromisoformat(created_at.replace('Z', '+00:00').replace('+00', ''))
            elif not created_at:
                created_at = datetime.now()
            
            activities.append(ActivityLogResponse(
                id=act["id"],
                action=act["action"],
                details=act.get("details"),
                ip_address=act.get("ip_address"),
                location=act.get("location") or "Ubicación desconocida",
                status=act.get("status", "success"),
                created_at=created_at
            ))
        
        return activities
        
    except Exception as e:
        print(f"❌ [GET_ACTIVITY] Error: {str(e)}")
        return []


@router.get("/login-history", response_model=List[LoginHistoryResponse])
async def get_login_history(
    limit: int = 50,
    offset: int = 0,
    current_user: dict = Depends(get_current_user)
):
    """Obtener historial de inicios de sesión"""
    
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    
    print(f"📋 [GET_LOGIN_HISTORY] Usuario: {email}")
    
    supabase = get_supabase_admin()
    
    try:
        response = supabase.table("login_history").select("*")\
            .eq("user_id", user_id)\
            .order("created_at", desc=True)\
            .limit(min(limit, 100))\
            .offset(offset)\
            .execute()
        
        history = []
        for item in response.data:
            created_at = item.get("created_at")
            if isinstance(created_at, str):
                created_at = datetime.fromisoformat(created_at.replace('Z', '+00:00').replace('+00', ''))
            elif not created_at:
                created_at = datetime.now()
            
            device_name = item.get("device_model") or item.get("device_name", "Desconocido")
            if item.get("device_brand") and item.get("device_brand") != "Desconocido":
                if item.get("device_brand") not in device_name:
                    device_name = f"{item.get('device_brand')} {device_name}"
            
            history.append(LoginHistoryResponse(
                id=item["id"],
                login_type=item["login_type"],
                ip_address=item.get("ip_address"),
                device_name=device_name,
                device_type=item.get("device_type"),
                browser=item.get("browser"),
                os=item.get("os"),
                location=item.get("location") or "Ubicación desconocida",
                status=item.get("status", "success"),
                created_at=created_at
            ))
        
        print(f"✅ [GET_LOGIN_HISTORY] Retornando {len(history)} registros")
        return history
        
    except Exception as e:
        print(f"❌ [GET_LOGIN_HISTORY] Error: {str(e)}")
        return []


@router.get("/security-changes", response_model=List[SecurityChangeResponse])
async def get_security_changes(
    limit: int = 50,
    offset: int = 0,
    change_type_filter: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Obtener historial de cambios de seguridad"""
    
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    
    print(f"📋 [GET_SECURITY_CHANGES] Usuario: {email}")
    
    supabase = get_supabase_admin()
    
    try:
        query = supabase.table("security_changes").select("*")\
            .eq("user_id", user_id)\
            .order("created_at", desc=True)\
            .limit(min(limit, 100))\
            .offset(offset)
        
        if change_type_filter:
            query = query.eq("change_type", change_type_filter)
        
        response = query.execute()
        
        changes = []
        for item in response.data:
            created_at = item.get("created_at")
            if isinstance(created_at, str):
                created_at = datetime.fromisoformat(created_at.replace('Z', '+00:00').replace('+00', ''))
            elif not created_at:
                created_at = datetime.now()
            
            changes.append(SecurityChangeResponse(
                id=item["id"],
                change_type=item["change_type"],
                old_value=item.get("old_value"),
                new_value=item.get("new_value"),
                ip_address=item.get("ip_address"),
                location=item.get("location") or "Ubicación desconocida",
                status=item.get("status", "success"),
                created_at=created_at
            ))
        
        return changes
        
    except Exception as e:
        print(f"❌ [GET_SECURITY_CHANGES] Error: {str(e)}")
        return []


@router.get("/security-stats")
async def get_security_stats(current_user: dict = Depends(get_current_user)):
    """Obtener estadísticas de seguridad del usuario"""
    
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")
    
    print(f"📊 [SECURITY_STATS] Solicitando estadísticas para: {email}")
    
    supabase = get_supabase_admin()
    
    try:
        # Contar logins totales
        login_count = supabase.table("login_history")\
            .select("id", count="exact")\
            .eq("user_id", user_id)\
            .execute()
        
        total_logins = login_count.count if hasattr(login_count, 'count') else 0
        
        # Contar dispositivos únicos
        devices = supabase.table("login_history")\
            .select("device_type, os")\
            .eq("user_id", user_id)\
            .execute()
        
        unique_device_keys = set()
        for d in devices.data:
            device_type = d.get("device_type", "unknown")
            os_name = d.get("os", "unknown")
            key = f"{device_type}|{os_name}"
            unique_device_keys.add(key)
        
        unique_devices = len(unique_device_keys)
        
        # Último login
        last_login_data = supabase.table("login_history")\
            .select("*")\
            .eq("user_id", user_id)\
            .order("created_at", desc=True)\
            .limit(1)\
            .execute()
        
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
                "ip": last_login_item.get("ip_address")
            }
        
        # Passkey status
        passkey_response = supabase.table("passkeys").select("id", count="exact").eq("user_id", user_id).execute()
        has_passkey = passkey_response.count > 0 if hasattr(passkey_response, 'count') else False
        
        # 2FA status
        profile_response = supabase.table("profiles").select("two_factor_enabled").eq("id", user_id).execute()
        two_factor_enabled = False
        if profile_response.data:
            two_factor_enabled = profile_response.data[0].get("two_factor_enabled", False)
        
        # Security score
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
        
        # Recomendaciones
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
            "has_passkey": has_passkey
        }
        
    except Exception as e:
        print(f"❌ [SECURITY_STATS] Error: {str(e)}")
        import traceback
        traceback.print_exc()
        return {
            "total_logins": 0,
            "unique_devices": 0,
            "last_login": None,
            "security_score": 0,
            "recommendations": ["No se pudieron cargar las estadísticas de seguridad"],
            "has_passkey": False
        }


# ============================================
# PRINT DE DEPURACIÓN AL CARGAR EL ARCHIVO
# ============================================

print(f"✅ [sessions.py] Router creado con prefix: {router.prefix}")
print(f"   Rutas definidas: {len(router.routes)}")
for route in router.routes:
    if hasattr(route, 'path'):
        print(f"   - {route.path}")