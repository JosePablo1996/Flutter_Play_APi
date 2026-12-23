# backend/app/services/login_alerts.py
from datetime import datetime, timezone
import hashlib
from html import escape
import os
from typing import Any

from dotenv import load_dotenv
import httpx
from supabase import create_client

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip()
SUPABASE_SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY", "").strip()


def _get_supabase_admin():
    if not SUPABASE_URL or not SUPABASE_SERVICE_KEY:
        raise RuntimeError("Configuración de Supabase incompleta en login_alerts.py")
    return create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)


def _clean_optional(value: str | None) -> str:
    cleaned = (value or "").strip()
    if not cleaned or cleaned.lower() in ("unknown", "null", "none", "other"):
        return ""
    return cleaned


def _resolve_identity(
    supabase_admin,
    user_id: str,
    user_email: str,
    user_name: str,
) -> tuple[str, str]:
    resolved_email = (user_email or "").strip().lower()
    resolved_name = (user_name or "").strip()

    try:
        res = (
            supabase_admin.table("profiles")
            .select("email, full_name")
            .eq("id", user_id)
            .limit(1)
            .execute()
        )
        if res.data:
            row = res.data[0]
            resolved_email = (row.get("email") or resolved_email).strip().lower()
            resolved_name = (row.get("full_name") or resolved_name).strip()
    except Exception as e:
        print(f"⚠️ [LOGIN_ALERTS] Error leyendo profiles: {e}")

    if not resolved_name:
        if resolved_email:
            local_part = (
                resolved_email.split("@")[0]
                .replace(".", " ")
                .replace("_", " ")
                .strip()
            )
            resolved_name = local_part.title() if local_part else resolved_email
        else:
            resolved_name = "Usuario"

    return resolved_name, resolved_email


def _build_device_label(
    *,
    device_brand: str | None,
    device_model: str | None,
    fallback_label: str,
    user_agent: str,
) -> str:
    brand = _clean_optional(device_brand)
    model = _clean_optional(device_model)

    if brand and model:
        if model.lower().startswith(brand.lower()):
            return model
        return f"{brand} {model}"
    if model:
        return model
    fallback = _clean_optional(fallback_label)
    if fallback and fallback.lower() != "dispositivo":
        return fallback
    return (user_agent or "Dispositivo desconocido").strip()[:80]


def _build_device_hash(
    *,
    device_brand: str | None,
    device_model: str | None,
    os_name: str | None,
    user_agent: str,
) -> tuple[str, bool]:
    brand = _clean_optional(device_brand).lower()
    model = _clean_optional(device_model).lower()
    os_val = _clean_optional(os_name).lower()
    ua_val = _clean_optional(user_agent).lower()

    has_reliable_fingerprint = bool(brand or model or os_val)
    basis = "|".join([brand, model, os_val, ua_val])
    return hashlib.sha256(basis.encode("utf-8")).hexdigest(), has_reliable_fingerprint


def _format_auth_method(auth_method: str) -> str:
    labels = {
        "password": "Contraseña",
        "otp": "Código OTP",
        "2fa": "Autenticación en dos pasos (2FA)",
        "2fa_backup_code": "Código de respaldo 2FA",
        "biometric": "Biometría / Huella",
    }
    return labels.get((auth_method or "").strip().lower(), auth_method or "Desconocido")


def _send_alert_email_sendgrid_sync(
    *,
    to_email: str,
    user_name: str,
    auth_method: str,
    device_label: str,
    os_version: str | None,
    app_version: str | None,
    ip_address: str,
    occurred_at: str,
    is_new_device: bool,
) -> bool:
    api_key = os.getenv("SENDGRID_API_KEY", "").strip()
    from_email = (
        os.getenv("SENDGRID_FROM_EMAIL") or os.getenv("ALERT_FROM_EMAIL") or ""
    ).strip()
    from_name = (
        os.getenv("SENDGRID_FROM_NAME")
        or os.getenv("ALERT_FROM_NAME")
        or "Flutter Play Seguridad"
    ).strip()

    if not api_key or not from_email:
        print("⚠️ [LOGIN_ALERTS] SENDGRID_API_KEY o SENDGRID_FROM_EMAIL no configurados")
        return False

    safe_name = escape(user_name)
    safe_email = escape(to_email)
    safe_method = escape(_format_auth_method(auth_method))
    safe_device = escape(device_label)
    safe_ip = escape(ip_address)
    safe_occurred_at = escape(occurred_at)

    status_text = (
        "Nuevo dispositivo detectado"
        if is_new_device
        else "Alerta activada por configuración de cada inicio de sesión"
    )

    extra_rows = ""
    if _clean_optional(os_version):
        extra_rows += f"<li><strong>Sistema:</strong> {escape(os_version.strip())}</li>"
    if _clean_optional(app_version):
        extra_rows += f"<li><strong>App:</strong> {escape(app_version.strip())}</li>"

    html_body = f"""
    <div style="font-family: Arial, sans-serif; line-height: 1.6; color: #111827; max-width: 560px; margin: 0 auto;">
      <h2 style="margin-bottom: 8px;">Alerta de seguridad — Flutter Play</h2>
      <p style="margin-top: 0; color: #374151;">
        Hola <strong>{safe_name}</strong> ({safe_email}), se registró un inicio de sesión en tu cuenta.
      </p>
      <div style="background: #F9FAFB; border: 1px solid #E5E7EB; border-radius: 10px; padding: 14px; margin: 16px 0;">
        <p style="margin: 0 0 8px;"><strong>Motivo:</strong> {status_text}</p>
        <ul style="margin: 0; padding-left: 18px;">
          <li><strong>Método:</strong> {safe_method}</li>
          <li><strong>Dispositivo:</strong> {safe_device}</li>
          {extra_rows}
          <li><strong>Dirección IP:</strong> {safe_ip}</li>
          <li><strong>Fecha (UTC):</strong> {safe_occurred_at}</li>
        </ul>
      </div>
      <p style="font-size: 13px; color: #4B5563;">
        Si fuiste tú, puedes ignorar este mensaje. Si no reconoces este acceso, cambia tu contraseña
        y cierra tus sesiones activas desde la sección <strong>Seguridad</strong> en Flutter Play.
      </p>
    </div>
    """

    payload = {
        "personalizations": [{"to": [{"email": to_email}]}],
        "from": {"email": from_email, "name": from_name},
        "subject": "Alerta de seguridad: nuevo inicio de sesión en Flutter Play",
        "content": [{"type": "text/html", "value": html_body}],
    }

    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(
                "https://api.sendgrid.com/v3/mail/send",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            if 200 <= resp.status_code < 300:
                print(f"✅ [LOGIN_ALERTS] Correo enviado vía SendGrid a {to_email}")
                return True
            print(f"⚠️ [LOGIN_ALERTS] SendGrid {resp.status_code}: {resp.text}")
            return False
    except Exception as e:
        print(f"⚠️ [LOGIN_ALERTS] Error enviando correo vía SendGrid: {e}")
        return False


def record_login_and_maybe_alert_sync(
    *,
    user_id: str,
    user_email: str,
    user_name: str,
    auth_method: str = "password",
    ip_address: str = "unknown",
    user_agent: str = "",
    device_label: str = "Dispositivo",
    location_label: str | None = None,
    device_brand: str | None = None,
    device_model: str | None = None,
    os_name: str | None = None,
    os_version: str | None = None,
    app_version: str | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)

    try:
        supabase_admin = _get_supabase_admin()

        resolved_name, resolved_email = _resolve_identity(
            supabase_admin,
            user_id=user_id,
            user_email=user_email,
            user_name=user_name,
        )
        resolved_device_label = _build_device_label(
            device_brand=device_brand,
            device_model=device_model,
            fallback_label=device_label,
            user_agent=user_agent,
        )
        device_hash, has_reliable_fingerprint = _build_device_hash(
            device_brand=device_brand,
            device_model=device_model,
            os_name=os_name,
            user_agent=user_agent,
        )

        # 1. Leer preferencia de alertas del usuario (por defecto activa si no hay fila)
        email_alerts_enabled = True
        alert_on_every_login = os.getenv("LOGIN_ALERTS_EVERY_LOGIN", "true").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        try:
            settings_res = (
                supabase_admin.table("user_settings")
                .select("email_alerts_enabled, alert_on_every_login")
                .eq("user_id", user_id)
                .limit(1)
                .execute()
            )
            settings_row = settings_res.data[0] if settings_res.data else None
            if settings_row:
                email_alerts_enabled = bool(settings_row.get("email_alerts_enabled", True))
                if "alert_on_every_login" in settings_row and settings_row.get("alert_on_every_login") is not None:
                    alert_on_every_login = bool(settings_row.get("alert_on_every_login"))
        except Exception as e:
            print(f"⚠️ [LOGIN_ALERTS] Error leyendo user_settings: {e}")

        # 2. Detectar si el dispositivo/huella ya había entrado antes
        is_new_device = True
        if has_reliable_fingerprint:
            try:
                seen_res = (
                    supabase_admin.table("login_history")
                    .select("id")
                    .eq("user_id", user_id)
                    .eq("device_hash", device_hash)
                    .limit(1)
                    .execute()
                )
                is_new_device = not bool(seen_res.data)
            except Exception as e:
                print(f"⚠️ [LOGIN_ALERTS] Error consultando device_hash en login_history: {e}")

        should_send_alert = email_alerts_enabled and (
            is_new_device or alert_on_every_login
        )

        # 3. Registrar acceso en public.login_history incluyendo email (NOT NULL)
        inserted_id = None
        if not resolved_email:
            print(
                f"⚠️ [LOGIN_ALERTS] Sin email para user_id={user_id}; se omite insert en login_history"
            )
        else:
            try:
                insert_res = (
                    supabase_admin.table("login_history")
                    .insert(
                        {
                            "user_id": user_id,
                            "email": resolved_email,
                            "auth_method": auth_method,
                            "device_label": resolved_device_label,
                            "device_hash": device_hash,
                            "ip_address": ip_address,
                            "user_agent": user_agent,
                            "location_label": location_label,
                            "is_new_device": is_new_device,
                            "alert_sent": False,
                            "created_at": now.isoformat(),
                        }
                    )
                    .execute()
                )
                inserted_id = insert_res.data[0]["id"] if insert_res.data else None
            except Exception as e:
                print(f"⚠️ [LOGIN_ALERTS] Error insertando en login_history: {e}")

        # 4. Enviar alerta por SendGrid y actualizar alert_sent según resultado real
        email_sent = False
        if should_send_alert and resolved_email:
            email_sent = _send_alert_email_sendgrid_sync(
                to_email=resolved_email,
                user_name=resolved_name,
                auth_method=auth_method,
                device_label=resolved_device_label,
                os_version=os_version,
                app_version=app_version,
                ip_address=ip_address,
                occurred_at=now.strftime("%Y-%m-%d %H:%M:%S UTC"),
                is_new_device=is_new_device,
            )

            if inserted_id and email_sent:
                try:
                    supabase_admin.table("login_history").update(
                        {"alert_sent": True}
                    ).eq("id", inserted_id).execute()
                except Exception as e:
                    print(f"⚠️ [LOGIN_ALERTS] Error actualizando alert_sent: {e}")

        return {
            "is_new_device": is_new_device,
            "alert_queued": should_send_alert,
            "alert_sent": email_sent,
        }
    except Exception as e:
        print(f"⚠️ [LOGIN_ALERTS] Error en record_login_and_maybe_alert_sync: {e}")
        return {
            "is_new_device": False,
            "alert_queued": False,
            "alert_sent": False,
        }