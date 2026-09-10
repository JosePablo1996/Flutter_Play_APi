# app/main_test.py
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# ✅ Importar directamente el router de goals
from .routers.goals import router as goals_router

app = FastAPI(title="Test API - Goals")

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ✅ Registrar SOLO el router de goals
app.include_router(goals_router, prefix="/api/v1")

@app.get("/")
async def root():
    return {"message": "Test API funcionando"}

@app.get("/health")
async def health():
    return {"status": "ok"}