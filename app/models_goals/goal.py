# backend/app/models/goal.py
from pydantic import BaseModel, Field, ConfigDict
from typing import Optional, List
from datetime import datetime, date
from enum import Enum

# ============================================
# ENUMS
# ============================================

class PriorityLevel(str, Enum):
    """Nivel de prioridad de la meta"""
    HIGH = "alta"
    MEDIUM = "media"
    LOW = "baja"

class GoalStatus(str, Enum):
    """Estado de la meta"""
    ACTIVE = "active"
    COMPLETED = "completed"
    ARCHIVED = "archived"

class AutoSaveFrequency(str, Enum):
    """Frecuencia de ahorro automático"""
    DAILY = "daily"
    WEEKLY = "weekly"
    BIWEEKLY = "biweekly"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"

class TransactionType(str, Enum):
    """Tipo de transacción de la meta"""
    AUTO = "auto"          # Ahorro automático programado
    MANUAL = "manual"      # Depósito manual del usuario
    SURPLUS = "surplus"    # Excedente de fin de mes
    BONUS = "bonus"        # Bono o ingreso extra

# ============================================
# MODELOS DE CREACIÓN Y ACTUALIZACIÓN
# ============================================

class SavingGoalCreate(BaseModel):
    """Modelo para crear una nueva meta de ahorro"""
    name: str = Field(..., min_length=3, max_length=100, description="Nombre de la meta")
    target_amount: float = Field(..., gt=0, description="Monto objetivo")
    category: Optional[str] = Field(None, max_length=50, description="Categoría o etiqueta")
    priority: PriorityLevel = Field(default=PriorityLevel.MEDIUM, description="Prioridad de la meta")
    auto_save_amount: Optional[float] = Field(None, gt=0, description="Monto de ahorro automático")
    auto_save_frequency: Optional[AutoSaveFrequency] = Field(
        default=AutoSaveFrequency.MONTHLY,
        description="Frecuencia del ahorro automático"
    )
    target_date: Optional[date] = Field(None, description="Fecha objetivo opcional")
    notes: Optional[str] = Field(None, max_length=500, description="Notas adicionales")

class SavingGoalUpdate(BaseModel):
    """Modelo para actualizar una meta existente"""
    name: Optional[str] = Field(None, min_length=3, max_length=100)
    target_amount: Optional[float] = Field(None, gt=0)
    category: Optional[str] = Field(None, max_length=50)
    priority: Optional[PriorityLevel] = None
    auto_save_amount: Optional[float] = Field(None, gt=0)
    auto_save_frequency: Optional[AutoSaveFrequency] = None
    target_date: Optional[date] = None
    notes: Optional[str] = Field(None, max_length=500)
    status: Optional[GoalStatus] = None

class GoalTransactionCreate(BaseModel):
    """Modelo para crear una transacción de meta"""
    amount: float = Field(..., gt=0, description="Monto de la transacción")
    transaction_type: TransactionType = Field(..., description="Tipo de transacción")
    description: Optional[str] = Field(None, max_length=200, description="Descripción de la transacción")

# ============================================
# MODELOS DE RESPUESTA
# ============================================

class GoalTransactionResponse(BaseModel):
    """Modelo de respuesta para transacciones de meta"""
    id: str
    goal_id: str
    amount: float
    transaction_type: str
    description: Optional[str]
    created_at: str
    
    model_config = ConfigDict(from_attributes=True)

class SavingGoalResponse(BaseModel):
    """Modelo de respuesta para metas de ahorro"""
    id: str
    user_id: str
    name: str
    target_amount: float
    current_amount: float
    priority: str
    category: Optional[str]
    status: str
    auto_save_amount: Optional[float]
    auto_save_frequency: Optional[str]
    target_date: Optional[str]
    completed_date: Optional[str]
    notes: Optional[str]
    created_at: str
    updated_at: str
    
    # Campos calculados
    progress_percentage: float = 0.0
    remaining_amount: float = 0.0
    is_completed: bool = False
    estimated_completion_date: Optional[str] = None
    days_remaining: Optional[int] = None
    
    model_config = ConfigDict(from_attributes=True)

class SavingGoalDetailResponse(SavingGoalResponse):
    """Modelo de respuesta con transacciones incluidas"""
    transactions: List[GoalTransactionResponse] = []

class SavingGoalSummaryResponse(BaseModel):
    """Modelo de resumen de todas las metas"""
    total_goals: int
    active_goals: int
    completed_goals: int
    archived_goals: int
    total_target_amount: float
    total_current_amount: float
    overall_progress: float
    highest_priority_goal: Optional[SavingGoalResponse]
    goals: List[SavingGoalResponse]

class PriorityAssignmentResponse(BaseModel):
    """Modelo de respuesta para asignación prioritaria de fondos"""
    goal_id: str
    goal_name: str
    priority: str
    current_amount: float
    target_amount: float
    remaining_amount: float
    assigned_amount: float
    new_current_amount: float
    is_completed: bool

# ============================================
# MODELOS DE PROYECCIÓN
# ============================================

class ProjectionData(BaseModel):
    """Modelo de datos de proyección temporal"""
    goal_id: str
    goal_name: str
    target_amount: float
    current_amount: float
    remaining_amount: float
    auto_save_amount: Optional[float]
    auto_save_frequency: Optional[str]
    projected_months: Optional[float]
    projected_days: Optional[int]
    estimated_completion_date: Optional[str]
    daily_savings_needed: Optional[float]
    monthly_savings_needed: Optional[float]
    current_savings_rate: Optional[float]
    is_on_track: bool

class ProjectionScenario(BaseModel):
    """Modelo para simular escenarios de proyección"""
    goal_id: str
    additional_savings: Optional[float] = None
    increased_savings: Optional[float] = None
    reduced_savings: Optional[float] = None
    new_target_date: Optional[date] = None

class ProjectionScenarioResult(BaseModel):
    """Modelo de resultado de escenario de proyección"""
    original_projection: ProjectionData
    new_projection: ProjectionData
    days_saved: Optional[int]
    days_lost: Optional[int]
    savings_change: float
    recommendation: str

# ============================================
# MODELOS DE FILTROS Y BÚSQUEDA
# ============================================

class GoalFilter(BaseModel):
    """Modelo para filtrar metas"""
    status: Optional[GoalStatus] = None
    priority: Optional[PriorityLevel] = None
    category: Optional[str] = None
    search: Optional[str] = None
    min_progress: Optional[float] = Field(None, ge=0, le=100)
    max_progress: Optional[float] = Field(None, ge=0, le=100)
    sort_by: Optional[str] = Field(default="priority", description="priority, progress, target_amount, created_at")
    sort_order: Optional[str] = Field(default="desc", description="asc, desc")

class GoalStatsResponse(BaseModel):
    """Modelo de estadísticas de metas"""
    total_saved: float
    total_target: float
    total_goals: int
    completed_goals: int
    active_goals: int
    average_progress: float
    total_auto_save: float
    monthly_auto_save: float
    goals_by_priority: dict
    goals_by_status: dict
    goals_by_category: dict

# ============================================
# MODELOS DE NOTIFICACIONES
# ============================================

class GoalNotification(BaseModel):
    """Modelo de notificación de meta"""
    goal_id: str
    goal_name: str
    event_type: str  # "completed", "progress_updated", "target_reached", "auto_saved"
    message: str
    data: Optional[dict] = None
    created_at: str

# ============================================
# CONSTANTES Y CONFIGURACIÓN
# ============================================

# Prioridades con valores numéricos para ordenamiento
PRIORITY_WEIGHTS = {
    "alta": 3,
    "media": 2,
    "baja": 1
}

# Rangos de progreso para recomendaciones
PROGRESS_RANGES = {
    "early": (0, 25),
    "mid": (25, 50),
    "advanced": (50, 75),
    "near_completion": (75, 90),
    "almost_done": (90, 100)
}

# Mensajes de recomendación por rango de progreso
PROGRESS_RECOMMENDATIONS = {
    "early": "¡Buen comienzo! Mantén el ritmo de ahorro.",
    "mid": "Vas por buen camino. Revisa si puedes aumentar tu ahorro.",
    "advanced": "¡Excelente progreso! Estás cerca de tu meta.",
    "near_completion": "¡Casi llegas! No bajes la guardia.",
    "almost_done": "¡Último esfuerzo! Tu meta está al alcance."
}