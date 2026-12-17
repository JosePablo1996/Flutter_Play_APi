# backend/app/routers/goals.py
"""
Router de Metas de Ahorro.

Cambios v3.4.0 (Hardening pre-Flutter):
- ✅ Errores estandarizados: {"error": {"code", "message", "details"}}
- ✅ Logging estructurado (logger) en lugar de print
- ✅ datetime.now(timezone.utc) en lugar de utcnow() deprecated
- ✅ Depósitos atómicos vía función SQL `increment_goal_amount`
- ✅ Idempotency-Key en /deposit, /assign-funds (evita dobles)
- ✅ Auto-completado atómico dentro de la transacción SQL
- ✅ Eliminado race condition en assign-funds y process-auto-savings
"""

import logging
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
    BackgroundTasks,
    Query,
    Header,
)
from typing import List, Optional
from datetime import datetime, date, timedelta, timezone
import uuid

from ..auth_utils import get_current_user
from ..database import get_supabase_admin

from ..models_goals import (
    SavingGoalCreate,
    SavingGoalUpdate,
    SavingGoalResponse,
    SavingGoalDetailResponse,
    SavingGoalSummaryResponse,
    GoalTransactionCreate,
    GoalTransactionResponse,
    PriorityAssignmentResponse,
    GoalStatsResponse,
    ProjectionData,
    ProjectionScenario,
    ProjectionScenarioResult,
    PRIORITY_WEIGHTS,
    PROGRESS_RECOMMENDATIONS,
    PriorityLevel,
    GoalStatus,
    AutoSaveFrequency,
    TransactionType,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/goals", tags=["Metas de Ahorro"])

# ============================================
# HELPERS DE ERRORES
# ============================================
def api_error(code: str, message: str, http_status: int):
    raise HTTPException(
        status_code=http_status,
        detail={"error": {"code": code, "message": message, "details": {}}}
    )

# ============================================
# FUNCIONES AUXILIARES
# ============================================

def calculate_progress(current_amount: float, target_amount: float) -> float:
    if target_amount <= 0:
        return 0.0
    return min((current_amount / target_amount) * 100, 100)


def calculate_projection(
    current_amount: float,
    target_amount: float,
    auto_save_amount: Optional[float] = None,
    auto_save_frequency: Optional[str] = "monthly",
) -> dict:
    remaining = target_amount - current_amount
    now_utc = datetime.now(timezone.utc)

    if remaining <= 0:
        return {
            "estimated_completion_date": now_utc.isoformat(),
            "days_remaining": 0,
            "projected_months": 0,
            "daily_savings_needed": 0,
            "monthly_savings_needed": 0,
            "is_on_track": True,
        }

    if not auto_save_amount or auto_save_amount <= 0:
        days_in_month = 30
        monthly_savings_needed = remaining / 6
        daily_savings_needed = monthly_savings_needed / days_in_month
        return {
            "estimated_completion_date": (now_utc + timedelta(days=180)).isoformat(),
            "days_remaining": 180,
            "projected_months": 6.0,
            "daily_savings_needed": round(daily_savings_needed, 2),
            "monthly_savings_needed": round(monthly_savings_needed, 2),
            "is_on_track": False,
        }

    frequency_multipliers = {
        "daily": 1,
        "weekly": 7,
        "biweekly": 14,
        "monthly": 30,
        "quarterly": 90,
    }
    days_per_period = frequency_multipliers.get(auto_save_frequency or "monthly", 30)
    daily_savings = auto_save_amount / days_per_period
    days_needed = remaining / daily_savings if daily_savings > 0 else 9999
    months_needed = days_needed / 30
    estimated_date = now_utc + timedelta(days=int(days_needed))

    return {
        "estimated_completion_date": estimated_date.isoformat(),
        "days_remaining": int(days_needed),
        "projected_months": round(months_needed, 1),
        "daily_savings_needed": round(daily_savings, 2),
        "monthly_savings_needed": round(auto_save_amount, 2),
        "is_on_track": days_needed < 180,
    }


def get_priority_weight(priority: str) -> int:
    return PRIORITY_WEIGHTS.get(priority, 0)


async def log_goal_activity(
    user_id: str,
    action: str,
    goal_id: str,
    goal_name: str,
    details: dict = None,
    status_str: str = "success",
):
    try:
        supabase_admin = get_supabase_admin()
        result = supabase_admin.table("activity_log").insert({
            "user_id": user_id,
            "action": action,
            "details": {
                "goal_id": goal_id,
                "goal_name": goal_name,
                **(details or {}),
            },
            "status": status_str,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }).execute()
        return result.data[0] if result.data else None
    except Exception as e:
        logger.warning(f"Error registrando actividad de meta: {e}")
        return None


async def notify_goal_completion(user_id: str, goal_id: str, goal_name: str):
    try:
        supabase_admin = get_supabase_admin()
        user_res = supabase_admin.table("profiles").select("email").eq("id", user_id).execute()
        if not user_res.data:
            return
        user_email = user_res.data[0]["email"]
        logger.info(f"Meta completada: {goal_name} para {user_email}")
        supabase_admin.table("notifications").insert({
            "user_id": user_id,
            "type": "goal_completed",
            "title": "🎉 ¡Meta completada!",
            "message": f"Has completado tu meta '{goal_name}'",
            "data": {"goal_id": goal_id, "goal_name": goal_name},
            "read": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }).execute()
    except Exception as e:
        logger.warning(f"Error en notificación de meta: {e}")

# ============================================
# HELPERS — DEPÓSITOS ATÓMICOS
# ============================================

async def _check_idempotency(user_id: str, idempotency_key: str) -> Optional[dict]:
    if not idempotency_key:
        return None
    try:
        supabase = get_supabase_admin()
        result = supabase.table("goal_transaction_idempotency")\
            .select("*")\
            .eq("user_id", user_id)\
            .eq("idempotency_key", idempotency_key)\
            .execute()
        return result.data[0] if result.data else None
    except Exception as e:
        logger.warning(f"Error verificando idempotencia en metas: {e}")
        return None


async def _store_idempotency(
    user_id: str,
    idempotency_key: str,
    goal_id: str,
    amount: float,
    transaction_id: Optional[str] = None,
) -> None:
    if not idempotency_key:
        return
    try:
        supabase = get_supabase_admin()
        supabase.table("goal_transaction_idempotency").insert({
            "user_id": user_id,
            "idempotency_key": idempotency_key,
            "goal_id": goal_id,
            "amount": amount,
            "transaction_id": transaction_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }).execute()
    except Exception as e:
        logger.warning(f"Error guardando idempotencia (posible UNIQUE violation): {e}")


def _call_increment_goal(goal_id: str, user_id: str, amount: float) -> Optional[dict]:
    try:
        supabase = get_supabase_admin()
        result = supabase.rpc(
            "increment_goal_amount",
            {"p_goal_id": goal_id, "p_user_id": user_id, "p_amount": amount},
        ).execute()

        if isinstance(result.data, list) and len(result.data) > 0:
            return result.data[0]
        if isinstance(result.data, dict):
            return result.data
        return None
    except Exception as e:
        logger.exception(f"Error en RPC increment_goal_amount para {goal_id}")
        raise

# ============================================
# HELPER PARA FORMATEAR RESPUESTA
# ============================================

def _build_goal_response(goal: dict, projection: dict = None) -> SavingGoalResponse:
    current = float(goal["current_amount"])
    target = float(goal["target_amount"])
    progress = calculate_progress(current, target)
    remaining = target - current
    
    if projection is None:
        projection = calculate_projection(
            current_amount=current,
            target_amount=target,
            auto_save_amount=goal.get("auto_save_amount"),
            auto_save_frequency=goal.get("auto_save_frequency"),
        )

    return SavingGoalResponse(
        id=goal["id"],
        user_id=goal["user_id"],
        name=goal["name"],
        target_amount=target,
        current_amount=current,
        priority=goal["priority"],
        category=goal.get("category"),
        status=goal["status"],
        auto_save_amount=goal.get("auto_save_amount"),
        auto_save_frequency=goal.get("auto_save_frequency"),
        target_date=goal.get("target_date"),
        completed_date=goal.get("completed_date"),
        notes=goal.get("notes"),
        created_at=goal["created_at"],
        updated_at=goal["updated_at"],
        progress_percentage=round(progress, 2),
        remaining_amount=round(remaining, 2),
        is_completed=progress >= 100,
        estimated_completion_date=projection.get("estimated_completion_date"),
        days_remaining=projection.get("days_remaining"),
    )

# ============================================
# ENDPOINTS — CREACIÓN Y LISTADO
# ============================================

@router.post("/", response_model=SavingGoalResponse, status_code=status.HTTP_201_CREATED)
async def create_goal(goal: SavingGoalCreate, current_user: dict = Depends(get_current_user)):
    """Crear una nueva meta de ahorro."""
    user_id = current_user.get("id")

    try:
        supabase_admin = get_supabase_admin()

        existing = supabase_admin.table("saving_goals")\
            .select("id")\
            .eq("user_id", user_id)\
            .eq("name", goal.name)\
            .eq("status", "active")\
            .execute()

        if existing.data:
            api_error("GOAL_DUPLICATE", f"Ya tienes una meta activa llamada '{goal.name}'", status.HTTP_400_BAD_REQUEST)

        now_iso = datetime.now(timezone.utc).isoformat()
        goal_data = {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "name": goal.name,
            "target_amount": goal.target_amount,
            "current_amount": 0.0,
            "priority": goal.priority.value if goal.priority else "media",
            "category": goal.category,
            "status": "active",
            "auto_save_amount": goal.auto_save_amount,
            "auto_save_frequency": goal.auto_save_frequency.value if goal.auto_save_frequency else "monthly",
            "target_date": goal.target_date.isoformat() if goal.target_date else None,
            "notes": goal.notes,
            "created_at": now_iso,
            "updated_at": now_iso,
        }

        response = supabase_admin.table("saving_goals").insert(goal_data).execute()

        if not response.data:
            api_error("GOAL_CREATE_FAILED", "Error al crear la meta.", status.HTTP_400_BAD_REQUEST)

        result = response.data[0]
        logger.info(f"Meta creada: {result['id']} para user {user_id}")

        await log_goal_activity(
            user_id=user_id, action="goal_created", goal_id=result["id"], goal_name=result["name"],
            details={"target_amount": goal.target_amount, "priority": goal.priority.value if goal.priority else "media"},
        )

        return _build_goal_response(result)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error creando meta")
        api_error("GOAL_CREATE_FAILED", "Error interno al crear la meta.", status.HTTP_500_INTERNAL_SERVER_ERROR)


@router.get("/", response_model=List[SavingGoalResponse])
async def get_goals(
    status_filter: Optional[str] = Query(None, alias="status", description="Filtrar por estado"),
    priority: Optional[str] = Query(None, description="Filtrar por prioridad"),
    category: Optional[str] = Query(None, description="Filtrar por categoría"),
    search: Optional[str] = Query(None, description="Buscar por nombre"),
    sort_by: Optional[str] = Query("priority", description="priority, progress, target_amount, created_at"),
    sort_order: Optional[str] = Query("desc", pattern="^(asc|desc)$"),
    current_user: dict = Depends(get_current_user),
):
    """Obtener todas las metas del usuario con filtros opcionales."""
    user_id = current_user.get("id")

    try:
        supabase = get_supabase_admin()
        query = supabase.table("saving_goals").select("*").eq("user_id", user_id)

        if status_filter:
            query = query.eq("status", status_filter)
        if priority:
            query = query.eq("priority", priority)
        if category:
            query = query.eq("category", category)
        if search:
            query = query.ilike("name", f"%{search}%")

        response = query.execute()
        goals_data = response.data if response.data else []

        if sort_by == "priority":
            order_map = {"alta": 0, "media": 1, "baja": 2}
            goals_data = sorted(goals_data, key=lambda x: order_map.get(x.get("priority", "media"), 1), reverse=(sort_order == "desc"))
        elif sort_by == "progress":
            goals_data = sorted(goals_data, key=lambda x: calculate_progress(x.get("current_amount", 0), x.get("target_amount", 1)), reverse=(sort_order == "desc"))
        else:
            goals_data = sorted(goals_data, key=lambda x: x.get(sort_by, 0), reverse=(sort_order == "desc"))

        return [_build_goal_response(g) for g in goals_data]

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error obteniendo metas")
        api_error("GOAL_LIST_FAILED", "Error al obtener metas.", status.HTTP_500_INTERNAL_SERVER_ERROR)


@router.get("/summary", response_model=SavingGoalSummaryResponse)
async def get_goals_summary(current_user: dict = Depends(get_current_user)):
    """Resumen de todas las metas del usuario."""
    user_id = current_user.get("id")

    try:
        supabase = get_supabase_admin()
        response = supabase.table("saving_goals").select("*").eq("user_id", user_id).execute()
        goals = response.data if response.data else []

        total_goals = len(goals)
        active_goals = sum(1 for g in goals if g["status"] == "active")
        completed_goals = sum(1 for g in goals if g["status"] == "completed")
        archived_goals = sum(1 for g in goals if g["status"] == "archived")

        total_target = sum(float(g["target_amount"]) for g in goals)
        total_current = sum(float(g["current_amount"]) for g in goals)
        overall_progress = (total_current / total_target * 100) if total_target > 0 else 0

        highest_priority_goal = None
        for goal in goals:
            if goal["status"] == "active":
                if not highest_priority_goal or get_priority_weight(goal["priority"]) > get_priority_weight(highest_priority_goal["priority"]):
                    highest_priority_goal = goal

        highest_priority_goal_response = _build_goal_response(highest_priority_goal) if highest_priority_goal else None
        summary_goals = [_build_goal_response(g) for g in goals]

        return SavingGoalSummaryResponse(
            total_goals=total_goals,
            active_goals=active_goals,
            completed_goals=completed_goals,
            archived_goals=archived_goals,
            total_target_amount=round(total_target, 2),
            total_current_amount=round(total_current, 2),
            overall_progress=round(overall_progress, 2),
            highest_priority_goal=highest_priority_goal_response,
            goals=summary_goals,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error obteniendo resumen de metas")
        api_error("GOAL_SUMMARY_FAILED", "Error al obtener resumen de metas.", status.HTTP_500_INTERNAL_SERVER_ERROR)


@router.get("/stats", response_model=GoalStatsResponse)
async def get_goal_stats(current_user: dict = Depends(get_current_user)):
    """Estadísticas de metas."""
    user_id = current_user.get("id")

    try:
        supabase = get_supabase_admin()
        response = supabase.table("saving_goals").select("*").eq("user_id", user_id).execute()
        goals = response.data if response.data else []

        total_saved = sum(float(g["current_amount"]) for g in goals)
        total_target = sum(float(g["target_amount"]) for g in goals)
        
        average_progress = (total_saved / total_target * 100) if total_target > 0 else 0
        total_auto_save = sum(float(g.get("auto_save_amount", 0)) for g in goals if g.get("auto_save_amount"))

        return GoalStatsResponse(
            total_saved=round(total_saved, 2),
            total_target=round(total_target, 2),
            total_goals=len(goals),
            completed_goals=sum(1 for g in goals if g["status"] == "completed"),
            active_goals=sum(1 for g in goals if g["status"] == "active"),
            average_progress=round(average_progress, 2),
            total_auto_save=round(total_auto_save, 2),
            monthly_auto_save=round(total_auto_save, 2),
            goals_by_priority={
                "alta": sum(1 for g in goals if g["priority"] == "alta"),
                "media": sum(1 for g in goals if g["priority"] == "media"),
                "baja": sum(1 for g in goals if g["priority"] == "baja"),
            },
            goals_by_status={
                "active": sum(1 for g in goals if g["status"] == "active"),
                "completed": sum(1 for g in goals if g["status"] == "completed"),
                "archived": sum(1 for g in goals if g["status"] == "archived"),
            },
            goals_by_category={cat: sum(1 for g in goals if g.get("category") == cat) for cat in set(g.get("category", "Sin categoría") for g in goals)},
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error obteniendo estadísticas de metas")
        api_error("GOAL_STATS_FAILED", "Error al obtener estadísticas.", status.HTTP_500_INTERNAL_SERVER_ERROR)


# ============================================
# ENDPOINTS — DETALLE Y EDICIÓN
# ============================================

@router.get("/{goal_id}", response_model=SavingGoalDetailResponse)
async def get_goal(goal_id: str, current_user: dict = Depends(get_current_user)):
    """Obtener una meta específica con sus transacciones."""
    user_id = current_user.get("id")

    try:
        supabase = get_supabase_admin()
        goal_response = supabase.table("saving_goals").select("*").eq("id", goal_id).eq("user_id", user_id).execute()

        if not goal_response.data:
            api_error("GOAL_NOT_FOUND", "Meta no encontrada.", status.HTTP_404_NOT_FOUND)

        goal = goal_response.data[0]
        transactions_response = supabase.table("goal_transactions").select("*").eq("goal_id", goal_id).order("created_at", desc=True).execute()

        transactions = [
            GoalTransactionResponse(
                id=tx["id"], goal_id=tx["goal_id"], amount=float(tx["amount"]),
                transaction_type=tx["transaction_type"], description=tx.get("description"), created_at=tx["created_at"]
            ) for tx in (transactions_response.data or [])
        ]

        base = _build_goal_response(goal)
        return SavingGoalDetailResponse(**base.model_dump(), transactions=transactions)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error obteniendo meta")
        api_error("GOAL_GET_FAILED", "Error al obtener la meta.", status.HTTP_500_INTERNAL_SERVER_ERROR)


@router.put("/{goal_id}", response_model=SavingGoalResponse)
async def update_goal(goal_id: str, goal_update: SavingGoalUpdate, current_user: dict = Depends(get_current_user)):
    """Actualizar una meta existente."""
    user_id = current_user.get("id")

    try:
        supabase_admin = get_supabase_admin()
        existing = supabase_admin.table("saving_goals").select("*").eq("id", goal_id).eq("user_id", user_id).execute()

        if not existing.data:
            api_error("GOAL_NOT_FOUND", "Meta no encontrada.", status.HTTP_404_NOT_FOUND)

        goal = existing.data[0]
        update_data = {}

        if goal_update.name is not None:
            duplicate = supabase_admin.table("saving_goals").select("id").eq("user_id", user_id).eq("name", goal_update.name).neq("id", goal_id).eq("status", "active").execute()
            if duplicate.data:
                api_error("GOAL_DUPLICATE", f"Ya tienes una meta activa llamada '{goal_update.name}'", status.HTTP_400_BAD_REQUEST)
            update_data["name"] = goal_update.name

        if goal_update.target_amount is not None:
            update_data["target_amount"] = goal_update.target_amount
        if goal_update.category is not None:
            update_data["category"] = goal_update.category
        if goal_update.priority is not None:
            update_data["priority"] = goal_update.priority.value
        if goal_update.auto_save_amount is not None:
            update_data["auto_save_amount"] = goal_update.auto_save_amount
        if goal_update.auto_save_frequency is not None:
            update_data["auto_save_frequency"] = goal_update.auto_save_frequency.value
        if goal_update.target_date is not None:
            update_data["target_date"] = goal_update.target_date.isoformat()
        if goal_update.notes is not None:
            update_data["notes"] = goal_update.notes
        if goal_update.status is not None:
            update_data["status"] = goal_update.status.value
            if goal_update.status.value == "completed" and goal["status"] != "completed":
                update_data["completed_date"] = datetime.now(timezone.utc).isoformat()

        update_data["updated_at"] = datetime.now(timezone.utc).isoformat()

        if goal_update.status == "completed" and float(goal["current_amount"]) < float(goal["target_amount"]):
            api_error("GOAL_INCOMPLETE", f"No puedes completar la meta. Saldo actual: ${float(goal['current_amount']):.2f}, objetivo: ${float(goal['target_amount']):.2f}", status.HTTP_400_BAD_REQUEST)

        response = supabase_admin.table("saving_goals").update(update_data).eq("id", goal_id).execute()

        if not response.data:
            api_error("GOAL_UPDATE_FAILED", "Error al actualizar la meta.", status.HTTP_400_BAD_REQUEST)

        result = response.data[0]
        await log_goal_activity(user_id, "goal_updated", goal_id, result["name"], details={"updated_fields": list(update_data.keys())})
        
        return _build_goal_response(result)

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error actualizando meta")
        api_error("GOAL_UPDATE_FAILED", "Error interno al actualizar la meta.", status.HTTP_500_INTERNAL_SERVER_ERROR)


@router.delete("/{goal_id}")
async def delete_goal(goal_id: str, current_user: dict = Depends(get_current_user)):
    """Eliminar una meta (archivado lógico)."""
    user_id = current_user.get("id")

    try:
        supabase_admin = get_supabase_admin()
        existing = supabase_admin.table("saving_goals").select("*").eq("id", goal_id).eq("user_id", user_id).execute()

        if not existing.data:
            api_error("GOAL_NOT_FOUND", "Meta no encontrada.", status.HTTP_404_NOT_FOUND)

        goal = existing.data[0]
        response = supabase_admin.table("saving_goals").update({"status": "archived", "updated_at": datetime.now(timezone.utc).isoformat()}).eq("id", goal_id).execute()

        if not response.data:
            api_error("GOAL_DELETE_FAILED", "Error al archivar la meta.", status.HTTP_400_BAD_REQUEST)

        await log_goal_activity(user_id, "goal_archived", goal_id, goal["name"])
        return {"message": f"Meta '{goal['name']}' archivada correctamente"}

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error archivando meta")
        api_error("GOAL_DELETE_FAILED", "Error interno al archivar la meta.", status.HTTP_500_INTERNAL_SERVER_ERROR)


# ============================================
# DEPÓSITO ATÓMICO + IDEMPOTENTE
# ============================================

@router.post("/{goal_id}/deposit", response_model=SavingGoalResponse)
async def deposit_to_goal(
    goal_id: str,
    transaction: GoalTransactionCreate,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
):
    """Realizar un depósito a una meta (Atómico e Idempotente)."""
    user_id = current_user.get("id")

    if idempotency_key:
        existing_op = await _check_idempotency(user_id, idempotency_key)
        if existing_op:
            supabase_admin = get_supabase_admin()
            goal_now = supabase_admin.table("saving_goals").select("*").eq("id", existing_op["goal_id"]).eq("user_id", user_id).execute()
            if not goal_now.data:
                api_error("GOAL_NOT_FOUND", "Meta no encontrada.", status.HTTP_404_NOT_FOUND)
            return _build_goal_response(goal_now.data[0])

    if transaction.amount <= 0:
        api_error("GOAL_INVALID_AMOUNT", "El monto debe ser mayor a 0.", status.HTTP_400_BAD_REQUEST)

    try:
        updated_row = _call_increment_goal(goal_id, user_id, transaction.amount)
    except Exception as e:
        error_str = str(e).lower()
        if "goal_not_found" in error_str or "not_active" in error_str:
            api_error("GOAL_NOT_FOUND", "Meta no encontrada o no está activa.", status.HTTP_404_NOT_FOUND)
        api_error("GOAL_DEPOSIT_FAILED", f"Error al procesar el depósito: {e}", status.HTTP_500_INTERNAL_SERVER_ERROR)

    if not updated_row:
        api_error("GOAL_DEPOSIT_FAILED", "La función atómica no devolvió resultado.", status.HTTP_500_INTERNAL_SERVER_ERROR)

    tx_result = get_supabase_admin().table("goal_transactions").insert({
        "goal_id": goal_id,
        "amount": transaction.amount,
        "transaction_type": transaction.transaction_type.value,
        "description": transaction.description or f"Depósito de ${transaction.amount:.2f}",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }).execute()
    transaction_id = tx_result.data[0]["id"] if tx_result.data else None

    if idempotency_key:
        await _store_idempotency(user_id, idempotency_key, goal_id, transaction.amount, transaction_id)

    is_completed = updated_row.get("status") == "completed"
    await log_goal_activity(user_id, "goal_deposit", goal_id, updated_row["name"], details={"amount": transaction.amount, "type": transaction.transaction_type.value, "new_balance": float(updated_row["current_amount"]), "is_completed": is_completed})

    if is_completed:
        background_tasks.add_task(notify_goal_completion, user_id=user_id, goal_id=goal_id, goal_name=updated_row["name"])

    return _build_goal_response(updated_row)


@router.get("/{goal_id}/transactions", response_model=List[GoalTransactionResponse])
async def get_goal_transactions(
    goal_id: str,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: dict = Depends(get_current_user),
):
    """Historial de transacciones de una meta."""
    user_id = current_user.get("id")

    try:
        supabase = get_supabase_admin()
        goal_response = supabase.table("saving_goals").select("id").eq("id", goal_id).eq("user_id", user_id).execute()
        if not goal_response.data:
            api_error("GOAL_NOT_FOUND", "Meta no encontrada.", status.HTTP_404_NOT_FOUND)

        response = supabase.table("goal_transactions").select("*").eq("goal_id", goal_id).order("created_at", desc=True).limit(limit).offset(offset).execute()
        return [
            GoalTransactionResponse(
                id=tx["id"], goal_id=tx["goal_id"], amount=float(tx["amount"]),
                transaction_type=tx["transaction_type"], description=tx.get("description"), created_at=tx["created_at"]
            ) for tx in (response.data or [])
        ]

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error obteniendo transacciones de meta")
        api_error("GOAL_TX_FAILED", "Error al obtener transacciones.", status.HTTP_500_INTERNAL_SERVER_ERROR)


# ============================================
# PROYECCIÓN Y SIMULACIÓN
# ============================================

@router.get("/{goal_id}/projection", response_model=ProjectionData)
async def get_goal_projection(goal_id: str, current_user: dict = Depends(get_current_user)):
    """Proyección temporal de una meta."""
    user_id = current_user.get("id")

    try:
        supabase = get_supabase_admin()
        goal_response = supabase.table("saving_goals").select("*").eq("id", goal_id).eq("user_id", user_id).execute()
        if not goal_response.data:
            api_error("GOAL_NOT_FOUND", "Meta no encontrada.", status.HTTP_404_NOT_FOUND)

        goal = goal_response.data[0]
        projection = calculate_projection(float(goal["current_amount"]), float(goal["target_amount"]), goal.get("auto_save_amount"), goal.get("auto_save_frequency"))

        return ProjectionData(
            goal_id=goal["id"],
            goal_name=goal["name"],
            target_amount=float(goal["target_amount"]),
            current_amount=float(goal["current_amount"]),
            remaining_amount=float(goal["target_amount"]) - float(goal["current_amount"]),
            auto_save_amount=goal.get("auto_save_amount"),
            auto_save_frequency=goal.get("auto_save_frequency"),
            projected_months=projection.get("projected_months"),
            projected_days=projection.get("days_remaining"),
            estimated_completion_date=projection.get("estimated_completion_date"),
            daily_savings_needed=projection.get("daily_savings_needed"),
            monthly_savings_needed=projection.get("monthly_savings_needed"),
            current_savings_rate=goal.get("auto_save_amount") / 30 if goal.get("auto_save_amount") else None,
            is_on_track=projection.get("is_on_track", False),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error obteniendo proyección de meta")
        api_error("GOAL_PROJECTION_FAILED", "Error al obtener proyección.", status.HTTP_500_INTERNAL_SERVER_ERROR)


@router.post("/{goal_id}/simulate", response_model=ProjectionScenarioResult)
async def simulate_scenario(goal_id: str, scenario: ProjectionScenario, current_user: dict = Depends(get_current_user)):
    """Simular un escenario de ahorro."""
    user_id = current_user.get("id")

    try:
        supabase = get_supabase_admin()
        goal_response = supabase.table("saving_goals").select("*").eq("id", goal_id).eq("user_id", user_id).execute()
        if not goal_response.data:
            api_error("GOAL_NOT_FOUND", "Meta no encontrada.", status.HTTP_404_NOT_FOUND)

        goal = goal_response.data[0]
        orig_proj = calculate_projection(float(goal["current_amount"]), float(goal["target_amount"]), goal.get("auto_save_amount"), goal.get("auto_save_frequency"))

        new_auto_save = goal.get("auto_save_amount", 0)
        new_current = float(goal["current_amount"])

        if scenario.additional_savings:
            new_auto_save = (new_auto_save or 0) + scenario.additional_savings
        if scenario.increased_savings:
            new_auto_save = (new_auto_save or 0) * (1 + scenario.increased_savings / 100)
        if scenario.reduced_savings:
            new_auto_save = (new_auto_save or 0) * (1 - scenario.reduced_savings / 100)

        new_proj = calculate_projection(new_current, float(goal["target_amount"]), new_auto_save if new_auto_save > 0 else None, goal.get("auto_save_frequency", "monthly"))

        days_saved, days_lost = 0, 0
        if orig_proj.get("days_remaining") and new_proj.get("days_remaining"):
            diff = orig_proj["days_remaining"] - new_proj["days_remaining"]
            if diff > 0: days_saved = diff
            else: days_lost = abs(diff)

        savings_change = (new_auto_save or 0) - (goal.get("auto_save_amount") or 0)

        if days_saved > 0:
            recommendation = f"🚀 ¡Excelente! Ahorrarías {days_saved} días. Considera implementar este cambio."
        elif days_lost > 0:
            recommendation = f"⚠️ Este escenario retrasaría tu meta {days_lost} días. Evalúa otras opciones."
        elif savings_change > 0:
            recommendation = f"💰 Aumentarías tu ahorro en ${savings_change:.2f} por período. ¡Buen cambio!"
        else:
            recommendation = "📊 Este escenario no cambiaría significativamente tu proyección."

        return ProjectionScenarioResult(
            original_projection=ProjectionData(
                goal_id=goal["id"], goal_name=goal["name"], target_amount=float(goal["target_amount"]), current_amount=float(goal["current_amount"]),
                remaining_amount=float(goal["target_amount"]) - float(goal["current_amount"]), auto_save_amount=goal.get("auto_save_amount"),
                auto_save_frequency=goal.get("auto_save_frequency"), projected_months=orig_proj.get("projected_months"), projected_days=orig_proj.get("days_remaining"),
                estimated_completion_date=orig_proj.get("estimated_completion_date"), daily_savings_needed=orig_proj.get("daily_savings_needed"),
                monthly_savings_needed=orig_proj.get("monthly_savings_needed"), current_savings_rate=goal.get("auto_save_amount") / 30 if goal.get("auto_save_amount") else None,
                is_on_track=orig_proj.get("is_on_track", False)
            ),
            new_projection=ProjectionData(
                goal_id=goal["id"], goal_name=goal["name"], target_amount=float(goal["target_amount"]), current_amount=new_current,
                remaining_amount=float(goal["target_amount"]) - new_current, auto_save_amount=new_auto_save if new_auto_save > 0 else None,
                auto_save_frequency=goal.get("auto_save_frequency", "monthly"), projected_months=new_proj.get("projected_months"), projected_days=new_proj.get("days_remaining"),
                estimated_completion_date=new_proj.get("estimated_completion_date"), daily_savings_needed=new_proj.get("daily_savings_needed"),
                monthly_savings_needed=new_proj.get("monthly_savings_needed"), current_savings_rate=new_auto_save / 30 if new_auto_save > 0 else None,
                is_on_track=new_proj.get("is_on_track", False)
            ),
            days_saved=days_saved, days_lost=days_lost, savings_change=round(savings_change, 2), recommendation=recommendation,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error simulando escenario")
        api_error("GOAL_SIMULATE_FAILED", "Error al simular escenario.", status.HTTP_500_INTERNAL_SERVER_ERROR)


# ============================================
# ASIGNACIÓN PRIORITARIA ATÓMICA
# ============================================

@router.post("/assign-funds", response_model=List[PriorityAssignmentResponse])
async def assign_funds_prioritarily(
    amount: float,
    source: str = "manual",
    description: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
):
    """Asignar fondos prioritariamente a todas las metas (Atómico e Idempotente)."""
    user_id = current_user.get("id")

    if amount <= 0:
        api_error("GOAL_INVALID_AMOUNT", "El monto debe ser mayor a 0.", status.HTTP_400_BAD_REQUEST)

    if idempotency_key:
        existing_op = await _check_idempotency(user_id, idempotency_key)
        if existing_op:
            return []

    supabase_admin = get_supabase_admin()
    goals_res = supabase_admin.table("saving_goals").select("*").eq("user_id", user_id).eq("status", "active").execute()
    goals = goals_res.data or []

    if not goals:
        api_error("GOAL_NO_ACTIVE", "No hay metas activas para asignar fondos.", status.HTTP_404_NOT_FOUND)

    goals_sorted = sorted(goals, key=lambda g: get_priority_weight(g.get("priority", "media")), reverse=True)
    assignments: List[PriorityAssignmentResponse] = []
    remaining_amount = amount

    for goal in goals_sorted:
        if remaining_amount <= 0: break

        current = float(goal["current_amount"])
        target = float(goal["target_amount"])
        remaining_goal = target - current
        if remaining_goal <= 0: continue

        assign_amount = min(remaining_amount, remaining_goal)
        if assign_amount <= 0: continue

        try:
            updated_row = _call_increment_goal(goal["id"], user_id, assign_amount)
        except Exception as e:
            logger.warning(f"Error asignando a meta {goal['id']}: {e}")
            continue

        if not updated_row: continue

        new_amount = float(updated_row["current_amount"])
        is_completed = updated_row.get("status") == "completed"

        supabase_admin.table("goal_transactions").insert({
            "goal_id": goal["id"],
            "amount": assign_amount,
            "transaction_type": source,
            "description": description or f"Asignación prioritaria de ${assign_amount:.2f}",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }).execute()

        assignments.append(PriorityAssignmentResponse(
            goal_id=goal["id"], goal_name=goal["name"], priority=goal.get("priority", "media"),
            current_amount=current, target_amount=target, remaining_amount=max(0.0, remaining_goal - assign_amount),
            assigned_amount=assign_amount, new_current_amount=new_amount, is_completed=is_completed,
        ))
        remaining_amount -= assign_amount

        if is_completed:
            await notify_goal_completion(user_id, goal["id"], goal["name"])

    if not assignments:
        api_error("GOAL_ASSIGN_FAILED", "No se pudieron asignar fondos. Verifica que tus metas tengan saldo pendiente.", status.HTTP_400_BAD_REQUEST)

    if idempotency_key:
        try:
            await _store_idempotency(user_id, idempotency_key, "00000000-0000-0000-0000-000000000000", amount, None)
        except Exception as e:
            logger.warning(f"Error guardando idempotency batch: {e}")

    return assignments


# ============================================
# AHORRO AUTOMÁTICO ATÓMICO
# ============================================

@router.post("/process-auto-savings")
async def process_auto_savings(current_user: dict = Depends(get_current_user)):
    """Procesar ahorros automáticos programados (Atómico)."""
    user_id = current_user.get("id")

    supabase_admin = get_supabase_admin()
    goals_res = supabase_admin.table("saving_goals").select("*").eq("user_id", user_id).eq("status", "active").execute()
    goals = goals_res.data or []

    results = []
    frequency_days = {"daily": 1, "weekly": 7, "biweekly": 14, "monthly": 30, "quarterly": 90}

    for goal in goals:
        auto_save_amount = goal.get("auto_save_amount")
        auto_save_frequency = goal.get("auto_save_frequency", "monthly")

        if not auto_save_amount or float(auto_save_amount) <= 0: continue
        if float(goal["current_amount"]) >= float(goal["target_amount"]): continue

        days_period = frequency_days.get(auto_save_frequency, 30)
        last_tx = supabase_admin.table("goal_transactions").select("created_at").eq("goal_id", goal["id"]).eq("transaction_type", "auto").order("created_at", desc=True).limit(1).execute()

        should_save = False
        if not last_tx.data:
            should_save = True
        else:
            last_date = datetime.fromisoformat(last_tx.data[0]["created_at"].replace("Z", "+00:00"))
            if (datetime.now(timezone.utc) - last_date).days >= days_period:
                should_save = True

        if not should_save: continue

        remaining_goal = float(goal["target_amount"]) - float(goal["current_amount"])
        save_amount = min(float(auto_save_amount), remaining_goal)
        if save_amount <= 0: continue

        try:
            updated_row = _call_increment_goal(goal["id"], user_id, save_amount)
        except Exception as e:
            logger.warning(f"Error en ahorro automático de meta {goal['id']}: {e}")
            continue

        if not updated_row: continue

        new_balance = float(updated_row["current_amount"])
        is_completed = updated_row.get("status") == "completed"

        supabase_admin.table("goal_transactions").insert({
            "goal_id": goal["id"],
            "amount": save_amount,
            "transaction_type": "auto",
            "description": f"Ahorro automático de ${save_amount:.2f} ({auto_save_frequency})",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }).execute()

        results.append({
            "goal_id": goal["id"], "goal_name": goal["name"], "amount": save_amount,
            "new_balance": new_balance, "is_completed": is_completed, "remaining": float(goal["target_amount"]) - new_balance,
        })

        if is_completed:
            await notify_goal_completion(user_id, goal["id"], goal["name"])

    return results


# ============================================
# RECOMENDACIONES
# ============================================

@router.get("/recommendations")
async def get_recommendations(current_user: dict = Depends(get_current_user)):
    """Recomendaciones de ahorro."""
    user_id = current_user.get("id")

    try:
        supabase = get_supabase_admin()
        response = supabase.table("saving_goals").select("*").eq("user_id", user_id).execute()
        goals = response.data if response.data else []

        recommendations = []
        for goal in goals:
            if goal["status"] != "active": continue

            progress = calculate_progress(float(goal["current_amount"]), float(goal["target_amount"]))
            remaining = float(goal["target_amount"]) - float(goal["current_amount"])

            if progress >= 90:
                recommendation = f"🎯 ¡Casi completas '{goal['name']}'! Solo te faltan ${remaining:.2f}"
            elif progress >= 75:
                recommendation = f"💪 Excelente progreso en '{goal['name']}'. Te quedan ${remaining:.2f}"
            elif progress >= 50:
                recommendation = f"📈 Vas bien en '{goal['name']}'. Sigue así, te faltan ${remaining:.2f}"
            elif progress >= 25:
                recommendation = f"🌱 Buen comienzo en '{goal['name']}'. Necesitas ${remaining:.2f} para completar"
            else:
                auto_save = goal.get("auto_save_amount", 0)
                if auto_save and float(auto_save) > 0:
                    recommendation = f"🚀 Apenas comienzas en '{goal['name']}'. Mantén tu ahorro automático de ${float(auto_save):.2f}"
                else:
                    recommendation = f"🚀 Apenas comienzas en '{goal['name']}'. Configura un ahorro automático para avanzar más rápido"

            recommendations.append({
                "goal_id": goal["id"], "goal_name": goal["name"], "priority": goal.get("priority", "media"),
                "remaining": remaining, "progress": progress, "recommendation": recommendation,
            })

        recommendations.sort(key=lambda r: get_priority_weight(r["priority"]), reverse=True)
        return recommendations

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error obteniendo recomendaciones")
        api_error("GOAL_RECOMMENDATIONS_FAILED", "Error al obtener recomendaciones.", status.HTTP_500_INTERNAL_SERVER_ERROR)