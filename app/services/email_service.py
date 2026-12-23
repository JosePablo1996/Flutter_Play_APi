import asyncio
from html import escape
import os
from typing import Optional

from dotenv import load_dotenv
from sendgrid import SendGridAPIClient
from sendgrid.helpers.mail import Mail

load_dotenv()

FROM_EMAIL = (os.getenv("SENDGRID_FROM_EMAIL") or "noreply@flutterplay.app").strip()
FROM_NAME = (
    os.getenv("SENDGRID_FROM_NAME")
    or os.getenv("ALERT_FROM_NAME")
    or "Flutter Play Support"
).strip()
SECURITY_URL = (
    os.getenv("SECURITY_PAGE_URL") or "https://flutterplay.app/security"
).strip()
SESSIONS_URL = (
    os.getenv("SECURITY_SESSIONS_URL") or "https://flutterplay.app/security/sessions"
).strip()

_BRAND_STYLES: dict[str, tuple[str, str]] = {
    "poco": ("#FFD400", "#111827"),
    "xiaomi": ("#FF6900", "#FFFFFF"),
    "redmi": ("#FF6900", "#FFFFFF"),
    "samsung": ("#1428A0", "#FFFFFF"),
    "motorola": ("#5C92FA", "#FFFFFF"),
    "lg": ("#A50034", "#FFFFFF"),
    "nokia": ("#124191", "#FFFFFF"),
    "google": ("#4285F4", "#FFFFFF"),
    "apple": ("#111827", "#FFFFFF"),
}


def _get_api_key() -> Optional[str]:
    api_key = (os.getenv("SENDGRID_API_KEY") or "").strip()
    return api_key or None


def _send_mail_sync(message: Mail) -> Optional[int]:
    api_key = _get_api_key()
    if not api_key:
        return None
    sg = SendGridAPIClient(api_key)
    response = sg.send(message)
    return response.status_code


def _build_brand_pill(brand: Optional[str]) -> str:
    clean = (brand or "").strip()
    if not clean or clean.lower() in ("unknown", "null", "none", "n/a"):
        return escape(clean or "No especificada")

    style = _BRAND_STYLES.get(clean.lower())
    safe_brand = escape(clean)
    if style:
        bg, fg = style
        return (
            f'<span style="display:inline-block;background:{bg};color:{fg};'
            f'padding:2px 9px;border-radius:999px;font-size:11px;font-weight:700;">'
            f"{safe_brand}</span>"
        )
    return safe_brand


def _build_change_type_badge(change_type_value: Optional[str]) -> str:
    raw = (change_type_value or "").strip()
    lower = raw.lower()
    safe_raw = escape(raw)

    if any(token in lower for token in ("disable", "disabled", "revoked", "off")):
        return (
            '<span style="display:inline-block;background:#EF4444;color:#FFFFFF;'
            'padding:2px 9px;border-radius:999px;font-size:11px;font-weight:700;'
            'letter-spacing:0.4px;">DISABLE</span>'
        )

    if any(token in lower for token in ("enable", "enabled", "activated", "on")):
        return (
            '<span style="display:inline-block;background:#16A34A;color:#FFFFFF;'
            'padding:2px 9px;border-radius:999px;font-size:11px;font-weight:700;'
            'letter-spacing:0.4px;">ENABLE</span>'
        )

    return safe_raw


class EmailService:
    @staticmethod
    async def send_otp_email(
        to_email: str, otp_code: str, name: Optional[str] = None
    ) -> bool:
        """Send OTP code for password recovery."""
        clean_email = (to_email or "").strip().lower()
        if not clean_email:
            print("Error sending email: empty recipient")
            return False

        if not _get_api_key():
            print("⚠️ [EMAIL] SENDGRID_API_KEY no configurada; se omite send_otp_email.")
            return False

        subject = "Password Recovery - Flutter Play"
        safe_name = escape(name or "usuario")
        safe_otp = escape(otp_code)

        html_content = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="UTF-8">
            <style>
                body {{
                    font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
                    background-color: #0A0A0A;
                    margin: 0;
                    padding: 0;
                }}
                .container {{
                    max-width: 500px;
                    margin: 0 auto;
                    background: linear-gradient(135deg, #1A1A1A 0%, #0D0D0D 100%);
                    border-radius: 20px;
                    overflow: hidden;
                    box-shadow: 0 0 30px rgba(255,23,68,0.2);
                }}
                .header {{
                    background: linear-gradient(135deg, #FF1744, #00E676);
                    padding: 30px 20px;
                    text-align: center;
                }}
                .header h1 {{
                    color: white;
                    margin: 0;
                    font-size: 28px;
                    font-weight: bold;
                }}
                .content {{
                    padding: 30px;
                    text-align: center;
                }}
                .otp-code {{
                    background: linear-gradient(135deg, #FF1744, #00E676);
                    padding: 15px 30px;
                    border-radius: 12px;
                    display: inline-block;
                    margin: 20px 0;
                    font-size: 32px;
                    font-weight: bold;
                    letter-spacing: 5px;
                    color: white;
                    font-family: monospace;
                }}
                .message {{
                    color: #ffffff;
                    font-size: 16px;
                    line-height: 1.6;
                    margin: 20px 0;
                }}
                .footer {{
                    background-color: #0A0A0A;
                    padding: 20px;
                    text-align: center;
                    border-top: 1px solid rgba(255,255,255,0.1);
                }}
                .footer p {{
                    color: rgba(255,255,255,0.5);
                    font-size: 12px;
                    margin: 5px 0;
                }}
                .warning {{
                    background-color: rgba(255,23,68,0.1);
                    border-left: 4px solid #FF1744;
                    padding: 12px;
                    margin-top: 20px;
                    font-size: 12px;
                    color: rgba(255,255,255,0.7);
                    border-radius: 8px;
                }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <h1>Flutter Play</h1>
                </div>
                <div class="content">
                    <p class="message">
                        Hola {safe_name},<br><br>
                        Hemos recibido una solicitud para restablecer tu contrasena.
                        Utiliza el siguiente codigo para completar el proceso:
                    </p>
                    <div class="otp-code">{safe_otp}</div>
                    <p class="message">
                        Este codigo es valido por <strong>10 minutos</strong>.
                    </p>
                    <div class="warning">
                        Si no solicitaste este cambio, ignora este correo.
                        Tu cuenta permanece segura.
                    </div>
                </div>
                <div class="footer">
                    <p>Flutter Play</p>
                    <p>(c) 2026 All rights reserved</p>
                </div>
            </div>
        </body>
        </html>
        """

        plain_text_content = (
            f"Flutter Play - Recuperacion de Contrasena\n\n"
            f"Hola {name or 'usuario'},\n\n"
            f"Tu codigo de verificacion es: {otp_code}\n\n"
            f"Flutter Play - (c) 2026 All rights reserved"
        )

        try:
            message = Mail(
                from_email=(FROM_EMAIL, FROM_NAME),
                to_emails=clean_email,
                subject=subject,
                html_content=html_content,
                plain_text_content=plain_text_content,
            )
            status_code = await asyncio.to_thread(_send_mail_sync, message)
            print(f"Email sent to {clean_email}. Status: {status_code}")
            return status_code is not None and 200 <= status_code < 300
        except Exception as e:
            print(f"Error sending email: {str(e)}")
            return False

    @staticmethod
    async def send_login_otp_email(
        to_email: str, otp_code: str, name: Optional[str] = None
    ) -> bool:
        """Send OTP code for passwordless login."""
        clean_email = (to_email or "").strip().lower()
        if not clean_email:
            print("Error sending login OTP email: empty recipient")
            return False

        if not _get_api_key():
            print("⚠️ [EMAIL] SENDGRID_API_KEY no configurada; se omite send_login_otp_email.")
            return False

        subject = "Access Code - Flutter Play"
        safe_name = escape(name or "usuario")
        safe_otp = escape(otp_code)

        html_content = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="UTF-8">
            <style>
                body {{
                    font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
                    background-color: #0A0A0A;
                    margin: 0;
                    padding: 0;
                }}
                .container {{
                    max-width: 500px;
                    margin: 0 auto;
                    background: linear-gradient(135deg, #1A1A1A 0%, #0D0D0D 100%);
                    border-radius: 20px;
                    overflow: hidden;
                    box-shadow: 0 0 30px rgba(0,230,118,0.2);
                }}
                .header {{
                    background: linear-gradient(135deg, #00E676, #2979FF);
                    padding: 30px 20px;
                    text-align: center;
                }}
                .header h1 {{
                    color: white;
                    margin: 0;
                    font-size: 28px;
                    font-weight: bold;
                }}
                .content {{
                    padding: 30px;
                    text-align: center;
                }}
                .otp-code {{
                    background: linear-gradient(135deg, #00E676, #2979FF);
                    padding: 15px 30px;
                    border-radius: 12px;
                    display: inline-block;
                    margin: 20px 0;
                    font-size: 32px;
                    font-weight: bold;
                    letter-spacing: 5px;
                    color: white;
                    font-family: monospace;
                }}
                .message {{
                    color: #ffffff;
                    font-size: 16px;
                    line-height: 1.6;
                    margin: 20px 0;
                }}
                .footer {{
                    background-color: #0A0A0A;
                    padding: 20px;
                    text-align: center;
                    border-top: 1px solid rgba(255,255,255,0.1);
                }}
                .footer p {{
                    color: rgba(255,255,255,0.5);
                    font-size: 12px;
                    margin: 5px 0;
                }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <h1>Flutter Play</h1>
                </div>
                <div class="content">
                    <p class="message">
                        Hola {safe_name},<br><br>
                        Tu codigo de acceso para <strong>Flutter Play</strong> es:
                    </p>
                    <div class="otp-code">{safe_otp}</div>
                    <p class="message">
                        Este codigo es valido por <strong>10 minutos</strong> y es de un solo uso.
                    </p>
                </div>
                <div class="footer">
                    <p>Flutter Play</p>
                    <p>(c) 2026 All rights reserved</p>
                </div>
            </div>
        </body>
        </html>
        """

        plain_text_content = (
            f"Flutter Play - Codigo de Acceso\n\n"
            f"Hola {name or 'usuario'},\n\n"
            f"Tu codigo de verificacion es: {otp_code}\n\n"
            f"Flutter Play - (c) 2026 All rights reserved"
        )

        try:
            message = Mail(
                from_email=(FROM_EMAIL, FROM_NAME),
                to_emails=clean_email,
                subject=subject,
                html_content=html_content,
                plain_text_content=plain_text_content,
            )
            status_code = await asyncio.to_thread(_send_mail_sync, message)
            print(f"Login OTP email sent to {clean_email}. Status: {status_code}")
            return status_code is not None and 200 <= status_code < 300
        except Exception as e:
            print(f"Error sending login OTP email: {str(e)}")
            return False

    # ============================================
    # ALERTAS DE SEGURIDAD
    # ============================================

    @staticmethod
    async def send_security_alert_email(
        to_email: str,
        alert_type: str,
        details: dict,
        name: Optional[str] = None,
    ) -> bool:
        """Send security alert email without brand PNGs or Device field."""
        clean_email = (to_email or "").strip().lower()
        if not clean_email:
            print("Error sending security alert email: empty recipient")
            return False

        if not _get_api_key():
            print(
                "⚠️ [EMAIL] SENDGRID_API_KEY no configurada; se omite send_security_alert_email."
            )
            return False

        subject = (
            f"Security Alert - {alert_type.replace('_', ' ').title()} - Flutter Play"
        )

        alert_config = {
            "password_change": {
                "title": "Password Changed",
                "color": "#FF1744",
                "icon": "🔐",
                "message": "Your account password has been changed.",
            },
            "2fa_enable": {
                "title": "Two-Factor Authentication Activated",
                "color": "#00E676",
                "icon": "🛡️",
                "message": "Two-factor authentication has been activated on your account.",
            },
            "2fa_disable": {
                "title": "Two-Factor Authentication Deactivated",
                "color": "#FF1744",
                "icon": "⚠️",
                "message": "Two-factor authentication has been deactivated on your account.",
            },
            "biometric_disabled": {
                "title": "Biometric Disabled",
                "color": "#FF1744",
                "icon": "⚠️",
                "message": "Biometric authentication has been disabled on your account.",
            },
            "new_login": {
                "title": "New Login Detected",
                "color": "#2979FF",
                "icon": "🔔",
                "message": "A new login has been detected on your account.",
            },
            "session_revoked": {
                "title": "Session Closed Remotely",
                "color": "#FF9800",
                "icon": "🚪",
                "message": "A remote session has been closed on your account.",
            },
        }

        config = alert_config.get(
            alert_type,
            {
                "title": "Security Alert",
                "color": "#FF1744",
                "icon": "⚠️",
                "message": "Activity has been detected on your account.",
            },
        )

        safe_details = dict(details or {})
        for ignored_key in (
            "location",
            "device",
            "device_name",
            "brand_logo_url",
            "app_name",
            "copyright_year",
        ):
            safe_details.pop(ignored_key, None)

        brand_val = safe_details.pop("device_brand", None)
        model_val = safe_details.pop("device_model", None)

        rows_html = ""
        if brand_val:
            rows_html += (
                f"<tr><td style='padding: 5px 0;'><strong>Brand:</strong></td>"
                f"<td style='padding: 5px 0; text-align: right;'>{_build_brand_pill(str(brand_val))}</td></tr>"
            )
        if model_val:
            rows_html += (
                f"<tr><td style='padding: 5px 0;'><strong>Model:</strong></td>"
                f"<td style='padding: 5px 0; text-align: right;'>{escape(str(model_val))}</td></tr>"
            )

        for key, value in safe_details.items():
            if value is not None and str(value).strip() != "":
                label = escape(key.replace("_", " ").title())
                if key == "change_type":
                    val_html = _build_change_type_badge(str(value))
                else:
                    val_html = escape(str(value))
                rows_html += (
                    f"<tr><td style='padding: 5px 0;'><strong>{label}:</strong></td>"
                    f"<td style='padding: 5px 0; text-align: right;'>{val_html}</td></tr>"
                )

        details_html = ""
        if rows_html:
            details_html = (
                "<div style='margin-top: 20px; padding: 15px; "
                "background-color: #1A1A1A; border-radius: 12px;'>"
                "<h3 style='margin: 0 0 10px 0; color: #ffffff; font-size: 14px;'>Details:</h3>"
                f"<table style='width: 100%; font-size: 12px; color: #94a3b8;'>{rows_html}</table>"
                "</div>"
            )

        safe_name = escape(name or "usuario")
        plain_lines = []
        if brand_val:
            plain_lines.append(f"- Brand: {brand_val}")
        if model_val:
            plain_lines.append(f"- Model: {model_val}")
        for k, v in safe_details.items():
            if v is not None and str(v).strip() != "":
                if k == "change_type":
                    lower_v = str(v).lower()
                    tag = (
                        "DISABLE"
                        if any(
                            t in lower_v
                            for t in ("disable", "disabled", "revoked", "off")
                        )
                        else "ENABLE"
                        if any(
                            t in lower_v
                            for t in ("enable", "enabled", "activated", "on")
                        )
                        else str(v)
                    )
                    plain_lines.append(f"- Change Type: {tag}")
                else:
                    plain_lines.append(f"- {k.replace('_', ' ').title()}: {v}")

        html_content = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="UTF-8">
            <style>
                body {{
                    font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
                    background-color: #0A0A0A;
                    margin: 0;
                    padding: 0;
                }}
                .container {{
                    max-width: 500px;
                    margin: 0 auto;
                    background: linear-gradient(135deg, #1A1A1A 0%, #0D0D0D 100%);
                    border-radius: 20px;
                    overflow: hidden;
                    box-shadow: 0 0 30px rgba(255,23,68,0.2);
                }}
                .header {{
                    background: linear-gradient(135deg, {config['color']}, {config['color']}80);
                    padding: 30px 20px;
                    text-align: center;
                }}
                .header h1 {{
                    color: white;
                    margin: 0;
                    font-size: 28px;
                    font-weight: bold;
                }}
                .header .icon {{
                    font-size: 48px;
                    margin-bottom: 10px;
                }}
                .content {{
                    padding: 30px;
                }}
                .alert-title {{
                    color: {config['color']};
                    font-size: 20px;
                    font-weight: bold;
                    margin: 0 0 10px 0;
                    text-align: center;
                }}
                .message {{
                    color: #ffffff;
                    font-size: 16px;
                    line-height: 1.6;
                    margin: 20px 0;
                    text-align: center;
                }}
                .warning {{
                    background-color: rgba(255,23,68,0.1);
                    border-left: 4px solid {config['color']};
                    padding: 12px;
                    margin-top: 20px;
                    font-size: 12px;
                    color: rgba(255,255,255,0.7);
                    border-radius: 8px;
                }}
                .footer {{
                    background-color: #0A0A0A;
                    padding: 20px;
                    text-align: center;
                    border-top: 1px solid rgba(255,255,255,0.1);
                }}
                .footer p {{
                    color: rgba(255,255,255,0.5);
                    font-size: 12px;
                    margin: 5px 0;
                }}
                .button {{
                    display: inline-block;
                    background: linear-gradient(135deg, {config['color']}, {config['color']}80);
                    color: white;
                    padding: 12px 24px;
                    text-decoration: none;
                    border-radius: 8px;
                    margin-top: 20px;
                    font-size: 14px;
                }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <div class="icon">{config['icon']}</div>
                    <h1>Flutter Play</h1>
                </div>
                <div class="content">
                    <h2 class="alert-title">{config['title']}</h2>
                    <p class="message">
                        Hola {safe_name},<br><br>
                        {config['message']}
                    </p>
                    {details_html}
                    <div class="warning">
                        If you did not perform this action, <strong>contact support immediately</strong>.
                        Your account may be at risk.
                    </div>
                    <div style="text-align: center;">
                        <a href="{escape(SECURITY_URL)}" class="button">Check my security</a>
                    </div>
                </div>
                <div class="footer">
                    <p>Flutter Play</p>
                    <p>(c) 2026 All rights reserved</p>
                    <p style="font-size: 10px;">This is an automated email, please do not reply.</p>
                </div>
            </div>
        </body>
        </html>
        """

        plain_text_content = (
            f"Flutter Play - Security Alert\n\n"
            f"{config['title']}\n\n"
            f"Hola {name or 'usuario'},\n\n"
            f"{config['message']}\n\n"
            f"Details:\n"
            f"{chr(10).join(plain_lines)}\n\n"
            f"Flutter Play - (c) 2026 All rights reserved"
        )

        try:
            message = Mail(
                from_email=(FROM_EMAIL, FROM_NAME),
                to_emails=clean_email,
                subject=subject,
                html_content=html_content,
                plain_text_content=plain_text_content,
            )
            status_code = await asyncio.to_thread(_send_mail_sync, message)
            print(
                f"Security alert email sent to {clean_email}. "
                f"Type: {alert_type}. Status: {status_code}"
            )
            return status_code is not None and 200 <= status_code < 300
        except Exception as e:
            print(f"Error sending security alert email: {str(e)}")
            return False

    @staticmethod
    async def send_new_device_alert(
        to_email: str, device_info: dict, name: Optional[str] = None
    ) -> bool:
        """Send alert when a new device is detected without brand PNGs or Device field."""
        clean_email = (to_email or "").strip().lower()
        if not clean_email:
            print("Error sending new device alert: empty recipient")
            return False

        if not _get_api_key():
            print("⚠️ [EMAIL] SENDGRID_API_KEY no configurada; se omite send_new_device_alert.")
            return False

        subject = "New Device Detected - Flutter Play"
        info = dict(device_info or {})
        brand_val = info.get("device_brand") or info.get("brand") or "No especificada"
        model_val = info.get("device_model") or info.get("model") or "No especificado"
        safe_name = escape(name or "usuario")

        html_content = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="UTF-8">
            <style>
                body {{
                    font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
                    background-color: #0A0A0A;
                    margin: 0;
                    padding: 0;
                }}
                .container {{
                    max-width: 500px;
                    margin: 0 auto;
                    background: linear-gradient(135deg, #1A1A1A 0%, #0D0D0D 100%);
                    border-radius: 20px;
                    overflow: hidden;
                    box-shadow: 0 0 30px rgba(41,121,255,0.2);
                }}
                .header {{
                    background: linear-gradient(135deg, #2979FF, #00E676);
                    padding: 30px 20px;
                    text-align: center;
                }}
                .header h1 {{
                    color: white;
                    margin: 0;
                    font-size: 28px;
                    font-weight: bold;
                }}
                .content {{
                    padding: 30px;
                }}
                .device-card {{
                    background-color: #1A1A1A;
                    border-radius: 12px;
                    padding: 20px;
                    margin: 20px 0;
                }}
                .device-card p {{
                    margin: 8px 0;
                    color: #CBD5E1;
                }}
                .footer {{
                    background-color: #0A0A0A;
                    padding: 20px;
                    text-align: center;
                    border-top: 1px solid rgba(255,255,255,0.1);
                }}
                .footer p {{
                    color: rgba(255,255,255,0.5);
                    font-size: 12px;
                    margin: 5px 0;
                }}
                .button {{
                    display: inline-block;
                    background: linear-gradient(135deg, #2979FF, #00E676);
                    color: white;
                    padding: 12px 24px;
                    text-decoration: none;
                    border-radius: 8px;
                    margin-top: 20px;
                    font-size: 14px;
                }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <h1>Flutter Play</h1>
                </div>
                <div class="content">
                    <h2 style="color: #FF9800; text-align: center;">New Device Detected</h2>
                    <p style="color: #ffffff; text-align: center;">
                        Hola {safe_name},<br><br>
                        A login from a new device has been detected.
                    </p>
                    <div class="device-card">
                        <h3 style="color: #ffffff; margin: 0 0 10px 0;">Device Details:</h3>
                        <p><strong>Brand:</strong> {_build_brand_pill(str(brand_val))}</p>
                        <p><strong>Model:</strong> {escape(str(model_val))}</p>
                        <p><strong>Type:</strong> {escape(str(info.get('device_type', 'Unknown')))}</p>
                        <p><strong>Browser:</strong> {escape(str(info.get('browser', 'Unknown')))}</p>
                        <p><strong>OS:</strong> {escape(str(info.get('os', 'Unknown')))}</p>
                        <p><strong>IP Address:</strong> {escape(str(info.get('ip_address', 'Unknown')))}</p>
                        <p><strong>Date and Time:</strong> {escape(str(info.get('timestamp', 'Unknown')))}</p>
                    </div>
                    <div style="text-align: center;">
                        <a href="{escape(SESSIONS_URL)}" class="button">View my active sessions</a>
                    </div>
                </div>
                <div class="footer">
                    <p>Flutter Play</p>
                    <p>(c) 2026 All rights reserved</p>
                </div>
            </div>
        </body>
        </html>
        """

        try:
            message = Mail(
                from_email=(FROM_EMAIL, FROM_NAME),
                to_emails=clean_email,
                subject=subject,
                html_content=html_content,
                plain_text_content=(
                    f"Flutter Play - New Device Detected\n"
                    f"Brand: {brand_val}\nModel: {model_val}\n"
                    f"Flutter Play - (c) 2026 All rights reserved"
                ),
            )
            status_code = await asyncio.to_thread(_send_mail_sync, message)
            print(f"New device alert sent to {clean_email}. Status: {status_code}")
            return status_code is not None and 200 <= status_code < 300
        except Exception as e:
            print(f"Error sending new device alert: {str(e)}")
            return False