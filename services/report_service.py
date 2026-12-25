"""Automated Assessment Report generation with PDF attachment & Admin email trigger."""

import json
import os
import uuid

from config import BASE_DIR
from extensions import db
from models import AssessmentAttempt, AssessmentReport, AssociateProfile
from services.automation_service import record_event
from services.notification_service import send_assessment_report_email


def _generate_pdf_report(
    report: AssessmentReport,
    profile: AssociateProfile,
    attempt: AssessmentAttempt,
    topic_perf: dict,
) -> str | None:
    """Generate a PDF report in data/reports/ using ReportLab if available."""
    try:
        from reportlab.lib.pagesizes import letter
        from reportlab.pdfgen import canvas
    except ImportError:
        return None

    reports_dir = os.path.join(BASE_DIR, "data", "reports")
    os.makedirs(reports_dir, exist_ok=True)
    pdf_path = os.path.join(reports_dir, f"{report.report_ref}.pdf")

    c = canvas.Canvas(pdf_path, pagesize=letter)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(50, 750, f"PrepDeployPortal — Assessment Report ({report.report_ref})")

    c.setFont("Helvetica", 11)
    client_name = report.client_account.name if report.client_account else "Unassigned"
    active_ta = profile.get_active_trainer_assignment()
    trainer_name = active_ta.trainer.name if active_ta else "Pending Assignment"

    lines = [
        f"Associate: {profile.user.name} (ID: {profile.id}) | Email: {profile.user.email}",
        f"Target Client: {client_name} | Assigned Trainer: {trainer_name}",
        f"Completion Date: {report.created_at.strftime('%Y-%m-%d %H:%M UTC')}",
        f"Assessment Score: {attempt.score}%",
        f"Readiness Before: {report.readiness_before}%  ->  After: {report.readiness_after}% (Delta: {report.readiness_delta:+.1f}%)",
        f"Strong Topics: {', '.join(topic_perf.get('strong_topics', [])) or 'None'}",
        f"Weak Topics: {', '.join(topic_perf.get('weak_topics', [])) or 'None'}",
        f"Recommended Action: {report.recommended_action}",
    ]
    y = 710
    for line in lines:
        c.drawString(50, y, line[:95])
        y -= 24

    c.save()
    return pdf_path


def generate_and_notify_assessment_report(
    attempt: AssessmentAttempt,
    profile: AssociateProfile,
    readiness_before: float,
    readiness_after: float,
    results: list[dict],
) -> AssessmentReport:
    """Create a unique AssessmentReport (with PDF) for a completed attempt and email Admins."""
    existing = AssessmentReport.query.filter_by(attempt_id=attempt.id).first()
    if existing:
        return existing

    strong_topics = []
    weak_topics = []
    for item in results:
        topic = item.get("topic", "General")
        if item.get("is_correct"):
            if topic not in strong_topics:
                strong_topics.append(topic)
        else:
            if topic not in weak_topics:
                weak_topics.append(topic)

    topic_perf = {
        "strong_topics": strong_topics,
        "weak_topics": weak_topics,
        "total_questions": len(results),
        "correct_answers": sum(1 for r in results if r.get("is_correct")),
    }

    pass_mark = attempt.client_account.pass_mark if attempt.client_account else 70.0
    if attempt.score >= pass_mark:
        rec_action = "Proceed to Trainer Mock Interview and Digital Twin Missions."
    else:
        rec_action = (
            f"Trainer intervention recommended on {', '.join(weak_topics) if weak_topics else 'core topics'} "
            "before scheduling deployment."
        )

    report = AssessmentReport(
        attempt_id=attempt.id,
        associate_id=profile.id,
        client_account_id=attempt.client_account_id,
        report_ref=f"RPT-{attempt.id}-{uuid.uuid4().hex[:6].upper()}",
        readiness_before=round(readiness_before, 2),
        readiness_after=round(readiness_after, 2),
        readiness_delta=round(readiness_after - readiness_before, 2),
        topic_performance_json=json.dumps(topic_perf),
        recommended_action=rec_action,
    )
    db.session.add(report)
    db.session.commit()

    pdf_path = _generate_pdf_report(report, profile, attempt, topic_perf)

    record_event(
        event_type="ASSESSMENT_REPORT_GENERATED",
        entity_type="AssessmentReport",
        entity_id=report.id,
        associate_id=profile.id,
        client_id=attempt.client_account_id,
        associate_name=profile.user.name,
        client_name=attempt.client_account.name if attempt.client_account else "",
        actor="SYSTEM",
        status="SUCCESS",
        trigger_reason=f"Assessment attempt #{attempt.id} completed ({attempt.score}%)",
        details=f"Report {report.report_ref}, Readiness {readiness_before}% -> {readiness_after}%",
    )

    send_assessment_report_email(report, pdf_path=pdf_path)
    return report
