# backend/app/services/budget_tracker.py
from datetime import datetime, date, timedelta
from typing import Dict, Any, Optional, List, Tuple
from enum import Enum
import json

from ..database import get_supabase_client, get_supabase_admin

# ============================================
# ENUMS Y CONSTANTES
# ============================================

class BudgetStatus(str, Enum):
    """Estado del presupuesto (semáforo)"""
    GREEN = "green"      # Menos del 70% consumido
    YELLOW = "yellow"    # 70-85% consumido
    RED = "red"          # Más del 85% consumido o excedido

class BudgetPeriod(str, Enum):
    """Período del presupuesto"""
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    YEARLY = "yearly"

# Umbrales para alertas
ALERT_THRESHOLDS = {
    "warning": 0.70,   # 70% - Alerta amarilla
    "danger": 0.85,    # 85% - Alerta roja
    "exceeded": 1.0    # 100% - Excedido
}

# Presupuestos por defecto (categorías esenciales)
DEFAULT_BUDGETS = {
    "almuerzo": {
        "monthly": 100.0,
        "daily": 5.0,
        "icon": "🍽️",
        "label": "Almuerzos",
        "priority": "high"
    },
    "recarga": {
        "monthly": 20.0,
        "daily": 5.0,
        "icon": "📱",
        "label": "Recargas",
        "priority": "medium"
    },
    "transporte": {
        "monthly": 40.0,
        "daily": 2.0,
        "icon": "🚌",
        "label": "Transporte",
        "priority": "medium"
    },
    "cafe": {
        "monthly": 30.0,
        "daily": 3.0,
        "icon": "☕",
        "label": "Café",
        "priority": "low"
    }
}

# ============================================
# CLASE PRINCIPAL - BUDGET TRACKER
# ============================================

class BudgetTracker:
    """
    Servicio para el seguimiento de presupuestos.
    Maneja cálculos de gastos, alertas y estados de semáforo.
    """
    
    def __init__(self, user_id: str):
        self.user_id = user_id
        self.supabase = get_supabase_client()
        self.supabase_admin = get_supabase_admin()
        self.today = date.today()
    
    # ============================================
    # MÉTODOS DE CÁLCULO DE GASTOS
    # ============================================
    
    def get_category_spent(self, category: str) -> Dict[str, float]:
        """
        Calcula el gasto diario y mensual para una categoría.
        
        Returns:
            Dict con daily_spent, monthly_spent, weekly_spent
        """
        today = self.today
        start_of_month = today.replace(day=1)
        start_of_week = today - timedelta(days=today.weekday())
        
        # Gasto del día
        daily_result = self.supabase.table("expenses")\
            .select("amount")\
            .eq("user_id", self.user_id)\
            .eq("category", category)\
            .gte("date", today.isoformat())\
            .execute()
        daily_spent = sum(float(e["amount"]) for e in daily_result.data)
        
        # Gasto de la semana
        weekly_result = self.supabase.table("expenses")\
            .select("amount")\
            .eq("user_id", self.user_id)\
            .eq("category", category)\
            .gte("date", start_of_week.isoformat())\
            .execute()
        weekly_spent = sum(float(e["amount"]) for e in weekly_result.data)
        
        # Gasto del mes
        monthly_result = self.supabase.table("expenses")\
            .select("amount")\
            .eq("user_id", self.user_id)\
            .eq("category", category)\
            .gte("date", start_of_month.isoformat())\
            .execute()
        monthly_spent = sum(float(e["amount"]) for e in monthly_result.data)
        
        return {
            "daily_spent": daily_spent,
            "weekly_spent": weekly_spent,
            "monthly_spent": monthly_spent
        }
    
    def get_all_categories_spent(self) -> Dict[str, Dict[str, float]]:
        """Calcula el gasto para todas las categorías del usuario"""
        # Obtener todas las categorías únicas de los gastos
        result = self.supabase.table("expenses")\
            .select("category")\
            .eq("user_id", self.user_id)\
            .execute()
        
        categories = list(set(e["category"] for e in result.data))
        
        spent_data = {}
        for category in categories:
            spent_data[category] = self.get_category_spent(category)
        
        return spent_data
    
    # ============================================
    # MÉTODOS DE PRESUPUESTO
    # ============================================
    
    def get_user_budget(self, category: str) -> Optional[Dict[str, Any]]:
        """Obtiene el presupuesto del usuario para una categoría"""
        result = self.supabase.table("user_budgets")\
            .select("*")\
            .eq("user_id", self.user_id)\
            .eq("category", category)\
            .execute()
        
        if result.data:
            return result.data[0]
        return None
    
    def get_all_user_budgets(self) -> List[Dict[str, Any]]:
        """Obtiene todos los presupuestos del usuario"""
        result = self.supabase.table("user_budgets")\
            .select("*")\
            .eq("user_id", self.user_id)\
            .execute()
        return result.data
    
    def get_default_budget(self, category: str) -> Optional[Dict[str, Any]]:
        """Obtiene el presupuesto por defecto para una categoría"""
        return DEFAULT_BUDGETS.get(category)
    
    def get_or_create_budget(self, category: str) -> Dict[str, Any]:
        """Obtiene el presupuesto o crea uno por defecto si no existe"""
        budget = self.get_user_budget(category)
        
        if not budget:
            default = self.get_default_budget(category)
            if default:
                # Crear presupuesto por defecto
                budget_data = {
                    "user_id": self.user_id,
                    "category": category,
                    "daily_budget": default["daily"],
                    "monthly_budget": default["monthly"],
                    "icon": default["icon"],
                    "period": "monthly",
                    "created_at": datetime.utcnow().isoformat(),
                    "updated_at": datetime.utcnow().isoformat()
                }
                result = self.supabase_admin.table("user_budgets")\
                    .insert(budget_data)\
                    .execute()
                if result.data:
                    budget = result.data[0]
        
        return budget
    
    # ============================================
    # MÉTODOS DE CÁLCULO DE ESTADO
    # ============================================
    
    def calculate_budget_status(
        self,
        spent: float,
        budget: float,
        period: str = "monthly"
    ) -> Dict[str, Any]:
        """
        Calcula el estado del presupuesto (semáforo).
        
        Args:
            spent: Gasto actual
            budget: Límite del presupuesto
            period: Período (daily, weekly, monthly)
        
        Returns:
            Dict con status, percentage, message, remaining
        """
        if budget <= 0:
            return {
                "status": BudgetStatus.GREEN.value,
                "percentage": 0,
                "message": "Presupuesto no configurado",
                "remaining": 0,
                "is_exceeded": False,
                "is_near_limit": False
            }
        
        percentage = (spent / budget) * 100
        remaining = budget - spent
        
        if percentage >= 100:
            status = BudgetStatus.RED.value
            message = "🔴 ¡Excedido! Riesgo para tus metas"
            is_exceeded = True
            is_near_limit = False
        elif percentage >= 85:
            status = BudgetStatus.RED.value
            message = "🔴 Cerca del límite, ¡cuidado!"
            is_exceeded = False
            is_near_limit = True
        elif percentage >= 70:
            status = BudgetStatus.YELLOW.value
            message = "🟡 Cuidado, te estás acercando al límite"
            is_exceeded = False
            is_near_limit = True
        else:
            status = BudgetStatus.GREEN.value
            message = "🟢 Todo en orden, sigue así"
            is_exceeded = False
            is_near_limit = False
        
        return {
            "status": status,
            "percentage": round(min(percentage, 100), 2),
            "message": message,
            "remaining": round(remaining, 2),
            "is_exceeded": is_exceeded,
            "is_near_limit": is_near_limit
        }
    
    def get_category_status(self, category: str) -> Dict[str, Any]:
        """
        Obtiene el estado completo de una categoría (semáforo incluido).
        """
        # Obtener presupuesto del usuario o usar default
        budget = self.get_or_create_budget(category)
        
        if not budget:
            return {
                "category": category,
                "icon": "📦",
                "exists": False,
                "message": "No hay presupuesto configurado"
            }
        
        monthly_budget = float(budget.get("monthly_budget", 0))
        daily_budget = float(budget.get("daily_budget", 0))
        icon = budget.get("icon", "📦")
        
        # Calcular gastos
        spent = self.get_category_spent(category)
        
        # Calcular estados
        daily_status = self.calculate_budget_status(
            spent["daily_spent"],
            daily_budget,
            "daily"
        )
        monthly_status = self.calculate_budget_status(
            spent["monthly_spent"],
            monthly_budget,
            "monthly"
        )
        
        # Determinar estado general (el más crítico)
        if monthly_status["is_exceeded"] or daily_status["is_exceeded"]:
            general_status = BudgetStatus.RED.value
            message = "🔴 ¡Excedido! Riesgo para tus metas"
        elif monthly_status["is_near_limit"] or daily_status["is_near_limit"]:
            general_status = BudgetStatus.YELLOW.value
            message = "🟡 Cuidado, cerca del límite"
        else:
            general_status = BudgetStatus.GREEN.value
            message = "🟢 Todo en orden"
        
        return {
            "category": category,
            "icon": icon,
            "exists": True,
            "status": general_status,
            "message": message,
            "daily": {
                "budget": round(daily_budget, 2),
                "spent": round(spent["daily_spent"], 2),
                "remaining": round(daily_budget - spent["daily_spent"], 2),
                "percentage": daily_status["percentage"],
                "status": daily_status["status"]
            },
            "monthly": {
                "budget": round(monthly_budget, 2),
                "spent": round(spent["monthly_spent"], 2),
                "remaining": round(monthly_budget - spent["monthly_spent"], 2),
                "percentage": monthly_status["percentage"],
                "status": monthly_status["status"]
            },
            "is_exceeded": monthly_status["is_exceeded"] or daily_status["is_exceeded"],
            "is_near_limit": monthly_status["is_near_limit"] or daily_status["is_near_limit"]
        }
    
    def get_all_categories_status(self) -> List[Dict[str, Any]]:
        """Obtiene el estado de todas las categorías del usuario"""
        budgets = self.get_all_user_budgets()
        
        if not budgets:
            # Crear presupuestos por defecto
            for category, config in DEFAULT_BUDGETS.items():
                self.get_or_create_budget(category)
            budgets = self.get_all_user_budgets()
        
        statuses = []
        for budget in budgets:
            status = self.get_category_status(budget["category"])
            statuses.append(status)
        
        return statuses
    
    # ============================================
    # MÉTODOS DE PROYECCIÓN
    # ============================================
    
    def calculate_projection(
        self,
        category: str,
        days_ahead: int = 30
    ) -> Dict[str, Any]:
        """
        Calcula la proyección de gasto para una categoría.
        
        Args:
            category: Categoría a proyectar
            days_ahead: Días a proyectar
        
        Returns:
            Dict con proyección diaria, semanal y mensual
        """
        # Obtener gastos históricos (últimos 30 días)
        start_date = self.today - timedelta(days=30)
        result = self.supabase.table("expenses")\
            .select("amount, date")\
            .eq("user_id", self.user_id)\
            .eq("category", category)\
            .gte("date", start_date.isoformat())\
            .execute()
        
        expenses = result.data
        
        if not expenses:
            return {
                "category": category,
                "has_data": False,
                "message": "No hay datos históricos para esta categoría"
            }
        
        # Calcular promedio diario
        total_spent = sum(float(e["amount"]) for e in expenses)
        daily_avg = total_spent / 30
        
        # Obtener presupuesto
        budget = self.get_or_create_budget(category)
        monthly_budget = float(budget.get("monthly_budget", 0)) if budget else 0
        
        # Proyectar gasto
        projected_spent = daily_avg * days_ahead
        
        return {
            "category": category,
            "has_data": True,
            "daily_average": round(daily_avg, 2),
            "days_analyzed": 30,
            "projected_days": days_ahead,
            "projected_spent": round(projected_spent, 2),
            "monthly_budget": round(monthly_budget, 2),
            "will_exceed": projected_spent > monthly_budget if monthly_budget > 0 else False,
            "remaining_days": days_ahead,
            "recommendation": self._get_recommendation(daily_avg, monthly_budget)
        }
    
    def _get_recommendation(self, daily_avg: float, monthly_budget: float) -> str:
        """Genera una recomendación basada en el promedio diario"""
        if monthly_budget <= 0:
            return "Configura un presupuesto mensual para esta categoría"
        
        days_in_month = 30
        projected_monthly = daily_avg * days_in_month
        
        if projected_monthly > monthly_budget:
            excess = projected_monthly - monthly_budget
            return f"⚠️ Estás gastando ${excess:.2f} por encima de tu presupuesto. Intenta reducir ${(excess / days_in_month):.2f} por día"
        else:
            remaining = monthly_budget - projected_monthly
            return f"✅ Vas bien. Te sobran ${remaining:.2f} para el resto del mes"
    
    # ============================================
    # MÉTODOS DE ALERTAS
    # ============================================
    
    def check_alerts(self) -> List[Dict[str, Any]]:
        """
        Verifica todas las categorías y genera alertas cuando sea necesario.
        
        Returns:
            Lista de alertas con categoría, mensaje y nivel
        """
        alerts = []
        categories_status = self.get_all_categories_status()
        
        for status in categories_status:
            if status.get("is_exceeded", False):
                alerts.append({
                    "category": status["category"],
                    "icon": status.get("icon", "📦"),
                    "level": "danger",
                    "message": f"⚠️ ¡Has excedido tu presupuesto de {status['category']}!",
                    "details": status
                })
            elif status.get("is_near_limit", False):
                alerts.append({
                    "category": status["category"],
                    "icon": status.get("icon", "📦"),
                    "level": "warning",
                    "message": f"⚠️ Estás cerca del límite en {status['category']} ({status['monthly']['percentage']}%)",
                    "details": status
                })
        
        return alerts
    
    # ============================================
    # MÉTODOS DE ACTUALIZACIÓN
    # ============================================
    
    def update_budget_usage(self, category: str, amount: float) -> bool:
        """
        Actualiza el uso del presupuesto para una categoría.
        Este método se llama después de cada transacción.
        """
        try:
            # Obtener el presupuesto actual
            budget = self.get_or_create_budget(category)
            if not budget:
                return False
            
            # Calcular el nuevo gasto
            spent = self.get_category_spent(category)
            monthly_spent = spent["monthly_spent"]
            
            # Actualizar el gasto en la tabla de presupuestos
            self.supabase_admin.table("user_budgets")\
                .update({
                    "monthly_spent": monthly_spent,
                    "updated_at": datetime.utcnow().isoformat()
                })\
                .eq("user_id", self.user_id)\
                .eq("category", category)\
                .execute()
            
            return True
        except Exception as e:
            print(f"⚠️ [BudgetTracker] Error actualizando presupuesto: {str(e)}")
            return False
    
    # ============================================
    # MÉTODOS DE ESTADÍSTICAS
    # ============================================
    
    def get_summary(self) -> Dict[str, Any]:
        """
        Obtiene un resumen completo de todos los presupuestos del usuario.
        """
        categories_status = self.get_all_categories_status()
        
        total_budget = 0
        total_spent = 0
        total_remaining = 0
        alert_count = 0
        exceeded_count = 0
        
        for status in categories_status:
            if status.get("exists", False):
                monthly = status.get("monthly", {})
                total_budget += monthly.get("budget", 0)
                total_spent += monthly.get("spent", 0)
                total_remaining += monthly.get("remaining", 0)
                
                if status.get("is_exceeded", False):
                    exceeded_count += 1
                elif status.get("is_near_limit", False):
                    alert_count += 1
        
        # Calcular porcentaje promedio
        avg_percentage = 0
        if total_budget > 0:
            avg_percentage = (total_spent / total_budget) * 100
        
        return {
            "total_budget": round(total_budget, 2),
            "total_spent": round(total_spent, 2),
            "total_remaining": round(total_remaining, 2),
            "average_percentage": round(min(avg_percentage, 100), 2),
            "categories_count": len(categories_status),
            "exceeded_count": exceeded_count,
            "alert_count": alert_count,
            "status": "danger" if exceeded_count > 0 else "warning" if alert_count > 0 else "success",
            "categories": categories_status
        }
    
    # ============================================
    # MÉTODOS DE UTILIDAD
    # ============================================
    
    def get_category_icon(self, category: str) -> str:
        """Obtiene el icono de una categoría"""
        budget = self.get_user_budget(category)
        if budget:
            return budget.get("icon", "📦")
        default = self.get_default_budget(category)
        return default["icon"] if default else "📦"
    
    def get_category_label(self, category: str) -> str:
        """Obtiene la etiqueta de una categoría"""
        default = self.get_default_budget(category)
        return default["label"] if default else category.capitalize()
    
    def is_budget_exceeded(self, category: str) -> bool:
        """Verifica si una categoría ha excedido su presupuesto"""
        status = self.get_category_status(category)
        return status.get("is_exceeded", False)
    
    def get_exceeded_categories(self) -> List[str]:
        """Obtiene las categorías que han excedido su presupuesto"""
        statuses = self.get_all_categories_status()
        return [
            s["category"] for s in statuses
            if s.get("is_exceeded", False)
        ]
    
    def get_near_limit_categories(self) -> List[str]:
        """Obtiene las categorías que están cerca del límite"""
        statuses = self.get_all_categories_status()
        return [
            s["category"] for s in statuses
            if s.get("is_near_limit", False) and not s.get("is_exceeded", False)
        ]


# ============================================
# FUNCIÓN DE FÁBRICA
# ============================================

def get_budget_tracker(user_id: str) -> BudgetTracker:
    """Fábrica para crear instancias de BudgetTracker"""
    return BudgetTracker(user_id)