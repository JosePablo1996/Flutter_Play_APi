# backend/app/routers/profile.py
from datetime import datetime, timezone
from typing import Optional
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from pydantic import BaseModel

from ..auth_utils import get_current_user
from ..database import get_supabase_admin

router = APIRouter(prefix="/profile", tags=["Perfil"])

ALLOWED_IMAGE_TYPES = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
MAX_AVATAR_BYTES = 5 * 1024 * 1024   # 5 MB
MAX_BANNER_BYTES = 8 * 1024 * 1024   # 8 MB


# ============================================
# MODELOS DE DATOS
# ============================================

class ProfileUpdate(BaseModel):
    full_name: Optional[str] = None
    student_id: Optional[str] = None
    university: Optional[str] = None
    currency: Optional[str] = None
    monthly_budget: Optional[float] = None
    avatar_url: Optional[str] = None
    banner_url: Optional[str] = None
    biometric_enabled: Optional[bool] = None
    notifications_enabled: Optional[bool] = None


class UserResponse(BaseModel):
    id: str
    email: str
    full_name: Optional[str] = None
    student_id: Optional[str] = None
    university: Optional[str] = None
    avatar_url: Optional[str] = None
    banner_url: Optional[str] = None
    currency: str = "USD"
    monthly_budget: float = 1000
    role: str = "user"
    two_factor_enabled: bool = False
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


def _build_user_response(profile: dict) -> UserResponse:
    return UserResponse(
        id=str(profile.get("id", "")),
        email=str(profile.get("email", "")),
        full_name=profile.get("full_name"),
        student_id=profile.get("student_id"),
        university=profile.get("university"),
        avatar_url=profile.get("avatar_url"),
        banner_url=profile.get("banner_url"),
        currency=profile.get("currency") or "USD",
        monthly_budget=float(profile.get("monthly_budget") or 1000),
        role=profile.get("role") or "user",
        two_factor_enabled=bool(profile.get("two_factor_enabled", False)),
        created_at=profile.get("created_at"),
        updated_at=profile.get("updated_at"),
    )


def _extract_public_url(storage_response: object) -> str:
    if isinstance(storage_response, str):
        return storage_response
    if isinstance(storage_response, dict):
        data = storage_response.get("data") or storage_response
        if isinstance(data, dict):
            return str(data.get("publicUrl") or data.get("public_url") or "")
    public_url = getattr(storage_response, "public_url", None) or getattr(
        storage_response, "publicUrl", None
    )
    return str(public_url or "")


async def _upload_profile_media(
    *,
    file: UploadFile,
    bucket: str,
    column: str,
    max_bytes: int,
    current_user: dict,
) -> UserResponse:
    user_id = current_user.get("id") or current_user.get("sub")
    user_email = current_user.get("email")

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario no autenticado",
        )

    content_type = (file.content_type or "").lower().strip()
    if content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Formato no soportado. Usa JPG, PNG o WEBP.",
        )

    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El archivo está vacío.",
        )
    if len(content) > max_bytes:
        max_mb = max_bytes // (1024 * 1024)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"La imagen supera el límite de {max_mb} MB.",
        )

    ext = ALLOWED_IMAGE_TYPES[content_type]
    object_path = f"{user_id}/{column}_{uuid.uuid4().hex}.{ext}"
    now_iso = datetime.now(timezone.utc).isoformat()

    try:
        supabase_admin = get_supabase_admin()
        bucket_client = supabase_admin.storage.from_(bucket)

        bucket_client.upload(
            path=object_path,
            file=content,
            file_options={
                "content-type": content_type,
                "upsert": "true",
            },
        )

        raw_public_url = bucket_client.get_public_url(object_path)
        public_url = _extract_public_url(raw_public_url)
        if not public_url:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="No se pudo obtener la URL pública de la imagen",
            )

        update_res = (
            supabase_admin.table("profiles")
            .update({
                column: public_url,
                "updated_at": now_iso,
            })
            .eq("id", user_id)
            .execute()
        )

        if not update_res.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Perfil no encontrado para actualizar la imagen",
            )

        profile = dict(update_res.data[0])
        if user_email and not profile.get("email"):
            profile["email"] = user_email

        print(f"✅ [PROFILE] {column} actualizado para: {user_email}")
        return _build_user_response(profile)

    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [PROFILE] Error subiendo {column}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al subir {column}: {str(e)}",
        )


# ============================================
# ENDPOINTS
# ============================================

@router.get("", response_model=UserResponse)
@router.get("/", response_model=UserResponse, include_in_schema=False)
async def get_profile(current_user: dict = Depends(get_current_user)):
    """Obtener perfil del usuario actual"""
    user_id = current_user.get("id") or current_user.get("sub")
    user_email = current_user.get("email")

    print(f"👤 [PROFILE] Obteniendo perfil para: {user_email}")

    supabase_admin = get_supabase_admin()
    response = supabase_admin.table("profiles").select("*").eq("id", user_id).execute()

    if not response.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Perfil no encontrado",
        )

    profile = response.data[0]
    print(f"✅ [PROFILE] Perfil obtenido - Rol: {profile.get('role', 'user')}")
    return _build_user_response(profile)


@router.put("", response_model=UserResponse)
@router.put("/", response_model=UserResponse, include_in_schema=False)
async def update_profile(
    profile_data: ProfileUpdate,
    current_user: dict = Depends(get_current_user),
):
    """Actualizar perfil del usuario actual"""
    user_id = current_user.get("id") or current_user.get("sub")
    user_email = current_user.get("email")

    print(f"👤 [PROFILE] Actualizando perfil para: {user_email}")

    update_data = profile_data.model_dump(exclude_unset=True)
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    update_data.pop("role", None)

    try:
        supabase_admin = get_supabase_admin()
        response = (
            supabase_admin.table("profiles")
            .update(update_data)
            .eq("id", user_id)
            .execute()
        )

        if not response.data:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Error al actualizar el perfil",
            )

        profile = response.data[0]
        print(f"✅ [PROFILE] Perfil actualizado para: {user_email}")
        return _build_user_response(profile)

    except HTTPException:
        raise
    except Exception as e:
        print(f"❌ [PROFILE] Error: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al actualizar perfil: {str(e)}",
        )


@router.post("/avatar", response_model=UserResponse)
async def upload_avatar(
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    """Subir y actualizar el avatar del usuario en Supabase Storage"""
    return await _upload_profile_media(
        file=file,
        bucket="avatars",
        column="avatar_url",
        max_bytes=MAX_AVATAR_BYTES,
        current_user=current_user,
    )


@router.post("/banner", response_model=UserResponse)
async def upload_banner(
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    """Subir y actualizar el banner del usuario en Supabase Storage"""
    return await _upload_profile_media(
        file=file,
        bucket="banners",
        column="banner_url",
        max_bytes=MAX_BANNER_BYTES,
        current_user=current_user,
    )


@router.get("/admin/users")
async def get_all_users(current_user: dict = Depends(get_current_user)):
    """Obtener todos los usuarios (solo para administradores)"""
    if current_user.get("role", "user") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acceso denegado. Se requieren privilegios de administrador.",
        )

    supabase_admin = get_supabase_admin()
    response = (
        supabase_admin.table("profiles")
        .select("id, email, full_name, role, created_at")
        .execute()
    )
    return response.data


@router.put("/admin/role/{user_id}")
async def update_user_role(
    user_id: str,
    role: str,
    current_user: dict = Depends(get_current_user),
):
    """Actualizar el rol de un usuario (solo para administradores)"""
    if current_user.get("role", "user") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acceso denegado. Se requieren privilegios de administrador.",
        )

    if role not in ["user", "admin"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Rol inválido. Los roles permitidos son: user, admin",
        )

    supabase_admin = get_supabase_admin()
    response = (
        supabase_admin.table("profiles")
        .update({
            "role": role,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })
        .eq("id", user_id)
        .execute()
    )

    if not response.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Usuario no encontrado",
        )

    return {"message": f"Rol actualizado a {role} correctamente", "user": response.data[0]}