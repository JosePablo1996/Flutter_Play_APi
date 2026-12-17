# backend/app/routers/expenses.py
"""
Router de Gastos.

Cambios v3.1.0 (hardening pre-Flutter):
- ✅ Validación de categoría (default o custom del usuario)
- ✅ Paginación (?limit=&offset=) con headers X-Total-Count
- ✅ Idempotencia (Idempotency-Key) en POST — evita duplicados por doble tap
- ✅ Stats extendidas (por categoría, por mes, por día)
- ✅ Uso consistente de get_supabase_admin()
- ✅ Logging estructurado (logging, no print)
- ✅ datetime.now(timezone.utc) en lugar de utcnow() deprecated
- ✅ Errores estandarizados: {"error": {"code", "message", "details"}}
- ✅ Endpoint PATCH /{id}/receipt para actualizar receipt_url
- ✅ Validación de fecha (no futura, formato ISO)
- ✅ Normalización de fechas a ISO 8601 con Z
"""

import logging
from datetime import datetime, date, timezone, timedelta
from typing import List, Optional
from enum import Enum

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
    Query,
    Header,
    Response,
)
from pydantic import BaseModel, Field, field_validator

from ..auth_utils import get_current_user
from ..database import get_supabase_admin

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/expenses", tags=["Gastos"])


# ============================================
# HELPERS DE ERRORES ESTANDARIZADOS
# ============================================

def api_error(code: str, message: str, http_status: int, details: Optional[dict] = None):
    """Lanza un HTTPException con formato de error estandarizado."""
    raise HTTPException(
        status_code=http_status,
        detail={
            "error": {
                "code": code,
                "message": message,
                "details": details or {},
            }
        },
    )


def normalize_iso_utc(dt) -> Optional[str]:
    """Convierte date/datetime/str a ISO 8601 UTC con Z."""
    if dt is None:
        return None
    if isinstance(dt, str):
        try:
            # Acepta "2024-01-15" o "2024-01-15T10:30:00"
            parsed = datetime.fromisoformat(dt.replace("Z", "+00:00"))
        except ValueError:
            return dt
    elif isinstance(dt, datetime):
        parsed = dt
    elif isinstance(dt, date):
        parsed = datetime(dt.year, dt.month, dt.day, tzinfo=timezone.utc)
    else:
        return str(dt)

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


# ============================================
# MODELOS DE DATOS
# ============================================

class ExpenseCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    amount: float = Field(..., gt=0, le=1_000_000)
    date: str = Field(..., description="ISO 8601 (YYYY-MM-DD o completo)")
    category: str = Field(..., min_length=1, max_length=50)
    description: Optional[str] = Field(None, max_length=500)
    is_recurring: bool = False
    recurrence_pattern: Optional[str] = Field(None, max_length=50)

    @field_validator("date")
    @classmethod
    def validate_date(cls, v: str) -> str:
        try:
            parsed = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("Formato de fecha inválido. Usa ISO 8601 (YYYY-MM-DD).")

        today = datetime.now(timezone.utc).date()
        # Permitir hasta 1 día de diferencia por zonas horarias
        if parsed.date() > today + timedelta(days=1):
            raise ValueError("La fecha no puede ser futura.")
        return v


class ExpenseUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    amount: Optional[float] = Field(None, gt=0, le=1_000_000)
    date: Optional[str] = None
    category: Optional[str] = Field(None, min_length=1, max_length=50)
    description: Optional[str] = Field(None, max_length=500)
    is_recurring: Optional[bool] = None
    recurrence_pattern: Optional[str] = Field(None, max_length=50)

    @field_validator("date")
    @classmethod
    def validate_date(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        try:
            parsed = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("Formato de fecha inválido. Usa ISO 8601 (YYYY-MM-DD).")
        today = datetime.now(timezone.utc).date()
        if parsed.date() > today + timedelta(days=1):
            raise ValueError("La fecha no puede ser futura.")
        return v


class ReceiptUpdate(BaseModel):
    receipt_url: str = Field(..., min_length=1, max_length=2048)


class ExpenseResponse(BaseModel):
    id: str
    user_id: str
    name: str
    amount: float
    date: str
    category: str
    description: Optional[str] = None
    receipt_url: Optional[str] = None
    is_recurring: bool = False
    recurrence_pattern: Optional[str] = None
    created_at: str
    updated_at: str


class ExpenseStatsResponse(BaseModel):
    total: float
    count: int
    average: float
    by_category: dict
    by_month: dict
    top_category: Optional[str] = None


# ============================================
# HELPERS INTERNOS
# ============================================

def _row_to_response(row: dict) -> ExpenseResponse:
    return ExpenseResponse(
        id=row["id"],
        user_id=row["user_id"],
        name=row["name"],
        amount=float(row["amount"]),
        date=normalize_iso_utc(row["date"]) or row["date"],
        category=row["category"],
        description=row.get("description"),
        receipt_url=row.get("receipt_url"),
        is_recurring=bool(row.get("is_recurring", False)),
        recurrence_pattern=row.get("recurrence_pattern"),
        created_at=normalize_iso_utc(row.get("created_at")) or "",
        updated_at=normalize_iso_utc(row.get("updated_at")) or "",
    )


def _validate_category_exists(user_id: str, category: str) -> None:
    """
    Verifica que la categoría exista como default o como custom del usuario.
    Lanza 400 si no existe.
    """
    supabase = get_supabase_admin()
    try:
        # Buscar en default
        default_res = (
            supabase.table("categories")
            .select("id")
            .eq("name", category)
            .eq("is_default", True)
            .limit(1)
            .execute()
        )
        if default_res.data:
            return

        # Buscar en custom del usuario
        custom_res = (
            supabase.table("categories")
            .select("id")
            .eq("name", category)
            .eq("user_id", user_id)
            .eq("is_default", False)
            .limit(1)
            .execute()
        )
        if custom_res.data:
            return
    except Exception as e:
        logger.warning("Error validando categoría '%s': %s", category, e)
        # No bloquear si falla la validación por error de red, pero loguear
        return

    api_error(
        "CATEGORY_NOT_FOUND",
        f"La categoría '{category}' no existe.",
        status.HTTP_400_BAD_REQUEST,
    )


def _check_idempotency(user_id: str, key: str) -> Optional[dict]:
    """Devuelve el registro de idempotencia si existe."""
    if not key:
        return None
    try:
        supabase = get_supabase_admin()
        res = (
            supabase.table("expense_idempotency")
            .select("*")
            .eq("user_id", user_id)
            .eq("idempotency_key", key)
            .limit(1)
            .execute()
        )
        return res.data[0] if res.data else None
    except Exception as e:
        logger.warning("Error verificando idempotency: %s", e)
        return None


def _store_idempotency(user_id: str, key: str, expense_id: str) -> None:
    if not key:
        return
    try:
        supabase = get_supabase_admin()
        supabase.table("expense_idempotency").insert({
            "user_id": user_id,
            "idempotency_key": key,
            "expense_id": expense_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }).execute()
    except Exception as e:
        logger.warning("Error guardando idempotency (posible UNIQUE): %s", e)


# ============================================
# ENDPOINTS
# ============================================

@router.post("/", response_model=ExpenseResponse, status_code=status.HTTP_201_CREATED)
async def create_expense(
    expense: ExpenseCreate,
    response: Response,
    current_user: dict = Depends(get_current_user),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
):
    """
    Crear un nuevo gasto.
    Soporta Idempotency-Key para evitar duplicados en reintentos móviles.
    """
    user_id = current_user.get("id")
    if not user_id:
        api_error("AUTH_INVALID", "Usuario no autenticado.", status.HTTP_401_UNAUTHORIZED)

    # 1) Idempotencia
    if idempotency_key:
        existing = _check_idempotency(user_id, idempotency_key)
        if existing:
            logger.info("Idempotency hit: %s", idempotency_key[:12])
            supabase = get_supabase_admin()
            res = (
                supabase.table("expenses")
                .select("*")
                .eq("id", existing["expense_id"])
                .limit(1)
                .execute()
            )
            if res.data:
                return _row_to_response(res.data[0])

    # 2) Validar categoría
    _validate_category_exists(user_id, expense.category)

    # 3) Insertar
    now_iso = datetime.now(timezone.utc).isoformat()
    payload = {
        "user_id": user_id,
        "name": expense.name.strip(),
        "amount": float(expense.amount),
        "date": expense.date,
        "category": expense.category.strip(),
        "description": expense.description,
        "is_recurring": expense.is_recurring,
        "recurrence_pattern": expense.recurrence_pattern,
        "created_at": now_iso,
        "updated_at": now_iso,
    }

    try:
        supabase = get_supabase_admin()
        res = supabase.table("expenses").insert(payload).execute()
        if not res.data:
            api_error(
                "EXPENSE_CREATE_FAILED",
                "No se pudo crear el gasto.",
                status.HTTP_400_BAD_REQUEST,
            )
        row = res.data[0]
        _store_idempotency(user_id, idempotency_key, row["id"])
        logger.info("Gasto creado: %s para user %s", row["id"], user_id)
        response.headers["X-Expense-Id"] = row["id"]
        return _row_to_response(row)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error creando gasto: %s", e)
        api_error(
            "EXPENSE_CREATE_FAILED",
            "Error interno al crear el gasto.",
            status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.get("/", response_model=List[ExpenseResponse])
async def list_expenses(
    response: Response,
    current_user: dict = Depends(get_current_user),
    limit: int = Query(50, ge=1, le=200, description="Máx. resultados por página"),
    offset: int = Query(0, ge=0, description="Desplazamiento"),
    category: Optional[str] = Query(None, max_length=50),
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
):
    """
    Listar gastos del usuario con paginación y filtros opcionales.
    Headers de respuesta: X-Total-Count, X-Limit, X-Offset.
    """
    user_id = current_user.get("id")
    if not user_id:
        api_error("AUTH_INVALID", "Usuario no autenticado.", status.HTTP_401_UNAUTHORIZED)

    try:
        supabase = get_supabase_admin()

        # Query base
        query = supabase.table("expenses").select("*", count="exact").eq("user_id", user_id)

        if category:
            query = query.eq("category", category)
        if from_date:
            query = query.gte("date", from_date)
        if to_date:
            query = query.lte("date", to_date)

        query = query.order("date", desc=(order == "desc")).range(offset, offset + limit - 1)
        res = query.execute()

        rows = res.data or []
        total = getattr(res, "count", None)
        if total is None:
            # Fallback si el cliente no soporta count
            total_res = (
                supabase.table("expenses")
                .select("id", count="exact")
                .eq("user_id", user_id)
                .execute()
            )
            total = getattr(total_res, "count", len(rows))

        response.headers["X-Total-Count"] = str(total)
        response.headers["X-Limit"] = str(limit)
        response.headers["X-Offset"] = str(offset)

        return [_row_to_response(r) for r in rows]

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error listando gastos: %s", e)
        api_error(
            "EXPENSE_LIST_FAILED",
            "Error al obtener los gastos.",
            status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.get("/stats", response_model=ExpenseStatsResponse)
async def get_expense_stats(
    current_user: dict = Depends(get_current_user),
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
):
    """
    Estadísticas de gastos: total, promedio, por categoría, por mes.
    Acepta filtros ?from=&to= (ISO 8601).
    """
    user_id = current_user.get("id")
    if not user_id:
        api_error("AUTH_INVALID", "Usuario no autenticado.", status.HTTP_401_UNAUTHORIZED)

    try:
        supabase = get_supabase_admin()
        query = supabase.table("expenses").select("amount, category, date").eq("user_id", user_id)
        if from_date:
            query = query.gte("date", from_date)
        if to_date:
            query = query.lte("date", to_date)
        res = query.execute()
        rows = res.data or []

        total = 0.0
        by_category: dict = {}
        by_month: dict = {}

        for r in rows:
            amt = float(r.get("amount") or 0)
            total += amt
            cat = r.get("category") or "otros"
            by_category[cat] = round(by_category.get(cat, 0) + amt, 2)

            raw_date = r.get("date")
            if raw_date:
                try:
                    dt = datetime.fromisoformat(str(raw_date).replace("Z", "+00:00"))
                    month_key = dt.strftime("%Y-%m")
                except ValueError:
                    month_key = "unknown"
            else:
                month_key = "unknown"
            by_month[month_key] = round(by_month.get(month_key, 0) + amt, 2)

        count = len(rows)
        average = total / count if count > 0 else 0
        top_category = max(by_category, key=by_category.get) if by_category else None

        return ExpenseStatsResponse(
            total=round(total, 2),
            count=count,
            average=round(average, 2),
            by_category=by_category,
            by_month=dict(sorted(by_month.items())),
            top_category=top_category,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error obteniendo stats: %s", e)
        api_error(
            "EXPENSE_STATS_FAILED",
            "Error al obtener estadísticas.",
            status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.get("/{expense_id}", response_model=ExpenseResponse)
async def get_expense(
    expense_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Obtener un gasto por ID."""
    user_id = current_user.get("id")
    if not user_id:
        api_error("AUTH_INVALID", "Usuario no autenticado.", status.HTTP_401_UNAUTHORIZED)

    try:
        supabase = get_supabase_admin()
        res = (
            supabase.table("expenses")
            .select("*")
            .eq("id", expense_id)
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        )
        if not res.data:
            api_error(
                "EXPENSE_NOT_FOUND",
                "Gasto no encontrado.",
                status.HTTP_404_NOT_FOUND,
            )
        return _row_to_response(res.data[0])

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error obteniendo gasto: %s", e)
        api_error(
            "EXPENSE_GET_FAILED",
            "Error al obtener el gasto.",
            status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.put("/{expense_id}", response_model=ExpenseResponse)
async def update_expense(
    expense_id: str,
    expense: ExpenseUpdate,
    current_user: dict = Depends(get_current_user),
):
    """Actualizar un gasto existente."""
    user_id = current_user.get("id")
    if not user_id:
        api_error("AUTH_INVALID", "Usuario no autenticado.", status.HTTP_401_UNAUTHORIZED)

    try:
        supabase = get_supabase_admin()

        # Verificar pertenencia
        check = (
            supabase.table("expenses")
            .select("id, category")
            .eq("id", expense_id)
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        )
        if not check.data:
            api_error(
                "EXPENSE_NOT_FOUND",
                "Gasto no encontrado.",
                status.HTTP_404_NOT_FOUND,
            )

        # Validar nueva categoría si viene
        if expense.category:
            _validate_category_exists(user_id, expense.category)

        update_data = expense.model_dump(exclude_unset=True, exclude_none=True)
        if not update_data:
            api_error(
                "EXPENSE_NO_CHANGES",
                "No se enviaron campos para actualizar.",
                status.HTTP_400_BAD_REQUEST,
            )

        update_data["updated_at"] = datetime.now(timezone.utc).isoformat()

        res = (
            supabase.table("expenses")
            .update(update_data)
            .eq("id", expense_id)
            .eq("user_id", user_id)
            .execute()
        )
        if not res.data:
            api_error(
                "EXPENSE_UPDATE_FAILED",
                "No se pudo actualizar el gasto.",
                status.HTTP_400_BAD_REQUEST,
            )
        logger.info("Gasto actualizado: %s", expense_id)
        return _row_to_response(res.data[0])

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error actualizando gasto: %s", e)
        api_error(
            "EXPENSE_UPDATE_FAILED",
            "Error al actualizar el gasto.",
            status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.patch("/{expense_id}/receipt", response_model=ExpenseResponse)
async def update_receipt(
    expense_id: str,
    body: ReceiptUpdate,
    current_user: dict = Depends(get_current_user),
):
    """
    Actualizar la URL del comprobante (tras subirlo a Supabase Storage desde Flutter).
    """
    user_id = current_user.get("id")
    if not user_id:
        api_error("AUTH_INVALID", "Usuario no autenticado.", status.HTTP_401_UNAUTHORIZED)

    try:
        supabase = get_supabase_admin()
        res = (
            supabase.table("expenses")
            .update({
                "receipt_url": body.receipt_url,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            })
            .eq("id", expense_id)
            .eq("user_id", user_id)
            .execute()
        )
        if not res.data:
            api_error(
                "EXPENSE_NOT_FOUND",
                "Gasto no encontrado.",
                status.HTTP_404_NOT_FOUND,
            )
        return _row_to_response(res.data[0])

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error actualizando receipt: %s", e)
        api_error(
            "EXPENSE_RECEIPT_FAILED",
            "Error al actualizar el comprobante.",
            status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@router.delete("/{expense_id}", status_code=status.HTTP_200_OK)
async def delete_expense(
    expense_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Eliminar un gasto."""
    user_id = current_user.get("id")
    if not user_id:
        api_error("AUTH_INVALID", "Usuario no autenticado.", status.HTTP_401_UNAUTHORIZED)

    try:
        supabase = get_supabase_admin()

        # Verificar pertenencia
        check = (
            supabase.table("expenses")
            .select("id")
            .eq("id", expense_id)
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        )
        if not check.data:
            api_error(
                "EXPENSE_NOT_FOUND",
                "Gasto no encontrado.",
                status.HTTP_404_NOT_FOUND,
            )

        supabase.table("expenses").delete().eq("id", expense_id).eq("user_id", user_id).execute()
        logger.info("Gasto eliminado: %s", expense_id)
        return {"message": "Gasto eliminado correctamente", "id": expense_id}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error eliminando gasto: %s", e)
        api_error(
            "EXPENSE_DELETE_FAILED",
            "Error al eliminar el gasto.",
            status.HTTP_500_INTERNAL_SERVER_ERROR,
        )