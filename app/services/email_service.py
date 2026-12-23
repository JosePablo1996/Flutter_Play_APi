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
    or "Flutter Play"
).strip()
BRAND_LOGO_BASE_URL = os.getenv("BRAND_LOGO_BASE_URL", "").strip().rstrip("/")
SECURITY_URL = (
    os.getenv("SECURITY_PAGE_URL") or "https://flutterplay.app/security"
).strip()
SESSIONS_URL = (
    os.getenv("SECURITY_SESSIONS_URL") or "https://flutterplay.app/security/sessions"
).strip()

_BRAND_STYLES: dict[str, tuple[str, str, str]] = {
    "poco": ("#FFD400", "#111827", "poco.png"),
    "xiaomi": ("#FF6900", "#FFFFFF", "xiaomi.png"),
    "redmi": ("#FF6900", "#FFFFFF", "xiaomi.png"),
    "samsung": ("#1428A0", "#FFFFFF", "samsung.png"),
    "motorola": ("#5C92FA", "#FFFFFF", "motorola.png"),
    "lg": ("#A50034", "#FFFFFF", "lg.png"),
    "nokia": ("#124191", "#FFFFFF", "nokia.png"),
    "google": ("#4285F4", "#FFFFFF", "google.png"),
    "apple": ("#111827", "#FFFFFF", "apple.png"),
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


def _build_brand_html(brand: Optional[str]) -> str:
    clean = (brand or "").strip()
    if not clean or clean.lower() in ("unknown", "null", "none", "n/a"):
        return escape(clean or "No especificada")

    style = _BRAND_STYLES.get(clean.lower())
    safe_brand = escape(clean)

    img_tag = ""
    if BRAND_LOGO_BASE_URL and style:
        url = f"{BRAND_LOGO_BASE_URL}/{style[2]}"
        img_tag = (
            f'<img src="{escape(url)}" alt="{safe_brand}" height="16" '
            f'style="vertical-align:middle;margin-right:6px;border-radius:3px;" />'
        )

    if style:
        bg, fg, _ = style
        return (
            f'<span style="display:inline-flex;align-items:center;background:{bg};'
            f'color:{fg};padding:2px 8px;border-radius:999px;font-size:11px;'
            f'font-weight:700;">{img_tag}{safe_brand}</span>'
        )

    return f"{img_tag}{safe_brand}"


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
                    <div class="otp-code">
                        {safe_otp}
                    </div>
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

        plain_text_content = f"""
        Flutter Play - Recuperacion de Contrasena

        Hola {name or 'usuario'},

        Has solicitado restablecer tu contrasena.
        Tu codigo de verificacion es: {otp_code}

        Este codigo es valido por 10 minutos.

        Si no solicitaste este cambio, ignora este correo.

        ---
        Flutter Play
        (c) 2026 All rights reserved
        """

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
                    box-shadow: 0 0 20px rgba(0,230,118,0.4);
                }}
                .message {{
                    color: #ffffff;
                    font-size: 16px;
                    line-height: 1.6;
                    margin: 20px 0;
                }}
                .info {{
                    background-color: rgba(0,230,118,0.1);
                    border-left: 4px solid #00E676;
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
                        Has solicitado <strong>iniciar sesion en Flutter Play</strong>.
                        Utiliza el siguiente codigo para acceder a tu cuenta:
                    </p>
                    <div class="otp-code">
                        {safe_otp}
                    </div>
                    <p class="message">
                        Este codigo es valido por <strong>10 minutos</strong> y es de un solo uso.
                    </p>
                    <div class="info">
                        Si no solicitaste este acceso, ignora este correo.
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

        plain_text_content = f"""
        Flutter Play - Codigo de Acceso

        Hola {name or 'usuario'},

        Has solicitado iniciar sesion en Flutter Play.
        Tu codigo de verificacion es: {otp_code}

        Este codigo es valido por 10 minutos y es de un solo uso.

        Si no solicitaste este acceso, ignora este correo.

        ---
        Flutter Play
        (c) 2026 All rights reserved
        """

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
        """Send security alert email."""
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
        safe_details.pop("location", None)
        safe_details.pop("brand_logo_url", None)
        safe_details.pop("app_name", None)
        safe_details.pop("copyright_year", None)

        brand_val = safe_details.pop("device_brand", None)
        model_val = safe_details.pop("device_model", None)

        rows_html = ""
        if brand_val:
            rows_html += (
                f"<tr><td style='padding: 5px 0;'><strong>Brand:</strong></td>"
                f"<td style='padding: 5px 0; text-align: right;'>{_build_brand_html(str(brand_val))}</td></tr>"
            )
        if model_val:
            rows_html += (
                f"<tr><td style='padding: 5px 0;'><strong>Model:</strong></td>"
                f"<td style='padding: 5px 0; text-align: right;'>{escape(str(model_val))}</td></tr>"
            )

        for key, value in safe_details.items():
            if value is not None and str(value).strip() != "":
                label = escape(key.replace("_", " ").title())
                val = escape(str(value))
                rows_html += (
                    f"<tr><td style='padding: 5px 0;'><strong>{label}:</strong></td>"
                    f"<td style='padding: 5px 0; text-align: right;'>{val}</td></tr>"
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
        plain_lines = [
            f"- {k.replace('_', ' ').title()}: {v}"
            for k, v in (
                [("Brand", brand_val)] if brand_val else []
            )
            + ([("Model", model_val)] if model_val else [])
            + [
                (k, v)
                for k, v in safe_details.items()
                if v is not None and str(v).strip() != ""
            ]
        ]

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

        plain_text_content = f"""
        Flutter Play - Security Alert

        {config['title']}

        Hola {name or 'usuario'},

        {config['message']}

        Details:
        {chr(10).join(plain_lines)}

        If you did not perform this action, contact support immediately.

        ---
        Flutter Play
        (c) 2026 All rights reserved
        """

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
        """Send alert when a new device is detected."""
        clean_email = (to_email or "").strip().lower()
        if not clean_email:
            print("Error sending new device alert: empty recipient")
            return False

        if not _get_api_key():
            print(
                "⚠️ [EMAIL] SENDGRID_API_KEY no configurada; se omite send_new_device_alert."
            )
            return False

        subject = "New Device Detected - Flutter Play"
        info = dict(device_info or {})
        brand_val = info.get("device_brand") or info.get("brand") or "No especificada"
        model_val = (
            info.get("device_model")
            or info.get("model")
            or info.get("device_name")
            or "Unknown"
        )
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
                .warning {{
                    background-color: rgba(255,23,68,0.1);
                    border-left: 4px solid #FF1744;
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
                        <p><strong>Brand:</strong> {_build_brand_html(str(brand_val))}</p>
                        <p><strong>Model:</strong> {escape(str(model_val))}</p>
                        <p><strong>Device:</strong> {escape(str(info.get('device_name', 'Unknown')))}</p>
                        <p><strong>Type:</strong> {escape(str(info.get('device_type', 'Unknown')))}</p>
                        <p><strong>Browser:</strong> {escape(str(info.get('browser', 'Unknown')))}</p>
                        <p><strong>OS:</strong> {escape(str(info.get('os', 'Unknown')))}</p>
                        <p><strong>IP Address:</strong> {escape(str(info.get('ip_address', 'Unknown')))}</p>
                        <p><strong>Date and Time:</strong> {escape(str(info.get('timestamp', 'Unknown')))}</p>
                    </div>
                    <div class="warning">
                        <strong>Wasn't you?</strong> If you don't recognize this device,
                        we recommend closing the session remotely and changing your password immediately.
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
                plain_text_content=f"""
                Flutter Play - New Device Detected

                Hola {name or 'usuario'},

                A login from a new device has been detected.

                Details:
                - Brand: {brand_val}
                - Model: {model_val}
                - Device: {info.get('device_name', 'Unknown')}
                - Type: {info.get('device_type', 'Unknown')}
                - Browser: {info.get('browser', 'Unknown')}
                - OS: {info.get('os', 'Unknown')}
                - IP: {info.get('ip_address', 'Unknown')}
                - Date: {info.get('timestamp', 'Unknown')}

                Wasn't you? Log in to your account and check your active sessions.

                ---
                Flutter Play
                (c) 2026 All rights reserved
                """,
            )
            status_code = await asyncio.to_thread(_send_mail_sync, message)
            print(f"New device alert sent to {clean_email}. Status: {status_code}")
            return status_code is not None and 200 <= status_code < 300
        except Exception as e:
            print(f"Error sending new device alert: {str(e)}")
            return False