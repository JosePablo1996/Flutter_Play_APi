# backend/app/auth.py
import os
import secrets
import hashlib
from datetime import datetime, timedelta
from typing import Optional, Tuple

from jose import JWTError, jwt
from passlib.context import CryptContext
from dotenv import load_dotenv
from supabase import create_client

load_dotenv()

# ============================================
# CONFIGURACIÓN
# ============================================

SECRET_KEY = os.getenv("JWT_SECRET")
ALGORITHM = "HS256"

# ✅ NUEVO: Access token corto (30 min) + Refresh token largo (30 días)
ACCESS_TOKEN_EXPIRE_MINUTES = 30
REFRESH_TOKEN_EXPIRE_DAYS = 30

PASSWORD_HISTORY_LIMIT = 5

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY")


# ============================================
# PASSWORDS
# ============================================

def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)


# ============================================
# JWT: ACCESS TOKEN
# ============================================

def decode_access_token(token: str) -> Optional[dict]:
    """Decodifica un access token JWT."""
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        return None


def create_access_token(
    data: dict,
    expires_delta: Optional[timedelta] = None
) -> str:
    """
    Crea un access token JWT de corta duración.
    Por defecto: 30 minutos.
    """
    to_encode = data.copy()
    expire = datetime.utcnow() + (
        expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode.update({
        "exp": expire,
        "type": "access",          # ✅ distingue de refresh
    })
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


# ============================================
# ✅ NUEVO: REFRESH TOKEN (opaco + hash en BD)
# ============================================

def _hash_token(token: str) -> str:
    """Hash SHA-256 del refresh token (nunca guardamos el token crudo)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_refresh_token_value() -> str:
    """Genera un refresh token opaco (no JWT)."""
    return secrets.token_urlsafe(64)


def store_refresh_token(
    user_id: str,
    raw_token: str,
    session_token: Optional[str] = None,
    device_name: Optional[str] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    expires_days: int = REFRESH_TOKEN_EXPIRE_DAYS,
) -> Optional[dict]:
    """
    Guarda el hash del refresh token en Supabase.
    Devuelve el registro creado o None si falla.
    """
    try:
        supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)

        row = {
            "user_id": user_id,
            "token_hash": _hash_token(raw_token),
            "session_token": session_token,
            "device_name": device_name,
            "ip_address": ip_address,
            "user_agent": user_agent,
            "expires_at": (
                datetime.utcnow() + timedelta(days=expires_days)
            ).isoformat(),
            "created_at": datetime.utcnow().isoformat(),
        }
        result = supabase.table("refresh_tokens").insert(row).execute()
        return result.data[0] if result.data else None

    except Exception as e:
        print(f"❌ [REFRESH_TOKEN] Error guardando: {e}")
        return None


def verify_refresh_token(raw_token: str) -> Optional[dict]:
    """
    Verifica un refresh token contra la BD.
    Devuelve el registro (con user_id) si es válido, o None.
    """
    try:
        supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)
        token_hash = _hash_token(raw_token)

        result = (
            supabase.table("refresh_tokens")
            .select("*")
            .eq("token_hash", token_hash)
            .is_("revoked_at", "null")
            .execute()
        )

        if not result.data:
            return None

        row = result.data[0]

        # Verificar expiración
        expires_at = datetime.fromisoformat(
            row["expires_at"].replace("Z", "+00:00").replace("+00:00", "")
        )
        if datetime.utcnow() > expires_at:
            print("⚠️ [REFRESH_TOKEN] Expirado")
            return None

        # Actualizar last_used_at
        supabase.table("refresh_tokens").update({
            "last_used_at": datetime.utcnow().isoformat()
        }).eq("id", row["id"]).execute()

        return row

    except Exception as e:
        print(f"❌ [REFRESH_TOKEN] Error verificando: {e}")
        return None


def revoke_refresh_token(raw_token: str) -> bool:
    """Revoca un refresh token por su valor."""
    try:
        supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)
        result = (
            supabase.table("refresh_tokens")
            .update({"revoked_at": datetime.utcnow().isoformat()})
            .eq("token_hash", _hash_token(raw_token))
            .is_("revoked_at", "null")
            .execute()
        )
        return bool(result.data)
    except Exception as e:
        print(f"❌ [REFRESH_TOKEN] Error revocando: {e}")
        return False


def revoke_all_user_refresh_tokens(user_id: str) -> int:
    """Revoca TODOS los refresh tokens de un usuario (logout global)."""
    try:
        supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)
        result = (
            supabase.table("refresh_tokens")
            .update({"revoked_at": datetime.utcnow().isoformat()})
            .eq("user_id", user_id)
            .is_("revoked_at", "null")
            .execute()
        )
        return len(result.data) if result.data else 0
    except Exception as e:
        print(f"❌ [REFRESH_TOKEN] Error revocando todos: {e}")
        return 0


# ============================================
# HISTORIAL DE CONTRASEÑAS
# ============================================

async def add_password_to_history(user_id: str, password_hash: str) -> bool:
    try:
        supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)
        supabase.table("password_history").insert({
            "user_id": user_id,
            "password_hash": password_hash,
            "created_at": datetime.utcnow().isoformat()
        }).execute()

        response = (
            supabase.table("password_history")
            .select("id")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .execute()
        )

        if response.data and len(response.data) > PASSWORD_HISTORY_LIMIT:
            for item in response.data[PASSWORD_HISTORY_LIMIT:]:
                supabase.table("password_history").delete().eq("id", item["id"]).execute()

        print(f"✅ [PASSWORD_HISTORY] Contraseña agregada para {user_id}")
        return True
    except Exception as e:
        print(f"⚠️ [PASSWORD_HISTORY] Error: {e}")
        return False


async def check_password_reused(user_id: str, new_password: str) -> bool:
    try:
        supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)
        response = (
            supabase.table("password_history")
            .select("password_hash")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(PASSWORD_HISTORY_LIMIT)
            .execute()
        )
        if not response.data:
            return False
        for record in response.data:
            if verify_password(new_password, record["password_hash"]):
                return True
        return False
    except Exception as e:
        print(f"⚠️ [PASSWORD_HISTORY] Error verificando: {e}")
        return False


# ============================================
# HELPERS COMBINADOS
# ============================================

def issue_tokens(user_id: str, email: str, role: str) -> Tuple[str, str]:
    """
    Emite par (access_token, refresh_token).
    El refresh_token NO se guarda aún; el caller debe llamar a store_refresh_token.
    """
    access = create_access_token({"sub": user_id, "email": email, "role": role})
    refresh = create_refresh_token_value()
    return access, refresh