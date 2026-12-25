"""Algorithmic Weighted Client & Trainer Assignment Engine (Zero AI-agent dependency)."""

from datetime import datetime, timezone
from extensions import db
from models import (
    AssessmentAttempt,
    AssociateProfile,
    ClientAccount,
    ClientAssignment,
    MockInterview,
    ReadinessReport,
    TrainerAssignment,
    TrainerProfile,
    User,
)
from services.automation_service import get_automation_settings, record_audit, record_event
from services.event_bus import event_bus
from services.notification_service import send_assignment_email
from services.readiness_service import recalculate_and_persist_readiness

# Configurable compatibility weights (sum = 100%)
CLIENT_WEIGHTS = {
    "technical_skill_compatibility": 0.50,
    "assessment_performance": 0.25,
    "deployment_readiness": 0.15,
    "relevant_experience": 0.10,
}

TRAINER_WEIGHTS = {
    "technical_expertise": 0.50,
    "availability": 0.30,
    "workload_suitability": 0.20,
}


def _get_client_active_count(client_id: int) -> int:
    return ClientAssignment.query.filter_by(client_account_id=client_id, status="ACTIVE").count()


def _get_trainer_active_count(trainer_id: int) -> int:
    return TrainerAssignment.query.filter_by(trainer_id=trainer_id, status="ACTIVE").count()


def _get_or_create_trainer_profile(trainer_user: User) -> TrainerProfile:
    tp = TrainerProfile.query.filter_by(user_id=trainer_user.id).first()
    if not tp:
        tp = TrainerProfile(user_id=trainer_user.id)
        db.session.add(tp)
        db.session.commit()
    return tp


def evaluate_client_candidates(profile: AssociateProfile) -> tuple[list[dict], list[dict]]:
    """Filter and rank eligible ClientAccounts using deterministic weighted scoring (50/25/15/10)."""
    assoc_skills = {s.strip().lower() for s in profile.get_skills() if s.strip()}
    clients = ClientAccount.query.order_by(ClientAccount.priority.asc(), ClientAccount.id.asc()).all()

    # Latest assessment & readiness evidence (do not invent missing data)
    latest_any_assess = (
        AssessmentAttempt.query.filter_by(associate_id=profile.id, status="COMPLETED")
        .order_by(AssessmentAttempt.id.desc())
        .first()
    )
    latest_any_readiness = (
        ReadinessReport.query.filter_by(associate_id=profile.id)
        .order_by(ReadinessReport.id.desc())
        .first()
    )

    eligible = []
    excluded = []

    for c in clients:
        if not c.is_active:
            excluded.append({"client": c, "reason": "Client is inactive"})
            continue

        used = _get_client_active_count(c.id)
        already_assigned = (
            ClientAssignment.query.filter_by(
                associate_id=profile.id, client_account_id=c.id, status="ACTIVE"
            ).first()
            is not None
        )
        if used >= c.capacity and not already_assigned:
            excluded.append({"client": c, "reason": f"At full capacity ({used}/{c.capacity})"})
            continue

        req_skills = [s.strip().lower() for s in c.get_technologies() if s.strip()]
        skill_match = (
            (len([s for s in req_skills if s in assoc_skills]) / len(req_skills)) * 100.0
            if req_skills
            else 100.0
        )

        # Require at least one matching skill if client specifies required technologies
        if req_skills and skill_match == 0.0:
            excluded.append({"client": c, "reason": "Zero required skill overlap"})
            continue

        # 25% Assessment Performance (client-specific first, else latest valid attempt, else 0 without inventing)
        client_assess = (
            AssessmentAttempt.query.filter_by(
                associate_id=profile.id, client_account_id=c.id, status="COMPLETED"
            )
            .order_by(AssessmentAttempt.id.desc())
            .first()
        )
        assess_score = (
            float(client_assess.score)
            if client_assess
            else (float(latest_any_assess.score) if latest_any_assess else None)
        )

        # 15% Deployment Readiness
        readiness_score = (
            float(latest_any_readiness.overall_score) if latest_any_readiness else None
        )

        # 10% Relevant Experience (normalized from experience_years)
        exp_score = min(100.0, max(0.0, float(profile.experience_years or 1.0) * 25.0))

        # Weighted average across available factors (honest missing-score handling)
        weighted_parts = [
            (skill_match, CLIENT_WEIGHTS["technical_skill_compatibility"]),
            (exp_score, CLIENT_WEIGHTS["relevant_experience"]),
        ]
        if assess_score is not None:
            weighted_parts.append((assess_score, CLIENT_WEIGHTS["assessment_performance"]))
        if readiness_score is not None:
            weighted_parts.append((readiness_score, CLIENT_WEIGHTS["deployment_readiness"]))

        total_w = sum(w for _, w in weighted_parts)
        rank_score = round(sum(val * w for val, w in weighted_parts) / total_w, 2) if total_w else 0.0

        eligible.append(
            {
                "client": c,
                "score": rank_score,
                "skill_match": round(skill_match, 1),
                "used_capacity": used,
                "reason": "",
            }
        )

    eligible.sort(key=lambda item: (-item["score"], item["client"].priority, item["client"].id))
    for idx, item in enumerate(eligible, start=1):
        item["reason"] = (
            f"Rank #{idx} ({item['score']}% compatibility): {item['skill_match']}% skill match, "
            f"capacity {item['used_capacity']}/{item['client'].capacity}."
        )
    return eligible, excluded


def evaluate_trainer_candidates(
    profile: AssociateProfile, client: ClientAccount
) -> tuple[list[dict], list[dict]]:
    """Filter and rank eligible TRAINER users (50% expertise, 30% availability, 20% workload)."""
    trainers = User.query.filter_by(role="TRAINER").order_by(User.id.asc()).all()
    client_skills = {s.strip().lower() for s in client.get_technologies() if s.strip()}

    eligible = []
    excluded = []

    for t in trainers:
        tp = _get_or_create_trainer_profile(t)
        if not tp.is_active or not tp.is_available:
            excluded.append({"trainer": t, "reason": "Trainer is inactive or unavailable"})
            continue

        workload = _get_trainer_active_count(t.id)
        already_assigned = (
            TrainerAssignment.query.filter_by(
                associate_id=profile.id, trainer_id=t.id, status="ACTIVE"
            ).first()
            is not None
        )
        if workload >= tp.max_workload and not already_assigned:
            excluded.append(
                {"trainer": t, "reason": f"Workload full ({workload}/{tp.max_workload})"}
            )
            continue

        t_skills = {s.strip().lower() for s in tp.get_supported_skills() if s.strip()}
        expertise_score = (
            (len(client_skills & t_skills) / len(client_skills)) * 100.0
            if client_skills
            else 100.0
        )
        availability_score = 100.0 if (tp.is_active and tp.is_available) else 0.0
        workload_score = ((tp.max_workload - workload) / max(1, tp.max_workload)) * 100.0

        rank_score = round(
            TRAINER_WEIGHTS["technical_expertise"] * expertise_score
            + TRAINER_WEIGHTS["availability"] * availability_score
            + TRAINER_WEIGHTS["workload_suitability"] * workload_score,
            2,
        )

        eligible.append(
            {
                "trainer": t,
                "profile": tp,
                "score": rank_score,
                "workload": workload,
                "max_workload": tp.max_workload,
                "reason": (
                    f"Trainer match {rank_score}% ({round(expertise_score, 1)}% expertise, "
                    f"workload {workload}/{tp.max_workload})."
                ),
            }
        )

    eligible.sort(key=lambda item: (-item["score"], item["workload"], item["trainer"].id))
    return eligible, excluded


def _persist_client_assignment(
    profile: AssociateProfile,
    client: ClientAccount,
    actor_id: int,
    source: str,
    matching_score: float | None,
    reason: str,
) -> tuple[ClientAssignment, bool]:
    now = datetime.now(timezone.utc)
    active_ca = profile.get_active_client_assignment()
    if active_ca and active_ca.client_account_id == client.id:
        return active_ca, False

    if active_ca:
        active_ca.status = "ENDED"
        active_ca.ended_at = now
        pending_ivs = MockInterview.query.filter(
            MockInterview.associate_id == profile.id,
            MockInterview.assignment_id == active_ca.id,
            MockInterview.status.in_(["DRAFT", "PUBLISHED", "IN_PROGRESS"]),
        ).all()
        for iv in pending_ivs:
            iv.status = "CANCELLED"

    ca = ClientAssignment(
        associate_id=profile.id,
        client_account_id=client.id,
        assigned_by=actor_id,
        status="ACTIVE",
        assignment_source=source,
        matching_score=matching_score,
        assignment_reason=reason,
        assigned_at=now,
    )
    profile.account_id = client.id
    db.session.add(ca)
    db.session.commit()
    return ca, True


def _persist_trainer_assignment(
    profile: AssociateProfile,
    trainer_user: User,
    actor_id: int,
) -> tuple[TrainerAssignment, bool]:
    now = datetime.now(timezone.utc)
    active_ta = profile.get_active_trainer_assignment()
    if active_ta and active_ta.trainer_id == trainer_user.id:
        return active_ta, False

    if active_ta:
        active_ta.status = "ENDED"
        active_ta.ended_at = now

    ta = TrainerAssignment(
        associate_id=profile.id,
        trainer_id=trainer_user.id,
        assigned_by=actor_id,
        status="ACTIVE",
        assigned_at=now,
    )
    db.session.add(ta)
    db.session.commit()
    return ta, True


def run_auto_assignment(
    profile: AssociateProfile,
    actor_user: User | None = None,
    trigger_reason: str = "Automatic algorithmic assignment",
) -> dict:
    """Execute deterministic Client & Trainer matching without AI agents."""
    settings = get_automation_settings()
    actor_name = actor_user.name if actor_user else "AUTO_ENGINE"
    actor_id = actor_user.id if actor_user else profile.user_id

    if not settings.auto_assignment_enabled:
        record_event(
            event_type="ASSIGNMENT_SKIPPED",
            entity_type="AssociateProfile",
            entity_id=profile.id,
            associate_id=profile.id,
            associate_name=profile.user.name,
            actor=actor_name,
            status="SKIPPED",
            trigger_reason="Automatic assignment is disabled in Automation Settings",
        )
        return {"status": "SKIPPED", "reason": "Automatic assignment is disabled."}

    if not profile.get_skills():
        profile.assignment_status = "AWAITING_CLIENT"
        db.session.commit()
        reason = "Associate has no listed skills yet (Awaiting Suitable Client)."
        record_event(
            event_type="ASSIGNMENT_SKIPPED",
            entity_type="AssociateProfile",
            entity_id=profile.id,
            associate_id=profile.id,
            associate_name=profile.user.name,
            actor=actor_name,
            status="PENDING",
            trigger_reason=reason,
        )
        return {"status": "AWAITING_CLIENT", "reason": reason}

    # Check if already has active client; if not, select highest-ranked eligible client
    active_ca = profile.get_active_client_assignment()
    if active_ca and active_ca.client_account.is_active:
        best_client = active_ca.client_account
        client_score = active_ca.matching_score
        client_reason = active_ca.assignment_reason or "Existing active client assignment"
        ca = active_ca
        client_changed = False
    else:
        eligible_clients, _ = evaluate_client_candidates(profile)
        if not eligible_clients:
            profile.assignment_status = "AWAITING_CLIENT"
            db.session.commit()
            reason = "No eligible active client with available capacity (Awaiting Suitable Client)."
            record_event(
                event_type="ASSIGNMENT_FAILED",
                entity_type="AssociateProfile",
                entity_id=profile.id,
                associate_id=profile.id,
                associate_name=profile.user.name,
                actor=actor_name,
                status="PENDING",
                trigger_reason=reason,
            )
            return {"status": "AWAITING_CLIENT", "reason": reason}

        best_entry = eligible_clients[0]
        best_client = best_entry["client"]
        client_score = best_entry["score"]
        client_reason = best_entry["reason"]
        ca, client_changed = _persist_client_assignment(
            profile=profile,
            client=best_client,
            actor_id=actor_id,
            source="AUTO",
            matching_score=client_score,
            reason=client_reason,
        )
        if client_changed:
            record_event(
                event_type="CLIENT_ASSIGNED",
                entity_type="ClientAssignment",
                entity_id=ca.id,
                associate_id=profile.id,
                client_id=best_client.id,
                associate_name=profile.user.name,
                client_name=best_client.name,
                compatibility_score=client_score,
                actor=actor_name,
                status="SUCCESS",
                trigger_reason=trigger_reason,
                details=client_reason,
            )
            event_bus.publish("CLIENT_ASSIGNED", {"associate_id": profile.id, "client_id": best_client.id})

    # Trainer matching
    active_ta = profile.get_active_trainer_assignment()
    if active_ta and active_ta.trainer:
        best_trainer = active_ta.trainer
        ta = active_ta
        trainer_changed = False
        trainer_reason = "Existing active trainer assignment"
    else:
        eligible_trainers, _ = evaluate_trainer_candidates(profile, best_client)
        if not eligible_trainers:
            profile.assignment_status = "AWAITING_TRAINER"
            db.session.commit()
            reason = f"Client {best_client.name} assigned; awaiting available trainer."
            record_event(
                event_type="TRAINER_ASSIGNMENT_PENDING",
                entity_type="AssociateProfile",
                entity_id=profile.id,
                associate_id=profile.id,
                client_id=best_client.id,
                associate_name=profile.user.name,
                client_name=best_client.name,
                compatibility_score=client_score,
                actor=actor_name,
                status="PENDING",
                trigger_reason=reason,
            )
            return {
                "status": "AWAITING_TRAINER",
                "reason": reason,
                "client": best_client,
                "client_assignment": ca,
                "score": client_score,
            }

        best_t_entry = eligible_trainers[0]
        best_trainer = best_t_entry["trainer"]
        trainer_reason = best_t_entry["reason"]
        ta, trainer_changed = _persist_trainer_assignment(profile, best_trainer, actor_id)
        if trainer_changed:
            record_event(
                event_type="TRAINER_ASSIGNED",
                entity_type="TrainerAssignment",
                entity_id=ta.id,
                associate_id=profile.id,
                client_id=best_client.id,
                trainer_id=best_trainer.id,
                associate_name=profile.user.name,
                client_name=best_client.name,
                trainer_name=best_trainer.name,
                compatibility_score=best_t_entry["score"],
                actor=actor_name,
                status="SUCCESS",
                trigger_reason=trigger_reason,
                details=trainer_reason,
            )

    profile.assignment_status = "ASSIGNED"
    db.session.commit()

    if client_changed or trainer_changed:
        record_event(
            event_type="ASSIGNMENT_COMPLETED",
            entity_type="ClientAssignment",
            entity_id=ca.id,
            associate_id=profile.id,
            client_id=best_client.id,
            trainer_id=best_trainer.id,
            associate_name=profile.user.name,
            client_name=best_client.name,
            trainer_name=best_trainer.name,
            compatibility_score=client_score,
            actor=actor_name,
            status="SUCCESS",
            trigger_reason=trigger_reason,
            details=f"{client_reason} | {trainer_reason}",
        )
        record_audit(
            action="AUTO_ASSIGNMENT",
            entity_type="ClientAssignment",
            entity_id=ca.id,
            summary=f"Auto-assigned {profile.user.name} -> {best_client.name} (Trainer: {best_trainer.name}, Score: {client_score}%)",
            actor_user=actor_user,
        )
        dna = recalculate_and_persist_readiness(profile, reason="Automatic client & trainer assignment")
        send_assignment_email(
            ca,
            trainer_name=best_trainer.name,
            readiness_score=dna.get("overall_score") if dna.get("assigned") else None,
        )

    return {
        "status": "ASSIGNED",
        "changed": client_changed or trainer_changed,
        "client_assignment": ca,
        "trainer_assignment": ta,
        "client": best_client,
        "trainer": best_trainer,
        "score": client_score,
        "reason": f"{client_reason} | {trainer_reason}",
    }


def reconsider_pending_associates(trigger_reason: str = "Capacity or availability updated") -> int:
    """Re-run automatic matching for associates awaiting a client or trainer."""
    pending = AssociateProfile.query.filter(
        AssociateProfile.assignment_status.in_(["AWAITING_CLIENT", "AWAITING_TRAINER", "UNASSIGNED"])
    ).all()
    assigned_count = 0
    for prof in pending:
        res = run_auto_assignment(prof, trigger_reason=trigger_reason)
        if res.get("status") == "ASSIGNED" and res.get("changed"):
            assigned_count += 1
    return assigned_count


def admin_override_assignment(
    profile: AssociateProfile,
    client: ClientAccount,
    trainer_user: User,
    admin_user: User,
    override_reason: str,
) -> tuple[ClientAssignment, TrainerAssignment]:
    """Authorized admin override/reassignment with mandatory reason & audit."""
    if not client.is_active:
        raise ValueError(f"Client '{client.name}' is inactive.")
    if trainer_user.role != "TRAINER":
        raise ValueError(f"User '{trainer_user.name}' is not a TRAINER.")

    used = _get_client_active_count(client.id)
    already_on_client = (
        ClientAssignment.query.filter_by(
            associate_id=profile.id, client_account_id=client.id, status="ACTIVE"
        ).first()
        is not None
    )
    if used >= client.capacity and not already_on_client:
        raise ValueError(f"Client '{client.name}' is at full capacity ({used}/{client.capacity}).")

    tp = _get_or_create_trainer_profile(trainer_user)
    t_load = _get_trainer_active_count(trainer_user.id)
    already_on_trainer = (
        TrainerAssignment.query.filter_by(
            associate_id=profile.id, trainer_id=trainer_user.id, status="ACTIVE"
        ).first()
        is not None
    )
    if t_load >= tp.max_workload and not already_on_trainer:
        raise ValueError(
            f"Trainer '{trainer_user.name}' is at max workload ({t_load}/{tp.max_workload})."
        )

    ca, c_changed = _persist_client_assignment(
        profile=profile,
        client=client,
        actor_id=admin_user.id,
        source="ADMIN_OVERRIDE",
        matching_score=None,
        reason=override_reason,
    )
    ta, t_changed = _persist_trainer_assignment(profile, trainer_user, admin_user.id)
    profile.assignment_status = "ASSIGNED"
    db.session.commit()

    if c_changed or t_changed:
        record_event(
            event_type="ASSIGNMENT_OVERRIDDEN",
            entity_type="ClientAssignment",
            entity_id=ca.id,
            associate_id=profile.id,
            client_id=client.id,
            trainer_id=trainer_user.id,
            associate_name=profile.user.name,
            client_name=client.name,
            trainer_name=trainer_user.name,
            actor=admin_user.name,
            status="SUCCESS",
            trigger_reason=override_reason,
        )
        record_audit(
            action="ADMIN_OVERRIDE_ASSIGNMENT",
            entity_type="ClientAssignment",
            entity_id=ca.id,
            summary=f"Admin override: {profile.user.name} -> {client.name} (Trainer: {trainer_user.name}). Reason: {override_reason}",
            actor_user=admin_user,
        )
        dna = recalculate_and_persist_readiness(profile, reason="Admin override assignment")
        send_assignment_email(
            ca,
            trainer_name=trainer_user.name,
            readiness_score=dna.get("overall_score") if dna.get("assigned") else None,
        )

    return ca, ta
