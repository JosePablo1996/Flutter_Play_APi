# app/main.py
"""
Punto de entrada de la API.

Versión: 3.6.8 (Validación estricta de sesiones activas y política de sesión única)

Cambios v3.6.8:
- ✅ Actualización de versión de la API a 3.6.8
- ✅ Validación de sesión activa en user_sessions dentro de dependencies.py y auth_utils.py (HTTP 401 SESSION_REVOKED)
- ✅ Revocación de refresh_tokens previos al iniciar sesión en un nuevo dispositivo (session_manager.py)
- ✅ Estandarización de motivos (revoked_all, concurrent_login, timeout, not_found) en sessions.py

Cambios v3.6.7:
- ✅ Actualización de versión de la API a 3.6.7
- ✅ Soporte para DELETE /api/v1/auth/account con revocación de sesiones, tokens y biometría

Cambios v3.6.6:
- ✅ Actualización de versión de la API a 3.6.6
- ✅ Alineación con endpoints de sesiones: POST /revoke-current, revoke-all (include_current/clear_history) y DELETE /history

Cambios v3.6.5:
- ✅ Limpieza de plantillas de correo (sin fila "Dispositivo" ni imágenes rotas)
- ✅ Fallback de plataforma/marca para web (Windows, Apple, Linux, Web) en login_alerts.py
- ✅ Lectura de cabeceras X-Device-* y Client Hints (Sec-CH-UA-*) en session_manager.py
- ✅ Actualización de latest_app_version en /version a 2.7.0

Cambios v3.6.4:
- ✅ Agrupación explícita de rutas two_factor en logs de arranque
- ✅ Exposición de X-Device-Resolved en CORS para trazabilidad opcional

Cambios v3.6.3:
- ✅ Actualización de versión de la API y limpieza del título (sin referencia universitaria)
- ✅ Exposición de cabecera X-Password-History-Notice en CORS
- ✅ Formato ISO-8601 UTC limpio sin doble sufijo (+00:00Z) en logs y /health

Cambios v3.6.1:
- ✅ Reenvío de cabeceras reales de dispositivo en auth.py y huellas sin GeoIP

Cambios v3.4.0 (Hardening pre-Flutter):
- ✅ Migración de @app.on_event("startup") a lifespan (FastAPI moderno)
- ✅ Formato de error estandarizado: {"error": {"code", "message", "details"}}
- ✅ Logging estructurado en JSON
- ✅ Middleware X-Request-ID para trazabilidad de errores
- ✅ Rate Limiting centralizado en extensions.py (evita importación circular)
- ✅ Healthcheck real (valida conexión a Supabase)
- ✅ redirect_slashes=True para compatibilidad con rutas sin slash final
"""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
import logging
import time
import uuid

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from starlette.exceptions import HTTPException as StarletteHTTPException

from .database import get_supabase_admin
from .extensions import limiter
from .routers import (
    auth,
    budgets,
    categories,
    dashboard,
    expenses,
    profile,
    quick_transactions,
    sessions,
    two_factor,
    webauthn,
)
from .routers.goals import router as goals_router


# ============================================
# CONFIGURACIÓN DE LOGGING ESTRUCTURADO (JSON)
# ============================================
class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        log_record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = getattr(record, "request_id", None)
        if request_id:
            log_record["request_id"] = request_id
        if record.exc_info:
            log_record["exception"] = self.formatException(record.exc_info)
        return json.dumps(log_record, ensure_ascii=False)


logger = logging.getLogger("wallet_api")
logger.setLevel(logging.INFO)
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
logger.propagate = False

# ============================================
# CONFIGURACIÓN DE LA APLICACIÓN
# ============================================
API_VERSION = "3.6.8"


@asynccontextmanager
async def lifespan(app: FastAPI):
    print("\n" + "=" * 60)
    print(f"🚀 INICIANDO APLICACIÓN v{API_VERSION}")
    print("=" * 60)

    try:
        supabase = get_supabase_admin()
        supabase.table("profiles").select("id").limit(1).execute()
        logger.info("Conexión a Supabase verificada correctamente.")
    except Exception as e:
        logger.error(f"Error conectando a Supabase: {e}")

    grouped_routes = {
        "two_factor": [],
        "auth": [],
        "goals": [],
        "budgets": [],
        "transactions": [],
        "sessions": [],
        "webauthn": [],
        "dashboard": [],
        "expenses": [],
        "categories": [],
        "profile": [],
    }
    for route in app.routes:
        path = getattr(route, "path", None)
        if not path:
            continue
        for key in grouped_routes:
            if f"/{key}" in path:
                grouped_routes[key].append(path)
                break

    for key, paths in grouped_routes.items():
        if paths:
            print(f"\n✅ RUTAS {key.upper()} ({len(paths)}):")
            for p in sorted(set(paths)):
                print(f"   🔹 {p}")

    print("\n" + "=" * 60)
    print(f"📌 VERSION: {API_VERSION} | REDIRECT_SLASHES: True")
    print("=" * 60 + "\n")

    yield

    logger.info("Apagando aplicación...")


app = FastAPI(
    title="Flutter Play API",
    description=f"API para la aplicación de billetera personal. Versión {API_VERSION}",
    version=API_VERSION,
    contact={"name": "Soporte Flutter Play", "email": "soporte@flutterplay.com"},
    license_info={"name": "MIT"},
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    redirect_slashes=True,
    lifespan=lifespan,
)

# ============================================
# CORS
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
    "http://10.0.2.2:8000",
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
        "X-Process-Time",
        "X-Total-Count",
        "X-Limit",
        "X-Offset",
        "X-Password-History-Notice",
        "X-Device-Resolved",
    ],
    max_age=3600,
)


# ============================================
# MIDDLEWARE: REQUEST-ID Y LOGGING
# ============================================
@app.middleware("http")
async def add_request_id_and_logging(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    request.state.request_id = request_id
    start_time = time.perf_counter()

    try:
        response = await call_next(request)
    except Exception:
        logger.exception(
            f"Error no controlado en {request.method} {request.url.path}",
            extra={"request_id": request_id},
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "error": {
                    "code": "INTERNAL_SERVER_ERROR",
                    "message": "Error inesperado en el servidor.",
                    "details": {"request_id": request_id},
                }
            },
            headers={"X-Request-ID": request_id},
        )

    process_time = time.perf_counter() - start_time
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Process-Time"] = f"{process_time:.3f}s"

    if request.url.path not in {"/health", "/"}:
        logger.info(
            f"{request.method} {request.url.path} - {response.status_code} ({process_time:.3f}s)",
            extra={"request_id": request_id},
        )
    return response


# ============================================
# MANEJO GLOBAL DE ERRORES
# ============================================
@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    req_id = getattr(request.state, "request_id", "")

    if isinstance(exc.detail, dict) and "error" in exc.detail:
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.detail,
            headers={"X-Request-ID": req_id},
        )

    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": f"HTTP_{exc.status_code}",
                "message": str(exc.detail),
                "details": {},
            }
        },
        headers={"X-Request-ID": req_id},
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "Datos de entrada inválidos.",
                "details": exc.errors(),
            }
        },
        headers={"X-Request-ID": getattr(request.state, "request_id", "")},
    )


# ============================================
# RATE LIMITING (Configuración Global)
# ============================================
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# ============================================
# REGISTRO DE ROUTERS
# ============================================
API_PREFIX = "/api/v1"

app.include_router(auth.router, prefix=API_PREFIX)
app.include_router(expenses.router, prefix=API_PREFIX)
app.include_router(profile.router, prefix=API_PREFIX)
app.include_router(two_factor.router, prefix=API_PREFIX)
app.include_router(sessions.router, prefix=API_PREFIX)
app.include_router(webauthn.router, prefix=API_PREFIX)
app.include_router(categories.router, prefix=API_PREFIX)
app.include_router(budgets.router, prefix=API_PREFIX)
app.include_router(quick_transactions.router, prefix=API_PREFIX)
app.include_router(dashboard.router, prefix=API_PREFIX)
app.include_router(goals_router, prefix=API_PREFIX)


# ============================================
# ENDPOINTS DE STATUS
# ============================================
@app.get("/", tags=["Status"])
async def root():
    return {
        "message": "API de Flutter Play funcionando correctamente",
        "version": API_VERSION,
        "status": "online",
        "endpoints": {
            "auth": f"{API_PREFIX}/auth",
            "expenses": f"{API_PREFIX}/expenses",
            "goals": f"{API_PREFIX}/goals",
            "dashboard": f"{API_PREFIX}/dashboard",
            "docs": "/docs",
        },
    }


@app.get("/health", tags=["Status"])
async def health_check():
    """Valida que la API y Supabase estén operativos."""
    db_status = "ok"
    try:
        supabase = get_supabase_admin()
        supabase.table("profiles").select("id").limit(1).execute()
    except Exception as e:
        db_status = f"error: {e}"
        logger.error(f"Healthcheck falló: {e}")

    return {
        "status": "ok" if db_status == "ok" else "degraded",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "version": API_VERSION,
        "database": db_status,
    }


@app.get("/version", tags=["Status"])
async def get_version():
    return {
        "api_version": API_VERSION,
        "min_app_version": "1.0.0",
        "latest_app_version": "2.7.0",
        "force_update": False,
        "update_url": None,
    }
