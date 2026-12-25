"""Centralized automation event logging, append-only audit trail, and settings."""

from flask import current_app
from extensions import db
from models import AuditLog, AutomationEvent, AutomationSettings, User


def get_automation_settings() -> AutomationSettings:
    """Return the singleton AutomationSettings row, creating defaults if missing."""
    settings = AutomationSettings.query.first()
    if not settings:
        default_admin = current_app.config.get("ADMIN_EMAIL", "admin@prepdeploy.local")
        settings = AutomationSettings(
            auto_assignment_enabled=True,
            email_notifications_enabled=True,
            admin_report_recipients=default_admin,
        )
        db.session.add(settings)
        db.session.commit()
    return settings


def record_event(
    event_type: str,
    entity_type: str,
    entity_id: int | None = None,
    associate_id: int | None = None,
    client_id: int | None = None,
    trainer_id: int | None = None,
    associate_name: str = "",
    client_name: str = "",
    trainer_name: str = "",
    compatibility_score: float | None = None,
    actor: str = "SYSTEM",
    status: str = "SUCCESS",
    trigger_reason: str = "",
    details: str = "",
    error_message: str = "",
    attempt_count: int = 1,
    commit: bool = True,
) -> AutomationEvent:
    """Persist an AutomationEvent for visibility in the Automation Control Center."""
    evt = AutomationEvent(
        event_type=event_type,
        entity_type=entity_type,
        entity_id=entity_id,
        associate_id=associate_id,
        client_id=client_id,
        trainer_id=trainer_id,
        associate_name=associate_name,
        client_name=client_name,
        trainer_name=trainer_name,
        compatibility_score=compatibility_score,
        actor=actor,
        status=status,
        trigger_reason=trigger_reason[:200],
        details=details,
        error_message=error_message,
        attempt_count=attempt_count,
    )
    db.session.add(evt)
    if commit:
        db.session.commit()
    return evt


def record_audit(
    action: str,
    entity_type: str,
    entity_id: int | None,
    summary: str,
    actor_user: User | None = None,
    commit: bool = True,
) -> AuditLog:
    """Append an immutable audit log entry."""
    entry = AuditLog(
        actor_id=actor_user.id if actor_user else None,
        actor_name=actor_user.name if actor_user else "SYSTEM",
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        summary=summary,
    )
    db.session.add(entry)
    if commit:
        db.session.commit()
    return entry
