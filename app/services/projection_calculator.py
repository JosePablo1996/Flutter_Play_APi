# backend/app/services/projection_calculator.py
from datetime import datetime, date, timedelta
from typing import Dict, Any, Optional, List, Tuple
from dataclasses import dataclass
import math

# ============================================
# DATACLASSES
# ============================================

@dataclass
class ProjectionResult:
    """Resultado de una proyección temporal"""
    estimated_completion_date: Optional[str]
    days_remaining: Optional[int]
    months_remaining: Optional[float]
    savings_rate: float
    daily_savings_needed: float
    monthly_savings_needed: float
    weekly_savings_needed: float
    is_on_track: bool
    confidence_level: str  # high, medium, low
    recommendation: str

@dataclass
class TrendAnalysis:
    """Análisis de tendencia de ahorro"""
    current_rate: float
    average_rate: float
    trend: str  # increasing, decreasing, stable
    volatility: float
    projected_completion_date: Optional[str]
    progress_acceleration: float
    recommendation: str

@dataclass
class ScenarioResult:
    """Resultado de una simulación de escenario"""
    original_projection: ProjectionResult
    new_projection: ProjectionResult
    days_saved: int
    days_lost: int
    savings_change: float
    recommendation: str

# ============================================
# CLASE PRINCIPAL - PROJECTION CALCULATOR
# ============================================

class ProjectionCalculator:
    """
    Calculadora de proyecciones temporales para metas de ahorro.
    Analiza tendencias de ahorro y simula diferentes escenarios.
    """
    
    def __init__(self, user_id: str):
        self.user_id = user_id
        self.supabase = None  # Inicializado bajo demanda
    
    def _get_supabase(self):
        """Obtiene el cliente de Supabase (inicialización tardía)"""
        if self.supabase is None:
            from ..database import get_supabase_client
            self.supabase = get_supabase_client()
        return self.supabase
    
    # ============================================
    # MÉTODOS DE PROYECCIÓN PRINCIPAL
    # ============================================
    
    def calculate_projection(
        self,
        current_amount: float,
        target_amount: float,
        auto_save_amount: Optional[float] = None,
        auto_save_frequency: Optional[str] = "monthly",
        historical_transactions: Optional[List[Dict[str, Any]]] = None
    ) -> ProjectionResult:
        """
        Calcula la proyección temporal para una meta.
        
        Args:
            current_amount: Saldo actual
            target_amount: Monto objetivo
            auto_save_amount: Monto de ahorro automático
            auto_save_frequency: Frecuencia del ahorro automático
            historical_transactions: Transacciones históricas para análisis de tendencia
        
        Returns:
            ProjectionResult con fecha estimada y métricas
        """
        remaining = target_amount - current_amount
        
        # Si ya está completada
        if remaining <= 0:
            return ProjectionResult(
                estimated_completion_date=datetime.utcnow().isoformat(),
                days_remaining=0,
                months_remaining=0,
                savings_rate=0,
                daily_savings_needed=0,
                monthly_savings_needed=0,
                weekly_savings_needed=0,
                is_on_track=True,
                confidence_level="high",
                recommendation="🎉 ¡Meta completada!"
            )
        
        # Calcular tasa de ahorro actual (si hay historial)
        savings_rate = self._calculate_savings_rate(historical_transactions)
        
        # Si hay ahorro automático configurado, usarlo
        if auto_save_amount and auto_save_amount > 0:
            frequency_days = self._get_frequency_days(auto_save_frequency or "monthly")
            auto_savings_rate = auto_save_amount / frequency_days
            
            # Usar el mayor entre la tasa actual y la automática
            effective_rate = max(savings_rate, auto_savings_rate)
        else:
            effective_rate = savings_rate
        
        # Si no hay tasa efectiva, calcular la necesaria
        if effective_rate <= 0:
            # Asumir meta en 6 meses por defecto
            days_needed = 180
            daily_needed = remaining / days_needed
            
            return ProjectionResult(
                estimated_completion_date=(datetime.utcnow() + timedelta(days=days_needed)).isoformat(),
                days_remaining=days_needed,
                months_remaining=6.0,
                savings_rate=0,
                daily_savings_needed=round(daily_needed, 2),
                monthly_savings_needed=round(daily_needed * 30, 2),
                weekly_savings_needed=round(daily_needed * 7, 2),
                is_on_track=False,
                confidence_level="low",
                recommendation=self._get_recommendation(remaining, daily_needed, 0)
            )
        
        # Calcular días necesarios
        days_needed = math.ceil(remaining / effective_rate)
        months_needed = days_needed / 30
        
        estimated_date = datetime.utcnow() + timedelta(days=days_needed)
        is_on_track = days_needed <= 180  # Menos de 6 meses es buen ritmo
        
        # Calcular necesidades diarias/mensuales/semanales
        daily_needed = remaining / 180 if remaining > 0 else 0  # Por defecto 6 meses
        monthly_needed = remaining / 6 if remaining > 0 else 0
        weekly_needed = remaining / 26 if remaining > 0 else 0
        
        # Determinar nivel de confianza
        confidence_level = self._calculate_confidence_level(
            has_auto_save=bool(auto_save_amount and auto_save_amount > 0),
            has_history=bool(historical_transactions and len(historical_transactions) > 0),
            days_needed=days_needed
        )
        
        return ProjectionResult(
            estimated_completion_date=estimated_date.isoformat(),
            days_remaining=days_needed,
            months_remaining=round(months_needed, 1),
            savings_rate=round(effective_rate, 2),
            daily_savings_needed=round(daily_needed, 2),
            monthly_savings_needed=round(monthly_needed, 2),
            weekly_savings_needed=round(weekly_needed, 2),
            is_on_track=is_on_track,
            confidence_level=confidence_level,
            recommendation=self._get_recommendation(remaining, daily_needed, effective_rate)
        )
    
    # ============================================
    # MÉTODOS DE ANÁLISIS DE TENDENCIA
    # ============================================
    
    def analyze_trend(
        self,
        goal_id: str,
        days_back: int = 90
    ) -> TrendAnalysis:
        """
        Analiza la tendencia de ahorro para una meta.
        
        Args:
            goal_id: ID de la meta
            days_back: Días a analizar
        
        Returns:
            TrendAnalysis con tendencia y recomendaciones
        """
        supabase = self._get_supabase()
        
        # Obtener transacciones de los últimos días
        start_date = datetime.utcnow() - timedelta(days=days_back)
        
        result = supabase.table("goal_transactions")\
            .select("amount, created_at")\
            .eq("goal_id", goal_id)\
            .gte("created_at", start_date.isoformat())\
            .order("created_at", asc=True)\
            .execute()
        
        transactions = result.data
        
        if not transactions or len(transactions) < 3:
            return TrendAnalysis(
                current_rate=0,
                average_rate=0,
                trend="stable",
                volatility=0,
                projected_completion_date=None,
                progress_acceleration=0,
                recommendation="📊 No hay suficientes datos para analizar tendencia. Comienza a ahorrar regularmente."
            )
        
        # Calcular tasas por período
        rates = []
        for i in range(1, len(transactions)):
            prev = datetime.fromisoformat(transactions[i-1]["created_at"])
            curr = datetime.fromisoformat(transactions[i]["created_at"])
            days_diff = (curr - prev).days
            if days_diff > 0:
                rate = transactions[i]["amount"] / days_diff
                rates.append(rate)
        
        if not rates:
            return TrendAnalysis(
                current_rate=0,
                average_rate=0,
                trend="stable",
                volatility=0,
                projected_completion_date=None,
                progress_acceleration=0,
                recommendation="📊 Datos insuficientes para análisis de tendencia."
            )
        
        # Calcular estadísticas
        current_rate = rates[-1] if rates else 0
        average_rate = sum(rates) / len(rates) if rates else 0
        
        # Calcular volatilidad
        volatility = self._calculate_volatility(rates)
        
        # Determinar tendencia
        trend = self._determine_trend(rates)
        
        # Calcular aceleración del progreso
        progress_acceleration = self._calculate_acceleration(rates)
        
        # Proyectar fecha de finalización basada en la tendencia
        projected_date = self._project_from_trend(current_rate, transactions)
        
        return TrendAnalysis(
            current_rate=round(current_rate, 2),
            average_rate=round(average_rate, 2),
            trend=trend,
            volatility=round(volatility, 2),
            projected_completion_date=projected_date,
            progress_acceleration=round(progress_acceleration, 2),
            recommendation=self._get_trend_recommendation(trend, current_rate, average_rate)
        )
    
    # ============================================
    # MÉTODOS DE SIMULACIÓN DE ESCENARIOS
    # ============================================
    
    def simulate_scenario(
        self,
        goal_id: str,
        current_amount: float,
        target_amount: float,
        scenario: Dict[str, Any]
    ) -> ScenarioResult:
        """
        Simula un escenario "Qué pasaría si...".
        
        Args:
            goal_id: ID de la meta
            current_amount: Saldo actual
            target_amount: Monto objetivo
            scenario: Escenario a simular
                - add_auto_save: Añadir ahorro automático
                - increase_savings: Aumentar ahorro en X%
                - decrease_savings: Disminuir ahorro en X%
                - one_time_deposit: Depósito único
        
        Returns:
            ScenarioResult con comparación entre original y nuevo escenario
        """
        # Obtener configuración actual
        supabase = self._get_supabase()
        goal_result = supabase.table("saving_goals")\
            .select("*")\
            .eq("id", goal_id)\
            .execute()
        
        if not goal_result.data:
            raise ValueError(f"Meta {goal_id} no encontrada")
        
        goal = goal_result.data[0]
        
        # Proyección original
        original_projection = self.calculate_projection(
            current_amount=current_amount,
            target_amount=target_amount,
            auto_save_amount=goal.get("auto_save_amount"),
            auto_save_frequency=goal.get("auto_save_frequency", "monthly")
        )
        
        # Aplicar cambios del escenario
        new_auto_save = goal.get("auto_save_amount", 0)
        new_current = current_amount
        
        if scenario.get("add_auto_save"):
            new_auto_save = scenario["add_auto_save"]
        elif scenario.get("increase_savings"):
            increase_pct = scenario["increase_savings"] / 100
            new_auto_save = new_auto_save * (1 + increase_pct) if new_auto_save > 0 else 0
        elif scenario.get("decrease_savings"):
            decrease_pct = scenario["decrease_savings"] / 100
            new_auto_save = new_auto_save * (1 - decrease_pct) if new_auto_save > 0 else 0
        
        if scenario.get("one_time_deposit"):
            new_current = current_amount + scenario["one_time_deposit"]
        
        # Nueva proyección
        new_projection = self.calculate_projection(
            current_amount=new_current,
            target_amount=target_amount,
            auto_save_amount=new_auto_save if new_auto_save > 0 else None,
            auto_save_frequency=goal.get("auto_save_frequency", "monthly")
        )
        
        # Calcular diferencia
        days_saved = 0
        days_lost = 0
        savings_change = 0
        
        if original_projection.days_remaining and new_projection.days_remaining:
            diff = original_projection.days_remaining - new_projection.days_remaining
            if diff > 0:
                days_saved = diff
            else:
                days_lost = abs(diff)
        
        if new_auto_save != goal.get("auto_save_amount", 0):
            savings_change = new_auto_save - goal.get("auto_save_amount", 0)
        
        # Generar recomendación
        recommendation = self._get_scenario_recommendation(
            days_saved=days_saved,
            days_lost=days_lost,
            savings_change=savings_change,
            is_completed=new_projection.days_remaining == 0
        )
        
        return ScenarioResult(
            original_projection=original_projection,
            new_projection=new_projection,
            days_saved=days_saved,
            days_lost=days_lost,
            savings_change=round(savings_change, 2),
            recommendation=recommendation
        )
    
    # ============================================
    # MÉTODOS DE UTILIDAD
    # ============================================
    
    def _calculate_savings_rate(self, transactions: Optional[List[Dict[str, Any]]]) -> float:
        """Calcula la tasa de ahorro promedio diaria"""
        if not transactions or len(transactions) < 2:
            return 0
        
        # Ordenar por fecha
        sorted_txs = sorted(transactions, key=lambda t: t["created_at"])
        
        if len(sorted_txs) < 2:
            return 0
        
        # Calcular días entre primera y última transacción
        first_date = datetime.fromisoformat(sorted_txs[0]["created_at"])
        last_date = datetime.fromisoformat(sorted_txs[-1]["created_at"])
        days_diff = (last_date - first_date).days
        
        if days_diff <= 0:
            return 0
        
        # Sumar montos (excluyendo el último, que es el actual)
        total = sum(float(t["amount"]) for t in sorted_txs[:-1])
        
        return total / days_diff if days_diff > 0 else 0
    
    def _get_frequency_days(self, frequency: str) -> int:
        """Obtiene el número de días para una frecuencia"""
        frequency_map = {
            "daily": 1,
            "weekly": 7,
            "biweekly": 14,
            "monthly": 30,
            "quarterly": 90
        }
        return frequency_map.get(frequency, 30)
    
    def _calculate_volatility(self, rates: List[float]) -> float:
        """Calcula la volatilidad de las tasas de ahorro"""
        if len(rates) < 2:
            return 0
        
        mean = sum(rates) / len(rates)
        variance = sum((r - mean) ** 2 for r in rates) / len(rates)
        return math.sqrt(variance)
    
    def _determine_trend(self, rates: List[float]) -> str:
        """Determina la tendencia de las tasas de ahorro"""
        if len(rates) < 3:
            return "stable"
        
        # Calcular tendencia usando regresión lineal simple
        n = len(rates)
        x = list(range(n))
        x_mean = sum(x) / n
        y_mean = sum(rates) / n
        
        numerator = sum((x[i] - x_mean) * (rates[i] - y_mean) for i in range(n))
        denominator = sum((x[i] - x_mean) ** 2 for i in range(n))
        
        if denominator == 0:
            return "stable"
        
        slope = numerator / denominator
        
        if slope > 0.05:
            return "increasing"
        elif slope < -0.05:
            return "decreasing"
        else:
            return "stable"
    
    def _calculate_acceleration(self, rates: List[float]) -> float:
        """Calcula la aceleración del progreso"""
        if len(rates) < 3:
            return 0
        
        # Dividir en dos mitades
        half = len(rates) // 2
        first_half = rates[:half]
        second_half = rates[half:]
        
        avg_first = sum(first_half) / len(first_half) if first_half else 0
        avg_second = sum(second_half) / len(second_half) if second_half else 0
        
        return avg_second - avg_first
    
    def _project_from_trend(self, current_rate: float, transactions: List[Dict[str, Any]]) -> Optional[str]:
        """Proyecta fecha de finalización basada en la tendencia"""
        if current_rate <= 0 or not transactions:
            return None
        
        last_tx = transactions[-1]
        last_date = datetime.fromisoformat(last_tx["created_at"])
        
        # Obtener saldo actual de la meta
        # Esto debería venir de la meta, no de las transacciones
        # Por ahora, retornamos None
        return None
    
    def _calculate_confidence_level(self, has_auto_save: bool, has_history: bool, days_needed: int) -> str:
        """Calcula el nivel de confianza de la proyección"""
        if has_auto_save and has_history:
            return "high"
        elif has_auto_save or has_history:
            return "medium"
        else:
            return "low"
    
    def _get_recommendation(self, remaining: float, daily_needed: float, current_rate: float) -> str:
        """Genera una recomendación basada en la proyección"""
        if remaining <= 0:
            return "🎉 ¡Meta completada!"
        
        if current_rate >= daily_needed:
            return f"✅ Vas bien. Ahorrando ${current_rate:.2f} diarios, completarás la meta en el tiempo estimado."
        elif current_rate > 0:
            daily_gap = daily_needed - current_rate
            return f"⚠️ Necesitas aumentar tu ahorro diario en ${daily_gap:.2f} para alcanzar tu meta a tiempo."
        else:
            return f"💡 Comienza a ahorrar ${daily_needed:.2f} diarios para alcanzar tu meta en 6 meses."
    
    def _get_trend_recommendation(self, trend: str, current_rate: float, average_rate: float) -> str:
        """Genera una recomendación basada en la tendencia"""
        if trend == "increasing":
            return "📈 ¡Excelente! Tu tendencia de ahorro es creciente. Sigue así."
        elif trend == "decreasing":
            return "📉 Tu tendencia de ahorro está disminuyendo. Revisa tus hábitos de ahorro."
        else:
            if current_rate >= average_rate:
                return "📊 Tu tendencia es estable y estás ahorrando consistentemente."
            else:
                return "📊 Tu tendencia es estable pero podrías aumentar tu ahorro."
    
    def _get_scenario_recommendation(self, days_saved: int, days_lost: int, savings_change: float, is_completed: bool) -> str:
        """Genera una recomendación para un escenario simulado"""
        if is_completed:
            return "🎉 ¡Con este escenario completarías tu meta inmediatamente!"
        
        if days_saved > 0:
            if days_saved > 30:
                return f"🚀 ¡Excelente! Ahorrarías {days_saved} días (más de un mes). Considera implementar este cambio."
            else:
                return f"✨ Ahorrarías {days_saved} días. Cada día cuenta, ¡adelante!"
        elif days_lost > 0:
            if days_lost > 30:
                return f"⚠️ Este escenario retrasaría tu meta {days_lost} días (más de un mes). Evalúa otras opciones."
            else:
                return f"⚠️ Este escenario retrasaría tu meta {days_lost} días. Considera alternativas."
        else:
            if savings_change > 0:
                return f"💰 Aumentarías tu ahorro en ${savings_change:.2f} por período. ¡Buen cambio!"
            else:
                return "📊 Este escenario no cambiaría significativamente tu proyección."


# ============================================
# FUNCIÓN DE FÁBRICA
# ============================================

def get_projection_calculator(user_id: str) -> ProjectionCalculator:
    """Fábrica para crear instancias de ProjectionCalculator"""
    return ProjectionCalculator(user_id)