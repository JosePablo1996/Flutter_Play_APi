# backend/app/routers/categories.py
"""
Router de Categorías.

Cambios v3.4.0 (Hardening pre-Flutter):
- ✅ Eliminada la creación de defaults en cada petición GET (ahora es vía SQL o endpoint manual).
- ✅ Uso consistente de get_supabase_admin().
- ✅ Errores estandarizados y Logging estructurado.
- ✅ datetime.now(timezone.utc) en lugar de utcnow().
"""
import logging
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime, timezone

from ..auth_utils import get_current_user
from ..database import get_supabase_admin

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/categories", tags=["Categorías"])

# ============================================
# HELPERS DE ERRORES
# ============================================
def api_error(code: str, message: str, http_status: int):
    raise HTTPException(
        status_code=http_status,
        detail={"error": {"code": code, "message": message, "details": {}}}
    )

# ============================================
# MODELOS DE DATOS
# ============================================

class CategoryCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=50)
    icon: str = Field(..., min_length=1, max_length=10)
    color: str = Field(..., min_length=4, max_length=9) # Ej: #FFF o #FFFFFF

class CategoryUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=50)
    icon: Optional[str] = Field(None, min_length=1, max_length=10)
    color: Optional[str] = Field(None, min_length=4, max_length=9)

class CategoryResponse(BaseModel):
    id: str
    name: str
    icon: str
    color: str
    is_default: bool
    user_id: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

# ============================================
# CATEGORÍAS PREDEFINIDAS
# ============================================

DEFAULT_CATEGORIES = [
    {"name": "Alimentación", "icon": "🍔", "color": "#FF6B6B"},
    {"name": "Transporte", "icon": "🚌", "color": "#4ECDC4"},
    {"name": "Materiales", "icon": "📚", "color": "#45B7D1"},
    {"name": "Matrícula", "icon": "🎓", "color": "#96CEB4"},
    {"name": "Vivienda", "icon": "🏠", "color": "#FFEAA7"},
    {"name": "Entretenimiento", "icon": "🎬", "color": "#DDA0DD"},
    {"name": "Salud", "icon": "🏥", "color": "#98D8C8"},
    {"name": "Otros", "icon": "📦", "color": "#F7DC6F"},
]

# ============================================
# HELPERS INTERNOS
# ============================================

def _row_to_response(row: dict) -> CategoryResponse:
    return CategoryResponse(
        id=row.get("id"),
        name=row.get("name"),
        icon=row.get("icon"),
        color=row.get("color"),
        is_default=bool(row.get("is_default", False)),
        user_id=row.get("user_id"),
        created_at=row.get("created_at"),
        updated_at=row.get("updated_at")
    )

async def _ensure_defaults_once():
    """
    Crea las categorías por defecto si no existen.
    Solo se llama desde el endpoint manual /ensure-default.
    """
    supabase = get_supabase_admin()
    now_iso = datetime.now(timezone.utc).isoformat()
    created = 0
    
    for cat in DEFAULT_CATEGORIES:
        existing = supabase.table("categories").select("id").eq("name", cat["name"]).eq("is_default", True).execute()
        if not existing.data:
            supabase.table("categories").insert({
                "name": cat["name"],
                "icon": cat["icon"],
                "color": cat["color"],
                "is_default": True,
                "user_id": None,
                "created_at": now_iso,
                "updated_at": now_iso
            }).execute()
            created += 1
            
    return created

# ============================================
# ENDPOINTS
# ============================================

@router.get("/", response_model=List[CategoryResponse])
async def get_categories(current_user: dict = Depends(get_current_user)):
    """
    Obtener todas las categorías (por defecto + personalizadas del usuario).
    Ahora es una consulta rápida, sin creación en caliente.
    """
    user_id = current_user.get("id")
    
    try:
        supabase = get_supabase_admin()
        
        # 1. Obtener por defecto
        default_response = supabase.table("categories").select("*").eq("is_default", True).execute()
        
        # 2. Obtener personalizadas
        custom_response = supabase.table("categories").select("*").eq("user_id", user_id).eq("is_default", False).execute()
        
        categories = [_row_to_response(c) for c in default_response.data]
        categories.extend([_row_to_response(c) for c in custom_response.data])
        
        return categories

    except Exception as e:
        logger.exception("Error obteniendo categorías")
        api_error("CATEGORY_LIST_FAILED", "Error al obtener las categorías.", status.HTTP_500_INTERNAL_SERVER_ERROR)


@router.get("/default", response_model=List[CategoryResponse])
async def get_default_categories():
    """Obtener solo las categorías por defecto."""
    try:
        supabase = get_supabase_admin()
        response = supabase.table("categories").select("*").eq("is_default", True).execute()
        return [_row_to_response(c) for c in response.data]
    except Exception as e:
        logger.exception("Error obteniendo categorías por defecto")
        api_error("CATEGORY_DEFAULT_FAILED", "Error al obtener categorías por defecto.", status.HTTP_500_INTERNAL_SERVER_ERROR)


@router.get("/my", response_model=List[CategoryResponse])
async def get_my_categories(current_user: dict = Depends(get_current_user)):
    """Obtener solo las categorías personalizadas del usuario."""
    user_id = current_user.get("id")
    try:
        supabase = get_supabase_admin()
        response = supabase.table("categories").select("*").eq("user_id", user_id).eq("is_default", False).execute()
        return [_row_to_response(c) for c in response.data]
    except Exception as e:
        logger.exception("Error obteniendo categorías del usuario")
        api_error("CATEGORY_MY_FAILED", "Error al obtener categorías personalizadas.", status.HTTP_500_INTERNAL_SERVER_ERROR)


@router.post("/", response_model=CategoryResponse, status_code=status.HTTP_201_CREATED)
async def create_category(
    category: CategoryCreate,
    current_user: dict = Depends(get_current_user)
):
    """Crear una nueva categoría personalizada."""
    user_id = current_user.get("id")
    
    try:
        supabase = get_supabase_admin()
        
        # Verificar duplicados del usuario
        existing = supabase.table("categories").select("id").eq("user_id", user_id).eq("name", category.name).execute()
        if existing.data:
            api_error("CATEGORY_EXISTS", f"Ya tienes una categoría llamada '{category.name}'", status.HTTP_400_BAD_REQUEST)
        
        # Verificar que no choque con una por defecto
        default_exists = supabase.table("categories").select("id").eq("name", category.name).eq("is_default", True).execute()
        if default_exists.data:
            api_error("CATEGORY_DEFAULT_EXISTS", f"Ya existe una categoría por defecto llamada '{category.name}'", status.HTTP_400_BAD_REQUEST)
        
        now_iso = datetime.now(timezone.utc).isoformat()
        category_data = {
            "user_id": user_id,
            "name": category.name,
            "icon": category.icon,
            "color": category.color,
            "is_default": False,
            "created_at": now_iso,
            "updated_at": now_iso
        }
        
        response = supabase.table("categories").insert(category_data).execute()
        if not response.data:
            api_error("CATEGORY_CREATE_FAILED", "No se pudo crear la categoría.", status.HTTP_400_BAD_REQUEST)
            
        return _row_to_response(response.data[0])
        
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error creando categoría")
        api_error("CATEGORY_CREATE_FAILED", "Error interno al crear la categoría.", status.HTTP_500_INTERNAL_SERVER_ERROR)


@router.put("/{category_id}", response_model=CategoryResponse)
async def update_category(
    category_id: str,
    category: CategoryUpdate,
    current_user: dict = Depends(get_current_user)
):
    """Actualizar una categoría personalizada."""
    user_id = current_user.get("id")
    
    try:
        supabase = get_supabase_admin()
        
        # Verificar existencia
        check = supabase.table("categories").select("*").eq("id", category_id).execute()
        if not check.data:
            api_error("CATEGORY_NOT_FOUND", "Categoría no encontrada.", status.HTTP_404_NOT_FOUND)
        
        category_data = check.data[0]
        
        if category_data.get("is_default", False):
            api_error("CATEGORY_DEFAULT_IMMUTABLE", "No se pueden editar las categorías por defecto.", status.HTTP_403_FORBIDDEN)
            
        if category_data.get("user_id") != user_id:
            api_error("CATEGORY_FORBIDDEN", "No tienes permiso para editar esta categoría.", status.HTTP_403_FORBIDDEN)
        
        update_data = category.model_dump(exclude_unset=True, exclude_none=True)
        if not update_data:
            api_error("CATEGORY_NO_CHANGES", "No se enviaron campos para actualizar.", status.HTTP_400_BAD_REQUEST)
            
        update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
        
        # Verificar conflicto de nombre
        if "name" in update_data:
            existing = supabase.table("categories").select("id").eq("user_id", user_id).eq("name", update_data["name"]).neq("id", category_id).execute()
            if existing.data:
                api_error("CATEGORY_EXISTS", f"Ya tienes una categoría llamada '{update_data['name']}'", status.HTTP_400_BAD_REQUEST)
        
        response = supabase.table("categories").update(update_data).eq("id", category_id).execute()
        if not response.data:
            api_error("CATEGORY_UPDATE_FAILED", "No se pudo actualizar la categoría.", status.HTTP_400_BAD_REQUEST)
            
        return _row_to_response(response.data[0])
        
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error actualizando categoría")
        api_error("CATEGORY_UPDATE_FAILED", "Error interno al actualizar la categoría.", status.HTTP_500_INTERNAL_SERVER_ERROR)


@router.delete("/{category_id}")
async def delete_category(
    category_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Eliminar una categoría personalizada."""
    user_id = current_user.get("id")
    
    try:
        supabase = get_supabase_admin()
        
        check = supabase.table("categories").select("*").eq("id", category_id).execute()
        if not check.data:
            api_error("CATEGORY_NOT_FOUND", "Categoría no encontrada.", status.HTTP_404_NOT_FOUND)
            
        category_data = check.data[0]
        
        if category_data.get("is_default", False):
            api_error("CATEGORY_DEFAULT_IMMUTABLE", "No se pueden eliminar las categorías por defecto.", status.HTTP_403_FORBIDDEN)
            
        if category_data.get("user_id") != user_id:
            api_error("CATEGORY_FORBIDDEN", "No tienes permiso para eliminar esta categoría.", status.HTTP_403_FORBIDDEN)
        
        supabase.table("categories").delete().eq("id", category_id).execute()
        return {"message": "Categoría eliminada correctamente"}
        
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error eliminando categoría")
        api_error("CATEGORY_DELETE_FAILED", "Error interno al eliminar la categoría.", status.HTTP_500_INTERNAL_SERVER_ERROR)


@router.post("/ensure-default")
async def ensure_default_categories_endpoint():
    """
    Endpoint manual para asegurar que las categorías por defecto existan.
    (Se ejecuta una sola vez o cuando se necesite restaurar).
    """
    try:
        created = await _ensure_defaults_once()
        if created > 0:
            logger.info(f"Se crearon {created} categorías por defecto.")
        return {"message": f"Categorías por defecto aseguradas. Creadas: {created}"}
    except Exception as e:
        logger.exception("Error asegurando categorías por defecto")
        api_error("CATEGORY_ENSURE_FAILED", "Error al asegurar categorías por defecto.", status.HTTP_500_INTERNAL_SERVER_ERROR)