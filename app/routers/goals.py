# app/routers/goals.py
from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks, Query
from typing import List, Optional
from datetime import datetime, date, timedelta
import uuid

from ..auth_utils import get_current_user
from ..database import get_supabase_client, get_supabase_admin

# ✅ IMPORTAR DESDE models_goals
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

# ✅ EL PREFIJO DEBE SER SOLO "/goals"
router = APIRouter(prefix="/goals", tags=["Metas de Ahorro"])

# ============================================
# FUNCIONES AUXILIARES
# ============================================

def calculate_progress(current_amount: float, target_amount: float) -> float:
    """Calcula el porcentaje de progreso"""
    if target_amount <= 0:
        return 0.0
    return min((current_amount / target_amount) * 100, 100)


def calculate_projection(
    current_amount: float,
    target_amount: float,
    auto_save_amount: Optional[float] = None,
    auto_save_frequency: Optional[str] = "monthly"
) -> dict:
    """
    Calcula la proyección temporal para una meta.
    """
    remaining = target_amount - current_amount
    
    if remaining <= 0:
        return {
            "estimated_completion_date": datetime.utcnow().isoformat(),
            "days_remaining": 0,
            "projected_months": 0,
            "daily_savings_needed": 0,
            "monthly_savings_needed": 0,
            "is_on_track": True
        }
    
    if not auto_save_amount or auto_save_amount <= 0:
        days_in_month = 30
        monthly_savings_needed = remaining / 6
        daily_savings_needed = monthly_savings_needed / days_in_month
        
        return {
            "estimated_completion_date": (datetime.utcnow() + timedelta(days=180)).isoformat(),
            "days_remaining": 180,
            "projected_months": 6.0,
            "daily_savings_needed": round(daily_savings_needed, 2),
            "monthly_savings_needed": round(monthly_savings_needed, 2),
            "is_on_track": False
        }
    
    frequency_multipliers = {
        "daily": 1,
        "weekly": 7,
        "biweekly": 14,
        "monthly": 30,
        "quarterly": 90
    }
    
    days_per_period = frequency_multipliers.get(auto_save_frequency or "monthly", 30)
    daily_savings = auto_save_amount / days_per_period
    
    days_needed = remaining / daily_savings if daily_savings > 0 else 9999
    months_needed = days_needed / 30
    
    estimated_date = datetime.utcnow() + timedelta(days=int(days_needed))
    
    return {
        "estimated_completion_date": estimated_date.isoformat(),
        "days_remaining": int(days_needed),
        "projected_months": round(months_needed, 1),
        "daily_savings_needed": round(daily_savings, 2),
        "monthly_savings_needed": round(auto_save_amount, 2),
        "is_on_track": days_needed < 180
    }


def get_priority_weight(priority: str) -> int:
    """Obtiene el peso numérico de una prioridad"""
    return PRIORITY_WEIGHTS.get(priority, 0)


def get_progress_recommendation(progress: float) -> str:
    """Obtiene una recomendación basada en el progreso"""
    if progress >= 90:
        return PROGRESS_RECOMMENDATIONS["almost_done"]
    elif progress >= 75:
        return PROGRESS_RECOMMENDATIONS["near_completion"]
    elif progress >= 50:
        return PROGRESS_RECOMMENDATIONS["advanced"]
    elif progress >= 25:
        return PROGRESS_RECOMMENDATIONS["mid"]
    else:
        return PROGRESS_RECOMMENDATIONS["early"]


async def log_goal_activity(
    user_id: str,
    action: str,
    goal_id: str,
    goal_name: str,
    details: dict = None,
    status_str: str = "success"
):
    """Registra actividad relacionada con metas"""
    try:
        supabase_admin = get_supabase_admin()
        
        activity_data = {
            "user_id": user_id,
            "action": action,
            "details": {
                "goal_id": goal_id,
                "goal_name": goal_name,
                **(details or {})
            },
            "status": status_str,
            "created_at": datetime.utcnow().isoformat()
        }
        
        result = supabase_admin.table("activity_log").insert(activity_data).execute()
        return result.data[0] if result.data else None
    except Exception as e:
        print(f"⚠️ [GOALS] Error registrando actividad: {str(e)}")
        return None


async def notify_goal_completion(user_id: str, goal_id: str, goal_name: str):
    """Notificar cuando una meta se completa"""
    try:
        supabase_admin = get_supabase_admin()
        
        user_response = supabase_admin.table("profiles")\
            .select("email")\
            .eq("id", user_id)\
            .execute()
        
        if not user_response.data:
            return
        
        user_email = user_response.data[0]["email"]
        
        print(f"🎉 [GOALS] ¡Meta completada! {goal_name} para {user_email}")
        
        notification_data = {
            "user_id": user_id,
            "type": "goal_completed",
            "title": "🎉 ¡Meta completada!",
            "message": f"Has completado tu meta '{goal_name}'",
            "data": {"goal_id": goal_id, "goal_name": goal_name},
            "read": False,
            "created_at": datetime.utcnow().isoformat()
        }
        
        supabase_admin.table("notifications").insert(notification_data).execute()
        
    except Exception as e:
        print(f"⚠️ [GOALS] Error en notificación: {str(e)}")


# ============================================
# ENDPOINTS
# ============================================

@router.post("/", response_model=SavingGoalResponse)
async def create_goal(
    goal: SavingGoalCreate,
    current_user: dict = Depends(get_current_user)
):
    """Crear una nueva meta de ahorro"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"🎯 [GOALS] Creando meta para: {user_email}")
    print(f"   Nombre: {goal.name}")
    print(f"   Monto objetivo: ${goal.target_amount:.2f}")
    print(f"   Prioridad: {goal.priority.value if goal.priority else 'media'}")
    print(f"   Categoría: {goal.category}")
    
    # ✅ LOG DEL DATO COMPLETO RECIBIDO
    print(f"📥 [GOALS] Datos recibidos (completos): {goal.model_dump()}")
    
    try:
        supabase_admin = get_supabase_admin()
        
        # ✅ VERIFICAR SI LA META YA EXISTE
        existing = supabase_admin.table("saving_goals")\
            .select("id")\
            .eq("user_id", user_id)\
            .eq("name", goal.name)\
            .eq("status", "active")\
            .execute()
        
        if existing.data:
            print(f"⚠️ [GOALS] Meta duplicada: {goal.name}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Ya tienes una meta activa llamada '{goal.name}'"
            )
        
        # ✅ PREPARAR DATOS CON VALORES POR DEFECTO EXPLÍCITOS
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
            "created_at": datetime.utcnow().isoformat(),
            "updated_at": datetime.utcnow().isoformat()
        }
        
        print(f"📤 [GOALS] Datos a insertar: {goal_data}")
        
        # ✅ INSERTAR EN SUPABASE
        response = supabase_admin.table("saving_goals").insert(goal_data).execute()
        
        if not response.data:
            print(f"❌ [GOALS] Error: No se insertó la meta")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Error al crear la meta"
            )
        
        result = response.data[0]
        print(f"✅ [GOALS] Meta creada: {result['id']}")
        print(f"   Nombre: {result['name']}")
        print(f"   Status: {result['status']}")
        print(f"   Current Amount: {result['current_amount']}")
        
        # ✅ VERIFICAR QUE LA META SE PUEDA CONSULTAR
        verify = supabase_admin.table("saving_goals")\
            .select("*")\
            .eq("id", result['id'])\
            .execute()
        
        if verify.data:
            print(f"✅ [GOALS] Verificación exitosa: meta encontrada en BD")
        else:
            print(f"❌ [GOALS] Verificación fallida: meta NO encontrada en BD")
        
        # ✅ CALCULAR PROYECCIÓN
        projection = calculate_projection(
            current_amount=0.0,
            target_amount=goal.target_amount,
            auto_save_amount=goal.auto_save_amount,
            auto_save_frequency=goal.auto_save_frequency.value if goal.auto_save_frequency else "monthly"
        )
        
        await log_goal_activity(
            user_id=user_id,
            action="goal_created",
            goal_id=result["id"],
            goal_name=result["name"],
            details={"target_amount": goal.target_amount, "priority": goal.priority.value if goal.priority else "media"}
        )
        
        print(f"✅ [GOALS] Meta creada exitosamente: {result['id']}")
        
        # ✅ RESPONDER CON EL OBJETO COMPLETO
        return SavingGoalResponse(
            id=result["id"],
            user_id=result["user_id"],
            name=result["name"],
            target_amount=float(result["target_amount"]),
            current_amount=float(result["current_amount"]),
            priority=result["priority"],
            category=result.get("category"),
            status=result["status"],
            auto_save_amount=result.get("auto_save_amount"),
            auto_save_frequency=result.get("auto_save_frequency"),
            target_date=result.get("target_date"),
            completed_date=result.get("completed_date"),
            notes=result.get("notes"),
            created_at=result["created_at"],
            updated_at=result["updated_at"],
            progress_percentage=0.0,
            remaining_amount=float(goal.target_amount),
            is_completed=False,
            estimated_completion_date=projection.get("estimated_completion_date"),
            days_remaining=projection.get("days_remaining")
        )
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [GOALS] Error detallado: {str(e)}")
        print(f"❌ [GOALS] Tipo de error: {type(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al crear la meta: {str(e)}"
        )

@router.get("/", response_model=List[SavingGoalResponse])
async def get_goals(
    status_filter: Optional[str] = Query(None, description="Filtrar por estado"),
    priority: Optional[str] = Query(None, description="Filtrar por prioridad"),
    category: Optional[str] = Query(None, description="Filtrar por categoría"),
    search: Optional[str] = Query(None, description="Buscar por nombre"),
    sort_by: Optional[str] = Query("priority", description="Ordenar por: priority, progress, target_amount, created_at"),
    sort_order: Optional[str] = Query("desc", description="asc o desc"),
    current_user: dict = Depends(get_current_user)
):
    """Obtener todas las metas del usuario con filtros opcionales"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"🎯 [GOALS] Obteniendo metas para: {user_email}")
    print(f"🔍 [GOALS] user_id: {user_id}")
    
    try:
        # ✅ USAR CLIENTE ADMIN PARA BYPASS RLS
        supabase = get_supabase_admin()
        
        # ✅ CONSTRUIR LA QUERY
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
        
        print(f"📊 [GOALS] Metas encontradas: {len(goals_data)}")
        
        # ✅ ORDENAMIENTO
        if sort_by == "priority":
            order_map = {"alta": 0, "media": 1, "baja": 2}
            goals_data = sorted(
                goals_data,
                key=lambda x: order_map.get(x.get("priority", "media"), 1),
                reverse=(sort_order == "desc")
            )
        elif sort_by == "progress":
            goals_data = sorted(
                goals_data,
                key=lambda x: calculate_progress(x.get("current_amount", 0), x.get("target_amount", 1)),
                reverse=(sort_order == "desc")
            )
        else:
            goals_data = sorted(
                goals_data,
                key=lambda x: x.get(sort_by, 0),
                reverse=(sort_order == "desc")
            )
        
        # ✅ CONSTRUIR RESPUESTA
        result_goals = []
        for goal in goals_data:
            progress = calculate_progress(goal["current_amount"], goal["target_amount"])
            remaining = goal["target_amount"] - goal["current_amount"]
            is_completed = progress >= 100
            
            projection = calculate_projection(
                current_amount=goal["current_amount"],
                target_amount=goal["target_amount"],
                auto_save_amount=goal.get("auto_save_amount"),
                auto_save_frequency=goal.get("auto_save_frequency")
            )
            
            result_goals.append(SavingGoalResponse(
                id=goal["id"],
                user_id=goal["user_id"],
                name=goal["name"],
                target_amount=float(goal["target_amount"]),
                current_amount=float(goal["current_amount"]),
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
                is_completed=is_completed,
                estimated_completion_date=projection.get("estimated_completion_date"),
                days_remaining=projection.get("days_remaining")
            ))
        
        print(f"✅ [GOALS] {len(result_goals)} metas encontradas")
        return result_goals
        
    except Exception as e:
        print(f"❌ [GOALS] Error: {str(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al obtener metas: {str(e)}"
        )


@router.get("/summary", response_model=SavingGoalSummaryResponse)
async def get_goals_summary(current_user: dict = Depends(get_current_user)):
    """Obtener un resumen de todas las metas del usuario"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"📊 [GOALS] Obteniendo resumen para: {user_email}")
    
    try:
        supabase = get_supabase_client()
        
        response = supabase.table("saving_goals")\
            .select("*")\
            .eq("user_id", user_id)\
            .execute()
        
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
        
        highest_priority_goal_response = None
        if highest_priority_goal:
            progress = calculate_progress(float(highest_priority_goal["current_amount"]), float(highest_priority_goal["target_amount"]))
            remaining = float(highest_priority_goal["target_amount"]) - float(highest_priority_goal["current_amount"])
            is_completed = progress >= 100
            
            projection = calculate_projection(
                current_amount=float(highest_priority_goal["current_amount"]),
                target_amount=float(highest_priority_goal["target_amount"]),
                auto_save_amount=highest_priority_goal.get("auto_save_amount"),
                auto_save_frequency=highest_priority_goal.get("auto_save_frequency")
            )
            
            highest_priority_goal_response = SavingGoalResponse(
                id=highest_priority_goal["id"],
                user_id=highest_priority_goal["user_id"],
                name=highest_priority_goal["name"],
                target_amount=float(highest_priority_goal["target_amount"]),
                current_amount=float(highest_priority_goal["current_amount"]),
                priority=highest_priority_goal["priority"],
                category=highest_priority_goal.get("category"),
                status=highest_priority_goal["status"],
                auto_save_amount=highest_priority_goal.get("auto_save_amount"),
                auto_save_frequency=highest_priority_goal.get("auto_save_frequency"),
                target_date=highest_priority_goal.get("target_date"),
                completed_date=highest_priority_goal.get("completed_date"),
                notes=highest_priority_goal.get("notes"),
                created_at=highest_priority_goal["created_at"],
                updated_at=highest_priority_goal["updated_at"],
                progress_percentage=round(progress, 2),
                remaining_amount=round(remaining, 2),
                is_completed=is_completed,
                estimated_completion_date=projection.get("estimated_completion_date"),
                days_remaining=projection.get("days_remaining")
            )
        
        summary_goals = []
        for goal in goals:
            progress = calculate_progress(float(goal["current_amount"]), float(goal["target_amount"]))
            remaining = float(goal["target_amount"]) - float(goal["current_amount"])
            is_completed = progress >= 100
            
            projection = calculate_projection(
                current_amount=float(goal["current_amount"]),
                target_amount=float(goal["target_amount"]),
                auto_save_amount=goal.get("auto_save_amount"),
                auto_save_frequency=goal.get("auto_save_frequency")
            )
            
            summary_goals.append(SavingGoalResponse(
                id=goal["id"],
                user_id=goal["user_id"],
                name=goal["name"],
                target_amount=float(goal["target_amount"]),
                current_amount=float(goal["current_amount"]),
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
                is_completed=is_completed,
                estimated_completion_date=projection.get("estimated_completion_date"),
                days_remaining=projection.get("days_remaining")
            ))
        
        return SavingGoalSummaryResponse(
            total_goals=total_goals,
            active_goals=active_goals,
            completed_goals=completed_goals,
            archived_goals=archived_goals,
            total_target_amount=round(total_target, 2),
            total_current_amount=round(total_current, 2),
            overall_progress=round(overall_progress, 2),
            highest_priority_goal=highest_priority_goal_response,
            goals=summary_goals
        )
        
    except Exception as e:
        print(f"❌ [GOALS] Error obteniendo resumen: {str(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al obtener resumen: {str(e)}"
        )


@router.get("/stats", response_model=GoalStatsResponse)
async def get_goal_stats(current_user: dict = Depends(get_current_user)):
    """Obtener estadísticas de metas"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"📊 [GOALS] Obteniendo estadísticas para: {user_email}")
    
    try:
        supabase = get_supabase_client()
        
        response = supabase.table("saving_goals")\
            .select("*")\
            .eq("user_id", user_id)\
            .execute()
        
        goals = response.data if response.data else []
        
        total_saved = sum(float(g["current_amount"]) for g in goals)
        total_target = sum(float(g["target_amount"]) for g in goals)
        total_goals = len(goals)
        completed_goals = sum(1 for g in goals if g["status"] == "completed")
        active_goals = sum(1 for g in goals if g["status"] == "active")
        
        average_progress = (total_saved / total_target * 100) if total_target > 0 else 0
        
        total_auto_save = sum(float(g.get("auto_save_amount", 0)) for g in goals if g.get("auto_save_amount"))
        monthly_auto_save = total_auto_save
        
        goals_by_priority = {
            "alta": sum(1 for g in goals if g["priority"] == "alta"),
            "media": sum(1 for g in goals if g["priority"] == "media"),
            "baja": sum(1 for g in goals if g["priority"] == "baja")
        }
        
        goals_by_status = {
            "active": active_goals,
            "completed": completed_goals,
            "archived": sum(1 for g in goals if g["status"] == "archived")
        }
        
        goals_by_category = {}
        for goal in goals:
            category = goal.get("category", "Sin categoría")
            goals_by_category[category] = goals_by_category.get(category, 0) + 1
        
        return GoalStatsResponse(
            total_saved=round(total_saved, 2),
            total_target=round(total_target, 2),
            total_goals=total_goals,
            completed_goals=completed_goals,
            active_goals=active_goals,
            average_progress=round(average_progress, 2),
            total_auto_save=round(total_auto_save, 2),
            monthly_auto_save=round(monthly_auto_save, 2),
            goals_by_priority=goals_by_priority,
            goals_by_status=goals_by_status,
            goals_by_category=goals_by_category
        )
        
    except Exception as e:
        print(f"❌ [GOALS] Error obteniendo estadísticas: {str(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al obtener estadísticas: {str(e)}"
        )


# ============================================
# DEPÓSITOS Y TRANSACCIONES
# ============================================

@router.get("/{goal_id}", response_model=SavingGoalDetailResponse)
async def get_goal(
    goal_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Obtener una meta específica con sus transacciones"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"🎯 [GOALS] Obteniendo meta {goal_id} para: {user_email}")
    
    try:
        supabase = get_supabase_client()
        
        goal_response = supabase.table("saving_goals")\
            .select("*")\
            .eq("id", goal_id)\
            .eq("user_id", user_id)\
            .execute()
        
        if not goal_response.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Meta no encontrada"
            )
        
        goal = goal_response.data[0]
        
        transactions_response = supabase.table("goal_transactions")\
            .select("*")\
            .eq("goal_id", goal_id)\
            .order("created_at", desc=True)\
            .execute()
        
        transactions = []
        for tx in (transactions_response.data or []):
            transactions.append(GoalTransactionResponse(
                id=tx["id"],
                goal_id=tx["goal_id"],
                amount=float(tx["amount"]),
                transaction_type=tx["transaction_type"],
                description=tx.get("description"),
                created_at=tx["created_at"]
            ))
        
        progress = calculate_progress(float(goal["current_amount"]), float(goal["target_amount"]))
        remaining = float(goal["target_amount"]) - float(goal["current_amount"])
        is_completed = progress >= 100
        
        projection = calculate_projection(
            current_amount=float(goal["current_amount"]),
            target_amount=float(goal["target_amount"]),
            auto_save_amount=goal.get("auto_save_amount"),
            auto_save_frequency=goal.get("auto_save_frequency")
        )
        
        return SavingGoalDetailResponse(
            id=goal["id"],
            user_id=goal["user_id"],
            name=goal["name"],
            target_amount=float(goal["target_amount"]),
            current_amount=float(goal["current_amount"]),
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
            is_completed=is_completed,
            estimated_completion_date=projection.get("estimated_completion_date"),
            days_remaining=projection.get("days_remaining"),
            transactions=transactions
        )
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [GOALS] Error: {str(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al obtener la meta: {str(e)}"
        )


@router.put("/{goal_id}", response_model=SavingGoalResponse)
async def update_goal(
    goal_id: str,
    goal_update: SavingGoalUpdate,
    current_user: dict = Depends(get_current_user)
):
    """Actualizar una meta existente"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"🎯 [GOALS] Actualizando meta {goal_id} para: {user_email}")
    
    try:
        supabase_admin = get_supabase_admin()
        
        existing = supabase_admin.table("saving_goals")\
            .select("*")\
            .eq("id", goal_id)\
            .eq("user_id", user_id)\
            .execute()
        
        if not existing.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Meta no encontrada"
            )
        
        goal = existing.data[0]
        
        update_data = {}
        if goal_update.name is not None:
            duplicate = supabase_admin.table("saving_goals")\
                .select("id")\
                .eq("user_id", user_id)\
                .eq("name", goal_update.name)\
                .neq("id", goal_id)\
                .eq("status", "active")\
                .execute()
            
            if duplicate.data:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Ya tienes una meta activa llamada '{goal_update.name}'"
                )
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
                update_data["completed_date"] = datetime.utcnow().isoformat()
        
        update_data["updated_at"] = datetime.utcnow().isoformat()
        
        if goal_update.status == "completed" and float(goal["current_amount"]) < float(goal["target_amount"]):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"No puedes completar la meta. Saldo actual: ${float(goal['current_amount']):.2f}, objetivo: ${float(goal['target_amount']):.2f}"
            )
        
        response = supabase_admin.table("saving_goals")\
            .update(update_data)\
            .eq("id", goal_id)\
            .execute()
        
        if not response.data:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Error al actualizar la meta"
            )
        
        result = response.data[0]
        
        await log_goal_activity(
            user_id=user_id,
            action="goal_updated",
            goal_id=goal_id,
            goal_name=result["name"],
            details={"updated_fields": list(update_data.keys())}
        )
        
        progress = calculate_progress(float(result["current_amount"]), float(result["target_amount"]))
        remaining = float(result["target_amount"]) - float(result["current_amount"])
        is_completed = progress >= 100
        
        projection = calculate_projection(
            current_amount=float(result["current_amount"]),
            target_amount=float(result["target_amount"]),
            auto_save_amount=result.get("auto_save_amount"),
            auto_save_frequency=result.get("auto_save_frequency")
        )
        
        print(f"✅ [GOALS] Meta actualizada: {goal_id}")
        
        return SavingGoalResponse(
            id=result["id"],
            user_id=result["user_id"],
            name=result["name"],
            target_amount=float(result["target_amount"]),
            current_amount=float(result["current_amount"]),
            priority=result["priority"],
            category=result.get("category"),
            status=result["status"],
            auto_save_amount=result.get("auto_save_amount"),
            auto_save_frequency=result.get("auto_save_frequency"),
            target_date=result.get("target_date"),
            completed_date=result.get("completed_date"),
            notes=result.get("notes"),
            created_at=result["created_at"],
            updated_at=result["updated_at"],
            progress_percentage=round(progress, 2),
            remaining_amount=round(remaining, 2),
            is_completed=is_completed,
            estimated_completion_date=projection.get("estimated_completion_date"),
            days_remaining=projection.get("days_remaining")
        )
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [GOALS] Error: {str(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al actualizar la meta: {str(e)}"
        )


@router.delete("/{goal_id}")
async def delete_goal(
    goal_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Eliminar una meta (archivado lógico)"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"🎯 [GOALS] Eliminando meta {goal_id} para: {user_email}")
    
    try:
        supabase_admin = get_supabase_admin()
        
        existing = supabase_admin.table("saving_goals")\
            .select("*")\
            .eq("id", goal_id)\
            .eq("user_id", user_id)\
            .execute()
        
        if not existing.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Meta no encontrada"
            )
        
        goal = existing.data[0]
        
        response = supabase_admin.table("saving_goals")\
            .update({
                "status": "archived",
                "updated_at": datetime.utcnow().isoformat()
            })\
            .eq("id", goal_id)\
            .execute()
        
        if not response.data:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Error al eliminar la meta"
            )
        
        await log_goal_activity(
            user_id=user_id,
            action="goal_archived",
            goal_id=goal_id,
            goal_name=goal["name"]
        )
        
        print(f"✅ [GOALS] Meta archivada: {goal_id}")
        return {"message": f"Meta '{goal['name']}' archivada correctamente"}
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [GOALS] Error: {str(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al eliminar la meta: {str(e)}"
        )


@router.post("/{goal_id}/deposit", response_model=SavingGoalResponse)
async def deposit_to_goal(
    goal_id: str,
    transaction: GoalTransactionCreate,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user)
):
    """Realizar un depósito a una meta"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"💰 [GOALS] Depósito a meta {goal_id} para: {user_email}")
    print(f"   Monto: ${transaction.amount:.2f}")
    print(f"   Tipo: {transaction.transaction_type.value}")
    
    try:
        supabase_admin = get_supabase_admin()
        
        existing = supabase_admin.table("saving_goals")\
            .select("*")\
            .eq("id", goal_id)\
            .eq("user_id", user_id)\
            .execute()
        
        if not existing.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Meta no encontrada"
            )
        
        goal = existing.data[0]
        
        if goal["status"] != "active":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"No se puede depositar a una meta {goal['status']}"
            )
        
        new_amount = float(goal["current_amount"]) + transaction.amount
        is_completed = new_amount >= float(goal["target_amount"])
        
        update_data = {
            "current_amount": new_amount,
            "updated_at": datetime.utcnow().isoformat()
        }
        
        if is_completed:
            update_data["status"] = "completed"
            update_data["completed_date"] = datetime.utcnow().isoformat()
        
        response = supabase_admin.table("saving_goals")\
            .update(update_data)\
            .eq("id", goal_id)\
            .execute()
        
        if not response.data:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Error al procesar el depósito"
            )
        
        result = response.data[0]
        
        transaction_data = {
            "goal_id": goal_id,
            "amount": transaction.amount,
            "transaction_type": transaction.transaction_type.value,
            "description": transaction.description or f"Depósito de ${transaction.amount:.2f}",
            "created_at": datetime.utcnow().isoformat()
        }
        
        supabase_admin.table("goal_transactions").insert(transaction_data).execute()
        
        await log_goal_activity(
            user_id=user_id,
            action="goal_deposit",
            goal_id=goal_id,
            goal_name=goal["name"],
            details={
                "amount": transaction.amount,
                "type": transaction.transaction_type.value,
                "new_balance": new_amount,
                "is_completed": is_completed
            }
        )
        
        if is_completed:
            background_tasks.add_task(
                notify_goal_completion,
                user_id=user_id,
                goal_id=goal_id,
                goal_name=goal["name"]
            )
        
        progress = calculate_progress(float(result["current_amount"]), float(result["target_amount"]))
        remaining = float(result["target_amount"]) - float(result["current_amount"])
        
        projection = calculate_projection(
            current_amount=float(result["current_amount"]),
            target_amount=float(result["target_amount"]),
            auto_save_amount=result.get("auto_save_amount"),
            auto_save_frequency=result.get("auto_save_frequency")
        )
        
        print(f"✅ [GOALS] Depósito realizado: ${transaction.amount:.2f}")
        
        return SavingGoalResponse(
            id=result["id"],
            user_id=result["user_id"],
            name=result["name"],
            target_amount=float(result["target_amount"]),
            current_amount=float(result["current_amount"]),
            priority=result["priority"],
            category=result.get("category"),
            status=result["status"],
            auto_save_amount=result.get("auto_save_amount"),
            auto_save_frequency=result.get("auto_save_frequency"),
            target_date=result.get("target_date"),
            completed_date=result.get("completed_date"),
            notes=result.get("notes"),
            created_at=result["created_at"],
            updated_at=result["updated_at"],
            progress_percentage=round(progress, 2),
            remaining_amount=round(remaining, 2),
            is_completed=is_completed,
            estimated_completion_date=projection.get("estimated_completion_date"),
            days_remaining=projection.get("days_remaining")
        )
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [GOALS] Error: {str(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al procesar el depósito: {str(e)}"
        )


@router.get("/{goal_id}/transactions", response_model=List[GoalTransactionResponse])
async def get_goal_transactions(
    goal_id: str,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: dict = Depends(get_current_user)
):
    """Obtener el historial de transacciones de una meta"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"📊 [GOALS] Obteniendo transacciones de meta {goal_id} para: {user_email}")
    
    try:
        supabase = get_supabase_client()
        
        goal_response = supabase.table("saving_goals")\
            .select("id")\
            .eq("id", goal_id)\
            .eq("user_id", user_id)\
            .execute()
        
        if not goal_response.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Meta no encontrada"
            )
        
        response = supabase.table("goal_transactions")\
            .select("*")\
            .eq("goal_id", goal_id)\
            .order("created_at", desc=True)\
            .limit(limit)\
            .offset(offset)\
            .execute()
        
        transactions = []
        for tx in (response.data or []):
            transactions.append(GoalTransactionResponse(
                id=tx["id"],
                goal_id=tx["goal_id"],
                amount=float(tx["amount"]),
                transaction_type=tx["transaction_type"],
                description=tx.get("description"),
                created_at=tx["created_at"]
            ))
        
        return transactions
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [GOALS] Error: {str(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al obtener transacciones: {str(e)}"
        )


# ============================================
# PROYECCIÓN Y SIMULACIÓN
# ============================================

@router.get("/{goal_id}/projection", response_model=ProjectionData)
async def get_goal_projection(
    goal_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Obtener proyección temporal de una meta"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"📊 [GOALS] Obteniendo proyección para meta {goal_id} para: {user_email}")
    
    try:
        supabase = get_supabase_client()
        
        goal_response = supabase.table("saving_goals")\
            .select("*")\
            .eq("id", goal_id)\
            .eq("user_id", user_id)\
            .execute()
        
        if not goal_response.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Meta no encontrada"
            )
        
        goal = goal_response.data[0]
        
        projection = calculate_projection(
            current_amount=float(goal["current_amount"]),
            target_amount=float(goal["target_amount"]),
            auto_save_amount=goal.get("auto_save_amount"),
            auto_save_frequency=goal.get("auto_save_frequency")
        )
        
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
            is_on_track=projection.get("is_on_track", False)
        )
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [GOALS] Error: {str(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al obtener proyección: {str(e)}"
        )


@router.post("/{goal_id}/simulate", response_model=ProjectionScenarioResult)
async def simulate_scenario(
    goal_id: str,
    scenario: ProjectionScenario,
    current_user: dict = Depends(get_current_user)
):
    """Simular un escenario de ahorro"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"📊 [GOALS] Simulando escenario para meta {goal_id} para: {user_email}")
    
    try:
        supabase = get_supabase_client()
        
        goal_response = supabase.table("saving_goals")\
            .select("*")\
            .eq("id", goal_id)\
            .eq("user_id", user_id)\
            .execute()
        
        if not goal_response.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Meta no encontrada"
            )
        
        goal = goal_response.data[0]
        
        original_projection = calculate_projection(
            current_amount=float(goal["current_amount"]),
            target_amount=float(goal["target_amount"]),
            auto_save_amount=goal.get("auto_save_amount"),
            auto_save_frequency=goal.get("auto_save_frequency")
        )
        
        new_auto_save = goal.get("auto_save_amount", 0)
        new_current = float(goal["current_amount"])
        
        if scenario.additional_savings:
            new_auto_save = (new_auto_save or 0) + scenario.additional_savings
        if scenario.increased_savings:
            new_auto_save = (new_auto_save or 0) * (1 + scenario.increased_savings / 100)
        if scenario.reduced_savings:
            new_auto_save = (new_auto_save or 0) * (1 - scenario.reduced_savings / 100)
        
        new_projection = calculate_projection(
            current_amount=new_current,
            target_amount=float(goal["target_amount"]),
            auto_save_amount=new_auto_save if new_auto_save > 0 else None,
            auto_save_frequency=goal.get("auto_save_frequency", "monthly")
        )
        
        days_saved = 0
        days_lost = 0
        
        if original_projection.get("days_remaining") and new_projection.get("days_remaining"):
            diff = original_projection["days_remaining"] - new_projection["days_remaining"]
            if diff > 0:
                days_saved = diff
            else:
                days_lost = abs(diff)
        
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
                goal_id=goal["id"],
                goal_name=goal["name"],
                target_amount=float(goal["target_amount"]),
                current_amount=float(goal["current_amount"]),
                remaining_amount=float(goal["target_amount"]) - float(goal["current_amount"]),
                auto_save_amount=goal.get("auto_save_amount"),
                auto_save_frequency=goal.get("auto_save_frequency"),
                projected_months=original_projection.get("projected_months"),
                projected_days=original_projection.get("days_remaining"),
                estimated_completion_date=original_projection.get("estimated_completion_date"),
                daily_savings_needed=original_projection.get("daily_savings_needed"),
                monthly_savings_needed=original_projection.get("monthly_savings_needed"),
                current_savings_rate=goal.get("auto_save_amount") / 30 if goal.get("auto_save_amount") else None,
                is_on_track=original_projection.get("is_on_track", False)
            ),
            new_projection=ProjectionData(
                goal_id=goal["id"],
                goal_name=goal["name"],
                target_amount=float(goal["target_amount"]),
                current_amount=new_current,
                remaining_amount=float(goal["target_amount"]) - new_current,
                auto_save_amount=new_auto_save if new_auto_save > 0 else None,
                auto_save_frequency=goal.get("auto_save_frequency", "monthly"),
                projected_months=new_projection.get("projected_months"),
                projected_days=new_projection.get("days_remaining"),
                estimated_completion_date=new_projection.get("estimated_completion_date"),
                daily_savings_needed=new_projection.get("daily_savings_needed"),
                monthly_savings_needed=new_projection.get("monthly_savings_needed"),
                current_savings_rate=new_auto_save / 30 if new_auto_save > 0 else None,
                is_on_track=new_projection.get("is_on_track", False)
            ),
            days_saved=days_saved,
            days_lost=days_lost,
            savings_change=round(savings_change, 2),
            recommendation=recommendation
        )
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [GOALS] Error: {str(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al simular escenario: {str(e)}"
        )


# ============================================
# ADICIONALES
# ============================================

@router.post("/assign-funds", response_model=List[PriorityAssignmentResponse])
async def assign_funds_prioritarily(
    amount: float,
    source: str = "manual",
    description: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Asignar fondos prioritariamente a todas las metas"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"💰 [GOALS] Asignando fondos prioritariamente para: {user_email}")
    print(f"   Monto: ${amount:.2f}")
    print(f"   Fuente: {source}")
    
    if amount <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El monto debe ser mayor a 0"
        )
    
    try:
        supabase_admin = get_supabase_admin()
        
        goals_response = supabase_admin.table("saving_goals")\
            .select("*")\
            .eq("user_id", user_id)\
            .eq("status", "active")\
            .execute()
        
        goals = goals_response.data if goals_response.data else []
        
        if not goals:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No hay metas activas para asignar fondos"
            )
        
        goals_sorted = sorted(
            goals,
            key=lambda g: get_priority_weight(g.get("priority", "media")),
            reverse=True
        )
        
        assignments = []
        remaining_amount = amount
        
        for goal in goals_sorted:
            if remaining_amount <= 0:
                break
            
            current_amount = float(goal["current_amount"])
            target_amount = float(goal["target_amount"])
            remaining_goal = target_amount - current_amount
            
            if remaining_goal <= 0:
                continue
            
            assign_amount = min(remaining_amount, remaining_goal)
            
            if assign_amount > 0:
                new_amount = current_amount + assign_amount
                is_completed = new_amount >= target_amount
                
                update_data = {
                    "current_amount": new_amount,
                    "updated_at": datetime.utcnow().isoformat()
                }
                
                if is_completed:
                    update_data["status"] = "completed"
                    update_data["completed_date"] = datetime.utcnow().isoformat()
                
                result = supabase_admin.table("saving_goals")\
                    .update(update_data)\
                    .eq("id", goal["id"])\
                    .execute()
                
                if result.data:
                    updated_goal = result.data[0]
                    
                    transaction_data = {
                        "goal_id": goal["id"],
                        "amount": assign_amount,
                        "transaction_type": source,
                        "description": description or f"Asignación prioritaria de ${assign_amount:.2f}",
                        "created_at": datetime.utcnow().isoformat()
                    }
                    
                    supabase_admin.table("goal_transactions").insert(transaction_data).execute()
                    
                    assignments.append(PriorityAssignmentResponse(
                        goal_id=goal["id"],
                        goal_name=goal["name"],
                        priority=goal.get("priority", "media"),
                        current_amount=current_amount,
                        target_amount=target_amount,
                        remaining_amount=remaining_goal - assign_amount,
                        assigned_amount=assign_amount,
                        new_current_amount=new_amount,
                        is_completed=is_completed
                    ))
                    
                    remaining_amount -= assign_amount
                    
                    if is_completed:
                        await notify_goal_completion(user_id, goal["id"], goal["name"])
        
        if not assignments:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No se pudieron asignar fondos. Verifica que tus metas tengan saldo pendiente."
            )
        
        print(f"✅ [GOALS] Fondos asignados: {len(assignments)} metas")
        return assignments
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [GOALS] Error: {str(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al asignar fondos: {str(e)}"
        )


@router.post("/process-auto-savings")
async def process_auto_savings(
    current_user: dict = Depends(get_current_user)
):
    """Procesar ahorros automáticos programados"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"🔄 [GOALS] Procesando ahorros automáticos para: {user_email}")
    
    try:
        supabase_admin = get_supabase_admin()
        
        goals_response = supabase_admin.table("saving_goals")\
            .select("*")\
            .eq("user_id", user_id)\
            .eq("status", "active")\
            .execute()
        
        goals = goals_response.data if goals_response.data else []
        
        results = []
        
        for goal in goals:
            auto_save_amount = goal.get("auto_save_amount")
            auto_save_frequency = goal.get("auto_save_frequency", "monthly")
            
            if not auto_save_amount or float(auto_save_amount) <= 0:
                continue
            
            if float(goal["current_amount"]) >= float(goal["target_amount"]):
                continue
            
            frequency_days = {
                "daily": 1,
                "weekly": 7,
                "biweekly": 14,
                "monthly": 30,
                "quarterly": 90
            }
            
            days_period = frequency_days.get(auto_save_frequency, 30)
            
            last_transaction = supabase_admin.table("goal_transactions")\
                .select("created_at")\
                .eq("goal_id", goal["id"])\
                .eq("transaction_type", "auto")\
                .order("created_at", desc=True)\
                .limit(1)\
                .execute()
            
            should_save = False
            
            if not last_transaction.data:
                should_save = True
            else:
                last_date = datetime.fromisoformat(last_transaction.data[0]["created_at"])
                days_since = (datetime.utcnow() - last_date).days
                if days_since >= days_period:
                    should_save = True
            
            if should_save:
                remaining = float(goal["target_amount"]) - float(goal["current_amount"])
                save_amount = min(float(auto_save_amount), remaining)
                
                if save_amount > 0:
                    new_amount = float(goal["current_amount"]) + save_amount
                    is_completed = new_amount >= float(goal["target_amount"])
                    
                    update_data = {
                        "current_amount": new_amount,
                        "updated_at": datetime.utcnow().isoformat()
                    }
                    
                    if is_completed:
                        update_data["status"] = "completed"
                        update_data["completed_date"] = datetime.utcnow().isoformat()
                    
                    result = supabase_admin.table("saving_goals")\
                        .update(update_data)\
                        .eq("id", goal["id"])\
                        .execute()
                    
                    if result.data:
                        updated_goal = result.data[0]
                        
                        transaction_data = {
                            "goal_id": goal["id"],
                            "amount": save_amount,
                            "transaction_type": "auto",
                            "description": f"Ahorro automático de ${save_amount:.2f} ({auto_save_frequency})",
                            "created_at": datetime.utcnow().isoformat()
                        }
                        
                        supabase_admin.table("goal_transactions").insert(transaction_data).execute()
                        
                        results.append({
                            "goal_id": goal["id"],
                            "goal_name": goal["name"],
                            "amount": save_amount,
                            "new_balance": new_amount,
                            "is_completed": is_completed,
                            "remaining": float(goal["target_amount"]) - new_amount
                        })
                        
                        if is_completed:
                            await notify_goal_completion(user_id, goal["id"], goal["name"])
        
        print(f"✅ [GOALS] Ahorros automáticos procesados: {len(results)}")
        return results
        
    except Exception as e:
        print(f"❌ [GOALS] Error: {str(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al procesar ahorros automáticos: {str(e)}"
        )


@router.get("/recommendations")
async def get_recommendations(
    current_user: dict = Depends(get_current_user)
):
    """Obtener recomendaciones de ahorro"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"📊 [GOALS] Obteniendo recomendaciones para: {user_email}")
    
    try:
        supabase = get_supabase_client()
        
        response = supabase.table("saving_goals")\
            .select("*")\
            .eq("user_id", user_id)\
            .execute()
        
        goals = response.data if response.data else []
        recommendations = []
        
        for goal in goals:
            if goal["status"] != "active":
                continue
            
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
                "goal_id": goal["id"],
                "goal_name": goal["name"],
                "priority": goal.get("priority", "media"),
                "remaining": remaining,
                "progress": progress,
                "recommendation": recommendation
            })
        
        recommendations.sort(
            key=lambda r: get_priority_weight(r["priority"]),
            reverse=True
        )
        
        return recommendations
        
    except Exception as e:
        print(f"❌ [GOALS] Error: {str(e)}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al obtener recomendaciones: {str(e)}"
        )


# ============================================
# PRINT DE DEPURACIÓN AL CARGAR EL ARCHIVO
# ============================================

print(f"✅ [goals.py] Router creado con prefix: {router.prefix}")
print(f"   Rutas definidas: {len(router.routes)}")
for route in router.routes:
    if hasattr(route, 'path'):
        print(f"   - {route.path}")