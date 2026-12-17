# backend/app/utils/datetime_utils.py
"""
Utilidades para parsear fechas ISO de forma robusta.

Supabase puede devolver fechas en varios formatos:
- '2026-10-25T02:06:50.083742+00:00'   (con TZ)
- '2026-10-25T02:06:50.083742Z'        (con Z)
- '2026-10-25T02:06:50.083742'         (sin TZ, UTC implícito)
- '2026-10-25T02:06:50+00:00'          (sin microsegundos)
- '2026-10-25 02:06:50.083742+00:00'   (con espacio en vez de T)

El código anterior intentaba:
    datetime.fromisoformat(x.replace("+00", "").replace("Z", ""))
Lo cual CORROMPÍA el string cuando había offset (dejaba ":00" huérfano).

Este helper hace lo correcto: usa fromisoformat (Python 3.11+ soporta
casi todo) con fallbacks manuales para casos edge.
"""

from datetime import datetime, timezone
from typing import Optional


def parse_iso_datetime(value) -> Optional[datetime]:
    """
    Parsea una fecha ISO de forma robusta.

    Args:
        value: str (ISO), datetime, o None

    Returns:
        datetime (siempre con tz=UTC o naive UTC según input), o None si falla
    """
    if value is None:
        return None

    # Si ya es datetime, devolverlo tal cual
    if isinstance(value, datetime):
        return value

    if not isinstance(value, str):
        return None

    s = value.strip()
    if not s:
        return None

    # Normalizar 'Z' → '+00:00' (formato ISO estándar)
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"

    # Reemplazar espacio por 'T' si existe (formato SQL)
    if " " in s and "T" not in s:
        s = s.replace(" ", "T", 1)

    # Intento 1: fromisoformat directo (Python 3.11+ maneja casi todo)
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        pass

    # Intento 2: quitar microsegundos si fromisoformat falló
    try:
        # Ej: '2026-10-25T02:06:50.083742+00:00' → '2026-10-25T02:06:50+00:00'
        base = s.split(".")[0]
        if "+" in s:
            offset = "+" + s.split("+")[1]
            return datetime.fromisoformat(base + offset)
        if "-" in s[10:]:  # offset negativo después de la fecha
            offset = "-" + s[10:].split("-")[-1]
            return datetime.fromisoformat(base + offset)
        return datetime.fromisoformat(base)
    except (ValueError, IndexError):
        pass

    # Intento 3: fallback manual
    try:
        # Intentar parsear solo YYYY-MM-DDTHH:MM:SS
        return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        pass

    # Falló todo
    print(f"⚠️ [DATETIME_UTILS] No se pudo parsear: {value!r}")
    return None


def to_utc_naive(dt: Optional[datetime]) -> Optional[datetime]:
    """
    Convierte cualquier datetime a UTC naive (sin tzinfo).
    Útil para comparar contra `datetime.utcnow()`.
    """
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt  # ya es naive (asumimos UTC)
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def utcnow() -> datetime:
    """Alias de datetime.utcnow() (compatibilidad futura con Python 3.12+)."""
    return datetime.utcnow()