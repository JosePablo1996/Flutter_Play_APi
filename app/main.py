# app/main.py
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# ✅ IMPORTS EXPLÍCITOS
from .routers import auth
from .routers import expenses
from .routers import profile
from .routers import two_factor
from .routers import sessions
from .routers import webauthn
from .routers import categories
from .routers import budgets
from .routers import quick_transactions

# ✅ IMPORTAR GOALS DIRECTAMENTE
from .routers.goals import router as goals_router

# ============================================
# CONFIGURACION DE LA APLICACION
# ============================================

app = FastAPI(
    title="Flutter Play API - Banca Universitaria",
    description="""
    ## API para la aplicación de billetera personal

    ### 🎯 Novedades v2.8.0:

    #### 🔐 Sesión Única (Single Session)
    - **Solo una sesión activa por usuario**: Al iniciar sesión en un dispositivo nuevo,
      se revocan automáticamente todas las sesiones anteriores
    - **Notificación al usuario**: El dispositivo anterior recibe un error 401 al
      siguiente request
    - **Sesión remota revocada**: El usuario puede cerrar sesiones en otros
      dispositivos desde la página de Seguridad

    #### ⏰ Cierre por Inactividad
    - **Timeout configurable**: 30 minutos de inactividad por defecto
    - **Modal de advertencia**: Aparece 2 minutos antes de expirar
    - **Extender sesión**: El usuario puede extender la sesión con un clic
    - **Cierre automático**: Si no hay actividad, la sesión se cierra
      automáticamente

    #### 📱 Gestión de Sesiones
    - **Ver dispositivos conectados**: Lista completa de sesiones activas
    - **Detalles enriquecidos**: Marca, modelo, navegador, SO, IP, última actividad
    - **Revocar sesiones remotas**: Cerrar sesión en otros dispositivos
    - **Actualizar en tiempo real**: La lista se actualiza automáticamente

    #### 🎯 Novedades v2.7.0:

    #### Metas de Ahorro (Savings & Goals)
    - Creación de objetivos personalizados con nombre, monto y prioridad
    - Visualización de progreso con barra y porcentaje
    - Proyección temporal dinámica (días, semanas, meses restantes)
    - Asignación automática de fondos por prioridad
    - Depósitos manuales y ahorros automáticos programados
    - Simulador "Qué pasaría si..." para evaluar escenarios
    - Recomendaciones inteligentes basadas en el progreso
    - Historial completo de transacciones por meta

    #### Presupuesto Simplificado
    - Techos de gasto activos por categoría
    - Alertas visuales con semáforo (Verde/Amarillo/Rojo)
    - Control diario y mensual
    - Proyecciones de gasto

    #### Registro Rápido 1-Tap
    - Botonera de acceso directo para gastos comunes
    - Endpoint optimizado para registrar en milisegundos
    - Categorías predefinidas: almuerzo, recarga, transporte, café, otros

    ### Características principales:
    * **Autenticación**: Registro, login tradicional, y login con OTP
    * **2FA**: Autenticación de Dos Factores con Google Authenticator
    * **Passkeys**: Autenticación biométrica con Windows Hello, Face ID, Touch ID
    * **Gestión de gastos**: CRUD completo de gastos
    * **Categorías**: Categorías predefinidas y personalizables
    * **Presupuestos**: Control de presupuestos por categoría
    * **Metas de Ahorro**: Creación y seguimiento de objetivos financieros
    * **Transacciones Rápidas**: Registro 1-Tap para gastos diarios
    * **Perfil de usuario**: Gestión de perfil con avatar y banner
    * **Estadísticas**: Análisis y reportes de gastos
    * **Seguridad**: Recuperación de contraseña con OTP
    * **Sesión Única**: Solo una sesión activa por usuario
    * **Cierre por Inactividad**: Cierre automático después de 30 min
    * **Gestión de Sesiones**: Ver y revocar dispositivos conectados
    * **Historial de accesos**: Registro completo de inicios de sesión

    ### Endpoints disponibles:

    #### Autenticación (`/api/v1/auth`)
    | Método | Endpoint | Descripción |
    |--------|----------|-------------|
    | POST | `/auth/register` | Registrar nuevo usuario |
    | POST | `/auth/login` | Iniciar sesión con email/contraseña |
    | POST | `/auth/login-otp-request` | Solicitar código OTP |
    | POST | `/auth/login-with-otp` | Iniciar sesión con OTP |
    | POST | `/auth/request-otp` | Solicitar OTP para recuperación |
    | POST | `/auth/verify-otp` | Verificar código OTP |
    | POST | `/auth/reset-password-with-otp` | Restablecer contraseña con OTP |
    | POST | `/auth/change-password` | Cambiar contraseña (requiere auth) |
    | GET | `/auth/me` | Obtener usuario actual |
    | POST | `/auth/logout` | Cerrar sesión |

    #### 2FA (`/api/v1/auth/2fa`)
    | Método | Endpoint | Descripción |
    |--------|----------|-------------|
    | POST | `/auth/2fa/setup` | Configurar 2FA (generar QR) |
    | POST | `/auth/2fa/verify` | Verificar y activar 2FA |
    | POST | `/auth/2fa/disable` | Desactivar 2FA |
    | GET | `/auth/2fa/status` | Obtener estado de 2FA |
    | POST | `/auth/2fa/verify-login` | Verificar durante login |
    | POST | `/auth/2fa/verify-backup-code` | Verificar código de respaldo |

    #### Passkeys (`/api/v1/webauthn`)
    | Método | Endpoint | Descripción |
    |--------|----------|-------------|
    | POST | `/webauthn/register/begin` | Iniciar registro de passkey |
    | POST | `/webauthn/register/complete` | Completar registro de passkey |
    | POST | `/webauthn/login/begin` | Iniciar autenticación con passkey |
    | POST | `/webauthn/login/begin-without-email` | Iniciar autenticación sin email |
    | POST | `/webauthn/login/complete` | Completar autenticación con passkey |
    | GET | `/webauthn/credentials` | Listar passkeys del usuario |
    | GET | `/webauthn/status` | Obtener estado de passkeys |
    | DELETE | `/webauthn/credentials/{id}` | Eliminar passkey |

    #### Gastos (`/api/v1/expenses`)
    | Método | Endpoint | Descripción |
    |--------|----------|-------------|
    | GET | `/expenses` | Listar todos los gastos |
    | POST | `/expenses` | Crear nuevo gasto |
    | PUT | `/expenses/{id}` | Actualizar gasto |
    | DELETE | `/expenses/{id}` | Eliminar gasto |
    | GET | `/expenses/stats` | Obtener estadísticas de gastos |

    #### Categorías (`/api/v1/categories`)
    | Método | Endpoint | Descripción |
    |--------|----------|-------------|
    | GET | `/categories` | Listar todas las categorías |
    | GET | `/categories/default` | Listar solo categorías por defecto |
    | GET | `/categories/my` | Listar solo categorías personalizadas |
    | POST | `/categories` | Crear nueva categoría personalizada |
    | PUT | `/categories/{id}` | Actualizar categoría |
    | DELETE | `/categories/{id}` | Eliminar categoría |

    #### Presupuestos (`/api/v1/budgets`)
    | Método | Endpoint | Descripción |
    |--------|----------|-------------|
    | GET | `/budgets` | Listar presupuestos |
    | GET | `/budgets/summary` | Obtener resumen con gastos actuales |
    | GET | `/budgets/status/{category}` | Obtener estado (semáforo) |
    | POST | `/budgets` | Crear presupuesto |
    | PUT | `/budgets/{category}` | Actualizar presupuesto |
    | DELETE | `/budgets/{category}` | Eliminar presupuesto |
    | POST | `/budgets/initialize-defaults` | Inicializar presupuestos por defecto |

    #### Transacciones Rápidas (`/api/v1/transactions`)
    | Método | Endpoint | Descripción |
    |--------|----------|-------------|
    | POST | `/transactions/quick` | Registrar transacción rápida 1-Tap |
    | GET | `/transactions/quick-categories` | Obtener categorías rápidas |
    | POST | `/transactions/quick-preset/{category}` | Registrar con categoría predefinida |

    #### 🎯 Metas de Ahorro (`/api/v1/goals`)
    | Método | Endpoint | Descripción |
    |--------|----------|-------------|
    | GET | `/goals` | Listar metas con filtros |
    | POST | `/goals` | Crear nueva meta |
    | GET | `/goals/{id}` | Obtener meta con transacciones |
    | PUT | `/goals/{id}` | Actualizar meta |
    | DELETE | `/goals/{id}` | Eliminar (archivar) meta |
    | POST | `/goals/{id}/deposit` | Depositar a meta |
    | GET | `/goals/{id}/transactions` | Obtener transacciones de meta |
    | GET | `/goals/{id}/projection` | Obtener proyección temporal |
    | POST | `/goals/{id}/simulate` | Simular escenario "Qué pasaría si..." |
    | GET | `/goals/summary` | Obtener resumen de metas |
    | GET | `/goals/stats` | Obtener estadísticas |
    | POST | `/goals/assign-funds` | Asignar fondos prioritariamente |
    | POST | `/goals/process-auto-savings` | Procesar ahorros automáticos |
    | GET | `/goals/recommendations` | Obtener recomendaciones |

    #### 🔐 Sesiones (`/api/v1/sessions`) - ACTUALIZADO en v2.8.0
    | Método | Endpoint | Descripción |
    |--------|----------|-------------|
    | GET | `/sessions` | Listar todas las sesiones |
    | GET | `/sessions/active-sessions` | Listar solo sesiones activas |
    | POST | `/sessions/create` | Crear nueva sesión |
    | POST | `/sessions/revoke-session/{id}` | Revocar sesión específica |
    | POST | `/sessions/revoke-all` | Revocar todas excepto la actual |
    | POST | `/sessions/update-activity` | Actualizar actividad de sesión |
    | GET | `/sessions/check-timeout` | Verificar si expiró por inactividad |
    | POST | `/sessions/extend-session` | Extender sesión actual |
    | GET | `/sessions/config` | Obtener configuración de sesiones |
    | GET | `/sessions/activity` | Historial de actividad |
    | GET | `/sessions/login-history` | Historial de inicios de sesión |
    | GET | `/sessions/security-changes` | Historial de cambios de seguridad |
    | GET | `/sessions/security-stats` | Estadísticas de seguridad |

    #### Perfil (`/api/v1/profile`)
    | Método | Endpoint | Descripción |
    |--------|----------|-------------|
    | GET | `/profile` | Obtener perfil del usuario |
    | PUT | `/profile` | Actualizar perfil del usuario |
    | POST | `/profile/avatar` | Actualizar avatar |
    | POST | `/profile/banner` | Actualizar banner |

    ### Autenticación:
    La mayoría de los endpoints requieren un token JWT en el header:
    `Authorization: Bearer <token>`

    ### Documentación interactiva:
    - Swagger UI: `/docs`
    - ReDoc: `/redoc`

    ### Novedades de seguridad v2.8.0:
    - **Single Session**: Una sesión activa por usuario
    - **Inactividad**: Timeout de 30 minutos configurable
    - **Gestión de sesiones**: Ver y revocar dispositivos conectados
    - **Advertencia previa**: Modal 2 minutos antes de expirar
    - **Extensión de sesión**: Continuar sesión con un clic
    """,
    version="2.8.0",
    contact={
        "name": "Soporte Flutter Play",
        "email": "soporte@flutterplay.com",
    },
    license_info={
        "name": "MIT",
    },
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

# ============================================
# CONFIGURACION CORS
# ============================================

origins = [
    "http://localhost:5173",
    "http://localhost:5174",
    "http://localhost:3000",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:8000",
    "http://localhost:4173",
    "https://flutter-play-web.onrender.com",
    "https://flutter-play-api.onrender.com",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "Content-Type",
        "Authorization",
        "X-Request-ID",
        "X-Response-Time",
    ],
    max_age=3600,
)

# ============================================
# INCLUIR ROUTERS CON PREFIJO /api/v1
# ============================================

API_PREFIX = "/api/v1"

print("\n" + "="*60)
print("📋 REGISTRANDO ROUTERS")
print("="*60)

app.include_router(auth.router, prefix=API_PREFIX)
print("✅ auth registrado")

app.include_router(expenses.router, prefix=API_PREFIX)
print("✅ expenses registrado")

app.include_router(profile.router, prefix=API_PREFIX)
print("✅ profile registrado")

app.include_router(two_factor.router, prefix=API_PREFIX)
print("✅ two_factor registrado")

app.include_router(sessions.router, prefix=API_PREFIX)
print("✅ sessions registrado")

app.include_router(webauthn.router, prefix=API_PREFIX)
print("✅ webauthn registrado")

app.include_router(categories.router, prefix=API_PREFIX)
print("✅ categories registrado")

app.include_router(budgets.router, prefix=API_PREFIX)
print("✅ budgets registrado")

app.include_router(quick_transactions.router, prefix=API_PREFIX)
print("✅ quick_transactions registrado")

# ✅ REGISTRAR GOALS (ya tiene prefix="/goals")
app.include_router(goals_router, prefix=API_PREFIX)
print("✅ goals registrado CORRECTAMENTE")

print("="*60)

# ============================================
# ENDPOINTS DE PRUEBA
# ============================================

@app.get("/", tags=["Status"])
async def root():
    return {
        "message": "API de Flutter Play - Mi Banca Universitaria funcionando correctamente",
        "version": "2.8.0",
        "status": "online",
        "endpoints": {
            "auth": "/api/v1/auth",
            "expenses": "/api/v1/expenses",
            "categories": "/api/v1/categories",
            "budgets": "/api/v1/budgets",
            "goals": "/api/v1/goals",
            "transactions": "/api/v1/transactions",
            "profile": "/api/v1/profile",
            "sessions": "/api/v1/sessions",
            "webauthn": "/api/v1/webauthn",
            "docs": "/docs"
        },
        "novedades_v2_8_0": {
            "single_session": "Solo una sesión activa por usuario",
            "inactividad": "Cierre automático después de 30 min",
            "gestion_sesiones": "Ver y revocar dispositivos conectados"
        }
    }

@app.get("/health", tags=["Status"])
async def health_check():
    return {"status": "ok", "version": "2.8.0"}

# ============================================
# EVENTO DE STARTUP PARA DEPURACIÓN
# ============================================

@app.on_event("startup")
async def startup_event():
    print("\n" + "="*60)
    print("🚀 RUTAS REGISTRADAS EN LA APLICACIÓN")
    print("="*60)

    goal_routes = []
    budget_routes = []
    transaction_routes = []
    session_routes = []

    for route in app.routes:
        if hasattr(route, 'path'):
            path = route.path
            if '/goals' in path:
                goal_routes.append(path)
            elif '/budgets' in path:
                budget_routes.append(path)
            elif '/transactions' in path:
                transaction_routes.append(path)
            elif '/sessions' in path:
                session_routes.append(path)

    print(f"\n✅ RUTAS GOALS ENCONTRADAS ({len(goal_routes)}):")
    for path in sorted(goal_routes):
        print(f"   🔹 {path}")

    print(f"\n✅ RUTAS BUDGETS ENCONTRADAS ({len(budget_routes)}):")
    for path in sorted(budget_routes):
        print(f"   🔹 {path}")

    print(f"\n✅ RUTAS TRANSACTIONS ENCONTRADAS ({len(transaction_routes)}):")
    for path in sorted(transaction_routes):
        print(f"   🔹 {path}")

    print(f"\n✅ RUTAS SESSIONS ENCONTRADAS ({len(session_routes)}):")
    for path in sorted(session_routes):
        print(f"   🔹 {path}")

    print("\n" + "="*60)
    print("📌 VERSION: 2.8.0")
    print("="*60)