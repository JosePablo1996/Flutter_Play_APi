# backend/app/routers/auth.py
"""
Router de autenticación.

Cambios v3.6.8:
- ✅ Biometría independiente por dispositivo (device_id / device_fingerprint) en /biometric/enable y /biometric/login.
- ✅ Sincronización de versión con la API v3.6.8 (validación estricta de sesiones activas y política de sesión única).
- ✅ get_current_user ahora valida vigencia de sesión en user_sessions vía dependencies.get_current_user.
- ✅ Logs de diagnóstico en /biometric/login cuando falla la validación o rotación de la credencial biométrica.
- ✅ Revocación de refresh_tokens previos al iniciar sesión en un nuevo dispositivo (session_manager.py).
- ✅ Estandarización de motivos (revoked_all, concurrent_login, timeout, not_found) en sessions.py.
- ✅ En DELETE /account, la contraseña incorrecta devuelve 400 para no disparar cierre de sesión por token expirado.
- ✅ Evita duplicar login_history en 2fa_pending (se registra el acceso definitivo en 2FA).

Cambios v3.6.7:
- ✅ Agrega endpoint DELETE /api/v1/auth/account para eliminación definitiva de cuenta.

Cambios v3.6.6:
- ✅ Sincronización de versión con la API v3.6.6 y flujo de sesiones (revocación actual, cierre masivo y purga de historial).

Cambios v3.6.5:
- ✅ Alinea el reenvío de metadatos de dispositivo/web y Client Hints hacia login_alerts / session_manager.

Cambios v3.6.4:
- ✅ Soporte opcional de X-Login-Reason: biometric en /refresh (sin alertar en renovaciones silenciosas).
- ✅ Conserva alerta biométrica explícita en /biometric/login (auth_method="biometric").
- ✅ Reenvía metadatos de dispositivo (marca, modelo, SO, versión de app y ubicación) a login_alerts.

Cambios v3.6.3:
- ✅ Conserva exportaciones requeridas por otros routers (get_current_user, two_factor_tokens, otp_storage).
- ✅ Normalización consistente de email y manejo seguro de errores en /login-otp-request y /login-with-otp.
- ✅ Limpieza de cabecera Authorization y respuestas explícitas en /logout y /refresh.
"""

from datetime import timedelta
import hashlib
import os
import random
import secrets
from typing import Optional

from dotenv import load_dotenv
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Response,
    status,
)
import httpx
from pydantic import BaseModel
from supabase import Client, create_client

from ..auth import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    add_password_to_history,
    check_password_reused,
    create_access_token,
    decode_access_token,
    get_password_hash,
    issue_tokens,
    revoke_all_user_refresh_tokens,
    revoke_refresh_token,
    store_refresh_token,
    verify_refresh_token,
)
from ..dependencies import get_current_user as _validate_and_get_current_user
from ..extensions import limiter
from ..models import (
    ChangePasswordRequest,
    RefreshResponse,
    RefreshTokenRequest,
    TokenResponse,
    UserLogin,
    UserRegister,
    UserResponse,
)
from ..services.activity_logger import (
    log_activity,
    log_login_history,
    log_security_change,
)
from ..services.email_service import EmailService
from ..services.login_alerts import record_login_and_maybe_alert_sync
from ..services.session_manager import (
    create_user_session,
    get_client_info,
)
from ..services.temp_store import (
    otp_store,
    put_otp,
    put_tfa_token,
    tfa_store,
)
from ..utils.datetime_utils import utcnow
from ..utils.session_utils import (
    revoke_all_user_sessions,
    revoke_session_by_token,
)

load_dotenv()

SUPABASE_URL = (os.getenv("SUPABASE_URL") or "").strip()
SUPABASE_ANON_KEY = (os.getenv("SUPABASE_ANON_KEY") or "").strip()
SUPABASE_SERVICE_KEY = (os.getenv("SUPABASE_SERVICE_KEY") or "").strip()

PASSWORD_HISTORY_LIMIT = 5
PASSWORD_HISTORY_NOTICE = (
    "Tu contraseña quedó registrada en el historial de seguridad; "
    "no podrás reutilizarla al cambiarla."
)

router = APIRouter(prefix="/auth", tags=["Autenticación"])

# Exportaciones para compatibilidad con otros routers (ej. two_factor.py)
get_current_user = _validate_and_get_current_user
otp_storage = otp_store
two_factor_tokens = tfa_store


def _get_supabase_admin() -> Client:
    if not SUPABASE_URL or not SUPABASE_SERVICE_KEY:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Configuración de Supabase incompleta en el servidor",
        )
    return create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)


def _get_supabase_anon() -> Client:
    if not SUPABASE_URL or not SUPABASE_ANON_KEY:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Configuración pública de Supabase incompleta en el servidor",
        )
    return create_client(SUPABASE_URL, SUPABASE_ANON_KEY)


# ============================================
# MODELOS Y HELPERS DE BIOMETRÍA / ALERTAS / HISTORIAL
# ============================================

class BiometricEnableRequest(BaseModel):
    device_id: Optional[str] = None
    device_fingerprint: Optional[str] = None


class BiometricLoginRequest(BaseModel):
    biometric_token: str
    device_id: Optional[str] = None
    device_fingerprint: Optional[str] = None


class DeleteAccountRequest(BaseModel):
    password: Optional[str] = None


def _hash_biometric_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _resolve_device_id(
    request: Request,
    client_info: dict,
    body_device_id: Optional[str] = None,
) -> str:
    raw = (
        (body_device_id or "").strip()
        or (request.headers.get("x-device-id") or "").strip()
        or (request.headers.get("x-installation-id") or "").strip()
    )
    if raw:
        return raw[:128]

    fallback_source = "|".join(
        [
            str(client_info.get("device_name") or "unknown"),
            str(client_info.get("os") or "unknown"),
            str(client_info.get("device_type") or "unknown"),
        ]
    )
    return "dev_" + hashlib.sha256(fallback_source.encode("utf-8")).hexdigest()[:24]


def _resolve_device_fingerprint(
    request: Request,
    body_fingerprint: Optional[str] = None,
) -> Optional[str]:
    raw = (
        (body_fingerprint or "").strip()
        or (request.headers.get("x-device-fingerprint") or "").strip()
    )
    return raw[:256] if raw else None


async def _safe_record_password_history(user_id: str, plain_password: str) -> None:
    """Registra el hash de una contraseña en el historial sin romper el flujo si falla."""
    if not user_id or not plain_password:
        return
    try:
        await add_password_to_history(user_id, get_password_hash(plain_password))
    except Exception as e:
        print(f"⚠️ [PASSWORD_HISTORY] No se pudo guardar hash para {user_id}: {e}")


def _revoke_user_biometric_credentials(
    supabase_admin: Client,
    user_id: str,
    *,
    device_id: Optional[str] = None,
    reason: str = "revoked",
) -> int:
    now_iso = utcnow().isoformat()
    query = (
        supabase_admin.table("biometric_credentials")
        .select("id")
        .eq("user_id", user_id)
        .eq("is_active", True)
        .is_("revoked_at", "null")
    )
    if device_id:
        query = query.eq("device_id", device_id)

    existing = query.execute()
    count = len(existing.data or [])
    if count > 0:
        update_query = (
            supabase_admin.table("biometric_credentials")
            .update(
                {
                    "is_active": False,
                    "revoked_at": now_iso,
                    "revoked_reason": reason,
                }
            )
            .eq("user_id", user_id)
            .eq("is_active", True)
            .is_("revoked_at", "null")
        )
        if device_id:
            update_query = update_query.eq("device_id", device_id)
        update_query.execute()
    return count


def _clean_header(request: Request, header_name: str) -> Optional[str]:
    raw = (request.headers.get(header_name) or "").strip()
    if not raw or raw.lower() in ("unknown", "null", "none", "other"):
        return None
    return raw


def _extract_request_location(request: Request, client_info: dict) -> Optional[str]:
    for header in ("x-geo-location", "cf-ipcity", "x-vercel-ip-city"):
        val = _clean_header(request, header)
        if val:
            return val
    loc = client_info.get("location")
    if isinstance(loc, str) and loc.strip() and loc.strip().lower() != "unknown":
        return loc.strip()
    return None


def _schedule_login_alert(
    background_tasks: BackgroundTasks,
    request: Request,
    client_info: dict,
    *,
    user_id: str,
    user_email: str,
    user_name: str,
    auth_method: str,
) -> None:
    forwarded = request.headers.get("x-forwarded-for", "")
    ip_address = (
        forwarded.split(",")[0].strip()
        if forwarded
        else (client_info.get("ip_address") or "unknown")
    )
    user_agent = client_info.get("user_agent") or request.headers.get("user-agent", "")

    device_brand = _clean_header(request, "x-device-brand")
    device_model = _clean_header(request, "x-device-model")
    os_name = _clean_header(request, "x-os-name")
    os_version = _clean_header(request, "x-os-version")
    app_version = _clean_header(request, "x-app-version")
    location_label = _extract_request_location(request, client_info)

    if device_brand and device_model:
        device_label = (
            device_model
            if device_model.lower().startswith(device_brand.lower())
            else f"{device_brand} {device_model}"
        )
    else:
        device_label = (
            device_model
            or client_info.get("device_name")
            or (user_agent[:60] if user_agent else "Dispositivo")
        )

    background_tasks.add_task(
        record_login_and_maybe_alert_sync,
        user_id=user_id,
        user_email=user_email,
        user_name=user_name or user_email,
        auth_method=auth_method,
        ip_address=ip_address,
        user_agent=user_agent,
        device_label=device_label,
        location_label=location_label,
        device_brand=device_brand,
        device_model=device_model,
        os_name=os_name,
        os_version=os_version,
        app_version=app_version,
    )


schedule_login_alert = _schedule_login_alert


# ============================================
# REGISTRO
# ============================================

@router.post("/register", response_model=TokenResponse)
@limiter.limit("3/minute")
async def register(request: Request, response: Response, user_data: UserRegister):
    normalized_email = user_data.email.strip().lower()
    if not SUPABASE_URL or not SUPABASE_ANON_KEY:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Configuración de Supabase incompleta en el servidor",
        )

    url = f"{SUPABASE_URL}/auth/v1/signup"
    headers = {
        "apikey": SUPABASE_ANON_KEY,
        "Content-Type": "application/json",
    }
    payload = {
        "email": normalized_email,
        "password": user_data.password,
        "data": {"full_name": user_data.full_name},
    }

    async with httpx.AsyncClient(timeout=15.0) as client:
        signup_resp = await client.post(url, headers=headers, json=payload)

        if signup_resp.status_code not in (200, 201):
            error_detail = "Error al registrar usuario"
            try:
                if "user already registered" in str(signup_resp.json()).lower():
                    error_detail = "El email ya está registrado"
            except Exception:
                pass
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=error_detail,
            )

        result = signup_resp.json()
        user_id = result.get("user", {}).get("id")
        email = (result.get("user", {}).get("email") or normalized_email).strip().lower()

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo obtener el ID del usuario registrado",
        )

    try:
        supabase_admin = _get_supabase_admin()
        now_iso = utcnow().isoformat()
        supabase_admin.table("profiles").upsert(
            {
                "id": user_id,
                "email": email,
                "full_name": user_data.full_name,
                "student_id": user_data.student_id,
                "university": user_data.university,
                "role": "user",
                "two_factor_enabled": False,
                "two_factor_secret": None,
                "created_at": now_iso,
                "updated_at": now_iso,
            },
            on_conflict="id",
        ).execute()
    except Exception as e:
        print(f"⚠️ [REGISTER] Error perfil: {e}")

    access_token, refresh_token = issue_tokens(user_id, email, "user")

    client_info = get_client_info(request)
    await create_user_session(request, user_id, email, access_token, reason="new_login")

    store_refresh_token(
        user_id=user_id,
        raw_token=refresh_token,
        session_token=access_token,
        device_name=client_info["device_name"],
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    await log_activity(
        user_id=user_id,
        action="user_registered",
        details={"email": email, "full_name": user_data.full_name},
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )
    await _safe_record_password_history(user_id, user_data.password)
    await log_activity(
        user_id=user_id,
        action="password_history_initialized",
        details={
            "notification": PASSWORD_HISTORY_NOTICE,
            "history_limit": PASSWORD_HISTORY_LIMIT,
        },
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    response.headers["X-Password-History-Notice"] = (
        "Password recorded in security history; reuse blocked."
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserResponse(
            id=user_id,
            email=email,
            full_name=user_data.full_name,
            student_id=user_data.student_id,
            university=user_data.university,
            role="user",
            two_factor_enabled=False,
        ),
    )


# ============================================
# LOGIN TRADICIONAL
# ============================================

@router.post("/login", response_model=TokenResponse)
@limiter.limit("5/minute")
async def login(
    request: Request,
    background_tasks: BackgroundTasks,
    user_data: UserLogin,
):
    normalized_email = user_data.email.strip().lower()
    if not SUPABASE_URL or not SUPABASE_ANON_KEY:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Configuración de Supabase incompleta en el servidor",
        )

    client_info = get_client_info(request)
    url = f"{SUPABASE_URL}/auth/v1/token?grant_type=password"
    headers = {
        "apikey": SUPABASE_ANON_KEY,
        "Content-Type": "application/json",
    }
    payload = {"email": normalized_email, "password": user_data.password}

    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.post(url, headers=headers, json=payload)

        if response.status_code != 200:
            await log_login_history(
                user_id="unknown",
                email=normalized_email,
                login_type="password",
                ip_address=client_info["ip_address"],
                user_agent=client_info["user_agent"],
                device_info=client_info,
                status="failed",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Email o contraseña incorrectos",
            )

        result = response.json()
        user_id = result.get("user", {}).get("id")
        email = (result.get("user", {}).get("email") or normalized_email).strip().lower()
        user_meta = result.get("user", {}).get("user_metadata") or {}

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No se pudo obtener el usuario autenticado",
        )

    profile = {}
    try:
        supabase_admin = _get_supabase_admin()
        profile_res = supabase_admin.table("profiles").select("*").eq("id", user_id).execute()
        if profile_res.data:
            profile = profile_res.data[0]
        else:
            fallback_name = user_meta.get("full_name") or email.split("@")[0]
            now_iso = utcnow().isoformat()
            new_profile = {
                "id": user_id,
                "email": email,
                "full_name": fallback_name,
                "role": "user",
                "two_factor_enabled": False,
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            supabase_admin.table("profiles").insert(new_profile).execute()
            profile = new_profile
    except Exception as e:
        print(f"⚠️ [LOGIN] Perfil: {e}")

    user_role = profile.get("role", "user")
    two_factor_enabled = bool(profile.get("two_factor_enabled", False))
    full_name = profile.get("full_name") or user_meta.get("full_name") or email.split("@")[0]

    if two_factor_enabled:
        secret = profile.get("two_factor_secret")
        if secret:
            temp_token = secrets.token_urlsafe(32)
            put_tfa_token(
                temp_token,
                {
                    "secret": secret,
                    "user_id": user_id,
                    "email": email,
                    "expires_at": utcnow() + timedelta(minutes=5),
                    "attempts": 0,
                },
            )
            # 2FA es un paso de verificación previo, no un inicio de sesión definitivo
            await log_activity(
                user_id=user_id,
                action="2fa_pending",
                details={"login_type": "2fa", "device": client_info["device_name"]},
                ip_address=client_info["ip_address"],
                user_agent=client_info["user_agent"],
            )
            return TokenResponse(
                access_token=None,
                refresh_token=None,
                requires_2fa=True,
                temp_token=temp_token,
                message="Se requiere autenticación de dos factores",
                user=UserResponse(
                    id=user_id,
                    email=email,
                    full_name=full_name,
                    avatar_url=profile.get("avatar_url"),
                    role=user_role,
                    two_factor_enabled=True,
                ),
            )

    access_token, refresh_token = issue_tokens(user_id, email, user_role)

    await create_user_session(request, user_id, email, access_token, reason="new_login")
    store_refresh_token(
        user_id=user_id,
        raw_token=refresh_token,
        session_token=access_token,
        device_name=client_info["device_name"],
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    try:
        _schedule_login_alert(
            background_tasks,
            request,
            client_info,
            user_id=user_id,
            user_email=email,
            user_name=full_name,
            auth_method="password",
        )
    except Exception as e:
        print(f"⚠️ [LOGIN] Alerta dispositivo: {e}")

    await log_login_history(
        user_id=user_id,
        email=email,
        login_type="password",
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
        device_info=client_info,
        status="success",
    )
    await log_activity(
        user_id=user_id,
        action="login",
        details={"login_type": "password", "device": client_info["device_name"]},
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserResponse(
            id=user_id,
            email=email,
            full_name=full_name,
            student_id=profile.get("student_id"),
            university=profile.get("university"),
            avatar_url=profile.get("avatar_url"),
            banner_url=profile.get("banner_url"),
            currency=profile.get("currency", "USD"),
            monthly_budget=float(profile.get("monthly_budget", 1000)),
            role=user_role,
            two_factor_enabled=two_factor_enabled,
        ),
    )


# ============================================
# LOGIN CON OTP (request + verify)
# ============================================

@router.post("/login-otp-request")
@limiter.limit("3/minute")
async def login_otp_request(request: Request, email: str):
    normalized_email = email.strip().lower()
    supabase_admin = _get_supabase_admin()
    client_info = get_client_info(request)

    user = (
        supabase_admin.table("profiles")
        .select("id, email, full_name, avatar_url, role")
        .ilike("email", normalized_email)
        .execute()
    )

    if not user.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El email no está registrado en el sistema",
        )

    user_data = user.data[0]
    user_id = user_data["id"]
    user_email = (user_data.get("email") or normalized_email).strip().lower()
    user_name = user_data.get("full_name", "usuario")

    otp_code = str(random.randint(100000, 999999))

    put_otp(
        f"login_{user_email}",
        {
            "code": otp_code,
            "expires_at": utcnow() + timedelta(minutes=10),
            "user_id": user_id,
            "attempts": 0,
            "purpose": "login",
        },
    )

    sent = await EmailService.send_login_otp_email(user_email, otp_code, user_name)
    if not sent:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al enviar el código OTP",
        )

    await log_activity(
        user_id=user_id,
        action="otp_requested",
        details={"login_type": "otp"},
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    return {
        "message": "Código OTP enviado a tu correo electrónico",
        "user": {
            "id": user_id,
            "email": user_email,
            "full_name": user_name,
            "avatar_url": user_data.get("avatar_url"),
            "role": user_data.get("role", "user"),
        },
    }


@router.post("/login-with-otp", response_model=TokenResponse)
@limiter.limit("5/minute")
async def login_with_otp(
    request: Request,
    background_tasks: BackgroundTasks,
    email: str,
    otp_code: str,
):
    normalized_email = email.strip().lower()
    clean_otp = otp_code.strip()
    client_info = get_client_info(request)
    storage_key = f"login_{normalized_email}"

    if storage_key not in otp_storage:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Código OTP no encontrado o expirado",
        )

    otp_data = otp_storage[storage_key]

    if otp_data.get("expires_at") and utcnow() > otp_data["expires_at"]:
        otp_storage.pop(storage_key, None)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El código OTP ha expirado",
        )

    if otp_data["attempts"] >= 5:
        otp_storage.pop(storage_key, None)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Demasiados intentos fallidos",
        )

    if otp_data["code"] != clean_otp:
        otp_data["attempts"] += 1
        otp_storage[storage_key] = otp_data
        remaining = 5 - otp_data["attempts"]
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Código incorrecto. Te quedan {remaining} intentos",
        )

    user_id = otp_data["user_id"]
    otp_storage.pop(storage_key, None)

    supabase_admin = _get_supabase_admin()
    profile_res = supabase_admin.table("profiles").select("*").eq("id", user_id).execute()
    profile = profile_res.data[0] if profile_res.data else {}

    user_role = profile.get("role", "user")
    two_factor_enabled = bool(profile.get("two_factor_enabled", False))
    user_email = (profile.get("email") or normalized_email).strip().lower()
    full_name = profile.get("full_name") or user_email.split("@")[0]

    access_token, refresh_token = issue_tokens(user_id, user_email, user_role)

    await create_user_session(request, user_id, user_email, access_token, reason="new_login")
    store_refresh_token(
        user_id=user_id,
        raw_token=refresh_token,
        session_token=access_token,
        device_name=client_info["device_name"],
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    try:
        _schedule_login_alert(
            background_tasks,
            request,
            client_info,
            user_id=user_id,
            user_email=user_email,
            user_name=full_name,
            auth_method="otp",
        )
    except Exception as e:
        print(f"⚠️ [LOGIN-OTP] Alerta dispositivo: {e}")

    await log_login_history(
        user_id=user_id,
        email=user_email,
        login_type="otp",
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
        device_info=client_info,
        status="success",
    )
    await log_activity(
        user_id=user_id,
        action="login",
        details={"login_type": "otp", "device": client_info["device_name"]},
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        requires_2fa=False,
        user=UserResponse(
            id=user_id,
            email=user_email,
            full_name=full_name,
            student_id=profile.get("student_id"),
            university=profile.get("university"),
            avatar_url=profile.get("avatar_url"),
            banner_url=profile.get("banner_url"),
            currency=profile.get("currency", "USD"),
            monthly_budget=float(profile.get("monthly_budget", 1000)),
            role=user_role,
            two_factor_enabled=two_factor_enabled,
        ),
    )


# ============================================
# BIOMETRÍA POR DISPOSITIVO (enable / login / disable)
# ============================================

@router.post("/biometric/enable")
@limiter.limit("10/minute")
async def enable_biometric(
    request: Request,
    body: Optional[BiometricEnableRequest] = None,
    current_user: dict = Depends(get_current_user),
):
    """Registra una credencial biométrica persistente para este dispositivo (sin borrar otros)."""
    user_id = current_user.get("sub")
    email = current_user.get("email")
    client_info = get_client_info(request)

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token inválido",
        )

    device_id = _resolve_device_id(request, client_info, body.device_id if body else None)
    device_fingerprint = _resolve_device_fingerprint(
        request,
        body.device_fingerprint if body else None,
    )

    supabase_admin = _get_supabase_admin()
    raw_token = secrets.token_urlsafe(48)
    token_hash = _hash_biometric_token(raw_token)
    now_iso = utcnow().isoformat()

    _revoke_user_biometric_credentials(
        supabase_admin,
        user_id,
        device_id=device_id,
        reason="replaced_on_device",
    )

    supabase_admin.table("biometric_credentials").insert(
        {
            "user_id": user_id,
            "device_id": device_id,
            "device_fingerprint": device_fingerprint,
            "token_hash": token_hash,
            "device_name": client_info["device_name"],
            "is_active": True,
            "revoked_at": None,
            "revoked_reason": None,
            "created_at": now_iso,
            "last_used_at": now_iso,
        }
    ).execute()

    await log_security_change(
        user_id=user_id,
        change_type="biometric_enabled",
        status="success",
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
        details={"device": client_info["device_name"], "device_id": device_id},
    )
    await log_activity(
        user_id=user_id,
        action="biometric_enabled",
        details={"device": client_info["device_name"], "device_id": device_id},
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    print(f"🖐️ [BIOMETRIC] Habilitada para {email} (device_id={device_id})")
    return {
        "enabled": True,
        "device_id": device_id,
        "biometric_token": raw_token,
    }


@router.post("/biometric/login")
@limiter.limit("10/minute")
async def login_with_biometric(
    request: Request,
    background_tasks: BackgroundTasks,
    body: BiometricLoginRequest,
):
    """Inicia sesión usando una credencial biométrica persistente por dispositivo."""
    raw_token = (body.biometric_token or "").strip()
    if not raw_token:
        print("⚠️ [BIOMETRIC-LOGIN] Token biométrico vacío o faltante")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credencial biométrica faltante",
        )

    client_info = get_client_info(request)
    token_hash = _hash_biometric_token(raw_token)
    requested_device_id = (
        (body.device_id or "").strip()
        or (request.headers.get("x-device-id") or "").strip()
        or (request.headers.get("x-installation-id") or "").strip()
        or None
    )
    device_fingerprint = _resolve_device_fingerprint(request, body.device_fingerprint)

    supabase_admin = _get_supabase_admin()

    cred_query = (
        supabase_admin.table("biometric_credentials")
        .select("id, user_id, device_id, device_name")
        .eq("token_hash", token_hash)
        .eq("is_active", True)
        .is_("revoked_at", "null")
    )
    if requested_device_id:
        cred_query = cred_query.eq("device_id", requested_device_id)

    cred_res = cred_query.execute()

    if not cred_res.data:
        print(
            f"⚠️ [BIOMETRIC-LOGIN] Hash no encontrado o inactivo "
            f"(device={client_info['device_name']}, device_id={requested_device_id}, "
            f"ip={client_info['ip_address']})"
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credencial biométrica inválida o revocada. Actívala nuevamente en Configuración.",
        )

    cred = cred_res.data[0]
    cred_id = cred["id"]
    user_id = cred["user_id"]
    resolved_device_id = cred.get("device_id") or _resolve_device_id(
        request, client_info, requested_device_id
    )

    profile_res = (
        supabase_admin.table("profiles")
        .select("*")
        .eq("id", user_id)
        .execute()
    )
    if not profile_res.data:
        print(f"⚠️ [BIOMETRIC-LOGIN] Perfil no encontrado para user_id={user_id}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario no encontrado",
        )

    profile = profile_res.data[0]
    email = (profile.get("email") or "").strip().lower()
    role = profile.get("role", "user")
    two_factor_enabled = bool(profile.get("two_factor_enabled", False))
    full_name = profile.get("full_name") or email.split("@")[0]

    next_raw_token = secrets.token_urlsafe(48)
    next_hash = _hash_biometric_token(next_raw_token)
    now_iso = utcnow().isoformat()

    update_payload = {
        "token_hash": next_hash,
        "device_id": resolved_device_id,
        "device_name": client_info["device_name"],
        "last_used_at": now_iso,
    }
    if device_fingerprint:
        update_payload["device_fingerprint"] = device_fingerprint

    updated_cred = (
        supabase_admin.table("biometric_credentials")
        .update(update_payload)
        .eq("id", cred_id)
        .eq("is_active", True)
        .is_("revoked_at", "null")
        .execute()
    )
    if not updated_cred.data:
        print(
            f"⚠️ [BIOMETRIC-LOGIN] Falló rotación de credencial id={cred_id} "
            f"(device_id={resolved_device_id}) para {email}"
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credencial biométrica inválida o revocada. Actívala nuevamente en Configuración.",
        )

    access_token, refresh_token = issue_tokens(user_id, email, role)

    await create_user_session(request, user_id, email, access_token, reason="biometric_login")
    store_refresh_token(
        user_id=user_id,
        raw_token=refresh_token,
        session_token=access_token,
        device_name=client_info["device_name"],
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    try:
        _schedule_login_alert(
            background_tasks,
            request,
            client_info,
            user_id=user_id,
            user_email=email,
            user_name=full_name,
            auth_method="biometric",
        )
    except Exception as e:
        print(f"⚠️ [BIOMETRIC-LOGIN] Alerta dispositivo: {e}")

    await log_login_history(
        user_id=user_id,
        email=email,
        login_type="biometric",
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
        device_info=client_info,
        status="success",
    )
    await log_activity(
        user_id=user_id,
        action="login",
        details={
            "login_type": "biometric",
            "device": client_info["device_name"],
            "device_id": resolved_device_id,
        },
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    payload = TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        requires_2fa=False,
        user=UserResponse(
            id=user_id,
            email=email,
            full_name=full_name,
            student_id=profile.get("student_id"),
            university=profile.get("university"),
            avatar_url=profile.get("avatar_url"),
            banner_url=profile.get("banner_url"),
            currency=profile.get("currency", "USD"),
            monthly_budget=float(profile.get("monthly_budget", 1000)),
            role=role,
            two_factor_enabled=two_factor_enabled,
        ),
    ).model_dump()

    payload["device_id"] = resolved_device_id
    payload["biometric_token"] = next_raw_token
    return payload


@router.post("/biometric/disable")
@limiter.limit("10/minute")
async def disable_biometric(
    request: Request,
    body: Optional[BiometricEnableRequest] = None,
    current_user: dict = Depends(get_current_user),
):
    """Revoca la credencial biométrica del dispositivo actual (o todas si no se indica)."""
    user_id = current_user.get("sub")
    client_info = get_client_info(request)

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token inválido",
        )

    device_id = (
        (body.device_id or "").strip() if body and body.device_id else None
    ) or (request.headers.get("x-device-id") or "").strip() or None

    supabase_admin = _get_supabase_admin()
    revoked = _revoke_user_biometric_credentials(
        supabase_admin,
        user_id,
        device_id=device_id,
        reason="disabled_by_user",
    )

    await log_security_change(
        user_id=user_id,
        change_type="biometric_disabled",
        status="success",
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
        details={"revoked": revoked, "device_id": device_id or "all"},
    )
    await log_activity(
        user_id=user_id,
        action="biometric_disabled",
        details={"revoked": revoked, "device_id": device_id or "all"},
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    return {"enabled": False, "revoked": revoked, "device_id": device_id}


# ============================================
# REFRESH TOKEN
# ============================================

@router.post("/refresh", response_model=RefreshResponse)
@limiter.limit("10/minute")
async def refresh_access_token(
    request: Request,
    background_tasks: BackgroundTasks,
    body: RefreshTokenRequest,
):
    """Renueva el access token usando un refresh token válido con rotación."""
    row = verify_refresh_token(body.refresh_token)
    if not row:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token inválido o expirado",
        )

    user_id = row["user_id"]
    supabase_admin = _get_supabase_admin()
    profile_res = (
        supabase_admin.table("profiles")
        .select("email, full_name, role")
        .eq("id", user_id)
        .execute()
    )

    if not profile_res.data:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario no encontrado",
        )

    profile = profile_res.data[0]
    email = (profile["email"] or "").strip().lower()
    role = profile.get("role", "user")
    full_name = profile.get("full_name") or (email.split("@")[0] if email else "usuario")

    revoke_refresh_token(body.refresh_token)
    new_access, new_refresh = issue_tokens(user_id, email, role)

    client_info = get_client_info(request)
    store_refresh_token(
        user_id=user_id,
        raw_token=new_refresh,
        session_token=new_access,
        device_name=row.get("device_name") or client_info["device_name"],
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    login_reason = (request.headers.get("x-login-reason") or "").strip().lower()
    if login_reason == "biometric":
        try:
            _schedule_login_alert(
                background_tasks,
                request,
                client_info,
                user_id=user_id,
                user_email=email,
                user_name=full_name,
                auth_method="biometric",
            )
        except Exception as e:
            print(f"⚠️ [REFRESH-BIOMETRIC] Alerta dispositivo: {e}")

    return RefreshResponse(
        access_token=new_access,
        token_type="bearer",
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


# ============================================
# OBTENER USUARIO ACTUAL (/me)
# ============================================

@router.get("/me", response_model=UserResponse)
async def get_me(current_user: dict = Depends(get_current_user)):
    supabase_admin = _get_supabase_admin()
    user_id = current_user.get("sub")
    email = (current_user.get("email") or "").strip().lower() or None

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token inválido: no user_id",
        )

    response = supabase_admin.table("profiles").select("*").eq("id", user_id).execute()

    if not response.data:
        now_iso = utcnow().isoformat()
        profile_data = {
            "id": user_id,
            "email": email,
            "role": "user",
            "two_factor_enabled": False,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        try:
            supabase_admin.table("profiles").insert(profile_data).execute()
            profile = profile_data
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Error al crear perfil: {e}",
            )
    else:
        profile = response.data[0]

    if not profile.get("email") and email:
        profile["email"] = email

    if not profile.get("email"):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Email no disponible para este usuario",
        )

    return UserResponse(
        id=user_id,
        email=profile.get("email"),
        full_name=profile.get("full_name"),
        student_id=profile.get("student_id"),
        university=profile.get("university"),
        avatar_url=profile.get("avatar_url"),
        banner_url=profile.get("banner_url"),
        currency=profile.get("currency", "USD"),
        monthly_budget=float(profile.get("monthly_budget", 1000)),
        role=profile.get("role", "user"),
        two_factor_enabled=bool(profile.get("two_factor_enabled", False)),
    )


# ============================================
# VERIFICAR TOKEN TEMPORAL 2FA
# ============================================

@router.post("/verify-2fa-token")
async def verify_2fa_token(temp_token: str):
    if temp_token not in two_factor_tokens:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Token inválido o expirado",
        )

    token_data = two_factor_tokens[temp_token]

    if token_data.get("expires_at") and utcnow() > token_data["expires_at"]:
        two_factor_tokens.pop(temp_token, None)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Token expirado",
        )

    return {"valid": True}


# ============================================
# RECUPERACIÓN DE CONTRASEÑA CON OTP
# ============================================

@router.post("/request-otp")
@limiter.limit("3/minute")
async def request_otp(request: Request, email: str):
    normalized_email = email.strip().lower()
    supabase_admin = _get_supabase_admin()
    client_info = get_client_info(request)

    user = (
        supabase_admin.table("profiles")
        .select("id, email, full_name")
        .ilike("email", normalized_email)
        .execute()
    )

    if not user.data:
        return {"message": "Si el email está registrado, recibirás un código OTP"}

    user_data = user.data[0]
    user_id = user_data["id"]
    user_email = (user_data.get("email") or normalized_email).strip().lower()
    user_name = user_data.get("full_name", "usuario")

    otp_code = str(random.randint(100000, 999999))

    put_otp(
        user_email,
        {
            "code": otp_code,
            "expires_at": utcnow() + timedelta(minutes=10),
            "user_id": user_id,
            "attempts": 0,
        },
    )

    sent = await EmailService.send_otp_email(user_email, otp_code, user_name)
    if not sent:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al enviar el código OTP",
        )

    await log_activity(
        user_id=user_id,
        action="password_reset_requested",
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    return {"message": "Código OTP enviado a tu correo electrónico"}


@router.post("/verify-otp")
@limiter.limit("5/minute")
async def verify_otp(request: Request, email: str, otp_code: str):
    normalized_email = email.strip().lower()
    clean_otp = otp_code.strip()
    client_info = get_client_info(request)

    if normalized_email not in otp_storage:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Código OTP no encontrado",
        )

    otp_data = otp_storage[normalized_email]

    if otp_data.get("expires_at") and utcnow() > otp_data["expires_at"]:
        otp_storage.pop(normalized_email, None)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Código expirado",
        )
    if otp_data["attempts"] >= 5:
        otp_storage.pop(normalized_email, None)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Demasiados intentos",
        )
    if otp_data["code"] != clean_otp:
        otp_data["attempts"] += 1
        otp_storage[normalized_email] = otp_data
        remaining = 5 - otp_data["attempts"]
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Código incorrecto. Te quedan {remaining} intentos",
        )

    reset_token = create_access_token(
        data={
            "sub": otp_data["user_id"],
            "email": normalized_email,
            "purpose": "password_reset",
        },
        expires_delta=timedelta(minutes=15),
    )

    otp_storage.pop(normalized_email, None)

    await log_activity(
        user_id=otp_data["user_id"],
        action="password_reset_verified",
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    return {"message": "Código verificado", "reset_token": reset_token}


@router.post("/reset-password-with-otp")
async def reset_password_with_otp(
    request: Request,
    reset_token: str,
    new_password: str,
):
    client_info = get_client_info(request)

    payload = decode_access_token(reset_token)
    if not payload or payload.get("purpose") != "password_reset":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token inválido",
        )

    user_id = payload.get("sub")

    if len(new_password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La contraseña debe tener al menos 8 caracteres",
        )

    if await check_password_reused(user_id, new_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"No puedes reutilizar una contraseña anterior (últimas {PASSWORD_HISTORY_LIMIT})",
        )

    supabase_admin = _get_supabase_admin()

    try:
        supabase_admin.auth.admin.update_user_by_id(user_id, {"password": new_password})
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Error al actualizar la contraseña: {e}",
        )

    await _safe_record_password_history(user_id, new_password)

    sessions_revoked = await revoke_all_user_sessions(
        user_id,
        except_token=None,
        reason="password_reset",
    )
    refresh_revoked = revoke_all_user_refresh_tokens(user_id)
    biometric_revoked = _revoke_user_biometric_credentials(
        supabase_admin,
        user_id,
        reason="password_reset",
    )

    await log_security_change(
        user_id=user_id,
        change_type="password_reset",
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
        status="success",
        details={
            "sessions_revoked": sessions_revoked,
            "refresh_revoked": refresh_revoked,
            "biometric_revoked": biometric_revoked,
        },
    )
    await log_activity(
        user_id=user_id,
        action="password_reset_completed",
        details={
            "sessions_revoked": sessions_revoked,
            "refresh_revoked": refresh_revoked,
            "biometric_revoked": biometric_revoked,
        },
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    return {
        "message": f"Contraseña actualizada. {sessions_revoked} sesiones cerradas.",
        "requires_relogin": True,
    }


# ============================================
# FORGOT PASSWORD / RESET PASSWORD (Supabase)
# ============================================

@router.post("/forgot-password")
async def forgot_password(request: Request, email: str):
    supabase = _get_supabase_anon()
    try:
        supabase.auth.reset_password_for_email(email.strip().lower())
    except Exception:
        pass
    return {"message": "Si el email está registrado, recibirás un enlace de recuperación"}


@router.post("/reset-password")
async def reset_password(request: Request, token: str, new_password: str):
    supabase = _get_supabase_anon()
    try:
        supabase.auth.update_user(password=new_password, access_token=token)
        return {"message": "Contraseña actualizada"}
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Token inválido o expirado",
        )


# ============================================
# CAMBIAR CONTRASEÑA (autenticado)
# ============================================

@router.post("/change-password")
async def change_password(
    request: Request,
    body: ChangePasswordRequest,
    current_user: dict = Depends(get_current_user),
):
    supabase_admin = _get_supabase_admin()
    supabase = _get_supabase_anon()
    user_id = current_user.get("sub")
    email = current_user.get("email")
    client_info = get_client_info(request)

    current_password = body.current_password
    new_password = body.new_password

    try:
        supabase.auth.sign_in_with_password({"email": email, "password": current_password})
    except Exception:
        await log_security_change(
            user_id=user_id,
            change_type="password_change",
            status="failed",
            ip_address=client_info["ip_address"],
            user_agent=client_info["user_agent"],
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Contraseña actual incorrecta",
        )

    if current_password == new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La nueva contraseña debe ser diferente a la actual",
        )

    if len(new_password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La contraseña debe tener al menos 8 caracteres",
        )

    if await check_password_reused(user_id, new_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"No puedes reutilizar una contraseña anterior (últimas {PASSWORD_HISTORY_LIMIT})",
        )

    await _safe_record_password_history(user_id, current_password)

    try:
        supabase_admin.auth.admin.update_user_by_id(user_id, {"password": new_password})
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Error al actualizar la contraseña: {e}",
        )

    await _safe_record_password_history(user_id, new_password)

    sessions_revoked = await revoke_all_user_sessions(
        user_id,
        except_token=None,
        reason="password_change",
    )
    refresh_revoked = revoke_all_user_refresh_tokens(user_id)
    biometric_revoked = _revoke_user_biometric_credentials(
        supabase_admin,
        user_id,
        reason="password_change",
    )

    await log_security_change(
        user_id=user_id,
        change_type="password_change",
        status="success",
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
        details={
            "sessions_revoked": sessions_revoked,
            "refresh_revoked": refresh_revoked,
            "biometric_revoked": biometric_revoked,
        },
    )
    await log_activity(
        user_id=user_id,
        action="password_changed",
        details={
            "sessions_revoked": sessions_revoked,
            "refresh_revoked": refresh_revoked,
            "biometric_revoked": biometric_revoked,
        },
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    return {
        "message": f"Contraseña actualizada. {sessions_revoked} sesiones cerradas. Inicia sesión de nuevo.",
        "requires_relogin": True,
        "sessions_revoked": sessions_revoked,
        "refresh_tokens_revoked": refresh_revoked,
        "biometric_credentials_revoked": biometric_revoked,
    }


# ============================================
# LOGOUT
# ============================================

@router.post("/logout")
async def logout(request: Request, current_user: dict = Depends(get_current_user)):
    """Revoca la sesión actual + refresh tokens del usuario (conserva biometría)."""
    user_id = current_user.get("sub")
    email = current_user.get("email")
    client_info = get_client_info(request)

    try:
        auth_header = request.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            current_token = auth_header[7:].strip()
            if current_token:
                await revoke_session_by_token(current_token, reason="logout")
    except Exception as e:
        print(f"⚠️ [LOGOUT] Error sesión: {e}")

    revoked = revoke_all_user_refresh_tokens(user_id)

    await log_activity(
        user_id=user_id,
        action="logout",
        details={"device": client_info["device_name"], "refresh_revoked": revoked},
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    print(f"🚪 [LOGOUT] {email} — {revoked} refresh tokens revocados (biometría intacta)")
    return {
        "message": "Sesión cerrada correctamente",
        "refresh_tokens_revoked": revoked,
    }


# ============================================
# ELIMINAR CUENTA (/account)
# ============================================

@router.delete("/account")
async def delete_account(
    request: Request,
    body: Optional[DeleteAccountRequest] = None,
    current_user: dict = Depends(get_current_user),
):
    """Revoca sesiones, limpia datos vinculados y elimina la cuenta del usuario."""
    user_id = current_user.get("sub")
    email = (current_user.get("email") or "").strip().lower()
    client_info = get_client_info(request)

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token inválido",
        )

    supabase_admin = _get_supabase_admin()

    # Validar contraseña directo contra GoTrue REST para evitar el bug 'NoneType' set_auth del SDK
    provided_password = (body.password or "").strip() if body else ""
    if provided_password and email:
        if not SUPABASE_URL or not SUPABASE_ANON_KEY:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Configuración pública de Supabase incompleta en el servidor",
            )
        verify_url = f"{SUPABASE_URL}/auth/v1/token?grant_type=password"
        verify_headers = {
            "apikey": SUPABASE_ANON_KEY,
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=15.0) as http_client:
                verify_resp = await http_client.post(
                    verify_url,
                    headers=verify_headers,
                    json={"email": email, "password": provided_password},
                )
            if verify_resp.status_code != 200:
                print(
                    f"⚠️ [DELETE_ACCOUNT] Credenciales inválidas para {email}: "
                    f"HTTP {verify_resp.status_code}"
                )
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Contraseña actual incorrecta.",
                )
        except HTTPException:
            raise
        except Exception as e:
            print(f"⚠️ [DELETE_ACCOUNT] Error verificando contraseña para {email}: {e}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No se pudo verificar la contraseña actual con el proveedor de autenticación.",
            )

    sessions_revoked = await revoke_all_user_sessions(
        user_id,
        except_token=None,
        reason="account_deleted",
    )
    refresh_revoked = revoke_all_user_refresh_tokens(user_id)
    biometric_revoked = _revoke_user_biometric_credentials(
        supabase_admin,
        user_id,
        reason="account_deleted",
    )

    await log_security_change(
        user_id=user_id,
        change_type="account_deleted",
        status="success",
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
        details={
            "sessions_revoked": sessions_revoked,
            "refresh_revoked": refresh_revoked,
            "biometric_revoked": biometric_revoked,
        },
    )
    await log_activity(
        user_id=user_id,
        action="account_deleted",
        details={"email": email},
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    # Limpieza defensiva de tablas de usuario (si no tienen ON DELETE CASCADE)
    for table_name, column_name in (
        ("user_sessions", "user_id"),
        ("refresh_tokens", "user_id"),
        ("biometric_credentials", "user_id"),
        ("login_history", "user_id"),
        ("security_changes", "user_id"),
        ("activity_logs", "user_id"),
        ("user_settings", "user_id"),
        ("expenses", "user_id"),
        ("categories", "user_id"),
        ("budgets", "user_id"),
        ("saving_goals", "user_id"),
        ("profiles", "id"),
    ):
        try:
            supabase_admin.table(table_name).delete().eq(column_name, user_id).execute()
        except Exception as e:
            print(f"⚠️ [DELETE_ACCOUNT] Limpieza {table_name}: {e}")

    try:
        supabase_admin.auth.admin.delete_user(user_id)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"No se pudo eliminar el usuario en Auth: {e}",
        )

    return {
        "message": "Cuenta eliminada permanentemente",
        "sessions_revoked": sessions_revoked,
        "refresh_tokens_revoked": refresh_revoked,
        "biometric_credentials_revoked": biometric_revoked,
    }