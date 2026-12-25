"""Shared backend service for resolving admin-assigned client context and readiness."""

import json
from extensions import db
from models import (
    AssessmentAttempt,
    AssociateProfile,
    ClientAccount,
    ClientAssignment,
    LearningPlan,
    MockInterview,
    ReadinessReport,
    TrainerAssignment,
    User,
)


def get_profile_active_context(profile: AssociateProfile) -> dict:
    """Resolve active client assignment, trainer assignment, and skill gaps for an associate."""
    active_client_assignment = profile.get_active_client_assignment()
    client_account: ClientAccount | None = (
        active_client_assignment.client_account if active_client_assignment else None
    )

    # Keep AssociateProfile.account_id consistent with active ClientAssignment
    if active_client_assignment and profile.account_id != active_client_assignment.client_account_id:
        profile.account_id = active_client_assignment.client_account_id
        db.session.commit()
    elif not active_client_assignment and profile.account_id is not None:
        client_account = ClientAccount.query.get(profile.account_id)

    active_trainer_assignment = profile.get_active_trainer_assignment()
    trainer_user: User | None = (
        active_trainer_assignment.trainer if active_trainer_assignment else None
    )

    current_skills = profile.get_skills()
    required_technologies = client_account.get_technologies() if client_account else []
    gap = profile.compute_skill_gap(client_account)

    return {
        "profile": profile,
        "client_assignment": active_client_assignment,
        "client_account": client_account,
        "trainer_assignment": active_trainer_assignment,
        "trainer_user": trainer_user,
        "current_skills": current_skills,
        "required_technologies": required_technologies,
        "competencies": client_account.competencies if client_account else "",
        "interview_standards": client_account.interview_standards if client_account else "",
        "pass_mark": client_account.pass_mark if client_account else 70.0,
        "matched_skills": gap["matched_skills"],
        "missing_skills": gap["missing_skills"],
        "match_percentage": gap["match_percentage"],
    }


def compute_readiness_for_active_client(profile: AssociateProfile) -> dict:
    """Calculate readiness strictly for the associate's current active client assignment."""
    ctx = get_profile_active_context(profile)
    client_account = ctx["client_account"]
    client_assignment = ctx["client_assignment"]

    if not client_account:
        return {
            "assigned": False,
            "account_name": "Unassigned",
            "pass_mark": 70.0,
            "assessment_score": None,
            "interview_score": None,
            "ai_suggested_score": None,
            "average_score": 0.0,
            "skill_match_percentage": 0.0,
            "missing_skills": [],
            "status": "NOT_STARTED",
            "status_label": "Not Assigned",
            "is_ready": False,
            "latest_assessment_feedback": None,
            "latest_interview_feedback": None,
            "latest_trainer_feedback": None,
        }

    # Filter strictly by current client_account_id so previous account scores never leak
    assess_q = AssessmentAttempt.query.filter_by(
        associate_id=profile.id, client_account_id=client_account.id
    )
    if client_assignment:
        assess_q = assess_q.filter(
            (AssessmentAttempt.assignment_id == client_assignment.id)
            | (AssessmentAttempt.assignment_id.is_(None))
        )
    latest_assessment = assess_q.order_by(AssessmentAttempt.id.desc()).first()

    # Only published/completed trainer evaluations count toward readiness
    interview_q = MockInterview.query.filter_by(
        associate_id=profile.id, client_account_id=client_account.id
    ).filter(MockInterview.evaluation_published_at.isnot(None))
    if client_assignment:
        interview_q = interview_q.filter(
            (MockInterview.assignment_id == client_assignment.id)
            | (MockInterview.assignment_id.is_(None))
        )
    latest_interview = interview_q.order_by(MockInterview.id.desc()).first()

    latest_plan = (
        LearningPlan.query.filter_by(
            associate_id=profile.id, client_account_id=client_account.id
        )
        .order_by(LearningPlan.id.desc())
        .first()
    )

    assessment_score = latest_assessment.score if latest_assessment else None
    interview_score = latest_interview.score if latest_interview else None
    pass_mark = float(client_account.pass_mark)

    scores = [s for s in (assessment_score, interview_score) if s is not None]
    average_score = round(sum(scores) / len(scores), 2) if scores else 0.0

    is_ready = (
        assessment_score is not None
        and interview_score is not None
        and assessment_score >= pass_mark
        and interview_score >= pass_mark
    )

    if is_ready:
        status = "READY_FOR_DEPLOYMENT"
        status_label = "Ready for Deployment"
    elif (assessment_score is not None and assessment_score < pass_mark) or (
        interview_score is not None and interview_score < pass_mark
    ):
        status = "NEEDS_IMPROVEMENT"
        status_label = "Needs Improvement"
    elif assessment_score is not None and interview_score is None:
        status = "INTERVIEW_PENDING"
        status_label = "Interview Pending"
    elif latest_plan is not None and assessment_score is None:
        status = "ASSESSMENT_PENDING"
        status_label = "Assessment Pending"
    elif latest_plan is not None:
        status = "IN_PREPARATION"
        status_label = "In Preparation"
    else:
        status = "NOT_STARTED"
        status_label = "Not Started"

    return {
        "assigned": True,
        "account_id": client_account.id,
        "account_name": client_account.name,
        "pass_mark": pass_mark,
        "assessment_score": assessment_score,
        "interview_score": interview_score,
        "ai_suggested_score": (
            latest_interview.ai_suggested_score if latest_interview else None
        ),
        "average_score": average_score,
        "skill_match_percentage": ctx["match_percentage"],
        "missing_skills": ctx["missing_skills"],
        "status": status,
        "status_label": status_label,
        "is_ready": is_ready,
        "latest_assessment_feedback": (
            latest_assessment.ai_feedback if latest_assessment else None
        ),
        "latest_interview_feedback": (
            latest_interview.ai_feedback if latest_interview else None
        ),
        "latest_trainer_feedback": (
            latest_interview.trainer_feedback if latest_interview else None
        ),
    }


def save_readiness_snapshot(profile: AssociateProfile) -> ReadinessReport | None:
    """Persist a ReadinessReport snapshot for the associate's active client."""
    ctx = get_profile_active_context(profile)
    client_account = ctx["client_account"]
    if not client_account:
        return None
    summary = compute_readiness_for_active_client(profile)
    report = ReadinessReport(
        associate_id=profile.id,
        client_account_id=client_account.id,
        assignment_id=ctx["client_assignment"].id if ctx["client_assignment"] else None,
        assessment_score=summary["assessment_score"],
        interview_score=summary["interview_score"],
        skill_match_percentage=summary["skill_match_percentage"],
        readiness_status=summary["status"],
        missing_requirements=json.dumps(summary["missing_skills"]),
    )
    db.session.add(report)
    db.session.commit()
    return report
