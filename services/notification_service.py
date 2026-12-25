"""Environment-driven SMTP email service with persistent queue, PDF attachments, and exponential backoff."""

import os
import re
import smtplib
from datetime import datetime, timedelta, timezone
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from flask import current_app, render_template

from extensions import db
from models import AssessmentReport, ClientAssignment, NotificationRecord
from services.automation_service import get_automation_settings, record_event

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def is_smtp_configured() -> bool:
    """Return True when minimum SMTP settings are present."""
    return bool(current_app.config.get("SMTP_HOST"))


def _validate_email(addr: str) -> bool:
    return bool(addr and EMAIL_REGEX.match(addr.strip()))


def _deliver_smtp(
    recipient: str,
    subject: str,
    html_body: str,
    text_body: str = "",
    attachment_path: str | None = None,
) -> None:
    """Send an HTML + plain-text email (with optional PDF attachment) via SMTP."""
    host = current_app.config.get("SMTP_HOST", "")
    port = int(current_app.config.get("SMTP_PORT", 587))
    username = current_app.config.get("SMTP_USERNAME", "")
    password = current_app.config.get("SMTP_PASSWORD", "")
    mail_from = current_app.config.get("MAIL_FROM", "noreply@prepdeploy.local")
    use_tls = bool(current_app.config.get("SMTP_USE_TLS", True))

    msg = MIMEMultipart("mixed")
    msg["Subject"] = subject
    msg["From"] = mail_from
    msg["To"] = recipient

    alt = MIMEMultipart("alternative")
    if text_body:
        alt.attach(MIMEText(text_body, "plain"))
    alt.attach(MIMEText(html_body, "html"))
    msg.attach(alt)

    if attachment_path and os.path.exists(attachment_path):
        with open(attachment_path, "rb") as f:
            part = MIMEBase("application", "pdf")
            part.set_payload(f.read())
        encoders.encode_base64(part)
        part.add_header(
            "Content-Disposition",
            f'attachment; filename="{os.path.basename(attachment_path)}"',
        )
        msg.attach(part)

    with smtplib.SMTP(host, port, timeout=15) as server:
        if use_tls:
            server.starttls()
        if username and password:
            server.login(username, password)
        server.sendmail(mail_from, [recipient], msg.as_string())


def _is_transient_smtp_error(exc: Exception) -> bool:
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return False
    if isinstance(
        exc,
        (
            TimeoutError,
            ConnectionError,
            OSError,
            smtplib.SMTPServerDisconnected,
            smtplib.SMTPConnectError,
        ),
    ):
        return True
    code = getattr(exc, "smtp_code", None)
    return bool(code and 400 <= int(code) < 500)


def _create_and_send(
    event_key: str,
    event_type: str,
    recipient_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    related_entity_type: str,
    related_entity_id: int,
    associate_id: int | None = None,
    assignment_id: int | None = None,
    assessment_id: int | None = None,
    client_id: int | None = None,
    attachment_path: str | None = None,
) -> NotificationRecord:
    """Queue a NotificationRecord (idempotent on event_key) and attempt delivery."""
    existing = NotificationRecord.query.filter_by(event_key=event_key).first()
    if existing:
        return existing

    max_retries = int(current_app.config.get("EMAIL_MAX_RETRIES", 3))
    record = NotificationRecord(
        event_key=event_key,
        event_type=event_type,
        recipient_email=recipient_email,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        attachment_path=attachment_path,
        related_entity_type=related_entity_type,
        related_entity_id=related_entity_id,
        associate_id=associate_id,
        assignment_id=assignment_id,
        assessment_id=assessment_id,
        status="PENDING",
        attempts=0,
        max_retries=max_retries,
    )
    db.session.add(record)
    db.session.commit()

    record_event(
        event_type="EMAIL_QUEUED",
        entity_type="NotificationRecord",
        entity_id=record.id,
        associate_id=associate_id,
        client_id=client_id,
        status="PENDING",
        trigger_reason=f"Queued {event_type} for {recipient_email}",
    )

    return execute_notification_send(record, associate_id=associate_id, client_id=client_id)


def execute_notification_send(
    record: NotificationRecord,
    associate_id: int | None = None,
    client_id: int | None = None,
) -> NotificationRecord:
    """Attempt SMTP delivery with exponential backoff (1m, 5m, 15m) on transient errors."""
    settings = get_automation_settings()
    if not settings.email_notifications_enabled:
        record.status = "FAILED"
        record.error_message = "Email notifications are disabled in Automation Settings."
        db.session.commit()
        return record

    if not _validate_email(record.recipient_email):
        record.status = "FAILED"
        record.error_message = f"Invalid recipient email address: {record.recipient_email}"
        db.session.commit()
        record_event(
            event_type="EMAIL_FAILED",
            entity_type="NotificationRecord",
            entity_id=record.id,
            associate_id=associate_id or record.associate_id,
            client_id=client_id,
            status="FAILED",
            trigger_reason="Invalid recipient address",
            error_message=record.error_message,
        )
        return record

    if not is_smtp_configured():
        record.status = "FAILED"
        record.error_message = "SMTP_HOST is not configured. Add SMTP settings in .env to enable delivery."
        db.session.commit()
        record_event(
            event_type="EMAIL_FAILED",
            entity_type="NotificationRecord",
            entity_id=record.id,
            associate_id=associate_id or record.associate_id,
            client_id=client_id,
            status="FAILED",
            trigger_reason="SMTP not configured",
            error_message=record.error_message,
        )
        return record

    record.status = "PROCESSING"
    record.attempts += 1
    db.session.commit()

    try:
        _deliver_smtp(
            recipient=record.recipient_email,
            subject=record.subject,
            html_body=record.html_body,
            text_body=record.text_body,
            attachment_path=record.attachment_path,
        )
        record.status = "SENT"
        record.sent_at = datetime.now(timezone.utc)
        record.next_retry_at = None
        record.error_message = ""
        db.session.commit()

        record_event(
            event_type="EMAIL_SENT",
            entity_type="NotificationRecord",
            entity_id=record.id,
            associate_id=associate_id or record.associate_id,
            client_id=client_id,
            status="SUCCESS",
            trigger_reason=f"Accepted by mail server for {record.recipient_email}",
            attempt_count=record.attempts,
        )
    except Exception as exc:
        current_app.logger.error("SMTP delivery failed for %s: %s", record.event_key, exc)
        is_transient = _is_transient_smtp_error(exc)
        backoff_list = current_app.config.get("EMAIL_RETRY_BACKOFF_SECONDS", [60, 300, 900])

        if is_transient and record.attempts < record.max_retries:
            delay_sec = backoff_list[min(record.attempts - 1, len(backoff_list) - 1)]
            record.status = "RETRYING"
            record.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay_sec)
            record.error_message = f"Transient SMTP error ({type(exc).__name__}); retry #{record.attempts} scheduled in {delay_sec}s."
        else:
            record.status = "FAILED"
            record.next_retry_at = None
            record.error_message = f"Permanent SMTP error ({type(exc).__name__}): {str(exc)[:180]}"

        db.session.commit()
        record_event(
            event_type="EMAIL_FAILED",
            entity_type="NotificationRecord",
            entity_id=record.id,
            associate_id=associate_id or record.associate_id,
            client_id=client_id,
            status="FAILED" if record.status == "FAILED" else "PENDING",
            trigger_reason="SMTP delivery error",
            error_message=record.error_message,
            attempt_count=record.attempts,
        )

    return record


def send_assignment_email(
    assignment: ClientAssignment,
    trainer_name: str,
    readiness_score: float | None = None,
) -> NotificationRecord:
    """Trigger automated assignment email to the associate after persistence."""
    profile = assignment.associate
    client = assignment.client_account
    gap = profile.compute_skill_gap(client)
    base_url = current_app.config.get("APP_BASE_URL", "http://127.0.0.1:5001")
    assigned_date = assignment.assigned_at.strftime("%Y-%m-%d %H:%M UTC")
    recs = (
        f"Prioritize closing gaps in: {', '.join(gap['missing_skills'])}."
        if gap["missing_skills"]
        else "All required skills matched; proceed to Client Digital Twin missions and mock interview."
    )

    html_body = render_template(
        "emails/assignment_email.html",
        associate_name=profile.user.name,
        client_name=client.name,
        client_domain=client.industry_domain,
        target_role=client.target_role,
        trainer_name=trainer_name,
        required_skills=client.get_technologies(),
        missing_skills=gap["missing_skills"],
        compatibility_score=assignment.matching_score,
        readiness_score=readiness_score,
        training_recommendations=recs,
        assigned_date=assigned_date,
        assignment_reason=assignment.assignment_reason or "Matched to client requirements.",
        dashboard_url=f"{base_url}/auth/login/associate",
        digital_twin_url=f"{base_url}/associate/digital-twin",
    )

    text_body = (
        f"Hello {profile.user.name},\n\n"
        f"Your Client and Trainer Assignment - Prep & Deploy Portal\n"
        f"Client: {client.name} ({client.target_role})\n"
        f"Required Skills: {', '.join(client.get_technologies())}\n"
        f"Assigned Trainer: {trainer_name}\n"
        f"Compatibility Score: {assignment.matching_score or 'N/A'}%\n"
        f"Readiness Score: {readiness_score if readiness_score is not None else 'Pending'}%\n"
        f"Training Recommendations: {recs}\n"
        f"Assignment Date: {assigned_date}\n"
        f"Portal Login: {base_url}/auth/login/associate\n"
    )

    event_key = f"assignment_email:{assignment.id}"
    subject = "Your Client and Trainer Assignment – Prep & Deploy Portal"
    return _create_and_send(
        event_key=event_key,
        event_type="ASSIGNMENT_EMAIL",
        recipient_email=profile.user.email,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        related_entity_type="ClientAssignment",
        related_entity_id=assignment.id,
        associate_id=profile.id,
        assignment_id=assignment.id,
        client_id=client.id,
    )


def send_assessment_report_email(
    report: AssessmentReport,
    pdf_path: str | None = None,
) -> list[NotificationRecord]:
    """Queue and send automated assessment report email (with PDF) to Admin."""
    settings = get_automation_settings()
    default_admin = current_app.config.get("ADMIN_EMAIL", "admin@prepdeploy.local")
    recipients = [
        e.strip() for e in settings.admin_report_recipients.split(",") if e.strip()
    ] or [default_admin]

    base_url = current_app.config.get("APP_BASE_URL", "http://127.0.0.1:5001")
    attempt = report.attempt
    profile = report.associate
    client = report.client_account
    active_ta = profile.get_active_trainer_assignment()
    trainer_name = active_ta.trainer.name if active_ta else "Pending Assignment"
    pass_mark = client.pass_mark if client else 70.0

    html_body = render_template(
        "emails/assessment_report_email.html",
        report=report,
        attempt=attempt,
        associate_name=profile.user.name,
        associate_id=profile.id,
        associate_email=profile.user.email,
        client_name=client.name if client else "Unassigned",
        trainer_name=trainer_name,
        passed=attempt.score >= pass_mark,
        pass_mark=pass_mark,
        report_url=f"{base_url}/admin/reports/{report.id}",
    )

    text_body = (
        f"Assessment Report {report.report_ref}\n"
        f"Associate: {profile.user.name} (ID: {profile.id})\n"
        f"Client: {client.name if client else 'Unassigned'} | Trainer: {trainer_name}\n"
        f"Score: {attempt.score}% (Pass Mark: {pass_mark}%)\n"
        f"Readiness: {report.readiness_before}% -> {report.readiness_after}%\n"
        f"Recommended Action: {report.recommended_action}\n"
        f"Report URL: {base_url}/admin/reports/{report.id}\n"
    )

    records = []
    for recipient in recipients:
        event_key = f"assessment_report_email:{report.id}:{recipient.lower()}"
        subject = f"Assessment Report [{report.report_ref}] – {profile.user.name} ({attempt.score}%)"
        rec = _create_and_send(
            event_key=event_key,
            event_type="ASSESSMENT_REPORT_EMAIL",
            recipient_email=recipient,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            related_entity_type="AssessmentReport",
            related_entity_id=report.id,
            associate_id=profile.id,
            assessment_id=attempt.id,
            client_id=client.id if client else None,
            attachment_path=pdf_path,
        )
        records.append(rec)
    return records
