# backend/app/routers/budgets.py
"""
Router de Presupuestos.

Cambios v3.4.0 (Hardening pre-Flutter):
- ✅ Normalización estricta de periodos (monthly, weekly, daily) a monthly_budget y daily_budget.
- ✅ Uso de monthly_spent pre-calculado por triggers (optimización de lectura).
- ✅ Errores estandarizados y Logging estructurado.
- ✅ datetime.now(timezone.utc) en lugar de utcnow() deprecated.
"""
import logging
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone
from enum import Enum

from ..auth_utils import get_current_user
from ..database import get_supabase_admin

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/budgets", tags=["Presupuestos"])

# ============================================
# HELPERS DE ERRORES
# ============================================
def api_error(code: str, message: str, http_status: int):
    raise HTTPException(
        status_code=http_status,
        detail={"error": {"code": code, "message": message, "details": {}}}
    )

# ============================================
# MODELOS DE DATOS
# ============================================

class BudgetStatus(str, Enum):
    """Estado del presupuesto (semáforo)"""
    GREEN = "green"      # Menos del 85% consumido
    YELLOW = "yellow"    # 85% - 99% consumido
    RED = "red"          # 100% o más consumido

class BudgetCreate(BaseModel):
    """Modelo para crear un presupuesto"""
    category: str = Field(..., min_length=1, max_length=50)
    amount: float = Field(..., gt=0, description="Monto total del presupuesto según el periodo")
    period: str = Field(default="monthly", pattern="^(monthly|weekly|daily)$")

class BudgetUpdate(BaseModel):
    """Modelo para actualizar un presupuesto"""
    amount: Optional[float] = Field(None, gt=0)
    period: Optional[str] = Field(None, pattern="^(monthly|weekly|daily)$")
    daily_budget: Optional[float] = Field(None, gt=0)
    monthly_budget: Optional[float] = Field(None, gt=0)

class BudgetResponse(BaseModel):
    """Modelo de respuesta para presupuestos"""
    id: str
    user_id: str
    category: str
    amount: float
    period: str
    daily_budget: Optional[float] = None
    monthly_budget: Optional[float] = None
    icon: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

class BudgetWithSpent(BaseModel):
    """Modelo de presupuesto con gasto actual (leído de DB)"""
    id: str
    user_id: str
    category: str
    amount: float
    period: str
    spent: float
    percentage: float
    remaining: float
    isOverBudget: bool
    isNearLimit: bool
    daily_spent: Optional[float] = None
    daily_remaining: Optional[float] = None
    daily_percentage: Optional[float] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

class BudgetStatusResponse(BaseModel):
    """Respuesta con estado del presupuesto (semáforo)"""
    category: str
    icon: str
    status: str  # green, yellow, red
    daily: Dict[str, Any]
    monthly: Dict[str, Any]
    message: str
    is_exceeded: bool

# ============================================
# CATEGORÍAS Y PRESUPUESTOS POR DEFECTO
# ============================================

DEFAULT_BUDGETS = {
    "Alimentación": {"monthly": 100.0, "daily": 5.0, "icon": "🍽️"},
    "Recarga":      {"monthly": 20.0,  "daily": 5.0, "icon": "📱"},
    "Transporte":   {"monthly": 40.0,  "daily": 2.0, "icon": "🚌"},
    "Café":         {"monthly": 30.0,  "daily": 3.0, "icon": "☕"},
}

# ============================================
# FUNCIONES AUXILIARES
# ============================================

def calculate_budget_status(spent: float, budget: float) -> Dict[str, Any]:
    """Calcula el estado del presupuesto basado en el gasto actual."""
    if budget <= 0:
        return {"status": BudgetStatus.GREEN.value, "percentage": 0, "message": "🟢 Presupuesto no configurado", "remaining": 0}
    
    percentage = (spent / budget) * 100
    
    if percentage >= 100:
        return {"status": BudgetStatus.RED.value, "percentage": min(percentage, 100), "message": "🔴 ¡Excedido! Riesgo para tus metas", "remaining": budget - spent}
    elif percentage >= 85:
        return {"status": BudgetStatus.YELLOW.value, "percentage": percentage, "message": "🟡 Cuidado, cerca del límite", "remaining": budget - spent}
    else:
        return {"status": BudgetStatus.GREEN.value, "percentage": percentage, "message": "🟢 Todo en orden", "remaining": budget - spent}

def normalize_amounts(amount: float, period: str) -> tuple[float, float]:
    """
    Toma el monto y el periodo enviado desde Flutter y calcula 
    siempre el monthly_budget y daily_budget correctos.
    Retorna: (monthly_budget, daily_budget)
    """
    if period == "daily":
        daily = amount
        monthly = amount * 30
    elif period == "weekly":
        daily = amount / 7
        monthly = amount * 4  # Aproximación de 4 semanas por mes
    else: # monthly
        monthly = amount
        daily = amount / 30
        
    return round(monthly, 2), round(daily, 2)

async def ensure_defaults(user_id: str):
    """Asegura que el usuario tenga los presupuestos por defecto si está vacío."""
    supabase = get_supabase_admin()
    existing = supabase.table("user_budgets").select("id").eq("user_id", user_id).limit(1).execute()
    
    if not existing.data:
        logger.info(f"Creando presupuestos por defecto para user {user_id}")
        now_iso = datetime.now(timezone.utc).isoformat()
        for category, config in DEFAULT_BUDGETS.items():
            supabase.table("user_budgets").insert({
                "user_id": user_id,
                "category": category,
                "monthly_budget": config["monthly"],
                "daily_budget": config["daily"],
                "monthly_spent": 0,
                "icon": config["icon"],
                "period": "monthly",
                "created_at": now_iso,
                "updated_at": now_iso
            }).execute()

# ============================================
# ENDPOINTS
# ============================================

@router.get("/", response_model=List[BudgetResponse])
async def get_budgets(current_user: dict = Depends(get_current_user)):
    """Obtener todos los presupuestos del usuario"""
    user_id = current_user.get("id")
    
    try:
        supabase = get_supabase_admin()
        response = supabase.table("user_budgets").select("*").eq("user_id", user_id).execute()
        
        budgets = []
        for row in response.data:
            # Fallback: usamos amount solo si no existe monthly_budget
            m_budget = float(row.get("monthly_budget") or row.get("amount") or 0)
            budgets.append(BudgetResponse(
                id=row.get("id"),
                user_id=row.get("user_id"),
                category=row.get("category"),
                amount=m_budget,
                period=row.get("period", "monthly"),
                daily_budget=float(row.get("daily_budget")) if row.get("daily_budget") else None,
                monthly_budget=m_budget,
                icon=row.get("icon"),
                created_at=row.get("created_at"),
                updated_at=row.get("updated_at")
            ))
        return budgets
    except Exception as e:
        logger.exception("Error obteniendo presupuestos")
        api_error("BUDGET_LIST_FAILED", "Error al obtener presupuestos.", status.HTTP_500_INTERNAL_SERVER_ERROR)

@router.get("/summary", response_model=List[BudgetWithSpent])
async def get_budget_summary(current_user: dict = Depends(get_current_user)):
    """
    Obtener resumen de presupuestos con gastos actuales.
    Aprovecha el monthly_spent pre-calculado por los triggers en la BD.
    """
    user_id = current_user.get("id")
    
    try:
        await ensure_defaults(user_id)
        
        supabase = get_supabase_admin()
        budgets_result = supabase.table("user_budgets").select("*").eq("user_id", user_id).execute()
        
        summary = []
        for budget in budgets_result.data:
            category = budget.get("category")
            monthly_budget = float(budget.get("monthly_budget") or 0)
            daily_budget = float(budget.get("daily_budget") or 0)
            
            # ✅ Leemos el gasto mensual directo del trigger (Optimización)
            monthly_spent = float(budget.get("monthly_spent") or 0)
            
            # El gasto diario sí lo calculamos al vuelo (es más rápido)
            today = datetime.now(timezone.utc).date().isoformat()
            daily_res = supabase.table("expenses").select("amount").eq("user_id", user_id).eq("category", category).gte("date", today).execute()
            daily_spent = sum(float(e.get("amount", 0)) for e in (daily_res.data or []))
            
            monthly_percentage = (monthly_spent / monthly_budget) * 100 if monthly_budget > 0 else 0
            daily_percentage = (daily_spent / daily_budget) * 100 if daily_budget > 0 else 0
            
            summary.append(BudgetWithSpent(
                id=budget.get("id"),
                user_id=budget.get("user_id"),
                category=category,
                amount=monthly_budget,
                period=budget.get("period", "monthly"),
                spent=monthly_spent,
                percentage=round(min(monthly_percentage, 100), 2),
                remaining=round(monthly_budget - monthly_spent, 2),
                isOverBudget=monthly_spent > monthly_budget,
                isNearLimit=80 <= monthly_percentage < 100,
                daily_spent=round(daily_spent, 2),
                daily_remaining=round(daily_budget - daily_spent, 2),
                daily_percentage=round(min(daily_percentage, 100), 2),
                created_at=budget.get("created_at"),
                updated_at=budget.get("updated_at")
            ))
        return summary
    except Exception as e:
        logger.exception("Error obteniendo resumen de presupuestos")
        api_error("BUDGET_SUMMARY_FAILED", "Error al obtener resumen de presupuestos.", status.HTTP_500_INTERNAL_SERVER_ERROR)

@router.get("/status/{category}", response_model=BudgetStatusResponse)
async def get_budget_status(category: str, current_user: dict = Depends(get_current_user)):
    """Obtener estado del presupuesto para una categoría específica (semáforo)."""
    user_id = current_user.get("id")
    
    try:
        supabase = get_supabase_admin()
        res = supabase.table("user_budgets").select("*").eq("user_id", user_id).eq("category", category).limit(1).execute()
        
        if not res.data:
            default = DEFAULT_BUDGETS.get(category)
            if not default:
                api_error("BUDGET_NOT_FOUND", f"No hay presupuesto configurado para '{category}'", status.HTTP_404_NOT_FOUND)
            monthly_budget = default["monthly"]
            daily_budget = default["daily"]
            icon = default["icon"]
            monthly_spent = 0.0
        else:
            ub = res.data[0]
            monthly_budget = float(ub.get("monthly_budget") or 0)
            daily_budget = float(ub.get("daily_budget") or 0)
            monthly_spent = float(ub.get("monthly_spent") or 0)
            icon = ub.get("icon", "📦")
        
        # Cálculo diario al vuelo
        today = datetime.now(timezone.utc).date().isoformat()
        daily_res = supabase.table("expenses").select("amount").eq("user_id", user_id).eq("category", category).gte("date", today).execute()
        daily_spent = sum(float(e.get("amount", 0)) for e in (daily_res.data or []))
        
        daily_status = calculate_budget_status(daily_spent, daily_budget)
        monthly_status = calculate_budget_status(monthly_spent, monthly_budget)
        
        if monthly_status["status"] == BudgetStatus.RED.value or daily_status["status"] == BudgetStatus.RED.value:
            general_status = BudgetStatus.RED.value
            message = "🔴 ¡Excedido! Riesgo para tus metas"
        elif monthly_status["status"] == BudgetStatus.YELLOW.value or daily_status["status"] == BudgetStatus.YELLOW.value:
            general_status = BudgetStatus.YELLOW.value
            message = "🟡 Cuidado, cerca del límite"
        else:
            general_status = BudgetStatus.GREEN.value
            message = "🟢 Todo en orden"
        
        return BudgetStatusResponse(
            category=category,
            icon=icon,
            status=general_status,
            daily={"budget": round(daily_budget, 2), "spent": round(daily_spent, 2), "remaining": round(daily_budget - daily_spent, 2), "percentage": round(min(daily_status["percentage"], 100), 2), "status": daily_status["status"]},
            monthly={"budget": round(monthly_budget, 2), "spent": round(monthly_spent, 2), "remaining": round(monthly_budget - monthly_spent, 2), "percentage": round(min(monthly_status["percentage"], 100), 2), "status": monthly_status["status"]},
            message=message,
            is_exceeded=general_status == BudgetStatus.RED.value
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error obteniendo estado de presupuesto")
        api_error("BUDGET_STATUS_FAILED", "Error al obtener estado del presupuesto.", status.HTTP_500_INTERNAL_SERVER_ERROR)

@router.post("/", response_model=BudgetResponse, status_code=status.HTTP_201_CREATED)
async def create_budget(budget: BudgetCreate, current_user: dict = Depends(get_current_user)):
    """Crear un nuevo presupuesto para una categoría."""
    user_id = current_user.get("id")
    
    try:
        supabase = get_supabase_admin()
        existing = supabase.table("user_budgets").select("id").eq("user_id", user_id).eq("category", budget.category).execute()
        if existing.data:
            api_error("BUDGET_EXISTS", f"Ya existe un presupuesto para '{budget.category}'", status.HTTP_400_BAD_REQUEST)
        
        # ✅ Normalización de montos
        monthly_budget, daily_budget = normalize_amounts(budget.amount, budget.period)
        
        default = DEFAULT_BUDGETS.get(budget.category, {})
        icon = default.get("icon", "📦")
        now_iso = datetime.now(timezone.utc).isoformat()
        
        budget_data = {
            "user_id": user_id,
            "category": budget.category,
            "amount": budget.amount, # Se guarda el original por si acaso
            "monthly_budget": monthly_budget,
            "daily_budget": daily_budget,
            "monthly_spent": 0,
            "period": budget.period,
            "icon": icon,
            "created_at": now_iso,
            "updated_at": now_iso
        }
        
        response = supabase.table("user_budgets").insert(budget_data).execute()
        if not response.data:
            api_error("BUDGET_CREATE_FAILED", "Error al crear el presupuesto.", status.HTTP_400_BAD_REQUEST)
        
        result = response.data[0]
        return BudgetResponse(
            id=result.get("id"), user_id=result.get("user_id"), category=result.get("category"),
            amount=float(result.get("monthly_budget") or 0), period=result.get("period", "monthly"),
            daily_budget=float(result.get("daily_budget") or 0), monthly_budget=float(result.get("monthly_budget") or 0),
            icon=result.get("icon"), created_at=result.get("created_at"), updated_at=result.get("updated_at")
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error creando presupuesto")
        api_error("BUDGET_CREATE_FAILED", "Error interno al crear presupuesto.", status.HTTP_500_INTERNAL_SERVER_ERROR)

@router.put("/{category}", response_model=BudgetResponse)
async def update_budget(category: str, budget_update: BudgetUpdate, current_user: dict = Depends(get_current_user)):
    """Actualizar un presupuesto existente."""
    user_id = current_user.get("id")
    
    try:
        supabase = get_supabase_admin()
        existing = supabase.table("user_budgets").select("*").eq("user_id", user_id).eq("category", category).execute()
        if not existing.data:
            api_error("BUDGET_NOT_FOUND", f"No existe presupuesto para '{category}'", status.HTTP_404_NOT_FOUND)
        
        update_data = {}
        
        # ✅ Si envían amount, recalculamos ambos budgets
        if budget_update.amount is not None:
            period = budget_update.period or existing.data[0].get("period", "monthly")
            m_budget, d_budget = normalize_amounts(budget_update.amount, period)
            update_data["amount"] = budget_update.amount
            update_data["monthly_budget"] = m_budget
            update_data["daily_budget"] = d_budget
        # ✅ Si envían solo los budgets manuales, los respetamos
        elif budget_update.daily_budget is not None or budget_update.monthly_budget is not None:
            if budget_update.daily_budget is not None:
                update_data["daily_budget"] = budget_update.daily_budget
            if budget_update.monthly_budget is not None:
                update_data["monthly_budget"] = budget_update.monthly_budget
                update_data["amount"] = budget_update.monthly_budget
        
        if budget_update.period is not None:
            update_data["period"] = budget_update.period
            
        update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
        
        response = supabase.table("user_budgets").update(update_data).eq("user_id", user_id).eq("category", category).execute()
        if not response.data:
            api_error("BUDGET_UPDATE_FAILED", "Error al actualizar el presupuesto.", status.HTTP_400_BAD_REQUEST)
        
        result = response.data[0]
        return BudgetResponse(
            id=result.get("id"), user_id=result.get("user_id"), category=result.get("category"),
            amount=float(result.get("monthly_budget") or 0), period=result.get("period", "monthly"),
            daily_budget=float(result.get("daily_budget") or 0), monthly_budget=float(result.get("monthly_budget") or 0),
            icon=result.get("icon"), created_at=result.get("created_at"), updated_at=result.get("updated_at")
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error actualizando presupuesto")
        api_error("BUDGET_UPDATE_FAILED", "Error interno al actualizar presupuesto.", status.HTTP_500_INTERNAL_SERVER_ERROR)

@router.delete("/{category}")
async def delete_budget(category: str, current_user: dict = Depends(get_current_user)):
    """Eliminar un presupuesto."""
    user_id = current_user.get("id")
    
    try:
        supabase = get_supabase_admin()
        existing = supabase.table("user_budgets").select("id").eq("user_id", user_id).eq("category", category).execute()
        if not existing.data:
            api_error("BUDGET_NOT_FOUND", f"No existe presupuesto para '{category}'", status.HTTP_404_NOT_FOUND)
        
        supabase.table("user_budgets").delete().eq("user_id", user_id).eq("category", category).execute()
        return {"message": f"Presupuesto para '{category}' eliminado correctamente"}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error eliminando presupuesto")
        api_error("BUDGET_DELETE_FAILED", "Error interno al eliminar presupuesto.", status.HTTP_500_INTERNAL_SERVER_ERROR)

@router.post("/initialize-defaults")
async def initialize_default_budgets(current_user: dict = Depends(get_current_user)):
    """Inicializar presupuestos por defecto para el usuario de forma manual."""
    user_id = current_user.get("id")
    
    try:
        supabase = get_supabase_admin()
        created_count = 0
        now_iso = datetime.now(timezone.utc).isoformat()
        
        for category, config in DEFAULT_BUDGETS.items():
            existing = supabase.table("user_budgets").select("id").eq("user_id", user_id).eq("category", category).execute()
            if not existing.data:
                supabase.table("user_budgets").insert({
                    "user_id": user_id,
                    "category": category,
                    "daily_budget": config["daily"],
                    "monthly_budget": config["monthly"],
                    "monthly_spent": 0,
                    "icon": config["icon"],
                    "period": "monthly",
                    "created_at": now_iso,
                    "updated_at": now_iso
                }).execute()
                created_count += 1
                
        return {"message": f"{created_count} presupuestos por defecto creados", "created_count": created_count}
    except Exception as e:
        logger.exception("Error inicializando presupuestos")
        api_error("BUDGET_INIT_FAILED", "Error interno al inicializar presupuestos.", status.HTTP_500_INTERNAL_SERVER_ERROR)