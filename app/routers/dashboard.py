# backend/app/routers/dashboard.py
"""
Endpoint unificado para la pantalla principal (Home) de Flutter.

Reduce 6 llamadas HTTP a 1 sola, mejorando drásticamente el tiempo de carga
y el consumo de batería en dispositivos móviles.
"""

from fastapi import APIRouter, Depends, Request  # ✅ Request importado correctamente
from pydantic import BaseModel
from typing import List, Optional

from ..auth_utils import get_current_user
from ..database import get_supabase_admin
from ..services.session_manager import get_client_info
from ..utils.session_utils import get_session_config, check_session_timeout

router = APIRouter(prefix="/dashboard", tags=["Dashboard (Home)"])


# ============================================
# MODELOS DE RESPUESTA
# ============================================

class DashboardUser(BaseModel):
    id: str
    full_name: Optional[str]
    email: str
    avatar_url: Optional[str]
    currency: str
    monthly_budget: float

class DashboardBudget(BaseModel):
    total_budget: float
    total_spent: float
    remaining: float
    percentage: float
    status_color: str  # "green" | "yellow" | "red"

class DashboardGoal(BaseModel):
    id: str
    name: str
    progress_percentage: float
    remaining_amount: float
    is_completed: bool

class DashboardGoalsSummary(BaseModel):
    active_count: int
    next_goal: Optional[DashboardGoal]

class DashboardRecentExpense(BaseModel):
    id: str
    name: str
    amount: float
    category: str
    date: str

class DashboardSession(BaseModel):
    timeout_minutes: int
    minutes_remaining: float
    show_warning: bool
    device_name: str

class DashboardResponse(BaseModel):
    user: DashboardUser
    budget: DashboardBudget
    goals: DashboardGoalsSummary
    recent_expenses: List[DashboardRecentExpense]
    session: DashboardSession


# ============================================
# ENDPOINT PRINCIPAL
# ============================================

@router.get("/", response_model=DashboardResponse)
async def get_dashboard(
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """
    Devuelve toda la información necesaria para renderizar la pantalla
    de inicio de la app móvil en una sola petición.
    """
    user_id = current_user.get("id")
    user_email = current_user.get("email")
    supabase = get_supabase_admin()

    print(f"📱 [DASHBOARD] Generando dashboard para: {user_email}")

    # ============================================
    # 1. Datos del usuario
    # ============================================
    profile_res = supabase.table("profiles").select("*").eq("id", user_id).execute()
    profile = profile_res.data[0] if profile_res.data else {}

    user_data = DashboardUser(
        id=user_id,
        full_name=profile.get("full_name", "Usuario"),
        email=user_email,
        avatar_url=profile.get("avatar_url"),
        currency=profile.get("currency", "USD"),
        monthly_budget=float(profile.get("monthly_budget", 1000))
    )

    # ============================================
    # 2. Resumen de Presupuestos (Presupuesto Global)
    # ============================================
    budgets_res = supabase.table("user_budgets")\
        .select("monthly_budget, monthly_spent")\
        .eq("user_id", user_id)\
        .execute()

    total_budget = 0.0
    total_spent = 0.0
    if budgets_res.data:
        for b in budgets_res.data:
            total_budget += float(b.get("monthly_budget") or 0)
            total_spent += float(b.get("monthly_spent") or 0)

    if total_budget == 0:
        total_budget = user_data.monthly_budget

    remaining = total_budget - total_spent
    percentage = (total_spent / total_budget * 100) if total_budget > 0 else 0

    if percentage >= 100:
        status_color = "red"
    elif percentage >= 85:
        status_color = "yellow"
    else:
        status_color = "green"

    budget_data = DashboardBudget(
        total_budget=total_budget,
        total_spent=total_spent,
        remaining=remaining,
        percentage=round(min(percentage, 100), 2),
        status_color=status_color
    )

    # ============================================
    # 3. Resumen de Metas
    # ============================================
    goals_res = supabase.table("saving_goals")\
        .select("*")\
        .eq("user_id", user_id)\
        .eq("status", "active")\
        .execute()

    active_goals = goals_res.data if goals_res.data else []
    active_count = len(active_goals)

    next_goal = None
    if active_goals:
        priority_map = {"alta": 0, "media": 1, "baja": 2}
        active_goals.sort(
            key=lambda g: (
                priority_map.get(g.get("priority", "media"), 1),
                -float(g.get("current_amount", 0)) / float(g.get("target_amount", 1))
            )
        )
        best_goal = active_goals[0]

        current = float(best_goal.get("current_amount", 0))
        target = float(best_goal.get("target_amount", 1))
        progress = (current / target * 100) if target > 0 else 0

        next_goal = DashboardGoal(
            id=best_goal["id"],
            name=best_goal["name"],
            progress_percentage=round(progress, 2),
            remaining_amount=target - current,
            is_completed=progress >= 100
        )

    goals_data = DashboardGoalsSummary(
        active_count=active_count,
        next_goal=next_goal
    )

    # ============================================
    # 4. Últimos 5 Gastos
    # ============================================
    expenses_res = supabase.table("expenses")\
        .select("id, name, amount, category, date")\
        .eq("user_id", user_id)\
        .order("date", desc=True)\
        .limit(5)\
        .execute()

    recent_expenses = []
    for e in (expenses_res.data or []):
        recent_expenses.append(DashboardRecentExpense(
            id=e["id"],
            name=e["name"],
            amount=float(e["amount"]),
            category=e["category"],
            date=e["date"]
        ))

    # ============================================
    # 5. Estado de la Sesión (Timeout)
    # ============================================
    config = get_session_config()
    timeout_minutes = config["timeout_minutes"]

    auth_header = request.headers.get("authorization", "")
    current_token = auth_header.replace("Bearer ", "") if auth_header.startswith("Bearer ") else ""
    
    session_status = await check_session_timeout(user_id, current_token)
    
    client_info = get_client_info(request)
    
    session_data = DashboardSession(
        timeout_minutes=timeout_minutes,
        minutes_remaining=session_status.get("minutes_remaining", timeout_minutes),
        show_warning=session_status.get("show_warning", False),
        device_name=client_info["device_name"]
    )

    # ============================================
    # RESPUESTA FINAL
    # ============================================
    print(f"✅ [DASHBOARD] Dashboard generado para {user_email}")
    
    return DashboardResponse(
        user=user_data,
        budget=budget_data,
        goals=goals_data,
        recent_expenses=recent_expenses,
        session=session_data
    )