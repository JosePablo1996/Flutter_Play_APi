# backend/app/auth.py
import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

from dotenv import load_dotenv
from jose import JWTError, jwt
from passlib.context import CryptContext
from supabase import Client, create_client

load_dotenv()

# ============================================
# CONFIGURACIÓN
# ============================================

SECRET_KEY = (os.getenv("JWT_SECRET") or "").strip()
ALGORITHM = "HS256"

ACCESS_TOKEN_EXPIRE_MINUTES = 30
REFRESH_TOKEN_EXPIRE_DAYS = 30
PASSWORD_HISTORY_LIMIT = 5

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

SUPABASE_URL = (os.getenv("SUPABASE_URL") or "").strip()
SUPABASE_SERVICE_KEY = (os.getenv("SUPABASE_SERVICE_KEY") or "").strip()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _get_supabase_admin() -> Client:
    if not SUPABASE_URL or not SUPABASE_SERVICE_KEY:
        raise RuntimeError("Configuración de Supabase incompleta en auth.py")
    return create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)


def _parse_iso_utc(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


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
    if not SECRET_KEY or not token:
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        if payload.get("type") not in (None, "access"):
            return None
        return payload
    except JWTError:
        return None


def create_access_token(
    data: dict,
    expires_delta: Optional[timedelta] = None,
) -> str:
    """Crea un access token JWT de corta duración (por defecto: 30 minutos)."""
    if not SECRET_KEY:
        raise RuntimeError("JWT_SECRET no está configurado en el entorno")

    to_encode = data.copy()
    expire = _utcnow() + (
        expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode.update({
        "exp": expire,
        "type": "access",
    })
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


# ============================================
# REFRESH TOKEN (opaco + hash en BD)
# ============================================

def _hash_token(token: str) -> str:
    """Hash SHA-256 del refresh token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_refresh_token_value() -> str:
    """Genera un refresh token opaco."""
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
    """Guarda el hash del refresh token en Supabase."""
    try:
        supabase = _get_supabase_admin()
        now = _utcnow()

        row = {
            "user_id": user_id,
            "token_hash": _hash_token(raw_token),
            "session_token": session_token,
            "device_name": device_name,
            "ip_address": ip_address,
            "user_agent": user_agent,
            "expires_at": (now + timedelta(days=expires_days)).isoformat(),
            "created_at": now.isoformat(),
        }
        result = supabase.table("refresh_tokens").insert(row).execute()
        return result.data[0] if result.data else None
    except Exception as e:
        print(f"❌ [REFRESH_TOKEN] Error guardando: {e}")
        return None


def verify_refresh_token(raw_token: str) -> Optional[dict]:
    """Verifica un refresh token contra la BD."""
    try:
        supabase = _get_supabase_admin()
        token_hash = _hash_token(raw_token)

        result = (
            supabase.table("refresh_tokens")
            .select("*")
            .eq("token_hash", token_hash)
            .is_("revoked_at", "null")
            .limit(1)
            .execute()
        )

        if not result.data:
            return None

        row = result.data[0]
        expires_at = _parse_iso_utc(row["expires_at"])
        if _utcnow() > expires_at:
            print("⚠️ [REFRESH_TOKEN] Expirado")
            return None

        try:
            supabase.table("refresh_tokens").update({
                "last_used_at": _utcnow().isoformat(),
            }).eq("id", row["id"]).execute()
        except Exception as update_err:
            print(f"⚠️ [REFRESH_TOKEN] No se pudo actualizar last_used_at: {update_err}")

        return row
    except Exception as e:
        print(f"❌ [REFRESH_TOKEN] Error verificando: {e}")
        return None


def revoke_refresh_token(raw_token: str) -> bool:
    """Revoca un refresh token por su valor."""
    try:
        supabase = _get_supabase_admin()
        result = (
            supabase.table("refresh_tokens")
            .update({"revoked_at": _utcnow().isoformat()})
            .eq("token_hash", _hash_token(raw_token))
            .is_("revoked_at", "null")
            .execute()
        )
        return bool(result.data)
    except Exception as e:
        print(f"❌ [REFRESH_TOKEN] Error revocando: {e}")
        return False


def revoke_all_user_refresh_tokens(user_id: str) -> int:
    """Revoca todos los refresh tokens activos de un usuario."""
    try:
        supabase = _get_supabase_admin()
        result = (
            supabase.table("refresh_tokens")
            .update({"revoked_at": _utcnow().isoformat()})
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
        supabase = _get_supabase_admin()
        supabase.table("password_history").insert({
            "user_id": user_id,
            "password_hash": password_hash,
            "created_at": _utcnow().isoformat(),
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
        supabase = _get_supabase_admin()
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
    """Emite par (access_token, refresh_token)."""
    normalized_email = (email or "").strip().lower()
    access = create_access_token({
        "sub": user_id,
        "email": normalized_email,
        "role": role,
    })
    refresh = create_refresh_token_value()
    return access, refresh