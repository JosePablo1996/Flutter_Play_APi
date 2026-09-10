# backend/app/services/goal_engine.py
from datetime import datetime, date, timedelta
from typing import Dict, Any, Optional, List, Tuple
import json
import uuid

from ..database import get_supabase_client, get_supabase_admin
from ..models.goal import (
    PriorityLevel,
    GoalStatus,
    AutoSaveFrequency,
    TransactionType,
    PriorityAssignmentResponse,
    PRIORITY_WEIGHTS
)

# ============================================
# CONSTANTES
# ============================================

# Configuración de frecuencia de ahorro en días
FREQUENCY_DAYS = {
    "daily": 1,
    "weekly": 7,
    "biweekly": 14,
    "monthly": 30,
    "quarterly": 90
}

# ============================================
# CLASE PRINCIPAL - GOAL ENGINE
# ============================================

class GoalEngine:
    """
    Motor de metas de ahorro.
    Maneja la asignación automática de fondos, prioridades y ahorros programados.
    """
    
    def __init__(self, user_id: str):
        self.user_id = user_id
        self.supabase = get_supabase_client()
        self.supabase_admin = get_supabase_admin()
        self.today = date.today()
    
    # ============================================
    # MÉTODOS DE CONSULTA DE METAS
    # ============================================
    
    def get_active_goals(self) -> List[Dict[str, Any]]:
        """Obtiene todas las metas activas del usuario"""
        result = self.supabase.table("saving_goals")\
            .select("*")\
            .eq("user_id", self.user_id)\
            .eq("status", "active")\
            .order("priority", desc=False)\
            .execute()
        return result.data
    
    def get_goal(self, goal_id: str) -> Optional[Dict[str, Any]]:
        """Obtiene una meta específica"""
        result = self.supabase.table("saving_goals")\
            .select("*")\
            .eq("id", goal_id)\
            .eq("user_id", self.user_id)\
            .execute()
        return result.data[0] if result.data else None
    
    def get_goals_by_priority(self) -> Dict[str, List[Dict[str, Any]]]:
        """Obtiene metas agrupadas por prioridad"""
        goals = self.get_active_goals()
        
        grouped = {
            "alta": [],
            "media": [],
            "baja": []
        }
        
        for goal in goals:
            priority = goal.get("priority", "media")
            if priority in grouped:
                grouped[priority].append(goal)
        
        return grouped
    
    def get_priority_weight(self, priority: str) -> int:
        """Obtiene el peso numérico de una prioridad"""
        return PRIORITY_WEIGHTS.get(priority, 0)
    
    # ============================================
    # MÉTODOS DE ASIGNACIÓN PRIORITARIA
    # ============================================
    
    def assign_funds_prioritarily(
        self,
        amount: float,
        source: str = "manual",
        description: Optional[str] = None
    ) -> List[PriorityAssignmentResponse]:
        """
        Asigna fondos a las metas según su prioridad.
        Las metas de mayor prioridad reciben fondos primero.
        
        Args:
            amount: Monto total a asignar
            source: Fuente de los fondos (manual, surplus, bonus)
            description: Descripción opcional
        
        Returns:
            Lista de asignaciones realizadas
        """
        if amount <= 0:
            return []
        
        active_goals = self.get_active_goals()
        
        if not active_goals:
            return []
        
        # Ordenar metas por prioridad (alta -> media -> baja)
        sorted_goals = sorted(
            active_goals,
            key=lambda g: self.get_priority_weight(g.get("priority", "media")),
            reverse=True
        )
        
        assignments = []
        remaining_amount = amount
        
        for goal in sorted_goals:
            if remaining_amount <= 0:
                break
            
            current_amount = goal["current_amount"]
            target_amount = goal["target_amount"]
            remaining_goal = target_amount - current_amount
            
            if remaining_goal <= 0:
                continue
            
            # Calcular cuánto asignar a esta meta
            assign_amount = min(remaining_amount, remaining_goal)
            
            if assign_amount > 0:
                # Actualizar la meta
                new_amount = current_amount + assign_amount
                is_completed = new_amount >= target_amount
                
                update_data = {
                    "current_amount": new_amount,
                    "updated_at": datetime.utcnow().isoformat()
                }
                
                if is_completed:
                    update_data["status"] = "completed"
                    update_data["completed_date"] = datetime.utcnow().isoformat()
                
                result = self.supabase_admin.table("saving_goals")\
                    .update(update_data)\
                    .eq("id", goal["id"])\
                    .execute()
                
                if result.data:
                    updated_goal = result.data[0]
                    
                    # Registrar transacción
                    transaction_data = {
                        "goal_id": goal["id"],
                        "amount": assign_amount,
                        "transaction_type": source,
                        "description": description or f"Asignación prioritaria de ${assign_amount:.2f}",
                        "created_at": datetime.utcnow().isoformat()
                    }
                    
                    self.supabase_admin.table("goal_transactions").insert(transaction_data).execute()
                    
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
                    
                    # Si se completó la meta, registrar actividad
                    if is_completed:
                        self._log_goal_completed(goal["id"], goal["name"])
        
        return assignments
    
    def assign_surplus_funds(self, surplus_amount: float) -> List[PriorityAssignmentResponse]:
        """
        Asigna fondos excedentes al final del mes a las metas de mayor prioridad.
        """
        return self.assign_funds_prioritarily(
            amount=surplus_amount,
            source="surplus",
            description=f"Excedente de fin de mes: ${surplus_amount:.2f}"
        )
    
    # ============================================
    # MÉTODOS DE AHORRO AUTOMÁTICO
    # ============================================
    
    def process_auto_savings(self) -> List[Dict[str, Any]]:
        """
        Procesa los ahorros automáticos programados.
        Verifica qué metas necesitan ahorro automático y lo ejecuta.
        
        Returns:
            Lista de resultados de ahorro automático
        """
        results = []
        active_goals = self.get_active_goals()
        
        for goal in active_goals:
            auto_save_amount = goal.get("auto_save_amount")
            auto_save_frequency = goal.get("auto_save_frequency", "monthly")
            
            if not auto_save_amount or auto_save_amount <= 0:
                continue
            
            # Verificar si es momento de ahorrar
            if not self._should_auto_save(goal, auto_save_frequency):
                continue
            
            # Verificar que la meta no esté completada
            if goal["current_amount"] >= goal["target_amount"]:
                continue
            
            # Calcular cuánto ahorrar (sin exceder el objetivo)
            remaining = goal["target_amount"] - goal["current_amount"]
            save_amount = min(auto_save_amount, remaining)
            
            if save_amount <= 0:
                continue
            
            # Ejecutar el ahorro automático
            result = self._execute_auto_save(goal, save_amount)
            results.append(result)
        
        return results
    
    def _should_auto_save(self, goal: Dict[str, Any], frequency: str) -> bool:
        """Determina si es momento de ejecutar un ahorro automático"""
        # Obtener la última transacción automática
        result = self.supabase.table("goal_transactions")\
            .select("created_at")\
            .eq("goal_id", goal["id"])\
            .eq("transaction_type", "auto")\
            .order("created_at", desc=True)\
            .limit(1)\
            .execute()
        
        days_in_period = FREQUENCY_DAYS.get(frequency, 30)
        
        if not result.data:
            # Si no hay transacciones automáticas, es momento de ahorrar
            return True
        
        last_auto_date = datetime.fromisoformat(result.data[0]["created_at"])
        days_since = (datetime.utcnow() - last_auto_date).days
        
        return days_since >= days_in_period
    
    def _execute_auto_save(self, goal: Dict[str, Any], amount: float) -> Dict[str, Any]:
        """Ejecuta un ahorro automático en una meta"""
        current_amount = goal["current_amount"]
        new_amount = current_amount + amount
        is_completed = new_amount >= goal["target_amount"]
        
        update_data = {
            "current_amount": new_amount,
            "updated_at": datetime.utcnow().isoformat()
        }
        
        if is_completed:
            update_data["status"] = "completed"
            update_data["completed_date"] = datetime.utcnow().isoformat()
        
        result = self.supabase_admin.table("saving_goals")\
            .update(update_data)\
            .eq("id", goal["id"])\
            .execute()
        
        if result.data:
            updated_goal = result.data[0]
            
            # Registrar transacción automática
            transaction_data = {
                "goal_id": goal["id"],
                "amount": amount,
                "transaction_type": "auto",
                "description": f"Ahorro automático de ${amount:.2f}",
                "created_at": datetime.utcnow().isoformat()
            }
            
            self.supabase_admin.table("goal_transactions").insert(transaction_data).execute()
            
            if is_completed:
                self._log_goal_completed(goal["id"], goal["name"])
            
            return {
                "goal_id": goal["id"],
                "goal_name": goal["name"],
                "amount": amount,
                "new_balance": new_amount,
                "is_completed": is_completed,
                "remaining": goal["target_amount"] - new_amount
            }
        
        return {
            "goal_id": goal["id"],
            "goal_name": goal["name"],
            "amount": 0,
            "new_balance": current_amount,
            "is_completed": False,
            "remaining": goal["target_amount"] - current_amount,
            "error": "Error al procesar ahorro automático"
        }
    
    # ============================================
    # MÉTODOS DE VERIFICACIÓN DE METAS
    # ============================================
    
    def check_goal_completion(self, goal_id: str) -> bool:
        """Verifica si una meta ha sido completada"""
        goal = self.get_goal(goal_id)
        if not goal:
            return False
        
        if goal["status"] == "completed":
            return True
        
        if goal["current_amount"] >= goal["target_amount"]:
            # Completar la meta automáticamente
            result = self.supabase_admin.table("saving_goals")\
                .update({
                    "status": "completed",
                    "completed_date": datetime.utcnow().isoformat(),
                    "updated_at": datetime.utcnow().isoformat()
                })\
                .eq("id", goal_id)\
                .execute()
            
            if result.data:
                self._log_goal_completed(goal_id, goal["name"])
                return True
        
        return False
    
    def check_all_goals_completion(self) -> List[Dict[str, Any]]:
        """Verifica todas las metas activas y completa las que hayan alcanzado su objetivo"""
        completed_goals = []
        active_goals = self.get_active_goals()
        
        for goal in active_goals:
            if goal["current_amount"] >= goal["target_amount"]:
                self.check_goal_completion(goal["id"])
                completed_goals.append({
                    "goal_id": goal["id"],
                    "goal_name": goal["name"],
                    "completed_at": datetime.utcnow().isoformat()
                })
        
        return completed_goals
    
    # ============================================
    # MÉTODOS DE PRIORIZACIÓN Y RECOMENDACIÓN
    # ============================================
    
    def get_next_goal_to_fund(self) -> Optional[Dict[str, Any]]:
        """
        Obtiene la siguiente meta que debería recibir fondos según prioridad.
        """
        active_goals = self.get_active_goals()
        
        if not active_goals:
            return None
        
        # Filtrar metas incompletas
        incomplete_goals = [
            g for g in active_goals
            if g["current_amount"] < g["target_amount"]
        ]
        
        if not incomplete_goals:
            return None
        
        # Ordenar por prioridad (alta -> media -> baja)
        sorted_goals = sorted(
            incomplete_goals,
            key=lambda g: self.get_priority_weight(g.get("priority", "media")),
            reverse=True
        )
        
        return sorted_goals[0]
    
    def get_funding_recommendations(self) -> List[Dict[str, Any]]:
        """
        Genera recomendaciones sobre qué metas priorizar.
        """
        recommendations = []
        active_goals = self.get_active_goals()
        
        for goal in active_goals:
            if goal["current_amount"] >= goal["target_amount"]:
                continue
            
            remaining = goal["target_amount"] - goal["current_amount"]
            progress = (goal["current_amount"] / goal["target_amount"]) * 100
            
            recommendation = {
                "goal_id": goal["id"],
                "goal_name": goal["name"],
                "priority": goal.get("priority", "media"),
                "remaining": remaining,
                "progress": round(progress, 2),
                "recommendation": self._get_goal_recommendation(goal)
            }
            
            recommendations.append(recommendation)
        
        # Ordenar por prioridad
        recommendations.sort(
            key=lambda r: self.get_priority_weight(r["priority"]),
            reverse=True
        )
        
        return recommendations
    
    def _get_goal_recommendation(self, goal: Dict[str, Any]) -> str:
        """Genera una recomendación personalizada para una meta"""
        progress = (goal["current_amount"] / goal["target_amount"]) * 100
        remaining = goal["target_amount"] - goal["current_amount"]
        priority = goal.get("priority", "media")
        
        if progress >= 90:
            return f"🎯 ¡Casi completas '{goal['name']}'! Solo te faltan ${remaining:.2f}"
        elif progress >= 75:
            return f"💪 Excelente progreso en '{goal['name']}'. Te quedan ${remaining:.2f}"
        elif progress >= 50:
            return f"📈 Vas bien en '{goal['name']}'. Sigue así, te faltan ${remaining:.2f}"
        elif progress >= 25:
            return f"🌱 Buen comienzo en '{goal['name']}'. Necesitas ${remaining:.2f} para completar"
        else:
            return f"🚀 Apenas comienzas en '{goal['name']}'. Foco en acumular ${remaining:.2f}"
    
    # ============================================
    # MÉTODOS DE ESTADÍSTICAS
    # ============================================
    
    def get_goal_stats(self) -> Dict[str, Any]:
        """Obtiene estadísticas de todas las metas del usuario"""
        goals = self.get_active_goals()
        
        total_saved = sum(g["current_amount"] for g in goals)
        total_target = sum(g["target_amount"] for g in goals)
        
        completed_goals = sum(1 for g in goals if g["status"] == "completed")
        active_goals = sum(1 for g in goals if g["status"] == "active")
        
        # Agrupar por prioridad
        by_priority = {
            "alta": 0,
            "media": 0,
            "baja": 0
        }
        for goal in goals:
            priority = goal.get("priority", "media")
            if priority in by_priority:
                by_priority[priority] += 1
        
        return {
            "total_goals": len(goals),
            "active_goals": active_goals,
            "completed_goals": completed_goals,
            "total_saved": round(total_saved, 2),
            "total_target": round(total_target, 2),
            "overall_progress": round((total_saved / total_target * 100) if total_target > 0 else 0, 2),
            "by_priority": by_priority,
            "recommendations": self.get_funding_recommendations()
        }
    
    # ============================================
    # MÉTODOS DE UTILIDAD
    # ============================================
    
    def _log_goal_completed(self, goal_id: str, goal_name: str):
        """Registra la finalización de una meta"""
        try:
            # Registrar en activity_log
            activity_data = {
                "user_id": self.user_id,
                "action": "goal_completed",
                "details": {
                    "goal_id": goal_id,
                    "goal_name": goal_name,
                    "completed_at": datetime.utcnow().isoformat()
                },
                "status": "success",
                "created_at": datetime.utcnow().isoformat()
            }
            
            self.supabase_admin.table("activity_log").insert(activity_data).execute()
            
            # Crear notificación
            notification_data = {
                "user_id": self.user_id,
                "type": "goal_completed",
                "title": "🎉 ¡Meta completada!",
                "message": f"Has completado tu meta '{goal_name}'",
                "data": {"goal_id": goal_id, "goal_name": goal_name},
                "read": False,
                "created_at": datetime.utcnow().isoformat()
            }
            
            self.supabase_admin.table("notifications").insert(notification_data).execute()
            
        except Exception as e:
            print(f"⚠️ [GoalEngine] Error registrando finalización: {str(e)}")


# ============================================
# FUNCIÓN DE FÁBRICA
# ============================================

def get_goal_engine(user_id: str) -> GoalEngine:
    """Fábrica para crear instancias de GoalEngine"""
    return GoalEngine(user_id)