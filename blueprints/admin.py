from datetime import datetime, timezone
from flask import Blueprint, flash, redirect, render_template, request, url_for

from auth_utils import load_current_user, role_required
from extensions import db
from models import (
    AssessmentAttempt,
    AssessmentReport,
    AssociateProfile,
    AuditLog,
    AutomationEvent,
    ClientAccount,
    ClientAssignment,
    MockInterview,
    NotificationRecord,
    TrainerAssignment,
    TrainerProfile,
    User,
    VirtualMission,
)
from services.assignment_service import (
    admin_override_assignment,
    evaluate_client_candidates,
    evaluate_trainer_candidates,
    run_auto_assignment,
)
from services.automation_service import (
    get_automation_settings,
    record_audit,
    record_event,
)
from services.digital_twin_service import (
    create_mission,
    generate_ai_mission_draft,
    publish_mission,
)
from services.event_bus import event_bus
from services.notification_service import execute_notification_send, is_smtp_configured
from services.readiness_service import (
    calculate_readiness_dna,
    get_readiness_config,
    recalculate_and_persist_readiness,
    update_readiness_config,
)

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.get("/dashboard")
@role_required("ADMIN")
def dashboard():
    user = load_current_user()
    status_filter = request.args.get("status", "all").lower()

    accounts = ClientAccount.query.order_by(ClientAccount.id.asc()).all()
    all_associates = AssociateProfile.query.order_by(AssociateProfile.id.asc()).all()
    trainers = User.query.filter_by(role="TRAINER").order_by(User.name.asc()).all()

    associate_rows = []
    ready_count = 0
    intervention_count = 0
    assigned_count = 0
    dna_scores = []

    for profile in all_associates:
        active_ca = profile.get_active_client_assignment()
        active_ta = profile.get_active_trainer_assignment()
        dna = calculate_readiness_dna(profile)

        if active_ca:
            assigned_count += 1
            dna_scores.append(dna["overall_score"])
        if dna["status"] == "DEPLOYMENT_READY":
            ready_count += 1
        elif dna["status"] in ("AT_RISK", "NEEDS_IMPROVEMENT") or dna["critical_risks"]:
            intervention_count += 1

        if status_filter == "assigned" and not active_ca:
            continue
        if status_filter == "unassigned" and active_ca:
            continue

        associate_rows.append(
            {
                "profile": profile,
                "client": active_ca.client_account if active_ca else None,
                "trainer": active_ta.trainer if active_ta else None,
                "dna": dna,
            }
        )

    total_associates = len(all_associates)
    pending_assignments = total_associates - assigned_count
    avg_readiness = round(sum(dna_scores) / len(dna_scores), 1) if dna_scores else 0.0

    # Client capacity utilization
    client_utilization = []
    for acc in accounts:
        used = ClientAssignment.query.filter_by(
            client_account_id=acc.id, status="ACTIVE"
        ).count()
        pct = round((used / max(1, acc.capacity)) * 100, 1)
        client_utilization.append({"account": acc, "used": used, "pct": pct})

    recent_assessments = (
        AssessmentAttempt.query.order_by(AssessmentAttempt.id.desc()).limit(6).all()
    )
    recent_reports = (
        AssessmentReport.query.order_by(AssessmentReport.id.desc()).limit(6).all()
    )
    recent_events = (
        AutomationEvent.query.order_by(AutomationEvent.id.desc()).limit(8).all()
    )
    failed_notifications = NotificationRecord.query.filter_by(status="FAILED").count()
    completed_assess_associates = (
        db.session.query(AssessmentAttempt.associate_id).distinct().count()
    )
    assessment_completion_rate = (
        round((completed_assess_associates / max(1, total_associates)) * 100, 1)
        if total_associates
        else 0.0
    )

    return render_template(
        "admin_dashboard.html",
        current_user=user,
        accounts=accounts,
        all_associates=all_associates,
        associate_rows=associate_rows,
        trainers=trainers,
        total_associates=total_associates,
        active_clients=sum(1 for a in accounts if a.is_active),
        assigned_count=assigned_count,
        pending_assignments=pending_assignments,
        ready_count=ready_count,
        intervention_count=intervention_count,
        avg_readiness=avg_readiness,
        assessment_completion_rate=assessment_completion_rate,
        failed_notifications=failed_notifications,
        client_utilization=client_utilization,
        recent_assessments=recent_assessments,
        recent_reports=recent_reports,
        recent_events=recent_events,
        status_filter=status_filter,
    )


@admin_bp.post("/accounts")
@role_required("ADMIN")
def create_account():
    admin_user = load_current_user()
    name = request.form.get("name", "").strip()
    domain = request.form.get("industry_domain", "Enterprise Technology").strip()
    target_role = request.form.get("target_role", "Backend Developer").strip()
    techs_raw = request.form.get("required_technologies", "")
    crit_raw = request.form.get("critical_skills", "")
    competencies = request.form.get("competencies", "").strip()
    interview_standards = request.form.get("interview_standards", "").strip()
    pass_mark_raw = request.form.get("pass_mark", "70")
    capacity_raw = request.form.get("capacity", "10")
    priority_raw = request.form.get("priority", "1")

    techs = [t.strip() for t in techs_raw.split(",") if t.strip()]
    crit_skills = [c.strip() for c in crit_raw.split(",") if c.strip()]
    if not name or not techs:
        flash("Account name and at least one required technology are needed.", "danger")
        return redirect(url_for("admin.dashboard"))

    try:
        pass_mark = float(pass_mark_raw)
        capacity = max(1, int(capacity_raw))
        priority = max(1, int(priority_raw))
        if pass_mark < 0 or pass_mark > 100:
            raise ValueError
    except ValueError:
        flash("Pass mark (0-100), capacity, and priority must be valid numbers.", "danger")
        return redirect(url_for("admin.dashboard"))

    if ClientAccount.query.filter_by(name=name).first():
        flash(f"Client account '{name}' already exists.", "warning")
        return redirect(url_for("admin.dashboard"))

    account = ClientAccount(
        name=name,
        industry_domain=domain,
        target_role=target_role,
        competencies=competencies,
        interview_standards=interview_standards,
        pass_mark=pass_mark,
        capacity=capacity,
        priority=priority,
        is_active=True,
    )
    account.set_technologies(techs)
    account.set_critical_skills(crit_skills)
    db.session.add(account)
    db.session.commit()

    record_audit(
        action="CLIENT_ACCOUNT_CREATED",
        entity_type="ClientAccount",
        entity_id=account.id,
        summary=f"Created client '{name}' ({domain}, capacity={capacity}, pass={pass_mark}%)",
        actor_user=admin_user,
    )
    event_bus.publish(
        "CLIENT_VACANCY_AVAILABLE",
        {"client_id": account.id, "reason": f"New active client '{name}' created"},
    )
    flash(f"Client account '{name}' configured successfully.", "success")
    return redirect(url_for("admin.dashboard"))


@admin_bp.post("/accounts/<int:account_id>/toggle")
@role_required("ADMIN")
def toggle_account(account_id: int):
    admin_user = load_current_user()
    account = ClientAccount.query.get_or_404(account_id)
    account.is_active = not account.is_active
    db.session.commit()
    record_audit(
        action="CLIENT_STATUS_TOGGLED",
        entity_type="ClientAccount",
        entity_id=account.id,
        summary=f"Client '{account.name}' set to {'ACTIVE' if account.is_active else 'INACTIVE'}",
        actor_user=admin_user,
    )
    if account.is_active:
        event_bus.publish(
            "CLIENT_VACANCY_AVAILABLE",
            {"client_id": account.id, "reason": f"Client '{account.name}' activated"},
        )
    flash(f"Client '{account.name}' is now {'Active' if account.is_active else 'Inactive'}.", "info")
    return redirect(url_for("admin.dashboard"))


@admin_bp.post("/assign-client")
@role_required("ADMIN")
def assign_client():
    admin_user = load_current_user()
    associate_id_raw = request.form.get("associate_id")
    client_account_id_raw = request.form.get("client_account_id")
    reason = request.form.get("reason", "Manual admin assignment").strip()

    if not associate_id_raw or not client_account_id_raw:
        flash("Please select both an associate and a target client account.", "danger")
        return redirect(url_for("admin.dashboard")), 400

    profile = AssociateProfile.query.get(int(associate_id_raw))
    client_account = ClientAccount.query.get(int(client_account_id_raw))
    if not profile or not client_account:
        flash("Selected associate or client account does not exist.", "danger")
        return redirect(url_for("admin.dashboard")), 404

    active_ta = profile.get_active_trainer_assignment()
    trainer_user = active_ta.trainer if active_ta else User.query.filter_by(role="TRAINER").first()
    if not trainer_user:
        flash("No trainer available in the system.", "danger")
        return redirect(url_for("admin.dashboard")), 400

    try:
        admin_override_assignment(
            profile=profile,
            client=client_account,
            trainer_user=trainer_user,
            admin_user=admin_user,
            override_reason=reason,
        )
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("admin.dashboard")), 400

    flash(f"Assigned {profile.user.name} to {client_account.name} successfully.", "success")
    return redirect(url_for("admin.dashboard"))


@admin_bp.post("/assign-trainer")
@role_required("ADMIN")
def assign_trainer():
    admin_user = load_current_user()
    associate_id_raw = request.form.get("associate_id")
    trainer_id_raw = request.form.get("trainer_id")

    if not associate_id_raw or not trainer_id_raw:
        flash("Please select both an associate and a trainer.", "danger")
        return redirect(url_for("admin.dashboard")), 400

    profile = AssociateProfile.query.get(int(associate_id_raw))
    trainer_user = User.query.get(int(trainer_id_raw))
    if not profile or not trainer_user:
        flash("Selected associate or trainer does not exist.", "danger")
        return redirect(url_for("admin.dashboard")), 404

    if trainer_user.role != "TRAINER":
        flash(f"Invalid trainer role: {trainer_user.name} has role {trainer_user.role}.", "danger")
        return redirect(url_for("admin.dashboard")), 400

    now = datetime.now(timezone.utc)
    active_trainers = TrainerAssignment.query.filter_by(
        associate_id=profile.id, status="ACTIVE"
    ).all()
    for old in active_trainers:
        if old.trainer_id == trainer_user.id:
            flash(f"{trainer_user.name} is already assigned to {profile.user.name}.", "info")
            return redirect(url_for("admin.dashboard"))
        old.status = "ENDED"
        old.ended_at = now

    new_ta = TrainerAssignment(
        associate_id=profile.id,
        trainer_id=trainer_user.id,
        assigned_by=admin_user.id,
        status="ACTIVE",
        assigned_at=now,
    )
    db.session.add(new_ta)
    db.session.commit()
    record_audit(
        action="TRAINER_ASSIGNED",
        entity_type="TrainerAssignment",
        entity_id=new_ta.id,
        summary=f"Assigned trainer {trainer_user.name} to {profile.user.name}",
        actor_user=admin_user,
    )
    flash(f"Assigned trainer {trainer_user.name} to {profile.user.name}.", "success")
    return redirect(url_for("admin.dashboard"))


@admin_bp.get("/assignment-intelligence")
@role_required("ADMIN")
def assignment_intelligence():
    user = load_current_user()
    settings = get_automation_settings()
    associates = AssociateProfile.query.order_by(AssociateProfile.id.asc()).all()
    accounts = ClientAccount.query.order_by(ClientAccount.id.asc()).all()
    trainers = User.query.filter_by(role="TRAINER").all()

    candidates = []
    for p in associates:
        eligible_clients, excluded_clients = evaluate_client_candidates(p)
        active_ca = p.get_active_client_assignment()
        active_ta = p.get_active_trainer_assignment()
        best_client = eligible_clients[0]["client"] if eligible_clients else None
        eligible_trainers, _ = (
            evaluate_trainer_candidates(p, best_client) if best_client else ([], [])
        )
        candidates.append(
            {
                "profile": p,
                "active_ca": active_ca,
                "active_ta": active_ta,
                "eligible_clients": eligible_clients,
                "excluded_clients": excluded_clients,
                "eligible_trainers": eligible_trainers,
            }
        )

    history = ClientAssignment.query.order_by(ClientAssignment.id.desc()).limit(25).all()
    return render_template(
        "admin_assignment_intelligence.html",
        current_user=user,
        settings=settings,
        candidates=candidates,
        accounts=accounts,
        trainers=trainers,
        history=history,
    )


@admin_bp.post("/auto-assign/<int:associate_id>")
@role_required("ADMIN")
def auto_assign_associate(associate_id: int):
    admin_user = load_current_user()
    profile = AssociateProfile.query.get_or_404(associate_id)
    res = run_auto_assignment(
        profile, actor_user=admin_user, trigger_reason="Admin triggered AI auto-assignment"
    )
    if res["status"] == "ASSIGNED":
        flash(
            f"Auto-assigned {profile.user.name} -> {res['client'].name} (Trainer: {res['trainer'].name}, Score: {res['score']}%).",
            "success",
        )
    else:
        flash(f"Auto-assignment {res['status']}: {res['reason']}", "warning")
    return redirect(url_for("admin.assignment_intelligence"))


@admin_bp.post("/assign-override")
@role_required("ADMIN")
def assign_override():
    admin_user = load_current_user()
    associate_id = int(request.form.get("associate_id", 0))
    client_id = int(request.form.get("client_account_id", 0))
    trainer_id = int(request.form.get("trainer_id", 0))
    reason = request.form.get("override_reason", "").strip()

    if not reason:
        flash("An override reason is mandatory for audit compliance.", "danger")
        return redirect(url_for("admin.assignment_intelligence")), 400

    profile = AssociateProfile.query.get_or_404(associate_id)
    client = ClientAccount.query.get_or_404(client_id)
    trainer = User.query.get_or_404(trainer_id)

    try:
        admin_override_assignment(profile, client, trainer, admin_user, reason)
        flash(f"Admin override applied: {profile.user.name} -> {client.name}.", "success")
    except ValueError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("admin.assignment_intelligence"))


@admin_bp.get("/automation-center")
@role_required("ADMIN")
def automation_center():
    user = load_current_user()
    event_type = request.args.get("event_type", "").strip()
    status = request.args.get("status", "").strip()
    search = request.args.get("q", "").strip()
    page = max(1, int(request.args.get("page", 1)))

    q = AutomationEvent.query
    if event_type:
        q = q.filter(AutomationEvent.event_type == event_type)
    if status:
        q = q.filter(AutomationEvent.status == status)
    if search:
        q = q.filter(
            (AutomationEvent.trigger_reason.ilike(f"%{search}%"))
            | (AutomationEvent.details.ilike(f"%{search}%"))
            | (AutomationEvent.event_type.ilike(f"%{search}%"))
        )

    pagination = q.order_by(AutomationEvent.id.desc()).paginate(
        page=page, per_page=15, error_out=False
    )
    notifications = (
        NotificationRecord.query.order_by(NotificationRecord.id.desc()).limit(20).all()
    )
    audits = AuditLog.query.order_by(AuditLog.id.desc()).limit(20).all()

    total_events = AutomationEvent.query.count()
    success_events = AutomationEvent.query.filter_by(status="SUCCESS").count()
    pending_events = AutomationEvent.query.filter_by(status="PENDING").count()
    failed_events = AutomationEvent.query.filter_by(status="FAILED").count()

    auto_assigned_associates = ClientAssignment.query.filter_by(
        status="ACTIVE", assignment_source="AUTO"
    ).count()
    pending_client_assignments = AssociateProfile.query.filter(
        AssociateProfile.assignment_status.in_(["AWAITING_CLIENT", "UNASSIGNED"])
    ).count()
    pending_trainer_assignments = AssociateProfile.query.filter_by(
        assignment_status="AWAITING_TRAINER"
    ).count()

    emails_sent = NotificationRecord.query.filter_by(status="SENT").count()
    emails_pending = NotificationRecord.query.filter(
        NotificationRecord.status.in_(["PENDING", "PROCESSING", "RETRYING"])
    ).count()
    emails_failed = NotificationRecord.query.filter_by(status="FAILED").count()

    distinct_types = [
        r[0] for r in db.session.query(AutomationEvent.event_type).distinct().all()
    ]

    return render_template(
        "admin_automation_center.html",
        current_user=user,
        events=pagination.items,
        pagination=pagination,
        notifications=notifications,
        audits=audits,
        total_events=total_events,
        success_events=success_events,
        pending_events=pending_events,
        failed_events=failed_events,
        auto_assigned_associates=auto_assigned_associates,
        pending_client_assignments=pending_client_assignments,
        pending_trainer_assignments=pending_trainer_assignments,
        emails_sent=emails_sent,
        emails_pending=emails_pending,
        emails_failed=emails_failed,
        distinct_types=distinct_types,
        filters={"event_type": event_type, "status": status, "q": search},
    )


@admin_bp.get("/notifications/<int:notif_id>/preview")
@role_required("ADMIN")
def preview_notification(notif_id: int):
    notif = NotificationRecord.query.get_or_404(notif_id)
    return notif.html_body


@admin_bp.post("/notifications/<int:notif_id>/retry")
@role_required("ADMIN")
def retry_notification(notif_id: int):
    admin_user = load_current_user()
    notif = NotificationRecord.query.get_or_404(notif_id)
    if notif.status == "SENT":
        flash("Notification was already sent.", "info")
        return redirect(url_for("admin.automation_center"))

    execute_notification_send(notif)
    record_audit(
        action="NOTIFICATION_RETRY",
        entity_type="NotificationRecord",
        entity_id=notif.id,
        summary=f"Admin retried notification #{notif.id} -> status: {notif.status}",
        actor_user=admin_user,
    )
    flash(f"Notification #{notif.id} retry result: {notif.status}.", "info")
    return redirect(url_for("admin.automation_center"))


@admin_bp.get("/reports/<int:report_id>")
@role_required("ADMIN")
def view_assessment_report(report_id: int):
    user = load_current_user()
    report = AssessmentReport.query.get_or_404(report_id)
    import json

    topic_perf = json.loads(report.topic_performance_json or "{}")
    notifications = NotificationRecord.query.filter_by(
        related_entity_type="AssessmentReport", related_entity_id=report.id
    ).all()
    return render_template(
        "admin_assessment_report.html",
        current_user=user,
        report=report,
        topic_perf=topic_perf,
        notifications=notifications,
    )


@admin_bp.route("/settings", methods=["GET", "POST"])
@role_required("ADMIN")
def settings():
    user = load_current_user()
    auto_settings = get_automation_settings()
    readiness_cfg = get_readiness_config()

    if request.method == "POST":
        form_type = request.form.get("form_type", "automation")
        if form_type == "automation":
            auto_settings.auto_assignment_enabled = (
                request.form.get("auto_assignment_enabled") == "on"
            )
            auto_settings.email_notifications_enabled = (
                request.form.get("email_notifications_enabled") == "on"
            )
            auto_settings.admin_report_recipients = request.form.get(
                "admin_report_recipients", "admin@prepdeploy.local"
            ).strip()
            auto_settings.updated_by = user.id
            db.session.commit()
            record_audit(
                action="AUTOMATION_SETTINGS_UPDATED",
                entity_type="AutomationSettings",
                entity_id=auto_settings.id,
                summary=f"AutoAssign={auto_settings.auto_assignment_enabled}, Email={auto_settings.email_notifications_enabled}",
                actor_user=user,
            )
            flash("Automation settings saved.", "success")
        elif form_type == "readiness":
            try:
                update_readiness_config(
                    w_skill=float(request.form.get("weight_skill_match", 25)),
                    w_assess=float(request.form.get("weight_assessment", 20)),
                    w_interview=float(request.form.get("weight_interview", 20)),
                    w_coding=float(request.form.get("weight_coding", 15)),
                    w_learning=float(request.form.get("weight_learning", 10)),
                    w_trend=float(request.form.get("weight_trend", 10)),
                    actor=user,
                )
                for p in AssociateProfile.query.all():
                    recalculate_and_persist_readiness(p, reason="Admin updated Readiness DNA weights")
                flash("Readiness DNA weights updated and recalculated.", "success")
            except ValueError as exc:
                flash(str(exc), "danger")
        return redirect(url_for("admin.settings"))

    trainers = User.query.filter_by(role="TRAINER").all()
    trainer_profiles = []
    for t in trainers:
        tp = TrainerProfile.query.filter_by(user_id=t.id).first()
        if not tp:
            tp = TrainerProfile(user_id=t.id)
            db.session.add(tp)
            db.session.commit()
        load = TrainerAssignment.query.filter_by(trainer_id=t.id, status="ACTIVE").count()
        trainer_profiles.append({"user": t, "profile": tp, "load": load})

    from flask import current_app

    ai_configured = bool(
        current_app.config.get("GEMINI_API_KEY") or current_app.config.get("OPENAI_API_KEY")
    )
    return render_template(
        "admin_settings.html",
        current_user=user,
        auto_settings=auto_settings,
        readiness_cfg=readiness_cfg,
        trainer_profiles=trainer_profiles,
        ai_configured=ai_configured,
        smtp_configured=is_smtp_configured(),
    )


@admin_bp.post("/trainers/<int:trainer_id>/config")
@role_required("ADMIN")
def update_trainer_config(trainer_id: int):
    admin_user = load_current_user()
    trainer = User.query.get_or_404(trainer_id)
    tp = TrainerProfile.query.filter_by(user_id=trainer.id).first()
    if not tp:
        tp = TrainerProfile(user_id=trainer.id)
        db.session.add(tp)

    tp.specialization = request.form.get("specialization", tp.specialization).strip()
    tp.max_workload = max(1, int(request.form.get("max_workload", tp.max_workload)))
    tp.is_available = request.form.get("is_available") == "on"
    tp.is_active = request.form.get("is_active") == "on"
    skills = [s.strip() for s in request.form.get("supported_skills", "").split(",") if s.strip()]
    if skills:
        tp.set_supported_skills(skills)
    db.session.commit()
    record_audit(
        action="TRAINER_CAPACITY_UPDATED",
        entity_type="TrainerProfile",
        entity_id=tp.id,
        summary=f"Updated {trainer.name}: max_workload={tp.max_workload}, active={tp.is_active}",
        actor_user=admin_user,
    )
    if tp.is_active and tp.is_available:
        event_bus.publish(
            "TRAINER_AVAILABILITY_UPDATED",
            {"trainer_id": trainer.id, "reason": f"Trainer {trainer.name} availability/workload updated"},
        )
    flash(f"Updated trainer configuration for {trainer.name}.", "success")
    return redirect(url_for("admin.settings"))


@admin_bp.get("/digital-twin")
@role_required("ADMIN")
def digital_twin_admin():
    user = load_current_user()
    accounts = ClientAccount.query.order_by(ClientAccount.id.asc()).all()
    missions = VirtualMission.query.order_by(VirtualMission.id.desc()).all()
    return render_template(
        "admin_digital_twin.html",
        current_user=user,
        accounts=accounts,
        missions=missions,
    )


@admin_bp.post("/missions/create")
@role_required("ADMIN")
def admin_create_mission():
    admin_user = load_current_user()
    client = ClientAccount.query.get_or_404(int(request.form.get("client_account_id", 0)))
    title = request.form.get("title", "").strip()
    mtype = request.form.get("mission_type", "Scenario")
    diff = request.form.get("difficulty", "Medium")
    desc = request.form.get("scenario_description", "").strip()
    crit = [c.strip() for c in request.form.get("criteria", "Technical Accuracy, Clarity").split(",") if c.strip()]
    publish_now = request.form.get("publish_now") == "on"
    if not title or not desc:
        flash("Title and scenario description are required.", "danger")
        return redirect(url_for("admin.digital_twin_admin"))
    create_mission(client, title, mtype, diff, desc, crit, admin_user, publish_now=publish_now)
    flash(f"Created mission '{title}' for {client.name}.", "success")
    return redirect(url_for("admin.digital_twin_admin"))


@admin_bp.post("/missions/generate-ai")
@role_required("ADMIN")
def admin_generate_mission_ai():
    admin_user = load_current_user()
    client = ClientAccount.query.get_or_404(int(request.form.get("client_account_id", 0)))
    try:
        mission = generate_ai_mission_draft(client, admin_user)
        flash(f"AI generated draft mission '{mission.title}' (review before publishing).", "success")
    except Exception as exc:
        flash(f"AI mission generation failed: {exc}", "danger")
    return redirect(url_for("admin.digital_twin_admin"))


@admin_bp.post("/missions/<int:mission_id>/publish")
@role_required("ADMIN")
def admin_publish_mission(mission_id: int):
    admin_user = load_current_user()
    mission = VirtualMission.query.get_or_404(mission_id)
    publish_mission(mission, admin_user)
    flash(f"Published mission '{mission.title}' to Digital Twin.", "success")
    return redirect(url_for("admin.digital_twin_admin"))
