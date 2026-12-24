from datetime import datetime, timezone
import hashlib
from html import escape
import os
import re
from typing import Any

from dotenv import load_dotenv
import httpx
from supabase import create_client

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip()
SUPABASE_SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY", "").strip()

_BRAND_ALIASES: dict[str, str] = {
    "xiaomi": "Xiaomi",
    "redmi": "Xiaomi",
    "poco": "POCO",
    "samsung": "Samsung",
    "lg": "LG",
    "motorola": "Motorola",
    "moto": "Motorola",
    "apple": "Apple",
    "macos": "Apple",
    "ios": "Apple",
    "huawei": "Huawei",
    "honor": "Honor",
    "google": "Google",
    "oneplus": "OnePlus",
    "oppo": "OPPO",
    "vivo": "Vivo",
    "realme": "Realme",
    "sony": "Sony",
    "nokia": "Nokia",
    "asus": "ASUS",
    "lenovo": "Lenovo",
    "hp": "HP",
    "dell": "Dell",
    "microsoft": "Microsoft",
    "windows": "Windows",
    "linux": "Linux",
    "android": "Android",
    "web": "Web",
}

_MODEL_ALIASES: dict[str, tuple[str, str]] = {
    "2412dpc0ag": ("POCO", "X7 Pro"),
    "2412dpc0ai": ("POCO", "X7 Pro"),
    "poco x7 pro": ("POCO", "X7 Pro"),
    "2311drk48g": ("POCO", "X6 Pro 5G"),
    "23122pcd1g": ("POCO", "X6 Pro 5G"),
    "23073rpbfg": ("Xiaomi", "Redmi Pad SE"),
    "23073rpbfi": ("Xiaomi", "Redmi Pad SE"),
    "sm-a356e": ("Samsung", "Galaxy A35"),
    "sm-a356b": ("Samsung", "Galaxy A35"),
}

_BRAND_EMAIL_STYLES: dict[str, tuple[str, str]] = {
    "poco": ("#FFD400", "#111827"),
    "xiaomi": ("#FF6900", "#FFFFFF"),
    "redmi": ("#FF6900", "#FFFFFF"),
    "samsung": ("#1428A0", "#FFFFFF"),
    "motorola": ("#5C92FA", "#FFFFFF"),
    "lg": ("#A50034", "#FFFFFF"),
    "nokia": ("#124191", "#FFFFFF"),
    "google": ("#4285F4", "#FFFFFF"),
    "apple": ("#111827", "#FFFFFF"),
    "windows": ("#0078D4", "#FFFFFF"),
    "microsoft": ("#0078D4", "#FFFFFF"),
    "linux": ("#334155", "#FFFFFF"),
    "android": ("#16A34A", "#FFFFFF"),
    "web": ("#475569", "#FFFFFF"),
}

_KNOWN_BROWSERS = {
    "firefox": "Firefox",
    "brave": "Brave",
    "chrome": "Chrome",
    "edge": "Edge",
    "edg": "Edge",
    "opera": "Opera",
    "opr": "Opera",
    "safari": "Safari",
}


def _get_supabase_admin():
    if not SUPABASE_URL or not SUPABASE_SERVICE_KEY:
        raise RuntimeError("Configuración de Supabase incompleta en login_alerts.py")
    return create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)


def _clean_optional(value: str | None) -> str:
    cleaned = (value or "").strip()
    if not cleaned or cleaned.lower() in (
        "unknown",
        "null",
        "none",
        "other",
        "desconocido",
        "desconocida",
        "no especificada",
        "no especificado",
    ):
        return ""
    return cleaned


def _normalize_login_type(auth_method: str | None) -> str:
    cleaned = (auth_method or "").strip().lower()
    if not cleaned:
        return "password"
    if cleaned in ("2fa_backup_code", "two_factor", "two_factor_pending"):
        return "2fa"
    return cleaned


def _is_android_signal(model: str | None, os_name: str | None, user_agent: str | None) -> bool:
    combined = f"{model or ''} {os_name or ''} {user_agent or ''}".lower()
    return "android" in combined


def _infer_web_brand(model_lower: str, os_lower: str, ua_lower: str) -> str:
    combined = f"{model_lower} {os_lower} {ua_lower}"
    if "android" in combined:
        return "Android"
    if any(token in combined for token in ("mac", "darwin", "iphone", "ipad", "ios")):
        return "Apple"
    if any(token in combined for token in ("windows", "win64", "win32", "wow64")):
        return "Windows"
    if any(token in combined for token in ("linux", "x11", "ubuntu", "debian", "fedora")):
        return "Linux"
    return "Web"


def _clean_model_prefix(model: str, is_android_web: bool) -> str:
    cleaned = re.sub(
        r"^(no especificada|no especificado|desconocido|desconocida)\s+",
        "",
        model,
        flags=re.IGNORECASE,
    ).strip()

    if is_android_web:
        cleaned = re.sub(r"\bandroid\s+pc\s+linux\b", "Navegador Android", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\bpc\s+linux\b", "Android", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
        if cleaned.lower() in ("", "linux", "android"):
            return "Navegador Android"

    return cleaned


def _normalize_brand_and_model(
    *,
    device_brand: str | None,
    device_model: str | None,
    fallback_label: str,
    user_agent: str,
    os_name: str | None = None,
    is_web: bool | None = None,
) -> tuple[str, str]:
    raw_brand = _clean_optional(device_brand)
    raw_model = _clean_optional(device_model)
    fallback = _clean_optional(fallback_label)
    ua_lower = (user_agent or "").lower()
    os_lower = _clean_optional(os_name).lower()
    is_android_web = bool(is_web) and _is_android_signal(raw_model or fallback, os_name, user_agent)

    model_key = raw_model.lower()
    if model_key in _MODEL_ALIASES and not is_android_web:
        return _MODEL_ALIASES[model_key]

    model = raw_model
    if not model and fallback and fallback.lower() not in ("dispositivo", "dispositivo desconocido"):
        model = fallback

    model = _clean_model_prefix(model, is_android_web)

    brand_key = raw_brand.lower()
    brand = _BRAND_ALIASES.get(brand_key, raw_brand)

    model_lower = model.lower()
    if is_android_web:
        brand = "Android"
    elif "poco" in model_lower:
        brand = "POCO"
    elif "redmi" in model_lower or "xiaomi" in model_lower:
        brand = "Xiaomi"
    elif not brand:
        for token, canonical in _BRAND_ALIASES.items():
            if token in ("windows", "linux", "android", "web", "macos", "ios"):
                continue
            if re.search(rf"\b{re.escape(token)}\b", model_lower) or re.search(
                rf"\b{re.escape(token)}\b", ua_lower
            ):
                brand = canonical
                break

    if brand and model.lower().startswith(brand.lower() + " "):
        model = model[len(brand) + 1 :].strip()

    if not model:
        model = "Navegador Android" if is_android_web else (user_agent or "Navegador web").strip()[:80]
    if not brand:
        brand = _infer_web_brand(model.lower(), os_lower, ua_lower)

    return brand, model


def _normalize_browser_name(browser: str | None, user_agent: str) -> str:
    clean = _clean_optional(browser)
    lower = clean.lower()
    if lower in _KNOWN_BROWSERS:
        return _KNOWN_BROWSERS[lower]

    ua = (user_agent or "").lower()
    if "brave" in ua:
        return "Brave"
    if "edg" in ua or "edge" in ua:
        return "Edge"
    if "opr" in ua or "opera" in ua:
        return "Opera"
    if "firefox" in ua:
        return "Firefox"
    if "chrome" in ua and "safari" in ua:
        return "Chrome"
    if "safari" in ua and "chrome" not in ua:
        return "Safari"

    return clean or "Navegador web"


def _is_web_login(
    *,
    is_web: bool | None,
    browser: str | None,
    app_version: str | None,
    os_name: str | None,
    user_agent: str,
) -> bool:
    if is_web is not None:
        return bool(is_web)
    if _clean_optional(app_version):
        return False

    browser_clean = _clean_optional(browser).lower()
    if browser_clean in _KNOWN_BROWSERS or browser_clean == "navegador web":
        return True

    ua_lower = (user_agent or "").lower()
    if any(token in ua_lower for token in ("mozilla/", "firefox", "edg/", "opr/", "brave")):
        return "wv" not in ua_lower and "; wv)" not in ua_lower

    return _clean_optional(os_name).lower() in ("windows", "macos", "linux", "android", "web")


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


def _build_device_label(*, device_brand: str, device_model: str) -> str:
    brand = _clean_optional(device_brand)
    model = _clean_optional(device_model)

    if brand and model:
        if model.lower().startswith(brand.lower()):
            return model
        return f"{brand} {model}"
    return model or brand or "Navegador web"


def _format_system_label(os_name: str | None, os_version: str | None, is_android_web: bool = False) -> str:
    name = _clean_optional(os_name)
    version = _clean_optional(os_version)

    if is_android_web and (not name or name.lower() == "linux"):
        name = "Android"

    if version and name and version.lower().startswith(name.lower()):
        return version
    if name and version:
        return f"{name} {version}"
    return version or name


def _build_device_hash(
    *,
    device_brand: str,
    device_model: str,
    os_name: str | None,
    user_agent: str,
) -> tuple[str, bool]:
    brand = _clean_optional(device_brand).lower()
    model = _clean_optional(device_model).lower()
    os_val = _clean_optional(os_name).lower()
    ua_val = _clean_optional(user_agent).lower()

    has_reliable_fingerprint = bool(model or os_val)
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


def _build_pill_html(label: str, style_key: str | None = None) -> str:
    key = (style_key or label).strip().lower()
    if key in ("macos", "mac os x", "ios"):
        key = "apple"
    if key.startswith("android"):
        key = "android"
    style = _BRAND_EMAIL_STYLES.get(key)
    safe_label = escape(label)

    if style:
        bg, fg = style
        return (
            f'<span style="display:inline-block;background:{bg};color:{fg};'
            f'padding:2px 9px;border-radius:999px;font-size:12px;font-weight:700;">'
            f"{safe_label}</span>"
        )

    return (
        f'<span style="display:inline-block;background:#E5E7EB;color:#111827;'
        f'padding:2px 9px;border-radius:999px;font-size:12px;font-weight:700;">'
        f"{safe_label}</span>"
    )


def _build_brand_badge_html(device_brand: str) -> str:
    return _build_pill_html(device_brand, device_brand)


def _send_alert_email_sendgrid_sync(
    *,
    to_email: str,
    user_name: str,
    auth_method: str,
    device_brand: str,
    device_model: str,
    os_name: str | None,
    os_version: str | None,
    browser: str | None,
    is_web: bool | None,
    user_agent: str,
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

    web_login = _is_web_login(
        is_web=is_web,
        browser=browser,
        app_version=app_version,
        os_name=os_name,
        user_agent=user_agent,
    )
    is_android_web = web_login and _is_android_signal(device_model, os_name, user_agent)

    safe_name = escape(user_name)
    safe_email = escape(to_email)
    safe_method = escape(_format_auth_method(auth_method))
    clean_model = _clean_model_prefix(device_model, is_android_web)
    safe_model = escape(clean_model)
    safe_ip = escape(ip_address)
    safe_occurred_at = escape(occurred_at)

    browser_label = _normalize_browser_name(browser, user_agent)
    system_label = _format_system_label(os_name, os_version, is_android_web=is_android_web)
    if not system_label and web_login:
        system_label = _infer_web_brand(
            clean_model.lower(),
            "",
            (user_agent or "").lower(),
        )

    status_text = (
        "Nuevo dispositivo detectado"
        if is_new_device
        else "Alerta activada por configuración de cada inicio de sesión"
    )

    if web_login:
        os_key = "Android" if is_android_web else (os_name or system_label)
        os_badge = _build_pill_html(system_label or "Web", os_key)
        identity_rows = (
            f"<li><strong>S.O:</strong> {os_badge}</li>"
            f"<li><strong>Modelo:</strong> {safe_model}</li>"
            f"<li><strong>Navegador:</strong> {escape(browser_label)}</li>"
        )
    else:
        brand_badge = _build_brand_badge_html(device_brand)
        identity_rows = (
            f"<li><strong>Marca:</strong> {brand_badge}</li>"
            f"<li><strong>Modelo:</strong> {safe_model}</li>"
        )
        if system_label:
            identity_rows += f"<li><strong>Sistema:</strong> {escape(system_label)}</li>"

    extra_rows = ""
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
          {identity_rows}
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
    browser: str | None = None,
    is_web: bool | None = None,
    app_version: str | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    normalized_auth_method = (auth_method or "password").strip() or "password"
    normalized_login_type = _normalize_login_type(normalized_auth_method)

    try:
        supabase_admin = _get_supabase_admin()

        resolved_name, resolved_email = _resolve_identity(
            supabase_admin,
            user_id=user_id,
            user_email=user_email,
            user_name=user_name,
        )
        normalized_brand, normalized_model = _normalize_brand_and_model(
            device_brand=device_brand,
            device_model=device_model,
            fallback_label=device_label,
            user_agent=user_agent,
            os_name=os_name,
            is_web=is_web,
        )
        effective_os_name = (
            "Android"
            if bool(is_web) and _is_android_signal(normalized_model, os_name, user_agent)
            else os_name
        )
        resolved_device_label = _build_device_label(
            device_brand=normalized_brand,
            device_model=normalized_model,
        )
        device_hash, has_reliable_fingerprint = _build_device_hash(
            device_brand=normalized_brand,
            device_model=normalized_model,
            os_name=effective_os_name,
            user_agent=user_agent,
        )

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
                if (
                    "alert_on_every_login" in settings_row
                    and settings_row.get("alert_on_every_login") is not None
                ):
                    alert_on_every_login = bool(settings_row.get("alert_on_every_login"))
        except Exception as e:
            print(f"⚠️ [LOGIN_ALERTS] Error leyendo user_settings: {e}")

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
                            "auth_method": normalized_auth_method,
                            "login_type": normalized_login_type,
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

        email_sent = False
        if should_send_alert and resolved_email:
            email_sent = _send_alert_email_sendgrid_sync(
                to_email=resolved_email,
                user_name=resolved_name,
                auth_method=normalized_auth_method,
                device_brand=normalized_brand,
                device_model=normalized_model,
                os_name=effective_os_name,
                os_version=os_version,
                browser=browser,
                is_web=is_web,
                user_agent=user_agent,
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