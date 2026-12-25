import json
from datetime import datetime, timezone
from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy.exc import SQLAlchemyError

from auth_utils import load_current_user, role_required
from extensions import db
from models import (
    AssociateProfile,
    MissionSubmission,
    MockInterview,
    TrainerAssignment,
    TrainerProfile,
)
from services.ai_service import AIServiceError, ai_service
from services.context_service import get_profile_active_context
from services.digital_twin_service import trainer_review_mission
from services.readiness_service import (
    calculate_readiness_dna,
    recalculate_and_persist_readiness,
)

trainer_bp = Blueprint("trainer", __name__, url_prefix="/trainer")


def _require_assigned_associate(trainer_id: int, associate_id: int) -> AssociateProfile:
    """Verify the associate exists and is actively assigned to this trainer."""
    profile = AssociateProfile.query.get_or_404(associate_id)
    assignment = TrainerAssignment.query.filter_by(
        associate_id=profile.id, trainer_id=trainer_id, status="ACTIVE"
    ).first()
    if not assignment:
        abort(403)
    return profile


def _require_trainer_interview(trainer_id: int, interview_id: int) -> MockInterview:
    """Verify interview belongs to this trainer and associate is assigned to them."""
    interview = MockInterview.query.get_or_404(interview_id)
    if interview.trainer_id != trainer_id:
        abort(403)
    _require_assigned_associate(trainer_id, interview.associate_id)
    return interview


@trainer_bp.get("/dashboard")
@role_required("TRAINER")
def dashboard():
    user = load_current_user()
    tp = TrainerProfile.query.filter_by(user_id=user.id).first()
    max_workload = tp.max_workload if tp else 5

    active_assignments = TrainerAssignment.query.filter_by(
        trainer_id=user.id, status="ACTIVE"
    ).all()

    associate_rows = []
    assigned_ids = []
    pending_interview_reviews = 0

    for ta in active_assignments:
        profile = ta.associate
        assigned_ids.append(profile.id)
        ctx = get_profile_active_context(profile)
        dna = calculate_readiness_dna(profile)
        latest_interview = (
            MockInterview.query.filter_by(
                associate_id=profile.id,
                trainer_id=user.id,
                client_account_id=ctx["client_account"].id if ctx["client_account"] else None,
            )
            .order_by(MockInterview.id.desc())
            .first()
        )
        if latest_interview and latest_interview.status == "SUBMITTED":
            pending_interview_reviews += 1

        associate_rows.append(
            {
                "profile": profile,
                "ctx": ctx,
                "dna": dna,
                "latest_interview": latest_interview,
            }
        )

    mission_submissions = (
        MissionSubmission.query.filter(MissionSubmission.associate_id.in_(assigned_ids))
        .order_by(MissionSubmission.id.desc())
        .limit(15)
        .all()
        if assigned_ids
        else []
    )
    pending_mission_evals = sum(
        1 for m in mission_submissions if m.status in ("SUBMITTED", "EVALUATED") and m.trainer_score is None
    )

    return render_template(
        "trainer_dashboard.html",
        current_user=user,
        associate_rows=associate_rows,
        workload=len(active_assignments),
        max_workload=max_workload,
        pending_interview_reviews=pending_interview_reviews,
        pending_mission_evals=pending_mission_evals,
        mission_submissions=mission_submissions,
    )


@trainer_bp.post("/interview/generate")
@role_required("TRAINER")
def generate_interview():
    """Explicitly generate and persist a new DRAFT mock interview for an assigned associate."""
    user = load_current_user()
    wants_json = request.is_json or "application/json" in request.headers.get("Accept", "")
    associate_id_raw = request.form.get("associate_id") or (
        request.get_json(silent=True) or {}
    ).get("associate_id")

    if not associate_id_raw:
        if wants_json:
            return jsonify({"error": "Please select an associate."}), 400
        flash("Please select an associate.", "danger")
        return redirect(url_for("trainer.dashboard"))

    profile = _require_assigned_associate(user.id, int(associate_id_raw))
    ctx = get_profile_active_context(profile)
    if not ctx["client_account"]:
        msg = f"{profile.user.name} does not have an assigned target client yet."
        if wants_json:
            return jsonify({"error": msg}), 400
        flash(msg, "warning")
        return redirect(url_for("trainer.dashboard"))

    existing_draft = (
        MockInterview.query.filter_by(
            associate_id=profile.id,
            trainer_id=user.id,
            client_account_id=ctx["client_account"].id,
            status="DRAFT",
        )
        .order_by(MockInterview.id.desc())
        .first()
    )
    if existing_draft:
        if wants_json:
            return (
                jsonify(
                    {
                        "interview_id": existing_draft.id,
                        "status": existing_draft.status,
                        "redirect_url": url_for("trainer.interview_detail", interview_id=existing_draft.id),
                    }
                ),
                200,
            )
        flash(f"Opened existing draft interview #{existing_draft.id} for {profile.user.name}.", "info")
        return redirect(url_for("trainer.interview_detail", interview_id=existing_draft.id))

    try:
        ai_res = ai_service.generate_interview_questions(
            account_name=ctx["client_account"].name,
            required_techs=ctx["required_technologies"],
            interview_standards=ctx["interview_standards"],
            missing_skills=ctx["missing_skills"],
            current_skills=ctx["current_skills"],
            competencies=ctx["competencies"],
        )
    except AIServiceError as exc:
        if wants_json:
            return jsonify({"error": str(exc)}), exc.http_status
        flash(str(exc), "danger")
        return redirect(url_for("trainer.dashboard"))

    try:
        interview = MockInterview(
            associate_id=profile.id,
            trainer_id=user.id,
            client_account_id=ctx["client_account"].id,
            assignment_id=ctx["client_assignment"].id if ctx["client_assignment"] else None,
            questions_json=json.dumps(ai_res["questions"]),
            responses_json="[]",
            ai_provider=ai_res["provider"],
            status="DRAFT",
        )
        db.session.add(interview)
        db.session.commit()
    except SQLAlchemyError as exc:
        db.session.rollback()
        current_app.logger.error("DB error saving mock interview: %s", exc)
        if wants_json:
            return jsonify({"error": "Database error while saving mock interview."}), 500
        flash("Database error while saving mock interview. Please retry.", "danger")
        return redirect(url_for("trainer.dashboard"))

    if wants_json:
        return (
            jsonify(
                {
                    "interview_id": interview.id,
                    "status": interview.status,
                    "provider": interview.ai_provider,
                    "redirect_url": url_for("trainer.interview_detail", interview_id=interview.id),
                }
            ),
            201,
        )

    flash(
        f"Generated mock interview #{interview.id} (DRAFT) for {profile.user.name}.",
        "success",
    )
    return redirect(url_for("trainer.interview_detail", interview_id=interview.id))


@trainer_bp.get("/interview/<int:interview_id>")
@role_required("TRAINER")
def interview_detail(interview_id: int):
    """Display the persisted mock interview without regenerating questions."""
    user = load_current_user()
    interview = _require_trainer_interview(user.id, interview_id)
    profile = interview.associate
    ctx = get_profile_active_context(profile)

    questions = interview.get_questions()
    responses = interview.get_responses()
    response_map = {str(r.get("question_id")): r for r in responses}

    return render_template(
        "trainer_interview_detail.html",
        current_user=user,
        interview=interview,
        profile=profile,
        ctx=ctx,
        questions=questions,
        response_map=response_map,
    )


@trainer_bp.post("/interview/<int:interview_id>/regenerate")
@role_required("TRAINER")
def regenerate_interview(interview_id: int):
    """Explicitly regenerate questions ONLY when interview is still in DRAFT."""
    user = load_current_user()
    interview = _require_trainer_interview(user.id, interview_id)
    if interview.status != "DRAFT":
        flash("Only DRAFT interviews can be regenerated.", "warning")
        return redirect(url_for("trainer.interview_detail", interview_id=interview.id)), 400

    ctx = get_profile_active_context(interview.associate)
    if not ctx["client_account"]:
        flash("No active client assignment found.", "danger")
        return redirect(url_for("trainer.interview_detail", interview_id=interview.id)), 400

    try:
        ai_res = ai_service.generate_interview_questions(
            account_name=ctx["client_account"].name,
            required_techs=ctx["required_technologies"],
            interview_standards=ctx["interview_standards"],
            missing_skills=ctx["missing_skills"],
            current_skills=ctx["current_skills"],
            competencies=ctx["competencies"],
        )
    except AIServiceError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("trainer.interview_detail", interview_id=interview.id))

    interview.questions_json = json.dumps(ai_res["questions"])
    interview.ai_provider = ai_res["provider"]
    db.session.commit()

    flash("Draft interview questions regenerated.", "success")
    return redirect(url_for("trainer.interview_detail", interview_id=interview.id))


@trainer_bp.post("/interview/<int:interview_id>/publish")
@role_required("TRAINER")
def publish_questions(interview_id: int):
    """Publish DRAFT questions so the assigned associate can view and answer them."""
    user = load_current_user()
    interview = _require_trainer_interview(user.id, interview_id)
    if interview.status == "DRAFT":
        interview.status = "PUBLISHED"
        db.session.commit()
        flash("Interview questions published to the associate's dashboard.", "success")
    else:
        flash("Interview questions are already published.", "info")
    return redirect(url_for("trainer.interview_detail", interview_id=interview.id))


@trainer_bp.post("/interview/<int:interview_id>/ai-feedback")
@role_required("TRAINER")
def generate_ai_feedback(interview_id: int):
    """Generate AI feedback & suggested score for an interview."""
    user = load_current_user()
    interview = _require_trainer_interview(user.id, interview_id)
    account_name = interview.client_account.name if interview.client_account else "General"
    pass_mark = interview.client_account.pass_mark if interview.client_account else 70.0

    try:
        fb_res = ai_service.generate_interview_feedback(
            account_name=account_name,
            score=interview.score,
            pass_mark=pass_mark,
            responses=interview.get_responses(),
            trainer_notes=interview.trainer_notes,
        )
    except AIServiceError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("trainer.interview_detail", interview_id=interview.id))

    interview.ai_feedback = fb_res["feedback"]
    interview.ai_suggested_score = fb_res.get("ai_suggested_score")
    db.session.commit()

    flash("AI feedback generated and saved.", "success")
    return redirect(url_for("trainer.interview_detail", interview_id=interview.id))


@trainer_bp.post("/interview/<int:interview_id>/evaluate")
@role_required("TRAINER")
def evaluate_interview(interview_id: int):
    """Save trainer score, notes, feedback, and optionally publish evaluation."""
    user = load_current_user()
    interview = _require_trainer_interview(user.id, interview_id)

    score_raw = request.form.get("trainer_score", "").strip()
    trainer_feedback = request.form.get("trainer_feedback", "").strip()
    trainer_notes = request.form.get("trainer_notes", "").strip()
    publish_eval = request.form.get("publish_evaluation") == "on"

    try:
        score_val = float(score_raw)
        if score_val < 0 or score_val > 100:
            raise ValueError
    except ValueError:
        flash("Trainer score must be between 0 and 100.", "danger")
        return redirect(url_for("trainer.interview_detail", interview_id=interview.id)), 400

    try:
        interview.score = round(score_val, 2)
        interview.trainer_feedback = trainer_feedback
        interview.trainer_notes = trainer_notes

        now = datetime.now(timezone.utc)
        if publish_eval:
            interview.status = "COMPLETED"
            interview.completed_at = now
            interview.evaluation_published_at = now
            flash("Evaluation saved and published to associate!", "success")
        else:
            interview.status = "EVALUATED"
            flash("Evaluation saved as draft (not yet published to associate).", "info")

        db.session.commit()
        if publish_eval:
            recalculate_and_persist_readiness(
                interview.associate, reason=f"Mock interview #{interview.id} evaluation published ({interview.score}%)"
            )
    except SQLAlchemyError as exc:
        db.session.rollback()
        current_app.logger.error("DB error saving evaluation: %s", exc)
        flash("Database error while saving evaluation.", "danger")

    return redirect(url_for("trainer.interview_detail", interview_id=interview.id))


@trainer_bp.post("/missions/<int:submission_id>/evaluate")
@role_required("TRAINER")
def evaluate_mission_submission(submission_id: int):
    user = load_current_user()
    sub = MissionSubmission.query.get_or_404(submission_id)
    _require_assigned_associate(user.id, sub.associate_id)

    try:
        score = float(request.form.get("trainer_score", 0))
        if score < 0 or score > 100:
            raise ValueError
    except ValueError:
        flash("Mission score must be between 0 and 100.", "danger")
        return redirect(url_for("trainer.dashboard")), 400

    feedback = request.form.get("trainer_feedback", "").strip()
    trainer_review_mission(sub, user, score, feedback, publish=True)
    flash(f"Published mission evaluation ({score}%) for {sub.associate.user.name}.", "success")
    return redirect(url_for("trainer.dashboard"))
