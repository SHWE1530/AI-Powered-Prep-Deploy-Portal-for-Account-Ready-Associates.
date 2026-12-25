"""Deterministic AI Deployment Readiness DNA engine (Feature B)."""

import json
from extensions import db
from models import (
    AssessmentAttempt,
    AssociateProfile,
    CodingActivity,
    LearningPlan,
    MissionSubmission,
    MockInterview,
    ReadinessConfig,
    ReadinessReport,
    User,
)
from services.automation_service import record_audit, record_event
from services.context_service import get_profile_active_context


def get_readiness_config() -> ReadinessConfig:
    """Return the latest ReadinessConfig, creating default 25/20/20/15/10/10 weights if none."""
    cfg = ReadinessConfig.query.order_by(ReadinessConfig.id.desc()).first()
    if not cfg:
        cfg = ReadinessConfig(
            version=1,
            weight_skill_match=25.0,
            weight_assessment=20.0,
            weight_interview=20.0,
            weight_coding=15.0,
            weight_learning=10.0,
            weight_trend=10.0,
        )
        db.session.add(cfg)
        db.session.commit()
    return cfg


def update_readiness_config(
    w_skill: float,
    w_assess: float,
    w_interview: float,
    w_coding: float,
    w_learning: float,
    w_trend: float,
    actor: User,
) -> ReadinessConfig:
    """Validate weights sum to 100% and create a new versioned ReadinessConfig."""
    total = round(w_skill + w_assess + w_interview + w_coding + w_learning + w_trend, 2)
    if abs(total - 100.0) > 0.01:
        raise ValueError(f"Readiness weights must sum to 100% (got {total}%).")

    latest = get_readiness_config()
    cfg = ReadinessConfig(
        version=latest.version + 1,
        weight_skill_match=w_skill,
        weight_assessment=w_assess,
        weight_interview=w_interview,
        weight_coding=w_coding,
        weight_learning=w_learning,
        weight_trend=w_trend,
        updated_by=actor.id,
    )
    db.session.add(cfg)
    db.session.commit()

    record_audit(
        action="READINESS_CONFIG_UPDATED",
        entity_type="ReadinessConfig",
        entity_id=cfg.id,
        summary=f"Readiness DNA weights updated to v{cfg.version} ({w_skill}/{w_assess}/{w_interview}/{w_coding}/{w_learning}/{w_trend})",
        actor_user=actor,
    )
    record_event(
        event_type="AUTOMATION_CONFIG_CHANGED",
        entity_type="ReadinessConfig",
        entity_id=cfg.id,
        actor=actor.name,
        status="SUCCESS",
        trigger_reason="Admin updated Readiness DNA weights",
    )
    return cfg


def _classify_score(overall_score: float, confidence: str) -> tuple[str, str]:
    if confidence == "INSUFFICIENT_EVIDENCE":
        return "INSUFFICIENT_EVIDENCE", "Insufficient Evidence"
    if overall_score >= 90.0:
        return "DEPLOYMENT_READY", "Deployment Ready"
    if overall_score >= 75.0:
        return "NEARLY_READY", "Nearly Ready"
    if overall_score >= 50.0:
        return "NEEDS_IMPROVEMENT", "Needs Improvement"
    return "AT_RISK", "At Risk"


def calculate_readiness_dna(profile: AssociateProfile) -> dict:
    """Compute deterministic Readiness DNA across 6 dimensions for the active client."""
    ctx = get_profile_active_context(profile)
    client = ctx["client_account"]
    cfg = get_readiness_config()

    if not client:
        return {
            "assigned": False,
            "account_name": "Unassigned",
            "overall_score": 0.0,
            "status": "INSUFFICIENT_EVIDENCE",
            "status_label": "Not Assigned",
            "confidence_level": "INSUFFICIENT_EVIDENCE",
            "dimensions": {},
            "missing_evidence": ["No target client assigned"],
            "critical_risks": [],
            "missing_skills": [],
            "explanation": "Assign a client account to begin Readiness DNA tracking.",
            "recommended_actions": ["Await admin or automated client assignment."],
            "config_version": cfg.version,
        }

    # 1. Client Skill Match (25%)
    skill_score = float(ctx["match_percentage"])
    critical_missing = profile.compute_skill_gap(client)["critical_missing_skills"]

    # 2. Assessment Performance (20%)
    attempts = (
        AssessmentAttempt.query.filter_by(
            associate_id=profile.id, client_account_id=client.id, status="COMPLETED"
        )
        .order_by(AssessmentAttempt.id.asc())
        .all()
    )
    assess_score = float(attempts[-1].score) if attempts else None

    # 3. Mock Interview Performance (20%) — only published trainer evaluations
    interviews = (
        MockInterview.query.filter_by(
            associate_id=profile.id, client_account_id=client.id
        )
        .filter(MockInterview.evaluation_published_at.isnot(None))
        .order_by(MockInterview.id.asc())
        .all()
    )
    interview_score = float(interviews[-1].score) if interviews and interviews[-1].score is not None else None

    # 4. Coding Performance (15%) — real CodingActivity or evaluated MissionSubmissions
    coding_records = CodingActivity.query.filter_by(
        associate_id=profile.id, client_account_id=client.id
    ).filter(CodingActivity.score.isnot(None)).all()
    mission_subs = MissionSubmission.query.filter_by(
        associate_id=profile.id, client_account_id=client.id
    ).filter(
        (MissionSubmission.trainer_score.isnot(None)) | (MissionSubmission.ai_score.isnot(None))
    ).all()

    coding_scores = [float(c.score) for c in coding_records] + [
        float(m.trainer_score if m.trainer_score is not None else m.ai_score)
        for m in mission_subs
    ]
    coding_score = round(sum(coding_scores) / len(coding_scores), 2) if coding_scores else None

    # 5. Learning Completion (10%)
    plans = LearningPlan.query.filter_by(
        associate_id=profile.id, client_account_id=client.id
    ).order_by(LearningPlan.id.desc()).all()
    learning_score = float(plans[0].progress) if plans else None

    # 6. Improvement Trend (10%)
    trend_score = None
    trend_label = "Unavailable (need 2+ assessments)"
    if len(attempts) >= 2:
        delta = float(attempts[-1].score) - float(attempts[-2].score)
        trend_score = max(0.0, min(100.0, round(50.0 + delta, 2)))
        trend_label = f"{'+' if delta >= 0 else ''}{round(delta, 1)}% vs previous attempt"

    raw_dims = {
        "client_skill_match": {"label": "Client Skill Match", "weight": cfg.weight_skill_match, "score": skill_score},
        "assessment_performance": {"label": "Assessment Performance", "weight": cfg.weight_assessment, "score": assess_score},
        "mock_interview_performance": {"label": "Mock Interview", "weight": cfg.weight_interview, "score": interview_score},
        "coding_performance": {"label": "Coding & Missions", "weight": cfg.weight_coding, "score": coding_score},
        "learning_completion": {"label": "Learning Completion", "weight": cfg.weight_learning, "score": learning_score},
        "improvement_trend": {"label": "Improvement Trend", "weight": cfg.weight_trend, "score": trend_score, "note": trend_label},
    }

    missing_evidence = [
        d["label"] for d in raw_dims.values() if d["score"] is None
    ]
    available_dims = [d for d in raw_dims.values() if d["score"] is not None]
    available_weight = sum(d["weight"] for d in available_dims)

    # Honest scoring: missing evidence is NOT treated as 100%; normalize over available weight
    # while tracking confidence separately.
    if available_weight > 0:
        weighted_sum = sum(d["score"] * d["weight"] for d in available_dims)
        overall_score = round(weighted_sum / available_weight, 2)
    else:
        overall_score = 0.0

    if len(available_dims) >= 4 and assess_score is not None and interview_score is not None:
        confidence = "HIGH"
    elif len(available_dims) >= 2:
        confidence = "PROVISIONAL"
    else:
        confidence = "INSUFFICIENT_EVIDENCE"

    status, status_label = _classify_score(overall_score, confidence)

    critical_risks = [
        f"Critical missing skill: {skill}" for skill in critical_missing
    ]
    if assess_score is not None and assess_score < client.pass_mark:
        critical_risks.append(
            f"Latest assessment ({assess_score}%) is below {client.name} pass mark ({client.pass_mark}%)."
        )
    if interview_score is not None and interview_score < client.pass_mark:
        critical_risks.append(
            f"Latest mock interview ({interview_score}%) is below pass mark ({client.pass_mark}%)."
        )

    recommended_actions = []
    if ctx["missing_skills"]:
        recommended_actions.append(f"Close skill gaps in: {', '.join(ctx['missing_skills'])}.")
    if assess_score is None:
        recommended_actions.append("Complete an AI technical assessment for your assigned client.")
    if interview_score is None:
        recommended_actions.append("Complete a trainer-evaluated mock interview.")
    if coding_score is None:
        recommended_actions.append("Submit a Client Digital Twin virtual mission.")
    if not recommended_actions:
        recommended_actions.append("Maintain readiness and await client deployment confirmation.")

    explanation = (
        f"Readiness DNA ({overall_score}%, Confidence: {confidence}) computed from "
        f"{len(available_dims)}/6 available evidence dimensions for {client.name}."
    )

    return {
        "assigned": True,
        "account_id": client.id,
        "account_name": client.name,
        "pass_mark": client.pass_mark,
        "overall_score": overall_score,
        "assessment_score": assess_score,
        "interview_score": interview_score,
        "skill_match_percentage": skill_score,
        "status": status,
        "status_label": status_label,
        "confidence_level": confidence,
        "dimensions": raw_dims,
        "missing_evidence": missing_evidence,
        "critical_risks": critical_risks,
        "missing_skills": ctx["missing_skills"],
        "explanation": explanation,
        "recommended_actions": recommended_actions,
        "config_version": cfg.version,
    }


def recalculate_and_persist_readiness(
    profile: AssociateProfile, reason: str = "Performance update"
) -> dict:
    """Recalculate Readiness DNA and persist a ReadinessReport snapshot."""
    dna = calculate_readiness_dna(profile)
    if not dna["assigned"]:
        return dna

    ctx = get_profile_active_context(profile)
    snapshot = ReadinessReport(
        associate_id=profile.id,
        client_account_id=dna["account_id"],
        assignment_id=ctx["client_assignment"].id if ctx["client_assignment"] else None,
        assessment_score=dna["assessment_score"],
        interview_score=dna["interview_score"],
        skill_match_percentage=dna["skill_match_percentage"],
        overall_score=dna["overall_score"],
        dimension_scores_json=json.dumps(dna["dimensions"]),
        missing_evidence_json=json.dumps(dna["missing_evidence"]),
        critical_risks_json=json.dumps(dna["critical_risks"]),
        confidence_level=dna["confidence_level"],
        readiness_status=dna["status"],
        missing_requirements=json.dumps(dna["missing_skills"]),
        calculation_reason=reason,
        explanation=dna["explanation"],
        config_version=dna["config_version"],
    )
    db.session.add(snapshot)
    db.session.commit()

    record_event(
        event_type="READINESS_RECALCULATED",
        entity_type="ReadinessReport",
        entity_id=snapshot.id,
        associate_id=profile.id,
        client_id=dna["account_id"],
        status="SUCCESS",
        trigger_reason=reason,
        details=f"Score={dna['overall_score']}%, Status={dna['status']}, Confidence={dna['confidence_level']}",
    )
    return dna
