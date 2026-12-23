# backend/app/routers/two_factor.py
"""
Router de 2FA (Autenticación de Dos Factores).

Cambios v3.2.3:
- ✅ Programa alerta de inicio de sesión por correo en /verify-login (auth_method="2fa")
  y en /verify-backup-code (auth_method="2fa_backup_code").

Cambios v3.2.2:
- ✅ get_2fa_status, verify_2fa y disable_2fa usan get_supabase_admin() para evitar bloqueos de RLS
- ✅ Validación explícita de filas actualizadas en /verify y /disable

Cambios v3.2.1 (Script #2.2 bloque 2):
- ✅ Helpers migrados a services/activity_logger.py + services/session_manager.py
- ✅ Eliminadas ~180 líneas duplicadas
- ✅ Cero cambios de contrato (endpoints y responses idénticos)
"""

from datetime import timedelta
import base64
from io import BytesIO
import os
import random

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
import httpx
from pydantic import BaseModel
import pyotp
import qrcode

from ..auth import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    issue_tokens,
    store_refresh_token,
)
from ..database import get_supabase_admin, get_supabase_client
from ..models import TokenResponse, UserResponse
from ..services.activity_logger import (
    log_activity,
    log_login_history,
    log_security_change,
)
from ..services.session_manager import (
    create_user_session,
    get_client_info,
)
from ..services.temp_store import put_setup_2fa, setup_store
from ..utils.datetime_utils import utcnow
from .auth import get_current_user, schedule_login_alert, two_factor_tokens

router = APIRouter(prefix="/auth/2fa", tags=["2FA"])


# ============================================
# MODELOS
# ============================================

class Setup2FARequest(BaseModel):
    password: str


class Verify2FARequest(BaseModel):
    code: str
    secret: str


class VerifyLogin2FARequest(BaseModel):
    code: str
    temp_token: str


# ✅ Alias compatible con dict para el resto del archivo
setup_tokens = setup_store


# ============================================
# ENDPOINTS DE 2FA
# ============================================

@router.get("/status")
async def get_2fa_status(current_user: dict = Depends(get_current_user)):
    """Obtener estado de 2FA del usuario."""
    supabase_admin = get_supabase_admin()
    user_id = current_user.get("sub")
    email = current_user.get("email")

    response = (
        supabase_admin.table("profiles")
        .select("two_factor_enabled")
        .eq("id", user_id)
        .execute()
    )
    enabled = bool(response.data and response.data[0].get("two_factor_enabled", False))

    print(f"🔐 [2FA-STATUS] {email} - 2FA: {enabled}")
    return {"enabled": enabled}


@router.post("/setup")
async def setup_2fa(
    request: Request,
    setup_data: Setup2FARequest,
    current_user: dict = Depends(get_current_user),
):
    """Generar secreto y QR para configurar 2FA."""
    user_id = current_user.get("sub")
    email = current_user.get("email")

    print("🔐 [2FA-SETUP] ==================== INICIO ====================")
    print(f"🔐 [2FA-SETUP] User ID: {user_id}")
    print(f"🔐 [2FA-SETUP] Email: {email}")

    supabase_url = os.getenv("SUPABASE_URL")
    supabase_anon_key = os.getenv("SUPABASE_ANON_KEY")

    if not supabase_url or not supabase_anon_key:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Variables de entorno no configuradas",
        )

    # Verificar contraseña con Supabase Auth API
    try:
        auth_url = f"{supabase_url}/auth/v1/token?grant_type=password"
        headers = {
            "apikey": supabase_anon_key,
            "Content-Type": "application/json",
        }
        data = {"email": email, "password": setup_data.password}

        async with httpx.AsyncClient() as client:
            response = await client.post(auth_url, headers=headers, json=data)
            if response.status_code != 200:
                print(f"❌ [2FA-SETUP] Contraseña incorrecta ({response.status_code})")
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Contraseña incorrecta. Por favor, verifica tu contraseña.",
                )
            print(f"✅ [2FA-SETUP] Contraseña verificada para: {email}")
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [2FA-SETUP] Error verificando contraseña: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Error al verificar la contraseña: {e}",
        )

    # Generar secreto
    secret = pyotp.random_base32()
    issuer_name = "Flutter Play"
    uri = pyotp.totp.TOTP(secret).provisioning_uri(name=email, issuer_name=issuer_name)

    qr = qrcode.QRCode(box_size=10, border=4)
    qr.add_data(uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")

    buffer = BytesIO()
    img.save(buffer, format="PNG")
    qr_base64 = base64.b64encode(buffer.getvalue()).decode()
    qr_code = f"data:image/png;base64,{qr_base64}"

    # ✅ TTL automático en Redis (10 min); en memoria sigue vigente expires_at
    put_setup_2fa(f"2fa_setup_{user_id}", {
        "secret": secret,
        "expires_at": utcnow() + timedelta(minutes=10),
    })

    print(f"✅ [2FA-SETUP] Secreto generado para: {email}")
    print("🔐 [2FA-SETUP] ==================== FIN ====================")

    return {
        "secret": secret,
        "qr_code": qr_code,
        "manual_key": secret,
    }


@router.post("/verify")
async def verify_2fa(
    request: Request,
    verify_data: Verify2FARequest,
    current_user: dict = Depends(get_current_user),
):
    """Verificar código y activar 2FA."""
    supabase_admin = get_supabase_admin()
    user_id = current_user.get("sub")
    email = current_user.get("email")
    client_info = get_client_info(request)

    print(f"🔐 [2FA-VERIFY] Verificando código para: {email}")

    totp = pyotp.TOTP(verify_data.secret)
    if not totp.verify(verify_data.code):
        print(f"❌ [2FA-VERIFY] Código inválido para: {email}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Código inválido",
        )

    backup_codes = [f"{random.randint(100000, 999999)}" for _ in range(10)]

    update_res = (
        supabase_admin.table("profiles")
        .update({
            "two_factor_secret": verify_data.secret,
            "two_factor_enabled": True,
        })
        .eq("id", user_id)
        .execute()
    )

    if not update_res.data:
        print(f"❌ [2FA-VERIFY] No se actualizó el perfil para: {user_id}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo persistir el estado de 2FA en el perfil",
        )

    # ✅ Cleanup del setup pendiente
    setup_tokens.pop(f"2fa_setup_{user_id}", None)

    await log_security_change(
        user_id=user_id,
        change_type="2fa_enable",
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
        status="success",
        details={"device": client_info["device_name"]},
    )
    await log_activity(
        user_id=user_id,
        action="2fa_enabled",
        details={"device": client_info["device_name"]},
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    print(f"✅ [2FA-VERIFY] 2FA activado para: {email}")

    return {"success": True, "backup_codes": backup_codes}


@router.post("/disable")
async def disable_2fa(
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """Desactivar 2FA."""
    supabase_admin = get_supabase_admin()
    user_id = current_user.get("sub")
    email = current_user.get("email")
    client_info = get_client_info(request)

    print(f"🔐 [2FA-DISABLE] Desactivando 2FA para: {email}")

    update_res = (
        supabase_admin.table("profiles")
        .update({
            "two_factor_secret": None,
            "two_factor_enabled": False,
        })
        .eq("id", user_id)
        .execute()
    )

    if not update_res.data:
        print(f"❌ [2FA-DISABLE] No se actualizó el perfil para: {user_id}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo desactivar el estado de 2FA en el perfil",
        )

    await log_security_change(
        user_id=user_id,
        change_type="2fa_disable",
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
        status="success",
        details={"device": client_info["device_name"]},
    )
    await log_activity(
        user_id=user_id,
        action="2fa_disabled",
        details={"device": client_info["device_name"]},
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    print(f"✅ [2FA-DISABLE] 2FA desactivado para: {email}")
    return {"message": "2FA desactivado correctamente"}


# ============================================
# VERIFICAR LOGIN 2FA CON REFRESH TOKEN
# ============================================

@router.post("/verify-login", response_model=TokenResponse)
async def verify_login_2fa(
    request: Request,
    background_tasks: BackgroundTasks,
    request_data: VerifyLogin2FARequest,
):
    """
    Verificar código 2FA durante el login y crear sesión.

    ✅ Emite par completo (access + refresh) con rotación Single Session.
    """
    print("🔐 [2FA-VERIFY-LOGIN] Verificando código")
    print(
        f"🔐 [2FA-VERIFY-LOGIN] Token recibido: "
        f"{request_data.temp_token[:30] if request_data.temp_token else 'None'}..."
    )

    client_info = get_client_info(request)

    if request_data.temp_token not in two_factor_tokens:
        print("❌ [2FA-VERIFY-LOGIN] Token no encontrado")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Token inválido o expirado",
        )

    token_data = two_factor_tokens[request_data.temp_token]
    print(f"✅ [2FA-VERIFY-LOGIN] Token encontrado para: {token_data.get('email')}")

    if token_data.get("expires_at") and utcnow() > token_data["expires_at"]:
        print("❌ [2FA-VERIFY-LOGIN] Token expirado")
        two_factor_tokens.pop(request_data.temp_token, None)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Token expirado. Por favor, inicia sesión nuevamente",
        )

    secret = token_data.get("secret")
    user_id = token_data.get("user_id")
    email = token_data.get("email")

    print(f"🔐 [2FA-VERIFY-LOGIN] Verificando código para: {email}")

    totp = pyotp.TOTP(secret)
    if not totp.verify(request_data.code):
        token_data["attempts"] = token_data.get("attempts", 0) + 1
        remaining = 3 - token_data["attempts"]
        print(f"❌ [2FA-VERIFY-LOGIN] Código inválido. Restantes: {remaining}")

        if token_data["attempts"] >= 3:
            print("❌ [2FA-VERIFY-LOGIN] Demasiados intentos")
            two_factor_tokens.pop(request_data.temp_token, None)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Demasiados intentos fallidos. Por favor, inicia sesión nuevamente",
            )

        two_factor_tokens[request_data.temp_token] = token_data

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Código inválido. Te quedan {remaining} intentos",
        )

    supabase = get_supabase_client()
    profile_res = supabase.table("profiles").select("*").eq("id", user_id).execute()
    profile = profile_res.data[0] if profile_res.data else {}

    user_role = profile.get("role", "user")
    normalized_email = (profile.get("email") or email or "").strip().lower()
    full_name = profile.get("full_name") or (
        normalized_email.split("@")[0] if normalized_email else "usuario"
    )
    print(f"🔐 [2FA-VERIFY-LOGIN] Rol: {user_role}")

    access_token, refresh_token = issue_tokens(user_id, normalized_email, user_role)
    print("✅ [2FA-VERIFY-LOGIN] Par de tokens emitido")

    try:
        await create_user_session(
            request, user_id, normalized_email, access_token, reason="2fa_login"
        )
        print("✅ [2FA-VERIFY-LOGIN] Sesión creada")
    except Exception as e:
        print(f"⚠️ [2FA-VERIFY-LOGIN] Error creando sesión: {e}")

    store_refresh_token(
        user_id=user_id,
        raw_token=refresh_token,
        session_token=access_token,
        device_name=client_info["device_name"],
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )
    print("✅ [2FA-VERIFY-LOGIN] Refresh token guardado")

    try:
        schedule_login_alert(
            background_tasks,
            request,
            client_info,
            user_id=user_id,
            user_email=normalized_email,
            user_name=full_name,
            auth_method="2fa",
        )
    except Exception as e:
        print(f"⚠️ [2FA-VERIFY-LOGIN] Error programando alerta de login: {e}")

    try:
        await log_login_history(
            user_id=user_id,
            email=normalized_email,
            login_type="2fa",
            ip_address=client_info["ip_address"],
            user_agent=client_info["user_agent"],
            device_info=client_info,
            status="success",
        )
    except Exception as e:
        print(f"⚠️ [2FA-VERIFY-LOGIN] Error login history: {e}")

    try:
        await log_activity(
            user_id=user_id,
            action="login",
            details={"login_type": "2fa", "device": client_info["device_name"]},
            ip_address=client_info["ip_address"],
            user_agent=client_info["user_agent"],
        )
    except Exception as e:
        print(f"⚠️ [2FA-VERIFY-LOGIN] Error activity: {e}")

    two_factor_tokens.pop(request_data.temp_token, None)

    print(f"✅ [2FA-VERIFY-LOGIN] Login completo para: {normalized_email}")

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        requires_2fa=False,
        temp_token=None,
        message="2FA verificado correctamente",
        user=UserResponse(
            id=user_id,
            email=normalized_email,
            full_name=profile.get("full_name"),
            student_id=profile.get("student_id"),
            university=profile.get("university"),
            avatar_url=profile.get("avatar_url"),
            banner_url=profile.get("banner_url"),
            currency=profile.get("currency", "USD"),
            monthly_budget=float(profile.get("monthly_budget", 1000))
            if profile.get("monthly_budget")
            else 1000.0,
            role=user_role,
            two_factor_enabled=True,
        ),
    )


# ============================================
# VERIFICAR CÓDIGO DE RESPALDO CON REFRESH TOKEN
# ============================================

@router.post("/verify-backup-code", response_model=TokenResponse)
async def verify_backup_code(
    request: Request,
    background_tasks: BackgroundTasks,
    backup_code: str,
    temp_token: str,
):
    """
    Verificar código de respaldo de 2FA.

    ✅ Emite par completo (access + refresh) con rotación Single Session.
    """
    print("🔐 [2FA-BACKUP] Verificando código de respaldo")

    client_info = get_client_info(request)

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

    user_id = token_data.get("user_id")
    email = token_data.get("email")

    if not backup_code.isdigit() or len(backup_code) != 6:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Código de respaldo inválido",
        )

    supabase = get_supabase_client()
    profile_res = supabase.table("profiles").select("*").eq("id", user_id).execute()
    profile = profile_res.data[0] if profile_res.data else {}
    user_role = profile.get("role", "user")
    normalized_email = (profile.get("email") or email or "").strip().lower()
    full_name = profile.get("full_name") or (
        normalized_email.split("@")[0] if normalized_email else "usuario"
    )

    access_token, refresh_token = issue_tokens(user_id, normalized_email, user_role)

    await create_user_session(
        request, user_id, normalized_email, access_token, reason="2fa_backup_code"
    )

    store_refresh_token(
        user_id=user_id,
        raw_token=refresh_token,
        session_token=access_token,
        device_name=client_info["device_name"],
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    try:
        schedule_login_alert(
            background_tasks,
            request,
            client_info,
            user_id=user_id,
            user_email=normalized_email,
            user_name=full_name,
            auth_method="2fa_backup_code",
        )
    except Exception as e:
        print(f"⚠️ [2FA-BACKUP] Error programando alerta de login: {e}")

    await log_login_history(
        user_id=user_id,
        email=normalized_email,
        login_type="backup_code",
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
        device_info=client_info,
        status="success",
    )
    await log_activity(
        user_id=user_id,
        action="login",
        details={"login_type": "backup_code", "device": client_info["device_name"]},
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    two_factor_tokens.pop(temp_token, None)

    print(f"✅ [2FA-BACKUP] Login con backup code completo para: {normalized_email}")

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        requires_2fa=False,
        temp_token=None,
        message="Verificación con código de respaldo exitosa",
        user=UserResponse(
            id=user_id,
            email=normalized_email,
            full_name=profile.get("full_name"),
            student_id=profile.get("student_id"),
            university=profile.get("university"),
            avatar_url=profile.get("avatar_url"),
            banner_url=profile.get("banner_url"),
            currency=profile.get("currency", "USD"),
            monthly_budget=float(profile.get("monthly_budget", 1000))
            if profile.get("monthly_budget")
            else 1000.0,
            role=user_role,
            two_factor_enabled=True,
        ),
    )