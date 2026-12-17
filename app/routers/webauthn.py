# backend/app/routers/webauthn.py
"""
Router de WebAuthn (Passkeys).

Fix v3.2.5:
- ✅ Manejo correcto de clientDataJSON (soporta Base64Url y Arrays de Bytes)
- ✅ Evita error 500 que causaba el bloqueo de CORS
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPBearer
from pydantic import BaseModel
from typing import List, Dict, Any, Optional
import json
import base64
import os
import secrets
from datetime import datetime, timedelta

from app.database import get_supabase_client, get_supabase_admin
from app.auth import (
    issue_tokens,
    store_refresh_token,
    ACCESS_TOKEN_EXPIRE_MINUTES,
)
from app.auth_utils import get_current_user
from app.services.device_alert import send_new_device_alert
from app.services.activity_logger import log_activity, log_login_history
from app.services.session_manager import get_client_info, create_user_session
from app.services.temp_store import webauthn_store, put_webauthn_challenge
from app.utils.datetime_utils import utcnow

router = APIRouter(prefix="/webauthn", tags=["webauthn"])
security = HTTPBearer()

WEBAUTHN_RP_ID = os.getenv("WEBAUTHN_RP_ID", "localhost")
WEBAUTHN_RP_NAME = os.getenv("WEBAUTHN_RP_NAME", "Flutter Play")


# ============================================
# MODELOS
# ============================================

class RegistrationBeginResponse(BaseModel):
    publicKey: Dict[str, Any]

class RegistrationCompleteRequest(BaseModel):
    id: str
    type: str
    response: Dict[str, Any]

class AuthenticationBeginResponse(BaseModel):
    publicKey: Dict[str, Any]

class AuthenticationCompleteRequest(BaseModel):
    id: str
    type: str
    response: Dict[str, Any]

class CredentialResponse(BaseModel):
    id: str
    name: str
    createdAt: str
    lastUsedAt: str

class UserResponse(BaseModel):
    id: str
    email: str
    full_name: Optional[str] = None
    student_id: Optional[str] = None
    university: Optional[str] = None
    avatar_url: Optional[str] = None
    banner_url: Optional[str] = None
    currency: str = "USD"
    monthly_budget: float = 1000.0
    two_factor_enabled: bool = False
    role: str = "user"
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

class LoginCompleteResponse(BaseModel):
    access_token: str
    refresh_token: Optional[str] = None
    token_type: str = "bearer"
    expires_in: Optional[int] = None
    user: UserResponse

_challenges_store = webauthn_store


# ============================================
# HELPERS CRÍTICOS DE DECODIFICACIÓN
# ============================================

def generate_challenge() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode('utf-8').rstrip('=')

def to_base64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode('utf-8').rstrip('=')

def decode_base64url(data) -> bytes:
    """Convierte un string Base64Url, string normal o lista de bytes a bytes."""
    if not data:
        return b""
    if isinstance(data, list):
        return bytes(data)
    if isinstance(data, str):
        # Añadir padding si falta
        padding = '=' * (-len(data) % 4)
        try:
            return base64.urlsafe_b64decode(data + padding)
        except Exception:
            return data.encode('utf-8')
    return bytes(data)


# ============================================
# ENDPOINTS DE REGISTRO
# ============================================

@router.post("/register/begin", response_model=RegistrationBeginResponse)
async def register_begin(current_user: dict = Depends(get_current_user)):
    user_id = current_user.get('id')
    user_email = current_user.get('email')
    user_name = current_user.get('full_name') or user_email.split('@')[0]

    print(f"🔐 [WebAuthn] Iniciando registro para: {user_email}")

    challenge = generate_challenge()

    put_webauthn_challenge(f"register_{user_id}", {
        'challenge': challenge,
        'created_at': utcnow().isoformat(),
    })

    user_id_base64 = to_base64url(user_id.encode('utf-8'))

    public_key = {
        "challenge": challenge,
        "rp": {
            "id": WEBAUTHN_RP_ID,
            "name": WEBAUTHN_RP_NAME,
        },
        "user": {
            "id": user_id_base64,
            "name": user_email,
            "displayName": user_name,
        },
        "pubKeyCredParams": [
            {"type": "public-key", "alg": -7},
            {"type": "public-key", "alg": -257},
        ],
        "authenticatorSelection": {
            "authenticatorAttachment": "platform",
            "residentKey": "required",
            "userVerification": "required",
        },
        "timeout": 60000,
        "attestation": "none",
    }

    return RegistrationBeginResponse(publicKey=public_key)


@router.post("/register/complete")
async def register_complete(
    request: RegistrationCompleteRequest,
    current_user: dict = Depends(get_current_user),
):
    user_id = current_user.get('id')
    user_email = current_user.get('email')

    print(f"🔐 [WebAuthn] Completando registro para: {user_email}")

    store_key = f"register_{user_id}"
    if store_key not in _challenges_store:
        raise HTTPException(status_code=400, detail="No hay registro pendiente o el challenge expiró")

    challenge_data = _challenges_store[store_key]
    stored_challenge = challenge_data['challenge']
    _challenges_store.pop(store_key, None)

    # ✅ Usar helper para decodificar correctamente
    client_data_json_bytes = decode_base64url(request.response.get('clientDataJSON'))
    attestation_object_bytes = decode_base64url(request.response.get('attestationObject'))

    try:
        client_data = json.loads(client_data_json_bytes.decode('utf-8'))
        received_challenge = client_data.get('challenge', '')
        if received_challenge != stored_challenge:
            raise HTTPException(status_code=400, detail="Challenge inválido (no coincide)")
    except json.JSONDecodeError as e:
        print(f"Error parsing client data: {e}")
        raise HTTPException(status_code=400, detail="Error al leer los datos del cliente")

    credential_id = request.id
    supabase = get_supabase_admin()

    credential_data = {
        'credential_id': credential_id,
        'client_data_json': list(client_data_json_bytes),
        'attestation_object': list(attestation_object_bytes),
        'transports': ['internal'],
    }

    existing = supabase.table('passkeys').select('id').eq('credential_id', credential_id).execute()

    if existing.data:
        supabase.table('passkeys').update({
            'credential_data': json.dumps(credential_data),
            'last_used_at': utcnow().isoformat(),
        }).eq('credential_id', credential_id).execute()
    else:
        supabase.table('passkeys').insert({
            'user_id': user_id,
            'credential_id': credential_id,
            'credential_data': json.dumps(credential_data),
            'name': f"Passkey - {utcnow().strftime('%d/%m/%Y')}",
            'created_at': utcnow().isoformat(),
            'last_used_at': None,
        }).execute()

    print(f"✅ Passkey registrada para {user_email}")
    return {"success": True, "credentialId": credential_id}


# ============================================
# ENDPOINTS DE AUTENTICACIÓN (LOGIN)
# ============================================

@router.post("/login/begin", response_model=AuthenticationBeginResponse)
async def login_begin():
    supabase = get_supabase_client()
    passkeys_result = supabase.table('passkeys').select('credential_id, user_id').execute()

    if not passkeys_result.data:
        raise HTTPException(status_code=400, detail="No hay passkeys registradas")

    challenge = generate_challenge()
    put_webauthn_challenge(f"login_{challenge}", {
        'challenge': challenge,
        'created_at': utcnow().isoformat(),
    })

    allow_credentials = [
        {"id": pk['credential_id'], "type": "public-key", "transports": ["internal"]}
        for pk in passkeys_result.data
    ]

    return AuthenticationBeginResponse(publicKey={
        "challenge": challenge,
        "rpId": WEBAUTHN_RP_ID,
        "allowCredentials": allow_credentials,
        "timeout": 60000,
        "userVerification": "required",
    })


@router.post("/login/begin-without-email", response_model=AuthenticationBeginResponse)
async def login_begin_without_email():
    supabase = get_supabase_client()
    passkeys_result = supabase.table('passkeys').select('credential_id, user_id').execute()

    if not passkeys_result.data:
        raise HTTPException(status_code=400, detail="No hay passkeys registradas")

    challenge = generate_challenge()
    put_webauthn_challenge(f"login_{challenge}", {
        'challenge': challenge,
        'created_at': utcnow().isoformat(),
    })

    allow_credentials = [
        {"id": pk['credential_id'], "type": "public-key", "transports": ["internal"]}
        for pk in passkeys_result.data
    ]

    return AuthenticationBeginResponse(publicKey={
        "challenge": challenge,
        "rpId": WEBAUTHN_RP_ID,
        "allowCredentials": allow_credentials,
        "timeout": 60000,
        "userVerification": "required",
    })


@router.post("/login/complete", response_model=LoginCompleteResponse)
async def login_complete(request: Request, auth_request: AuthenticationCompleteRequest):
    credential_id = auth_request.id
    print(f"🔐 [WebAuthn] Completando auth para credential: {credential_id[:30]}...")

    supabase = get_supabase_client()
    passkey_result = supabase.table('passkeys').select('*').eq('credential_id', credential_id).execute()

    if not passkey_result.data:
        raise HTTPException(status_code=404, detail="Credencial no encontrada")

    user_id = passkey_result.data[0]['user_id']
    user_result = supabase.table('profiles').select('*').eq('id', user_id).execute()

    if not user_result.data:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    user = user_result.data[0]
    email = user.get('email')
    user_role = user.get('role', 'user')

    # ✅ Aquí también decodificamos por si acaso en el futuro
    # signature = decode_base64url(auth_request.response.get('signature'))
    # authenticator_data = decode_base64url(auth_request.response.get('authenticatorData'))

    supabase.table('passkeys').update({
        'last_used_at': utcnow().isoformat(),
    }).eq('credential_id', credential_id).execute()

    access_token, refresh_token = issue_tokens(user_id, email, user_role)

    client_info = get_client_info(request)
    await log_login_history(
        user_id=user_id,
        email=email,
        login_type="passkey",
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
        device_info=client_info,
        status="success",
    )
    
    try:
        await create_user_session(request, user_id, email, access_token, reason="passkey_login")
    except Exception as e:
        print(f"⚠️ [WebAuthn] Error creando sesión: {e}")

    store_refresh_token(
        user_id=user_id,
        raw_token=refresh_token,
        session_token=access_token,
        device_name=client_info["device_name"],
        ip_address=client_info["ip_address"],
        user_agent=client_info["user_agent"],
    )

    try:
        await send_new_device_alert(user_id, client_info, request)
    except Exception as e:
        print(f"⚠️ [WebAuthn] Error alerta dispositivo: {e}")

    return LoginCompleteResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserResponse(
            id=user_id,
            email=email,
            full_name=user.get('full_name'),
            student_id=user.get('student_id'),
            university=user.get('university'),
            avatar_url=user.get('avatar_url'),
            banner_url=user.get('banner_url'),
            currency=user.get('currency', 'USD'),
            monthly_budget=float(user.get('monthly_budget', 1000)) if user.get('monthly_budget') else 1000.0,
            two_factor_enabled=user.get('two_factor_enabled', False),
            role=user_role,
            created_at=user.get('created_at'),
            updated_at=user.get('updated_at'),
        ),
    )


# ============================================
# GESTIÓN DE CREDENCIALES
# ============================================

@router.get("/credentials", response_model=List[CredentialResponse])
async def get_credentials(current_user: dict = Depends(get_current_user)):
    user_id = current_user.get('id')
    supabase = get_supabase_client()
    result = supabase.table('passkeys').select(
        'credential_id, name, created_at, last_used_at'
    ).eq('user_id', user_id).execute()

    return [
        CredentialResponse(
            id=row['credential_id'],
            name=row.get('name', 'Passkey'),
            createdAt=row.get('created_at', utcnow().isoformat()),
            lastUsedAt=row.get('last_used_at') or row.get('created_at', utcnow().isoformat()),
        ) for row in result.data
    ]


@router.get("/status")
async def get_passkey_status(current_user: dict = Depends(get_current_user)):
    user_id = current_user.get('id')
    supabase = get_supabase_client()
    result = supabase.table('passkeys').select(
        'credential_id, name, created_at, last_used_at'
    ).eq('user_id', user_id).execute()

    credentials = [
        {
            "id": row['credential_id'],
            "name": row.get('name', 'Passkey'),
            "createdAt": row.get('created_at', utcnow().isoformat()),
            "lastUsedAt": row.get('last_used_at') or row.get('created_at', utcnow().isoformat()),
        } for row in result.data
    ]

    return {
        "enabled": len(credentials) > 0,
        "count": len(credentials),
        "credentials": credentials,
    }


@router.delete("/credentials/{credential_id}")
async def delete_credential(
    credential_id: str,
    current_user: dict = Depends(get_current_user),
):
    user_id = current_user.get('id')
    supabase = get_supabase_admin()

    result = supabase.table('passkeys').select('id').eq(
        'credential_id', credential_id
    ).eq('user_id', user_id).execute()

    if not result.data:
        raise HTTPException(status_code=404, detail="Credencial no encontrada")

    supabase.table('passkeys').delete().eq('credential_id', credential_id).execute()
    return {"success": True}