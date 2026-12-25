import json
from datetime import datetime, timezone
from flask import (
    Blueprint,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from auth_utils import load_current_user, role_required
from extensions import db
from models import (
    AssessmentAttempt,
    AssociateProfile,
    LearningPlan,
    MissionSubmission,
    MockInterview,
    NotificationRecord,
    ReadinessReport,
    VirtualMission,
)
from services.ai_service import AIServiceError, ai_service
from services.context_service import get_profile_active_context
from services.digital_twin_service import evaluate_mission_with_ai, submit_mission_response
from services.event_bus import event_bus
from services.readiness_service import (
    calculate_readiness_dna,
    recalculate_and_persist_readiness,
)
from services.report_service import generate_and_notify_assessment_report

associate_bp = Blueprint("associate", __name__, url_prefix="/associate")

VISIBLE_INTERVIEW_STATUSES = ("PUBLISHED", "IN_PROGRESS", "SUBMITTED", "EVALUATED", "COMPLETED")


def _get_or_create_profile(user_id: int) -> AssociateProfile:
    profile = AssociateProfile.query.filter_by(user_id=user_id).first()
    if not profile:
        profile = AssociateProfile(user_id=user_id, account_id=None)
        profile.set_skills([])
        db.session.add(profile)
        db.session.commit()
    return profile


@associate_bp.get("/dashboard")
@role_required("ASSOCIATE")
def dashboard():
    user = load_current_user()
    profile = _get_or_create_profile(user.id)
    ctx = get_profile_active_context(profile)
    dna = calculate_readiness_dna(profile)

    client_account = ctx["client_account"]
    latest_plan = None
    plan_data = None
    current_assessments = []
    current_interviews = []
    published_missions = []
    readiness_history = []

    if client_account:
        latest_plan = (
            LearningPlan.query.filter_by(
                associate_id=profile.id, client_account_id=client_account.id
            )
            .order_by(LearningPlan.id.desc())
            .first()
        )
        plan_data = json.loads(latest_plan.content_json) if latest_plan else None

        current_assessments = (
            AssessmentAttempt.query.filter_by(
                associate_id=profile.id, client_account_id=client_account.id
            )
            .order_by(AssessmentAttempt.id.desc())
            .all()
        )
        current_interviews = (
            MockInterview.query.filter(
                MockInterview.associate_id == profile.id,
                MockInterview.client_account_id == client_account.id,
                MockInterview.status.in_(VISIBLE_INTERVIEW_STATUSES),
            )
            .order_by(MockInterview.id.desc())
            .all()
        )
        published_missions = VirtualMission.query.filter_by(
            client_account_id=client_account.id, status="PUBLISHED"
        ).all()
        readiness_history = (
            ReadinessReport.query.filter_by(
                associate_id=profile.id, client_account_id=client_account.id
            )
            .order_by(ReadinessReport.id.desc())
            .limit(6)
            .all()
        )

    historical_assessments = (
        AssessmentAttempt.query.filter(
            AssessmentAttempt.associate_id == profile.id,
            AssessmentAttempt.client_account_id != (client_account.id if client_account else -1),
        )
        .order_by(AssessmentAttempt.id.desc())
        .all()
    )
    historical_interviews = (
        MockInterview.query.filter(
            MockInterview.associate_id == profile.id,
            MockInterview.client_account_id != (client_account.id if client_account else -1),
            MockInterview.status.in_(VISIBLE_INTERVIEW_STATUSES),
        )
        .order_by(MockInterview.id.desc())
        .all()
    )

    latest_notif = (
        NotificationRecord.query.filter_by(associate_id=profile.id)
        .order_by(NotificationRecord.id.desc())
        .first()
    )

    assignment_status_map = {
        "ASSIGNED": "Client & Trainer Assigned",
        "AWAITING_CLIENT": "Awaiting Suitable Client",
        "AWAITING_TRAINER": "Awaiting Available Trainer",
        "UNASSIGNED": "Awaiting Suitable Client",
    }
    assignment_status_label = assignment_status_map.get(
        profile.assignment_status, "Assigned" if ctx["client_account"] else "Awaiting Suitable Client"
    )

    if not ctx["client_account"]:
        next_action = "Update your skills below so the matching engine can assign a suitable client."
    elif not current_assessments:
        next_action = "Generate and complete your AI Technical Assessment in Section D."
    elif any(iv.status in ("PUBLISHED", "IN_PROGRESS") for iv in current_interviews):
        next_action = "Open and submit your published Mock Interview in Section E."
    elif published_missions:
        next_action = "Complete an active virtual mission in your Client Digital Twin."
    else:
        next_action = dna["recommended_actions"][0] if dna.get("recommended_actions") else "Review your Readiness DNA."

    return render_template(
        "associate_dashboard.html",
        current_user=user,
        profile=profile,
        ctx=ctx,
        dna=dna,
        latest_plan=latest_plan,
        plan_data=plan_data,
        current_assessments=current_assessments,
        current_interviews=current_interviews,
        published_missions=published_missions,
        readiness_history=readiness_history,
        historical_assessments=historical_assessments,
        historical_interviews=historical_interviews,
        latest_notif=latest_notif,
        assignment_status_label=assignment_status_label,
        next_action=next_action,
    )


@associate_bp.post("/profile")
@role_required("ASSOCIATE")
def update_profile():
    """Associates may update their own skills ONLY; target client self-selection is forbidden."""
    if "account_id" in request.form or (
        request.is_json and "account_id" in (request.get_json(silent=True) or {})
    ):
        abort(403)

    user = load_current_user()
    profile = _get_or_create_profile(user.id)
    skills_raw = request.form.get("skills", "")
    skills = [s.strip() for s in skills_raw.split(",") if s.strip()]
    profile.set_skills(skills)
    db.session.commit()
    recalculate_and_persist_readiness(profile, reason="Associate updated skills")
    if skills and not profile.get_active_client_assignment():
        event_bus.publish(
            "ASSOCIATE_PROFILE_COMPLETED",
            {"associate_id": profile.id, "reason": "Associate updated skills"},
        )

    flash("Your skills have been updated.", "success")
    return redirect(url_for("associate.dashboard"))


@associate_bp.post("/learning/generate")
@role_required("ASSOCIATE")
def generate_learning():
    user = load_current_user()
    profile = _get_or_create_profile(user.id)
    ctx = get_profile_active_context(profile)

    if not ctx["client_account"]:
        flash("No target client has been assigned yet. Please contact your administrator.", "warning")
        return redirect(url_for("associate.dashboard")), 403

    try:
        ai_result = ai_service.generate_learning_plan(
            account_name=ctx["client_account"].name,
            required_techs=ctx["required_technologies"],
            competencies=ctx["competencies"],
            missing_skills=ctx["missing_skills"],
            current_skills=ctx["current_skills"],
            interview_standards=ctx["interview_standards"],
        )
    except AIServiceError as exc:
        flash(f"AI service unavailable: {exc}", "danger")
        return redirect(url_for("associate.dashboard")), exc.http_status

    plan = LearningPlan(
        associate_id=profile.id,
        client_account_id=ctx["client_account"].id,
        assignment_id=ctx["client_assignment"].id if ctx["client_assignment"] else None,
        account_name=ctx["client_account"].name,
        missing_skills=json.dumps(ctx["missing_skills"]),
        content_json=json.dumps(ai_result),
        ai_provider=ai_result.get("provider", "demo-fallback"),
        progress=0,
    )
    db.session.add(plan)
    db.session.commit()

    flash(
        f"AI Learning Plan for {ctx['client_account'].name} generated via {plan.ai_provider}.",
        "success",
    )
    return redirect(url_for("associate.dashboard"))


@associate_bp.post("/learning/<int:plan_id>/progress")
@role_required("ASSOCIATE")
def update_learning_progress(plan_id: int):
    user = load_current_user()
    profile = _get_or_create_profile(user.id)
    plan = LearningPlan.query.get_or_404(plan_id)

    if plan.associate_id != profile.id:
        abort(403)

    try:
        progress = int(request.form.get("progress", 0))
        progress = max(0, min(100, progress))
    except (TypeError, ValueError):
        flash("Progress must be between 0 and 100.", "danger")
        return redirect(url_for("associate.dashboard")), 400

    plan.progress = progress
    db.session.commit()
    recalculate_and_persist_readiness(profile, reason=f"Learning progress updated to {progress}%")
    flash(f"Learning progress updated to {progress}%.", "success")
    return redirect(url_for("associate.dashboard"))


@associate_bp.post("/assessment/start")
@role_required("ASSOCIATE")
def start_assessment():
    user = load_current_user()
    profile = _get_or_create_profile(user.id)
    ctx = get_profile_active_context(profile)

    if not ctx["client_account"]:
        return (
            jsonify(
                {
                    "error": "No target client has been assigned yet. Please contact your administrator."
                }
            ),
            403,
        )

    try:
        ai_result = ai_service.generate_assessment_questions(
            account_name=ctx["client_account"].name,
            required_techs=ctx["required_technologies"],
            missing_skills=ctx["missing_skills"],
            competencies=ctx["competencies"],
        )
    except AIServiceError as exc:
        return jsonify({"error": str(exc)}), exc.http_status

    session["active_assessment_questions"] = ai_result["questions"]
    session["active_assessment_provider"] = ai_result["provider"]
    session["active_assessment_client_id"] = ctx["client_account"].id
    session["active_assessment_assignment_id"] = (
        ctx["client_assignment"].id if ctx["client_assignment"] else None
    )

    public_questions = [
        {
            "id": q["id"],
            "topic": q["topic"],
            "question": q["question"],
            "options": q["options"],
        }
        for q in ai_result["questions"]
    ]
    return jsonify({"provider": ai_result["provider"], "questions": public_questions}), 200


@associate_bp.post("/assessment/submit")
@role_required("ASSOCIATE")
def submit_assessment():
    user = load_current_user()
    profile = _get_or_create_profile(user.id)
    ctx = get_profile_active_context(profile)

    if not ctx["client_account"]:
        return jsonify({"error": "No target client has been assigned yet."}), 403

    questions = session.get("active_assessment_questions")
    provider = session.get("active_assessment_provider", "demo-fallback")
    client_id = session.get("active_assessment_client_id")
    assignment_id = session.get("active_assessment_assignment_id")

    if not questions or client_id != ctx["client_account"].id:
        return (
            jsonify({"error": "No active assessment for your current client. Generate one first."}),
            400,
        )

    payload = request.get_json(silent=True) or {}
    answers = payload.get("answers", {})

    readiness_before = calculate_readiness_dna(profile)["overall_score"]

    correct = 0
    weak_topics = []
    results = []

    for q in questions:
        qid = str(q["id"])
        submitted = str(answers.get(qid, "")).strip().upper()
        is_correct = submitted == str(q["correct_answer"]).strip().upper()
        if is_correct:
            correct += 1
        else:
            weak_topics.append(q["topic"])
        results.append(
            {
                "id": q["id"],
                "topic": q["topic"],
                "submitted": submitted,
                "correct_answer": q["correct_answer"],
                "is_correct": is_correct,
                "explanation": q.get("explanation", ""),
            }
        )

    score = round((correct / len(questions)) * 100, 2) if questions else 0.0
    pass_mark = ctx["pass_mark"]

    try:
        fb_res = ai_service.generate_assessment_feedback(
            account_name=ctx["client_account"].name,
            score=score,
            pass_mark=pass_mark,
            weak_topics=list(dict.fromkeys(weak_topics)),
        )
    except AIServiceError as exc:
        return jsonify({"error": str(exc)}), exc.http_status

    now = datetime.now(timezone.utc)
    attempt = AssessmentAttempt(
        associate_id=profile.id,
        client_account_id=ctx["client_account"].id,
        assignment_id=assignment_id,
        questions_json=json.dumps(questions),
        answers_json=json.dumps(answers),
        score=score,
        ai_feedback=fb_res["feedback"],
        ai_provider=provider,
        status="COMPLETED",
        completed_at=now,
    )
    db.session.add(attempt)
    db.session.commit()

    dna_after = recalculate_and_persist_readiness(
        profile, reason=f"Assessment #{attempt.id} submitted ({score}%)"
    )
    generate_and_notify_assessment_report(
        attempt=attempt,
        profile=profile,
        readiness_before=readiness_before,
        readiness_after=dna_after["overall_score"],
        results=results,
    )
    event_bus.publish(
        "ASSESSMENT_COMPLETED",
        {"associate_id": profile.id, "attempt_id": attempt.id, "reason": "Assessment completed"},
    )
    event_bus.publish(
        "READINESS_UPDATED",
        {"associate_id": profile.id, "score": dna_after["overall_score"]},
    )

    session.pop("active_assessment_questions", None)
    return (
        jsonify(
            {
                "score": score,
                "correct": correct,
                "total": len(questions),
                "passed": score >= pass_mark,
                "feedback": fb_res["feedback"],
                "provider": provider,
                "results": results,
            }
        ),
        201,
    )


@associate_bp.get("/digital-twin")
@role_required("ASSOCIATE")
def digital_twin():
    user = load_current_user()
    profile = _get_or_create_profile(user.id)
    ctx = get_profile_active_context(profile)
    dna = calculate_readiness_dna(profile)

    client = ctx["client_account"]
    missions = []
    submissions_by_mission = {}
    if client:
        missions = VirtualMission.query.filter_by(
            client_account_id=client.id, status="PUBLISHED"
        ).order_by(VirtualMission.id.desc()).all()
        subs = MissionSubmission.query.filter_by(
            associate_id=profile.id, client_account_id=client.id
        ).order_by(MissionSubmission.id.desc()).all()
        for s in subs:
            if s.mission_id not in submissions_by_mission:
                submissions_by_mission[s.mission_id] = s

    return render_template(
        "associate_digital_twin.html",
        current_user=user,
        profile=profile,
        ctx=ctx,
        dna=dna,
        missions=missions,
        submissions_by_mission=submissions_by_mission,
    )


@associate_bp.post("/digital-twin/missions/<int:mission_id>/submit")
@role_required("ASSOCIATE")
def submit_digital_twin_mission(mission_id: int):
    user = load_current_user()
    profile = _get_or_create_profile(user.id)
    ctx = get_profile_active_context(profile)
    mission = VirtualMission.query.get_or_404(mission_id)

    if not ctx["client_account"] or mission.client_account_id != ctx["client_account"].id:
        abort(403)
    if mission.status != "PUBLISHED":
        abort(403)

    response_text = request.form.get("response_text", "").strip()
    if not response_text:
        flash("Please enter your solution before submitting.", "danger")
        return redirect(url_for("associate.digital_twin")), 400

    sub = submit_mission_response(mission, profile, response_text)
    try:
        evaluate_mission_with_ai(sub)
        flash(f"Mission '{mission.title}' submitted and evaluated by AI ({sub.ai_score}%).", "success")
    except AIServiceError as exc:
        flash(f"Mission submitted, but AI evaluation is unavailable: {exc}", "warning")

    return redirect(url_for("associate.digital_twin"))


@associate_bp.get("/interviews/<int:interview_id>")
@role_required("ASSOCIATE")
def view_interview(interview_id: int):
    """View a single published mock interview belonging to the logged-in associate."""
    user = load_current_user()
    profile = _get_or_create_profile(user.id)
    interview = MockInterview.query.get_or_404(interview_id)

    if interview.associate_id != profile.id:
        abort(403)
    if interview.status == "DRAFT":
        abort(403)

    if interview.status == "PUBLISHED":
        interview.status = "IN_PROGRESS"
        db.session.commit()

    questions = interview.get_questions()
    responses = interview.get_responses()
    response_map = {str(r.get("question_id")): r.get("answer", "") for r in responses}
    eval_published = interview.evaluation_published_at is not None

    return render_template(
        "associate_interview.html",
        current_user=user,
        profile=profile,
        interview=interview,
        questions=questions,
        response_map=response_map,
        eval_published=eval_published,
    )


@associate_bp.post("/interviews/<int:interview_id>/submit")
@role_required("ASSOCIATE")
def submit_interview_answers(interview_id: int):
    """Allow the owning associate to submit answers to a published mock interview."""
    user = load_current_user()
    profile = _get_or_create_profile(user.id)
    interview = MockInterview.query.get_or_404(interview_id)

    if interview.associate_id != profile.id:
        abort(403)
    if interview.status not in ("PUBLISHED", "IN_PROGRESS", "SUBMITTED"):
        flash("This interview is not open for answer submission.", "warning")
        return redirect(url_for("associate.view_interview", interview_id=interview.id)), 400

    questions = interview.get_questions()
    responses = []
    for q in questions:
        qid = q["id"]
        ans = request.form.get(f"answer_{qid}", "").strip()
        responses.append({"question_id": qid, "answer": ans})

    interview.responses_json = json.dumps(responses)
    interview.status = "SUBMITTED"
    db.session.commit()

    flash("Your mock interview answers have been submitted to your trainer.", "success")
    return redirect(url_for("associate.view_interview", interview_id=interview.id))
