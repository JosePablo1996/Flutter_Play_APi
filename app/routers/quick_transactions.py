# backend/app/routers/quick_transactions.py
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from pydantic import BaseModel
from datetime import datetime, date
from typing import Optional

from ..auth_utils import get_current_user
from ..database import get_supabase_admin

# ✅ CORREGIDO: SOLO /transactions (sin /api/v1)
router = APIRouter(prefix="/transactions", tags=["Transacciones Rápidas"])

# ============================================
# MODELOS DE DATOS
# ============================================

class QuickTransactionCreate(BaseModel):
    """Modelo para transacción rápida de 1-Tap"""
    amount: float
    category: str
    notes: Optional[str] = None
    date: Optional[date] = None

class QuickTransactionResponse(BaseModel):
    """Respuesta para transacción rápida"""
    success: bool
    transaction_id: str
    message: str
    new_balance: Optional[float] = None

# ============================================
# CATEGORÍAS RÁPIDAS PREDEFINIDAS
# ============================================

QUICK_CATEGORIES = {
    "almuerzo": {"default_amount": 5.00, "icon": "🍽️", "label": "Almuerzo"},
    "recarga": {"default_amount": 5.00, "icon": "📱", "label": "Recarga"},
    "transporte": {"default_amount": 2.00, "icon": "🚌", "label": "Transporte"},
    "cafe": {"default_amount": 3.00, "icon": "☕", "label": "Café"},
    "otros": {"default_amount": 10.00, "icon": "📦", "label": "Otros"},
}

# ============================================
# FUNCIONES AUXILIARES
# ============================================

async def log_activity(
    user_id: str,
    action: str,
    details: dict = None,
    ip_address: str = None,
    user_agent: str = None,
    status_str: str = "success"
):
    """Registrar actividad del usuario"""
    try:
        supabase_admin = get_supabase_admin()

        activity_data = {
            "user_id": user_id,
            "action": action,
            "details": details or {},
            "ip_address": ip_address,
            "user_agent": user_agent,
            "status": status_str,
            "created_at": datetime.utcnow().isoformat()
        }

        result = supabase_admin.table("activity_log").insert(activity_data).execute()
        print(f"✅ [QUICK] Actividad registrada: {action} para {user_id}")
        return result.data[0] if result.data else None
    except Exception as e:
        print(f"⚠️ [QUICK] Error registrando actividad: {str(e)}")
        return None

async def update_budget_usage(user_id: str, category: str, amount: float):
    """
    Actualiza el uso del presupuesto para la categoría.
    Esta función se ejecuta en background para no bloquear la respuesta.
    """
    try:
        supabase_admin = get_supabase_admin()

        budget_result = supabase_admin.table("user_budgets")\
            .select("*")\
            .eq("user_id", user_id)\
            .eq("category", category)\
            .execute()

        if not budget_result.data:
            print(f"ℹ️ [QUICK] No hay presupuesto para {category} - usuario {user_id}")
            return

        start_of_month = date.today().replace(day=1).isoformat()

        expenses_result = supabase_admin.table("expenses")\
            .select("amount")\
            .eq("user_id", user_id)\
            .eq("category", category)\
            .gte("date", start_of_month)\
            .execute()

        monthly_spent = sum(float(e["amount"]) for e in expenses_result.data)

        supabase_admin.table("user_budgets")\
            .update({
                "monthly_spent": monthly_spent,
                "updated_at": datetime.utcnow().isoformat()
            })\
            .eq("user_id", user_id)\
            .eq("category", category)\
            .execute()

        print(f"✅ [QUICK] Presupuesto actualizado para {category}: ${monthly_spent:.2f}")

    except Exception as e:
        print(f"⚠️ [QUICK] Error actualizando presupuesto: {str(e)}")

# ============================================
# ENDPOINT PRINCIPAL - REGISTRO RÁPIDO
# ============================================

@router.post("/quick", response_model=QuickTransactionResponse)
async def create_quick_transaction(
    transaction: QuickTransactionCreate,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user)
):
    """
    Registro ultra rápido para transacciones diarias.
    Optimizado para registrar gastos comunes en milisegundos.
    """
    user_id = current_user.get("id")
    user_email = current_user.get("email")

    print(f"⚡ [QUICK] Transacción rápida para: {user_email}")
    print(f"   Categoría: {transaction.category}")
    print(f"   Monto: ${transaction.amount:.2f}")

    if transaction.amount <= 0:
        raise HTTPException(
            status_code=400,
            detail="El monto debe ser mayor a 0"
        )

    if not transaction.category or len(transaction.category) < 2:
        raise HTTPException(
            status_code=400,
            detail="La categoría es requerida (mínimo 2 caracteres)"
        )

    expense_data = {
        "user_id": user_id,
        "name": f"Rápido: {transaction.category}",
        "amount": transaction.amount,
        "date": (transaction.date or date.today()).isoformat(),
        "category": transaction.category,
        "description": transaction.notes or f"Transacción rápida - {transaction.category}",
        "is_recurring": False,
        "created_at": datetime.utcnow().isoformat(),
        "updated_at": datetime.utcnow().isoformat()
    }

    try:
        supabase_admin = get_supabase_admin()

        response = supabase_admin.table("expenses").insert(expense_data).execute()

        if not response.data:
            raise HTTPException(
                status_code=400,
                detail="Error al registrar el gasto rápido"
            )

        result = response.data[0]
        transaction_id = result.get("id")

        print(f"✅ [QUICK] Gasto registrado: {transaction_id}")

        background_tasks.add_task(
            update_budget_usage,
            user_id=user_id,
            category=transaction.category,
            amount=transaction.amount
        )

        background_tasks.add_task(
            log_activity,
            user_id=user_id,
            action="quick_transaction",
            details={
                "category": transaction.category,
                "amount": transaction.amount,
                "transaction_id": transaction_id
            }
        )

        return QuickTransactionResponse(
            success=True,
            transaction_id=transaction_id,
            message=f"Gasto de ${transaction.amount:.2f} registrado en {transaction.category}"
        )

    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [QUICK] Error: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Error al procesar la transacción rápida: {str(e)}"
        )

# ============================================
# ENDPOINT PARA OBTENER CATEGORÍAS RÁPIDAS
# ============================================

@router.get("/quick-categories")
async def get_quick_categories(
    current_user: dict = Depends(get_current_user)
):
    """
    Obtener la lista de categorías predefinidas para transacciones rápidas.
    Retorna las categorías con sus montos por defecto e íconos.
    """
    return {
        "categories": QUICK_CATEGORIES,
        "default_category": "almuerzo",
        "default_amount": 5.00
    }

# ============================================
# ENDPOINT PARA REGISTRO RÁPIDO CON PRESET
# ============================================

@router.post("/quick-preset/{category_key}")
async def create_quick_transaction_preset(
    category_key: str,
    notes: Optional[str] = None,
    amount: Optional[float] = None,
    background_tasks: BackgroundTasks = None,
    current_user: dict = Depends(get_current_user)
):
    """
    Registro rápido con categoría predefinida.
    Usa la cantidad por defecto de la categoría si no se especifica.
    Ejemplo: POST /quick-preset/almuerzo
    """
    if category_key not in QUICK_CATEGORIES:
        raise HTTPException(
            status_code=400,
            detail=f"Categoría '{category_key}' no encontrada. Opciones: {list(QUICK_CATEGORIES.keys())}"
        )

    default_amount = QUICK_CATEGORIES[category_key]["default_amount"]
    final_amount = amount if amount is not None else default_amount

    transaction = QuickTransactionCreate(
        amount=final_amount,
        category=category_key,
        notes=notes or f"Rápido: {QUICK_CATEGORIES[category_key]['label']}"
    )

    return await create_quick_transaction(
        transaction=transaction,
        background_tasks=background_tasks,
        current_user=current_user
    )

# ============================================
# PRINT DE DEPURACIÓN AL CARGAR EL ARCHIVO
# ============================================

print(f"✅ [quick_transactions.py] Router creado con prefix: {router.prefix}")
print(f"   Rutas definidas: {len(router.routes)}")
for route in router.routes:
    if hasattr(route, 'path'):
        print(f"   - {route.path}")