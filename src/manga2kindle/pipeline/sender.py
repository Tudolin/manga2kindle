"""Envio por e-mail para o endereço Send to Kindle.

Requisitos do lado da Amazon:
- o remetente (M2K_SMTP_FROM) precisa estar em amazon.com.br/myk >
  Preferências > Configurações de documentos pessoais > E-mails aprovados;
- EPUB é aceito e convertido pela Amazon; MOBI não é mais aceito por e-mail.
"""
from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

from manga2kindle.config import Secrets
from manga2kindle.utils import log

MIME = {".epub": ("application", "epub+zip"), ".pdf": ("application", "pdf")}


def send_to_kindle(file: Path, secrets: Secrets, subject: str | None = None,
                   to: str | None = None) -> None:
    """`to` substitui o M2K_KINDLE_EMAIL (no servidor, cada perfil tem o seu)."""
    if to:
        secrets = secrets.model_copy(update={"kindle_email": to})
    if not (secrets.kindle_email and secrets.smtp_user and secrets.smtp_password):
        raise RuntimeError("Preencha M2K_KINDLE_EMAIL, M2K_SMTP_USER e M2K_SMTP_PASSWORD no .env")

    maintype, subtype = MIME.get(file.suffix.lower(), ("application", "octet-stream"))
    msg = EmailMessage()
    msg["From"] = secrets.smtp_from or secrets.smtp_user
    msg["To"] = secrets.kindle_email
    msg["Subject"] = subject or file.stem
    msg.set_content(f"{file.name} enviado pelo manga2kindle.")
    msg.add_attachment(file.read_bytes(), maintype=maintype, subtype=subtype, filename=file.name)

    ctx = ssl.create_default_context()
    with smtplib.SMTP(secrets.smtp_host, secrets.smtp_port, timeout=120) as smtp:
        smtp.starttls(context=ctx)
        smtp.login(secrets.smtp_user, secrets.smtp_password)
        smtp.send_message(msg)
    log.info(f"  ✉ Enviado ao Kindle: {file.name} ({file.stat().st_size / 1_048_576:.1f} MB)")
