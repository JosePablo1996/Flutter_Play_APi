# backend/app/services/temp_store.py
"""
Almacén temporal con Redis + fallback en memoria.

Diseño:
- Si REDIS_URL está configurada → usa Redis con TTL nativo.
- Si no → usa dict en memoria con cleanup por TTL manual.

API compatible con dict (get, set, pop, __getitem__, __setitem__,
__contains__, __delitem__) para que los routers no cambien su lógica.
"""

import json
import os
import time
from datetime import datetime
from typing import Any, Optional

from dotenv import load_dotenv

load_dotenv()

REDIS_URL = os.getenv("REDIS_URL", "").strip()
USE_REDIS = bool(REDIS_URL)


# ============================================
# SERIALIZADORES (datetime → ISO string)
# ============================================

def _to_json(value: Any) -> str:
    """Serializa datetime anidadas a ISO strings (para Redis)."""
    def default(o):
        if isinstance(o, datetime):
            return {"__dt__": o.isoformat()}
        raise TypeError(f"Type not serializable: {type(o)}")
    return json.dumps(value, default=default)


def _from_json(raw: str) -> Any:
    """Reconstruye datetime desde ISO strings."""
    def object_hook(d):
        if "__dt__" in d:
            try:
                return datetime.fromisoformat(d["__dt__"])
            except ValueError:
                return d["__dt__"]
        return d
    return json.loads(raw, object_hook=object_hook)


# ============================================
# IMPLEMENTACIÓN EN MEMORIA (fallback)
# ============================================

class InMemoryStore:
    """
    Dict con TTL. Se usa cuando REDIS_URL no está configurado.
    Solo apto para desarrollo / single-worker.
    """

    def __init__(self, name: str = "default"):
        self._data: dict = {}
        self._name = name
        self._last_cleanup = time.time()

    def _maybe_cleanup(self) -> None:
        now = time.time()
        if now - self._last_cleanup < 60:
            return
        self._last_cleanup = now
        to_delete = [
            key for key, item in self._data.items()
            if item.get("_exp", 0) and item["_exp"] < now
        ]
        for k in to_delete:
            self._data.pop(k, None)

    def get(self, key: str, default: Any = None) -> Any:
        self._maybe_cleanup()
        item = self._data.get(key)
        if not item:
            return default
        if item.get("_exp", 0) and item["_exp"] < time.time():
            self._data.pop(key, None)
            return default
        return item.get("value")

    def set(self, key: str, value: Any, ttl_seconds: Optional[int] = None) -> None:
        exp = (time.time() + ttl_seconds) if ttl_seconds else 0
        self._data[key] = {"value": value, "_exp": exp}

    def pop(self, key: str, default: Any = None) -> Any:
        value = self.get(key, default)
        self._data.pop(key, None)
        return value

    def __getitem__(self, key: str) -> Any:
        value = self.get(key)
        if value is None:
            raise KeyError(key)
        return value

    def __setitem__(self, key: str, value: Any) -> None:
        self.set(key, value)

    def __delitem__(self, key: str) -> None:
        self._data.pop(key, None)

    def __contains__(self, key: str) -> bool:
        return self.get(key) is not None

    def clear(self) -> None:
        self._data.clear()

    def __len__(self) -> int:
        self._maybe_cleanup()
        return len(self._data)

    def __repr__(self) -> str:
        return f"InMemoryStore(name={self._name}, size={len(self)})"


# ============================================
# IMPLEMENTACIÓN REDIS
# ============================================

class RedisStore:
    """
    Almacén Redis con TTL nativo.
    Compatible con dict (get, set, pop, __contains__, etc.).
    """

    def __init__(self, client, prefix: str):
        self._client = client
        self._prefix = prefix

    def _key(self, key: str) -> str:
        return f"{self._prefix}:{key}"

    def _ensure_alive(self) -> None:
        try:
            self._client.ping()
        except Exception:
            global _redis_client
            _redis_client = None
            client = _get_redis_client()
            if client is not None:
                self._client = client

    def get(self, key: str, default: Any = None) -> Any:
        try:
            raw = self._client.get(self._key(key))
            if raw is None:
                return default
            return _from_json(raw)
        except Exception as e:
            print(f"⚠️ [REDIS] Error get({key}): {e}")
            self._ensure_alive()
            return default

    def set(self, key: str, value: Any, ttl_seconds: Optional[int] = None) -> None:
        try:
            payload = _to_json(value)
            if ttl_seconds:
                self._client.setex(self._key(key), ttl_seconds, payload)
            else:
                self._client.set(self._key(key), payload)
        except Exception as e:
            print(f"⚠️ [REDIS] Error set({key}): {e}")
            self._ensure_alive()

    def pop(self, key: str, default: Any = None) -> Any:
        value = self.get(key, default)
        try:
            self._client.delete(self._key(key))
        except Exception as e:
            print(f"⚠️ [REDIS] Error delete({key}): {e}")
        return value

    def __getitem__(self, key: str) -> Any:
        value = self.get(key)
        if value is None:
            raise KeyError(key)
        return value

    def __setitem__(self, key: str, value: Any) -> None:
        self.set(key, value)

    def __delitem__(self, key: str) -> None:
        try:
            self._client.delete(self._key(key))
        except Exception as e:
            print(f"⚠️ [REDIS] Error delete({key}): {e}")

    def __contains__(self, key: str) -> bool:
        try:
            return bool(self._client.exists(self._key(key)))
        except Exception:
            return False

    def clear(self) -> None:
        try:
            for k in self._client.scan_iter(f"{self._prefix}:*"):
                self._client.delete(k)
        except Exception as e:
            print(f"⚠️ [REDIS] Error clear: {e}")

    def __len__(self) -> int:
        try:
            return sum(1 for _ in self._client.scan_iter(f"{self._prefix}:*"))
        except Exception:
            return 0

    def __repr__(self) -> str:
        return f"RedisStore(prefix={self._prefix}, size={len(self)})"


# ============================================
# INICIALIZACIÓN (una sola vez por proceso)
# ============================================

_redis_client = None


def _get_redis_client():
    global _redis_client
    if _redis_client is not None:
        return _redis_client
    if not USE_REDIS:
        return None
    try:
        import redis
        _redis_client = redis.from_url(
            REDIS_URL,
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5,
        )
        _redis_client.ping()
        safe_url = REDIS_URL.split("@")[-1] if "@" in REDIS_URL else REDIS_URL
        print(f"✅ [TEMP_STORE] Redis conectado ({safe_url})")
        return _redis_client
    except Exception as e:
        print(f"❌ [TEMP_STORE] Redis no disponible ({e}) — usando memoria")
        _redis_client = None
        return None


def _make_store(name: str):
    client = _get_redis_client()
    if client:
        return RedisStore(client, prefix=f"app:{name}")
    return InMemoryStore(name=name)


# ============================================
# STORES EXPORTADOS
# ============================================

otp_store = _make_store("otp")
tfa_store = _make_store("tfa")
webauthn_store = _make_store("webauthn")
setup_store = _make_store("setup_2fa")


# ============================================
# HELPERS DE ALTO NIVEL (TTL estándar)
# ============================================

OTP_TTL_SECONDS = 10 * 60
TFA_TTL_SECONDS = 5 * 60
WEBAUTHN_TTL_SECONDS = 5 * 60
SETUP_2FA_TTL_SECONDS = 10 * 60


def put_otp(key: str, value: dict) -> None:
    otp_store.set(key, value, ttl_seconds=OTP_TTL_SECONDS)


def put_tfa_token(key: str, value: dict) -> None:
    tfa_store.set(key, value, ttl_seconds=TFA_TTL_SECONDS)


def put_webauthn_challenge(key: str, value: dict) -> None:
    webauthn_store.set(key, value, ttl_seconds=WEBAUTHN_TTL_SECONDS)


def put_setup_2fa(key: str, value: dict) -> None:
    setup_store.set(key, value, ttl_seconds=SETUP_2FA_TTL_SECONDS)


# ============================================
# PRINT DE INICIALIZACIÓN
# ============================================

if USE_REDIS:
    safe_url = REDIS_URL.split("@")[-1] if "@" in REDIS_URL else REDIS_URL
    print(f"✅ [temp_store.py] Modo REDIS activado (URL: {safe_url})")
else:
    print("⚠️ [temp_store.py] Modo MEMORIA — solo válido para 1 worker / desarrollo")
    print("   Configura REDIS_URL en .env para producción multi-worker")