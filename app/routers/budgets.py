# backend/app/routers/budgets.py
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from typing import List, Optional, Dict, Any
from datetime import datetime, date, timedelta
from enum import Enum
import os

from ..auth_utils import get_current_user
from ..database import get_supabase_client, get_supabase_admin

# ✅ CORREGIDO: SOLO /budgets (sin /api/v1)
router = APIRouter(prefix="/budgets", tags=["Presupuestos"])

# ============================================
# MODELOS DE DATOS
# ============================================

class BudgetStatus(str, Enum):
    """Estado del presupuesto (semáforo)"""
    GREEN = "green"      # Menos del 70% consumido
    YELLOW = "yellow"    # Más del 85% consumido
    RED = "red"          # Excedido

class BudgetCreate(BaseModel):
    """Modelo para crear un presupuesto"""
    category: str
    amount: float
    period: str = "monthly"  # monthly, weekly, daily

class BudgetUpdate(BaseModel):
    """Modelo para actualizar un presupuesto"""
    amount: Optional[float] = None
    period: Optional[str] = None
    daily_budget: Optional[float] = None
    monthly_budget: Optional[float] = None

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
    """Modelo de presupuesto con gasto actual"""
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

class BudgetSummaryResponse(BaseModel):
    """Resumen de todos los presupuestos del usuario"""
    total_budget: float
    total_spent: float
    total_remaining: float
    average_percentage: float
    currency: str = "USD"
    budgets: List[BudgetWithSpent]

# ============================================
# CATEGORÍAS Y PRESUPUESTOS POR DEFECTO
# ============================================

DEFAULT_BUDGETS = {
    "almuerzo": {
        "monthly": 100.0,
        "daily": 5.0,
        "icon": "🍽️",
        "label": "Almuerzos"
    },
    "recarga": {
        "monthly": 20.0,
        "daily": 5.0,
        "icon": "📱",
        "label": "Recargas"
    },
    "transporte": {
        "monthly": 40.0,
        "daily": 2.0,
        "icon": "🚌",
        "label": "Transporte"
    },
    "cafe": {
        "monthly": 30.0,
        "daily": 3.0,
        "icon": "☕",
        "label": "Café"
    }
}

# ============================================
# FUNCIONES AUXILIARES
# ============================================

def calculate_budget_status(spent: float, budget: float) -> Dict[str, Any]:
    """
    Calcula el estado del presupuesto basado en el gasto actual.
    Retorna: status, percentage, message
    """
    if budget <= 0:
        return {
            "status": BudgetStatus.GREEN.value,
            "percentage": 0,
            "message": "🟢 Presupuesto no configurado",
            "remaining": 0
        }
    
    percentage = (spent / budget) * 100
    
    if percentage >= 100:
        return {
            "status": BudgetStatus.RED.value,
            "percentage": min(percentage, 100),
            "message": "🔴 ¡Excedido! Riesgo para tus metas",
            "remaining": budget - spent
        }
    elif percentage >= 85:
        return {
            "status": BudgetStatus.YELLOW.value,
            "percentage": percentage,
            "message": "🟡 Cuidado, cerca del límite",
            "remaining": budget - spent
        }
    else:
        return {
            "status": BudgetStatus.GREEN.value,
            "percentage": percentage,
            "message": "🟢 Todo en orden",
            "remaining": budget - spent
        }

async def get_user_budget(user_id: str, category: str) -> Optional[Dict[str, Any]]:
    """Obtiene el presupuesto personalizado del usuario para una categoría"""
    try:
        supabase = get_supabase_client()
        result = supabase.table("user_budgets")\
            .select("*")\
            .eq("user_id", user_id)\
            .eq("category", category)\
            .execute()
        
        if result.data:
            return result.data[0]
        return None
    except Exception as e:
        print(f"⚠️ [BUDGETS] Error obteniendo presupuesto: {str(e)}")
        return None

async def get_default_budget(category: str) -> Optional[Dict[str, Any]]:
    """Obtiene el presupuesto por defecto para una categoría"""
    return DEFAULT_BUDGETS.get(category)

async def calculate_category_spent(user_id: str, category: str) -> Dict[str, float]:
    """
    Calcula el gasto diario y mensual para una categoría
    """
    supabase = get_supabase_client()
    today = date.today()
    start_of_month = today.replace(day=1)
    
    # Gasto del día
    daily_result = supabase.table("expenses")\
        .select("amount")\
        .eq("user_id", user_id)\
        .eq("category", category)\
        .gte("date", today.isoformat())\
        .execute()
    
    daily_total = sum(float(e["amount"]) for e in daily_result.data)
    
    # Gasto del mes
    monthly_result = supabase.table("expenses")\
        .select("amount")\
        .eq("user_id", user_id)\
        .eq("category", category)\
        .gte("date", start_of_month.isoformat())\
        .execute()
    
    monthly_total = sum(float(e["amount"]) for e in monthly_result.data)
    
    return {
        "daily_spent": daily_total,
        "monthly_spent": monthly_total
    }

# ============================================
# ENDPOINTS
# ============================================

@router.get("/", response_model=List[BudgetResponse])
async def get_budgets(current_user: dict = Depends(get_current_user)):
    """Obtener todos los presupuestos del usuario"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"📊 [BUDGETS] Obteniendo presupuestos para: {user_email}")
    
    try:
        supabase = get_supabase_client()
        response = supabase.table("user_budgets")\
            .select("*")\
            .eq("user_id", user_id)\
            .execute()
        
        budgets = []
        for row in response.data:
            budgets.append(BudgetResponse(
                id=row.get("id"),
                user_id=row.get("user_id"),
                category=row.get("category"),
                amount=float(row.get("monthly_budget", 0)) if row.get("monthly_budget") else float(row.get("amount", 0)),
                period=row.get("period", "monthly"),
                daily_budget=float(row.get("daily_budget")) if row.get("daily_budget") else None,
                monthly_budget=float(row.get("monthly_budget")) if row.get("monthly_budget") else None,
                icon=row.get("icon"),
                created_at=row.get("created_at"),
                updated_at=row.get("updated_at")
            ))
        
        print(f"✅ [BUDGETS] {len(budgets)} presupuestos encontrados")
        return budgets
        
    except Exception as e:
        print(f"❌ [BUDGETS] Error: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al obtener presupuestos"
        )

@router.get("/summary", response_model=List[BudgetWithSpent])
async def get_budget_summary(current_user: dict = Depends(get_current_user)):
    """
    Obtener resumen de presupuestos con gastos actuales.
    Incluye porcentajes, estados y alertas.
    """
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"📊 [BUDGETS] Obteniendo resumen para: {user_email}")
    
    try:
        supabase = get_supabase_client()
        
        # Obtener todos los presupuestos del usuario
        budgets_result = supabase.table("user_budgets")\
            .select("*")\
            .eq("user_id", user_id)\
            .execute()
        
        # Si no hay presupuestos, crear los por defecto
        if not budgets_result.data:
            print(f"ℹ️ [BUDGETS] Usuario sin presupuestos, creando defaults...")
            for category, config in DEFAULT_BUDGETS.items():
                budget_data = {
                    "user_id": user_id,
                    "category": category,
                    "daily_budget": config["daily"],
                    "monthly_budget": config["monthly"],
                    "icon": config["icon"],
                    "period": "monthly",
                    "created_at": datetime.utcnow().isoformat(),
                    "updated_at": datetime.utcnow().isoformat()
                }
                supabase.table("user_budgets").insert(budget_data).execute()
            
            # Volver a obtener los presupuestos
            budgets_result = supabase.table("user_budgets")\
                .select("*")\
                .eq("user_id", user_id)\
                .execute()
        
        summary = []
        
        for budget in budgets_result.data:
            category = budget.get("category")
            monthly_budget = float(budget.get("monthly_budget", 0))
            daily_budget = float(budget.get("daily_budget", 0))
            
            # Calcular gastos
            spent_data = await calculate_category_spent(user_id, category)
            daily_spent = spent_data["daily_spent"]
            monthly_spent = spent_data["monthly_spent"]
            
            # Calcular porcentajes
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
        
        print(f"✅ [BUDGETS] Resumen generado: {len(summary)} presupuestos")
        return summary
        
    except Exception as e:
        print(f"❌ [BUDGETS] Error: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al obtener resumen de presupuestos"
        )

@router.get("/status/{category}", response_model=BudgetStatusResponse)
async def get_budget_status(
    category: str,
    current_user: dict = Depends(get_current_user)
):
    """
    Obtener estado del presupuesto para una categoría específica.
    Retorna semáforo (verde, amarillo, rojo) con métricas detalladas.
    """
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"📊 [BUDGETS] Obteniendo estado para {category} de: {user_email}")
    
    try:
        # Obtener presupuesto del usuario o usar default
        user_budget = await get_user_budget(user_id, category)
        
        if user_budget:
            monthly_budget = float(user_budget.get("monthly_budget", 0))
            daily_budget = float(user_budget.get("daily_budget", 0))
            icon = user_budget.get("icon", "📦")
        else:
            default = await get_default_budget(category)
            if not default:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"No hay presupuesto configurado para '{category}'"
                )
            monthly_budget = default["monthly"]
            daily_budget = default["daily"]
            icon = default["icon"]
        
        # Calcular gastos
        spent_data = await calculate_category_spent(user_id, category)
        daily_spent = spent_data["daily_spent"]
        monthly_spent = spent_data["monthly_spent"]
        
        # Calcular estados
        daily_status = calculate_budget_status(daily_spent, daily_budget)
        monthly_status = calculate_budget_status(monthly_spent, monthly_budget)
        
        # Determinar estado general (el más crítico)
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
            daily={
                "budget": round(daily_budget, 2),
                "spent": round(daily_spent, 2),
                "remaining": round(daily_budget - daily_spent, 2),
                "percentage": round(min(daily_status["percentage"], 100), 2),
                "status": daily_status["status"]
            },
            monthly={
                "budget": round(monthly_budget, 2),
                "spent": round(monthly_spent, 2),
                "remaining": round(monthly_budget - monthly_spent, 2),
                "percentage": round(min(monthly_status["percentage"], 100), 2),
                "status": monthly_status["status"]
            },
            message=message,
            is_exceeded=general_status == BudgetStatus.RED.value
        )
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [BUDGETS] Error obteniendo estado: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al obtener estado del presupuesto: {str(e)}"
        )

@router.post("/", response_model=BudgetResponse)
async def create_budget(
    budget: BudgetCreate,
    current_user: dict = Depends(get_current_user)
):
    """Crear un nuevo presupuesto para una categoría"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"📊 [BUDGETS] Creando presupuesto para: {user_email}")
    print(f"   Categoría: {budget.category}, Monto: ${budget.amount}")
    
    try:
        supabase_admin = get_supabase_admin()
        
        # Verificar si ya existe un presupuesto para esta categoría
        existing = supabase_admin.table("user_budgets")\
            .select("id")\
            .eq("user_id", user_id)\
            .eq("category", budget.category)\
            .execute()
        
        if existing.data:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Ya existe un presupuesto para la categoría '{budget.category}'"
            )
        
        # Obtener icono por defecto si existe
        default = await get_default_budget(budget.category)
        icon = default["icon"] if default else "📦"
        
        # Crear el presupuesto
        budget_data = {
            "user_id": user_id,
            "category": budget.category,
            "amount": budget.amount,
            "monthly_budget": budget.amount if budget.period == "monthly" else None,
            "daily_budget": budget.amount / 30 if budget.period == "monthly" else None,
            "period": budget.period,
            "icon": icon,
            "created_at": datetime.utcnow().isoformat(),
            "updated_at": datetime.utcnow().isoformat()
        }
        
        response = supabase_admin.table("user_budgets").insert(budget_data).execute()
        
        if not response.data:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Error al crear el presupuesto"
            )
        
        result = response.data[0]
        print(f"✅ [BUDGETS] Presupuesto creado: {result.get('id')}")
        
        return BudgetResponse(
            id=result.get("id"),
            user_id=result.get("user_id"),
            category=result.get("category"),
            amount=float(result.get("monthly_budget", result.get("amount", 0))),
            period=result.get("period", "monthly"),
            daily_budget=float(result.get("daily_budget")) if result.get("daily_budget") else None,
            monthly_budget=float(result.get("monthly_budget")) if result.get("monthly_budget") else None,
            icon=result.get("icon"),
            created_at=result.get("created_at"),
            updated_at=result.get("updated_at")
        )
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [BUDGETS] Error: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al crear presupuesto: {str(e)}"
        )

@router.put("/{category}", response_model=BudgetResponse)
async def update_budget(
    category: str,
    budget_update: BudgetUpdate,
    current_user: dict = Depends(get_current_user)
):
    """Actualizar un presupuesto existente"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"📊 [BUDGETS] Actualizando presupuesto para: {user_email}")
    print(f"   Categoría: {category}")
    
    try:
        supabase_admin = get_supabase_admin()
        
        # Verificar que el presupuesto existe y pertenece al usuario
        existing = supabase_admin.table("user_budgets")\
            .select("*")\
            .eq("user_id", user_id)\
            .eq("category", category)\
            .execute()
        
        if not existing.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No existe presupuesto para la categoría '{category}'"
            )
        
        # Preparar datos de actualización
        update_data = {}
        if budget_update.amount is not None:
            update_data["amount"] = budget_update.amount
            update_data["monthly_budget"] = budget_update.amount
            update_data["daily_budget"] = budget_update.amount / 30
        if budget_update.period is not None:
            update_data["period"] = budget_update.period
        if budget_update.daily_budget is not None:
            update_data["daily_budget"] = budget_update.daily_budget
        if budget_update.monthly_budget is not None:
            update_data["monthly_budget"] = budget_update.monthly_budget
        
        update_data["updated_at"] = datetime.utcnow().isoformat()
        
        response = supabase_admin.table("user_budgets")\
            .update(update_data)\
            .eq("user_id", user_id)\
            .eq("category", category)\
            .execute()
        
        if not response.data:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Error al actualizar el presupuesto"
            )
        
        result = response.data[0]
        print(f"✅ [BUDGETS] Presupuesto actualizado: {category}")
        
        return BudgetResponse(
            id=result.get("id"),
            user_id=result.get("user_id"),
            category=result.get("category"),
            amount=float(result.get("monthly_budget", result.get("amount", 0))),
            period=result.get("period", "monthly"),
            daily_budget=float(result.get("daily_budget")) if result.get("daily_budget") else None,
            monthly_budget=float(result.get("monthly_budget")) if result.get("monthly_budget") else None,
            icon=result.get("icon"),
            created_at=result.get("created_at"),
            updated_at=result.get("updated_at")
        )
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [BUDGETS] Error: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al actualizar presupuesto: {str(e)}"
        )

@router.delete("/{category}")
async def delete_budget(
    category: str,
    current_user: dict = Depends(get_current_user)
):
    """Eliminar un presupuesto"""
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"📊 [BUDGETS] Eliminando presupuesto para: {user_email}")
    print(f"   Categoría: {category}")
    
    try:
        supabase_admin = get_supabase_admin()
        
        # Verificar que el presupuesto existe y pertenece al usuario
        existing = supabase_admin.table("user_budgets")\
            .select("id")\
            .eq("user_id", user_id)\
            .eq("category", category)\
            .execute()
        
        if not existing.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No existe presupuesto para la categoría '{category}'"
            )
        
        # Eliminar el presupuesto
        supabase_admin.table("user_budgets")\
            .delete()\
            .eq("user_id", user_id)\
            .eq("category", category)\
            .execute()
        
        print(f"✅ [BUDGETS] Presupuesto eliminado: {category}")
        return {"message": f"Presupuesto para '{category}' eliminado correctamente"}
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [BUDGETS] Error: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al eliminar presupuesto: {str(e)}"
        )

@router.post("/initialize-defaults")
async def initialize_default_budgets(current_user: dict = Depends(get_current_user)):
    """
    Inicializar presupuestos por defecto para el usuario.
    Útil para nuevos usuarios o para restaurar presupuestos eliminados.
    """
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    
    print(f"📊 [BUDGETS] Inicializando presupuestos por defecto para: {user_email}")
    
    try:
        supabase_admin = get_supabase_admin()
        
        created_count = 0
        for category, config in DEFAULT_BUDGETS.items():
            # Verificar si ya existe
            existing = supabase_admin.table("user_budgets")\
                .select("id")\
                .eq("user_id", user_id)\
                .eq("category", category)\
                .execute()
            
            if not existing.data:
                budget_data = {
                    "user_id": user_id,
                    "category": category,
                    "daily_budget": config["daily"],
                    "monthly_budget": config["monthly"],
                    "icon": config["icon"],
                    "period": "monthly",
                    "created_at": datetime.utcnow().isoformat(),
                    "updated_at": datetime.utcnow().isoformat()
                }
                supabase_admin.table("user_budgets").insert(budget_data).execute()
                created_count += 1
        
        print(f"✅ [BUDGETS] {created_count} presupuestos por defecto creados")
        return {
            "message": f"{created_count} presupuestos por defecto creados",
            "created_count": created_count
        }
        
    except Exception as e:
        print(f"❌ [BUDGETS] Error: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al inicializar presupuestos: {str(e)}"
        )

# ============================================
# PRINT DE DEPURACIÓN AL CARGAR EL ARCHIVO
# ============================================

print(f"✅ [budgets.py] Router creado con prefix: {router.prefix}")
print(f"   Rutas definidas: {len(router.routes)}")
for route in router.routes:
    if hasattr(route, 'path'):
        print(f"   - {route.path}")