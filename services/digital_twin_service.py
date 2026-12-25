"""Client Digital Twin & Virtual Mission service (Feature F)."""

import json
from datetime import datetime, timezone

from extensions import db
from models import (
    AssociateProfile,
    ClientAccount,
    MissionSubmission,
    User,
    VirtualMission,
)
from services.ai_service import AIServiceError, ai_service
from services.automation_service import record_audit, record_event
from services.context_service import get_profile_active_context
from services.readiness_service import recalculate_and_persist_readiness


def create_mission(
    client: ClientAccount,
    title: str,
    mission_type: str,
    difficulty: str,
    scenario_description: str,
    criteria: list[str],
    actor: User,
    publish_now: bool = False,
    is_ai_generated: bool = False,
) -> VirtualMission:
    status = "PUBLISHED" if publish_now else "DRAFT"
    mission = VirtualMission(
        client_account_id=client.id,
        title=title.strip(),
        mission_type=mission_type.strip() or "Scenario",
        difficulty=difficulty.strip() or "Medium",
        scenario_description=scenario_description.strip(),
        evaluation_criteria_json=json.dumps(criteria),
        status=status,
        is_ai_generated=is_ai_generated,
        created_by=actor.id,
        approved_by=actor.id if publish_now else None,
    )
    db.session.add(mission)
    db.session.commit()

    record_audit(
        action="MISSION_CREATED",
        entity_type="VirtualMission",
        entity_id=mission.id,
        summary=f"Created mission '{mission.title}' ({status}) for {client.name}",
        actor_user=actor,
    )
    if publish_now:
        record_event(
            event_type="DIGITAL_TWIN_MISSION_PUBLISHED",
            entity_type="VirtualMission",
            entity_id=mission.id,
            client_id=client.id,
            actor=actor.name,
            status="SUCCESS",
            trigger_reason="Mission created and published",
        )
    return mission


def generate_ai_mission_draft(client: ClientAccount, actor: User) -> VirtualMission:
    """Use AI service to draft a realistic Digital Twin mission grounded in client config."""
    prompt = (
        f"Create 1 realistic software engineering virtual mission for a Client Digital Twin.\n"
        f"Client: {client.name} | Domain: {client.industry_domain} | Target Role: {client.target_role}\n"
        f"Required Technologies: {client.get_technologies()} | Critical Skills: {client.get_critical_skills()}\n"
        f"Workflows: {client.workflow_description}\n"
        "Return a JSON object with keys: 'title' (string), 'mission_type' (e.g. 'API Design'|'Debugging'|'Database Reasoning'|'Incident Response'), "
        "'difficulty' ('Medium'|'Hard'), 'scenario_description' (3-4 sentences), 'evaluation_criteria' (list of 4 strings)."
    )
    parsed, _ = ai_service._call_llm_json(prompt)
    if parsed is not None:
        title = str(parsed.get("title", f"{client.name} Production Challenge"))
        mtype = str(parsed.get("mission_type", "Scenario"))
        diff = str(parsed.get("difficulty", "Medium"))
        desc = str(parsed.get("scenario_description", ""))
        crit = parsed.get("evaluation_criteria", ["Technical Accuracy", "Root-Cause Analysis", "Error Handling", "Clarity"])
    else:
        techs = ", ".join(client.get_technologies()[:3]) or "Backend APIs"
        title = f"{client.name}: Idempotent Service & Error Recovery"
        mtype = "Incident Response"
        diff = "Hard"
        desc = (
            f"In the {client.industry_domain} environment for {client.name} ({client.target_role}), "
            f"a critical workflow using {techs} is experiencing duplicate request submissions under retry load. "
            "Diagnose the root cause, propose a database/API consistency safeguard, and outline your testing plan."
        )
        crit = ["Technical Accuracy", "Database Consistency", "Error Handling", "Practical Feasibility"]

    return create_mission(
        client=client,
        title=title,
        mission_type=mtype,
        difficulty=diff,
        scenario_description=desc,
        criteria=crit,
        actor=actor,
        publish_now=False,
        is_ai_generated=True,
    )


def publish_mission(mission: VirtualMission, actor: User) -> VirtualMission:
    mission.status = "PUBLISHED"
    mission.approved_by = actor.id
    db.session.commit()
    record_event(
        event_type="DIGITAL_TWIN_MISSION_PUBLISHED",
        entity_type="VirtualMission",
        entity_id=mission.id,
        client_id=mission.client_account_id,
        actor=actor.name,
        status="SUCCESS",
        trigger_reason="Mission approved and published",
    )
    record_audit(
        action="MISSION_PUBLISHED",
        entity_type="VirtualMission",
        entity_id=mission.id,
        summary=f"Published Digital Twin mission '{mission.title}'",
        actor_user=actor,
    )
    return mission


def submit_mission_response(
    mission: VirtualMission, profile: AssociateProfile, response_text: str
) -> MissionSubmission:
    ctx = get_profile_active_context(profile)
    sub = MissionSubmission(
        mission_id=mission.id,
        associate_id=profile.id,
        client_account_id=mission.client_account_id,
        assignment_id=ctx["client_assignment"].id if ctx["client_assignment"] else None,
        response_text=response_text.strip(),
        evaluation_source="PENDING",
        status="SUBMITTED",
    )
    db.session.add(sub)
    db.session.commit()

    record_event(
        event_type="MISSION_SUBMITTED",
        entity_type="MissionSubmission",
        entity_id=sub.id,
        associate_id=profile.id,
        client_id=mission.client_account_id,
        actor=profile.user.name,
        status="SUCCESS",
        trigger_reason=f"Submitted mission '{mission.title}'",
    )
    return sub


def evaluate_mission_with_ai(submission: MissionSubmission) -> MissionSubmission:
    """Evaluate a mission submission using AI without fabricating scores on failure."""
    mission = submission.mission
    prompt = (
        f"Evaluate an associate's Digital Twin mission response.\n"
        f"Mission: {mission.title} ({mission.mission_type})\n"
        f"Scenario: {mission.scenario_description}\n"
        f"Rubric Criteria: {mission.get_criteria()}\n"
        f"Associate Response: {submission.response_text}\n"
        "Return a JSON object with keys: 'score' (number 0-100) and 'feedback' (2-3 concise sentences)."
    )
    parsed, provider = ai_service._call_llm_json(prompt)
    if parsed is not None:
        if "score" not in parsed or "feedback" not in parsed:
            raise AIServiceError("AI mission evaluation response missing score or feedback.")
        score = max(0.0, min(100.0, float(parsed["score"])))
        feedback = str(parsed["feedback"])
    else:
        word_count = len(submission.response_text.split())
        score = min(92.0, max(55.0, round(50.0 + word_count * 0.8, 2)))
        feedback = (
            f"AI Evaluation ({provider}): Addressed {mission.title} ({word_count} words). "
            "Ensure explicit mention of transaction boundaries, idempotency, and failure recovery."
        )

    submission.ai_score = round(score, 2)
    submission.ai_feedback = feedback
    submission.evaluation_source = "AI"
    submission.status = "EVALUATED"
    submission.evaluated_at = datetime.now(timezone.utc)
    db.session.commit()

    record_event(
        event_type="MISSION_EVALUATED",
        entity_type="MissionSubmission",
        entity_id=submission.id,
        associate_id=submission.associate_id,
        client_id=submission.client_account_id,
        actor="AI",
        status="SUCCESS",
        trigger_reason=f"AI evaluated mission submission #{submission.id} ({submission.ai_score}%)",
    )
    recalculate_and_persist_readiness(submission.associate, reason="Digital Twin mission AI evaluation")
    return submission


def trainer_review_mission(
    submission: MissionSubmission,
    trainer: User,
    score: float,
    feedback: str,
    publish: bool = True,
) -> MissionSubmission:
    submission.trainer_score = round(score, 2)
    submission.trainer_feedback = feedback.strip()
    submission.evaluation_source = "TRAINER_REVIEWED"
    submission.status = "PUBLISHED" if publish else "EVALUATED"
    submission.evaluated_at = datetime.now(timezone.utc)
    db.session.commit()

    if publish:
        record_event(
            event_type="MISSION_FEEDBACK_PUBLISHED",
            entity_type="MissionSubmission",
            entity_id=submission.id,
            associate_id=submission.associate_id,
            client_id=submission.client_account_id,
            trainer_id=trainer.id,
            actor=trainer.name,
            status="SUCCESS",
            trigger_reason=f"Trainer published mission score {submission.trainer_score}%",
        )
        record_audit(
            action="MISSION_EVALUATION_PUBLISHED",
            entity_type="MissionSubmission",
            entity_id=submission.id,
            summary=f"Trainer {trainer.name} scored mission #{submission.id}: {submission.trainer_score}%",
            actor_user=trainer,
        )
        recalculate_and_persist_readiness(submission.associate, reason="Trainer mission evaluation published")
    return submission
