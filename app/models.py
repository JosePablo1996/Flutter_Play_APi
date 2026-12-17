# backend/app/models.py
"""
Modelos Pydantic centralizados de la aplicación.

Este archivo es la ÚNICA fuente de verdad para modelos de request/response.
NO dupliques modelos en routers. Importa siempre desde aquí:

    from ..models import UserResponse, TokenResponse

Autor: Equipo Flutter Play
Versión: 3.0.0 (consolidado)
"""

from pydantic import BaseModel, EmailStr, Field, ConfigDict
from typing import Optional, List, Dict, Any
from datetime import datetime
from enum import Enum


# ============================================
# ENUMS COMPARTIDOS
# ============================================

class UserRole(str, Enum):
    """Roles de usuario en el sistema"""
    USER = "user"
    ADMIN = "admin"


class LoginType(str, Enum):
    """Tipos de inicio de sesión registrados"""
    PASSWORD = "password"
    OTP = "otp"
    TWO_FA = "2fa"
    BACKUP_CODE = "backup_code"
    PASSKEY = "passkey"


# ============================================
# AUTENTICACIÓN — REQUEST
# ============================================

class UserRegister(BaseModel):
    """Registro de nuevo usuario"""
    email: EmailStr
    password: str = Field(..., min_length=6, max_length=128)
    full_name: str = Field(..., min_length=2, max_length=100)
    student_id: Optional[str] = Field(None, max_length=50)
    university: Optional[str] = Field(None, max_length=150)


class UserLogin(BaseModel):
    """Login tradicional con email + contraseña"""
    email: EmailStr
    password: str = Field(..., min_length=1)


class RefreshTokenRequest(BaseModel):
    """Solicitud para renovar access token"""
    refresh_token: str = Field(..., min_length=10)


class ChangePasswordRequest(BaseModel):
    """Cambio de contraseña autenticado"""
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8, max_length=128)


# ============================================
# AUTENTICACIÓN — RESPONSE
# ============================================

class UserResponse(BaseModel):
    """
    Respuesta estándar de usuario.
    Único modelo — NO duplicar en routers.
    """
    id: str
    email: str
    full_name: Optional[str] = None
    student_id: Optional[str] = None
    university: Optional[str] = None
    avatar_url: Optional[str] = None
    banner_url: Optional[str] = None
    currency: str = "USD"
    monthly_budget: float = 1000.0
    role: str = "user"
    two_factor_enabled: bool = False
    biometric_enabled: bool = False
    notifications_enabled: bool = True
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class TokenResponse(BaseModel):
    """
    Respuesta de autenticación con soporte para:
    - Refresh token (nuevo en v3.0)
    - 2FA (requires_2fa + temp_token)
    - Expiración explícita (expires_in en segundos)
    """
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None
    token_type: str = "bearer"
    expires_in: Optional[int] = None          # segundos hasta expirar access_token
    user: UserResponse
    requires_2fa: Optional[bool] = False
    temp_token: Optional[str] = None
    message: Optional[str] = "Autenticación exitosa"


class RefreshResponse(BaseModel):
    """Respuesta del endpoint /auth/refresh"""
    access_token: str
    token_type: str = "bearer"
    expires_in: int


# ============================================
# 2FA (TWO-FACTOR AUTHENTICATION)
# ============================================

class TwoFactorSetupResponse(BaseModel):
    """Respuesta al iniciar setup de 2FA"""
    secret: str
    qr_code: str
    manual_key: str


class TwoFactorVerifyRequest(BaseModel):
    """Verificación del código 2FA durante setup"""
    code: str = Field(..., min_length=6, max_length=6)
    secret: str


class TwoFactorVerifyLoginRequest(BaseModel):
    """Verificación del código 2FA durante login"""
    code: str = Field(..., min_length=6, max_length=6)
    temp_token: str


class TwoFactorStatusResponse(BaseModel):
    """Estado actual de 2FA del usuario"""
    enabled: bool


# ============================================
# PERFIL
# ============================================

class ProfileUpdate(BaseModel):
    """Actualización de perfil (todos los campos opcionales)"""
    full_name: Optional[str] = Field(None, min_length=2, max_length=100)
    student_id: Optional[str] = Field(None, max_length=50)
    university: Optional[str] = Field(None, max_length=150)
    currency: Optional[str] = Field(None, max_length=3)
    monthly_budget: Optional[float] = Field(None, ge=0)
    avatar_url: Optional[str] = None
    banner_url: Optional[str] = None
    biometric_enabled: Optional[bool] = None
    notifications_enabled: Optional[bool] = None


# ============================================
# GASTOS
# ============================================

class ExpenseCreate(BaseModel):
    """Creación de gasto"""
    name: str = Field(..., min_length=1, max_length=100)
    amount: float = Field(..., gt=0)
    date: str
    category: str = Field(..., min_length=1, max_length=50)
    description: Optional[str] = Field(None, max_length=500)
    is_recurring: bool = False
    recurrence_pattern: Optional[str] = None


class ExpenseUpdate(BaseModel):
    """Actualización de gasto (todos opcionales)"""
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    amount: Optional[float] = Field(None, gt=0)
    date: Optional[str] = None
    category: Optional[str] = Field(None, min_length=1, max_length=50)
    description: Optional[str] = Field(None, max_length=500)
    is_recurring: Optional[bool] = None
    recurrence_pattern: Optional[str] = None


class ExpenseResponse(BaseModel):
    """Respuesta de gasto"""
    id: str
    user_id: str
    name: str
    amount: float
    date: str
    category: str
    description: Optional[str] = None
    receipt_url: Optional[str] = None
    is_recurring: bool = False
    recurrence_pattern: Optional[str] = None
    created_at: str
    updated_at: str

    model_config = ConfigDict(from_attributes=True)


class ExpenseStatsResponse(BaseModel):
    """Estadísticas agregadas de gastos"""
    total: float
    count: int
    average: float


# ============================================
# CATEGORÍAS
# ============================================

class CategoryCreate(BaseModel):
    """Creación de categoría personalizada"""
    name: str = Field(..., min_length=2, max_length=50)
    icon: str = Field(..., min_length=1, max_length=10)
    color: str = Field(..., pattern=r"^#[0-9A-Fa-f]{6}$")


class CategoryUpdate(BaseModel):
    """Actualización de categoría"""
    name: Optional[str] = Field(None, min_length=2, max_length=50)
    icon: Optional[str] = Field(None, min_length=1, max_length=10)
    color: Optional[str] = Field(None, pattern=r"^#[0-9A-Fa-f]{6}$")


class CategoryResponse(BaseModel):
    """Respuesta de categoría"""
    id: str
    name: str
    icon: str
    color: str
    is_default: bool
    user_id: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


# ============================================
# PRESUPUESTOS
# ============================================

class BudgetCreate(BaseModel):
    """Creación de presupuesto"""
    category: str = Field(..., min_length=1, max_length=50)
    amount: float = Field(..., gt=0)
    period: str = "monthly"


class BudgetUpdate(BaseModel):
    """Actualización de presupuesto"""
    amount: Optional[float] = Field(None, gt=0)
    period: Optional[str] = None
    daily_budget: Optional[float] = Field(None, ge=0)
    monthly_budget: Optional[float] = Field(None, ge=0)


class BudgetResponse(BaseModel):
    """Respuesta básica de presupuesto"""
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
    """Presupuesto con gasto actual calculado"""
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


# ============================================
# TRANSACCIONES RÁPIDAS
# ============================================

class QuickTransactionCreate(BaseModel):
    """Transacción rápida 1-Tap"""
    amount: float = Field(..., gt=0)
    category: str = Field(..., min_length=2, max_length=50)
    notes: Optional[str] = Field(None, max_length=200)
    date: Optional[str] = None


class QuickTransactionResponse(BaseModel):
    """Respuesta de transacción rápida"""
    success: bool
    transaction_id: str
    message: str
    new_balance: Optional[float] = None


# ============================================
# SESIONES
# ============================================

class SessionResponse(BaseModel):
    """Sesión activa del usuario"""
    id: str
    device_name: str
    device_type: str
    browser: str
    os: str
    ip_address: str
    location: str
    is_current: bool
    last_activity: str
    created_at: str


class LoginHistoryResponse(BaseModel):
    """Registro de inicio de sesión"""
    id: str
    login_type: str
    ip_address: Optional[str] = None
    device_name: Optional[str] = None
    device_type: Optional[str] = None
    browser: Optional[str] = None
    os: Optional[str] = None
    location: Optional[str] = None
    status: str
    created_at: str


class SecurityChangeResponse(BaseModel):
    """Cambio de seguridad (contraseña, 2FA, etc.)"""
    id: str
    change_type: str
    old_value: Optional[str] = None
    new_value: Optional[str] = None
    ip_address: Optional[str] = None
    location: Optional[str] = None
    status: str
    created_at: str


class ActivityLogResponse(BaseModel):
    """Actividad general del usuario"""
    id: str
    action: str
    details: Optional[Dict[str, Any]] = None
    ip_address: Optional[str] = None
    location: Optional[str] = None
    status: str
    created_at: str


class SecurityStatsResponse(BaseModel):
    """Estadísticas agregadas de seguridad"""
    total_logins: int
    unique_devices: int
    last_login: Optional[Dict[str, Any]] = None
    security_score: int
    recommendations: List[str] = Field(default_factory=list)
    has_passkey: bool = False


class TimeoutCheckResponse(BaseModel):
    """Estado de timeout de la sesión"""
    is_expired: bool
    is_revoked: bool
    minutes_remaining: float
    seconds_remaining: int
    show_warning: bool
    last_activity: Optional[str] = None
    reason: Optional[str] = None


class ExtendSessionResponse(BaseModel):
    """Respuesta al extender sesión"""
    message: str
    extended: bool
    timeout_minutes: int
    new_last_activity: str


# ============================================
# WEBAUTHN (PASSKEYS)
# ============================================

class PasskeyCredentialResponse(BaseModel):
    """Passkey registrada del usuario"""
    id: str
    name: str
    createdAt: str
    lastUsedAt: str


class WebAuthnRegistrationBeginResponse(BaseModel):
    """Opciones para iniciar registro WebAuthn"""
    publicKey: Dict[str, Any]


class WebAuthnRegistrationCompleteRequest(BaseModel):
    """Solicitud para completar registro WebAuthn"""
    id: str
    type: str
    response: Dict[str, Any]


class WebAuthnLoginBeginResponse(BaseModel):
    """Opciones para iniciar autenticación WebAuthn"""
    publicKey: Dict[str, Any]


class WebAuthnLoginCompleteRequest(BaseModel):
    """Solicitud para completar autenticación WebAuthn"""
    id: str
    type: str
    response: Dict[str, Any]


# ============================================
# NOTIFICACIONES
# ============================================

class NotificationResponse(BaseModel):
    """Notificación del usuario"""
    id: str
    type: str
    title: str
    message: str
    data: Optional[Dict[str, Any]] = None
    read: bool = False
    created_at: str


# ============================================
# ADMINISTRACIÓN
# ============================================

class AdminUserUpdate(BaseModel):
    """Actualización de usuario por admin"""
    role: Optional[str] = Field(None, pattern=r"^(user|admin)$")
    full_name: Optional[str] = Field(None, min_length=2, max_length=100)
    email: Optional[EmailStr] = None


class AdminUserResponse(BaseModel):
    """Respuesta de admin sobre usuarios"""
    id: str
    email: str
    full_name: Optional[str] = None
    role: str
    created_at: Optional[str] = None
    last_login: Optional[str] = None


# ============================================
# METAS DE AHORRO — RE-EXPORT DESDE models_goals
# ============================================
# Los modelos de metas viven en models_goals/goal.py
# para mantener cohesión del dominio. Aquí NO se duplican.
#
# Si necesitas importarlos:
#   from ..models_goals import SavingGoalResponse, SavingGoalCreate, ...
#
# Los enums PriorityLevel, GoalStatus, AutoSaveFrequency y TransactionType
# también están en models_goals.