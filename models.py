import json
from datetime import datetime, timezone
from werkzeug.security import check_password_hash, generate_password_hash

from extensions import db


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class User(db.Model):
    """User account supporting ADMIN, ASSOCIATE, and TRAINER roles."""

    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, index=True)  # ADMIN, ASSOCIATE, TRAINER
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    associate_profile = db.relationship(
        "AssociateProfile",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )
    trainer_profile = db.relationship(
        "TrainerProfile",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)


class TrainerProfile(db.Model):
    """Workload, domain, and skill configuration for a TRAINER user."""

    __tablename__ = "trainer_profiles"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), unique=True, nullable=False, index=True
    )
    specialization = db.Column(db.String(150), nullable=False, default="Full-Stack Engineering")
    supported_skills = db.Column(db.Text, nullable=False, default='["Java", "Spring Boot", "SQL"]')
    supported_domains = db.Column(db.Text, nullable=False, default='["FinTech", "Cloud Commerce"]')
    max_workload = db.Column(db.Integer, nullable=False, default=5)
    is_available = db.Column(db.Boolean, nullable=False, default=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    user = db.relationship("User", back_populates="trainer_profile")

    def get_supported_skills(self) -> list[str]:
        return json.loads(self.supported_skills or "[]")

    def set_supported_skills(self, skills: list[str]) -> None:
        self.supported_skills = json.dumps(skills)

    def get_supported_domains(self) -> list[str]:
        return json.loads(self.supported_domains or "[]")

    def set_supported_domains(self, domains: list[str]) -> None:
        self.supported_domains = json.dumps(domains)


class ClientAccount(db.Model):
    """Client account & Digital Twin configuration managed by ADMIN."""

    __tablename__ = "client_accounts"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)
    industry_domain = db.Column(db.String(120), nullable=False, default="Enterprise Technology")
    target_role = db.Column(db.String(120), nullable=False, default="Backend Developer")
    required_technologies = db.Column(db.Text, nullable=False)  # JSON list
    critical_skills = db.Column(db.Text, nullable=False, default="[]")  # JSON list
    competencies = db.Column(db.Text, nullable=False, default="")
    interview_standards = db.Column(db.Text, nullable=False, default="")
    learning_prerequisites = db.Column(db.Text, nullable=False, default="")
    workflow_description = db.Column(db.Text, nullable=False, default="")
    pass_mark = db.Column(db.Float, nullable=False, default=70.0)
    capacity = db.Column(db.Integer, nullable=False, default=10)
    priority = db.Column(db.Integer, nullable=False, default=1)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    associates = db.relationship("AssociateProfile", back_populates="account")
    missions = db.relationship(
        "VirtualMission", back_populates="client_account", cascade="all, delete-orphan"
    )

    def get_technologies(self) -> list[str]:
        return json.loads(self.required_technologies or "[]")

    def set_technologies(self, techs: list[str]) -> None:
        self.required_technologies = json.dumps(techs)

    def get_critical_skills(self) -> list[str]:
        return json.loads(self.critical_skills or "[]")

    def set_critical_skills(self, skills: list[str]) -> None:
        self.critical_skills = json.dumps(skills)


class AssociateProfile(db.Model):
    """Profile linking an ASSOCIATE user to their skills and active admin/auto-assigned client."""

    __tablename__ = "associate_profiles"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), unique=True, nullable=False, index=True
    )
    account_id = db.Column(
        db.Integer, db.ForeignKey("client_accounts.id"), nullable=True, index=True
    )
    assignment_status = db.Column(
        db.String(30), nullable=False, default="UNASSIGNED", index=True
    )  # UNASSIGNED, AWAITING_CLIENT, AWAITING_TRAINER, ASSIGNED
    experience_years = db.Column(db.Float, nullable=False, default=1.0)
    skills = db.Column(db.Text, nullable=False, default="[]")  # JSON list
    updated_at = db.Column(db.DateTime, default=utc_now, onupdate=utc_now)

    user = db.relationship("User", back_populates="associate_profile")
    account = db.relationship("ClientAccount", back_populates="associates")

    client_assignments = db.relationship(
        "ClientAssignment",
        back_populates="associate",
        cascade="all, delete-orphan",
        order_by="ClientAssignment.id.desc()",
    )
    trainer_assignments = db.relationship(
        "TrainerAssignment",
        back_populates="associate",
        cascade="all, delete-orphan",
        order_by="TrainerAssignment.id.desc()",
    )
    learning_plans = db.relationship(
        "LearningPlan", back_populates="associate", cascade="all, delete-orphan"
    )
    assessments = db.relationship(
        "AssessmentAttempt", back_populates="associate", cascade="all, delete-orphan"
    )
    interviews = db.relationship(
        "MockInterview", back_populates="associate", cascade="all, delete-orphan"
    )
    readiness_reports = db.relationship(
        "ReadinessReport", back_populates="associate", cascade="all, delete-orphan"
    )

    def get_skills(self) -> list[str]:
        return json.loads(self.skills or "[]")

    def set_skills(self, skill_list: list[str]) -> None:
        self.skills = json.dumps(skill_list)

    def get_active_client_assignment(self) -> "ClientAssignment | None":
        return (
            ClientAssignment.query.filter_by(associate_id=self.id, status="ACTIVE")
            .order_by(ClientAssignment.id.desc())
            .first()
        )

    def get_active_trainer_assignment(self) -> "TrainerAssignment | None":
        return (
            TrainerAssignment.query.filter_by(associate_id=self.id, status="ACTIVE")
            .order_by(TrainerAssignment.id.desc())
            .first()
        )

    def compute_skill_gap(self, client_account: ClientAccount | None = None) -> dict:
        target = client_account or self.account
        if not target:
            return {
                "matched_skills": [],
                "missing_skills": [],
                "critical_missing_skills": [],
                "match_percentage": 0.0,
            }
        required = target.get_technologies()
        critical = {s.strip().lower() for s in target.get_critical_skills() if s.strip()}
        owned = {s.strip().lower() for s in self.get_skills() if s.strip()}
        matched = [t for t in required if t.strip().lower() in owned]
        missing = [t for t in required if t.strip().lower() not in owned]
        critical_missing = [t for t in missing if t.strip().lower() in critical]
        pct = round((len(matched) / len(required)) * 100, 2) if required else 100.0
        return {
            "matched_skills": matched,
            "missing_skills": missing,
            "critical_missing_skills": critical_missing,
            "match_percentage": pct,
        }


class ClientAssignment(db.Model):
    """Audit trail and active record of client assignments for associates."""

    __tablename__ = "client_assignments"

    id = db.Column(db.Integer, primary_key=True)
    associate_id = db.Column(
        db.Integer, db.ForeignKey("associate_profiles.id"), nullable=False, index=True
    )
    client_account_id = db.Column(
        db.Integer, db.ForeignKey("client_accounts.id"), nullable=False, index=True
    )
    assigned_by = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False, index=True
    )
    status = db.Column(db.String(20), nullable=False, default="ACTIVE", index=True)
    assignment_source = db.Column(db.String(30), nullable=False, default="ADMIN_OVERRIDE")
    matching_score = db.Column(db.Float, nullable=True)
    assignment_reason = db.Column(db.Text, nullable=False, default="")
    assigned_at = db.Column(db.DateTime, default=utc_now, nullable=False)
    ended_at = db.Column(db.DateTime, nullable=True)

    associate = db.relationship("AssociateProfile", back_populates="client_assignments")
    client_account = db.relationship("ClientAccount")
    admin_user = db.relationship("User", foreign_keys=[assigned_by])


class TrainerAssignment(db.Model):
    """Audit trail and active record of trainer assignments for associates."""

    __tablename__ = "trainer_assignments"

    id = db.Column(db.Integer, primary_key=True)
    associate_id = db.Column(
        db.Integer, db.ForeignKey("associate_profiles.id"), nullable=False, index=True
    )
    trainer_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False, index=True
    )
    assigned_by = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False, index=True
    )
    status = db.Column(db.String(20), nullable=False, default="ACTIVE", index=True)
    assigned_at = db.Column(db.DateTime, default=utc_now, nullable=False)
    ended_at = db.Column(db.DateTime, nullable=True)

    associate = db.relationship("AssociateProfile", back_populates="trainer_assignments")
    trainer = db.relationship("User", foreign_keys=[trainer_id])
    admin_user = db.relationship("User", foreign_keys=[assigned_by])


class LearningPlan(db.Model):
    """AI-generated personalized learning plan scoped to an associate and client assignment."""

    __tablename__ = "learning_plans"

    id = db.Column(db.Integer, primary_key=True)
    associate_id = db.Column(
        db.Integer, db.ForeignKey("associate_profiles.id"), nullable=False, index=True
    )
    client_account_id = db.Column(
        db.Integer, db.ForeignKey("client_accounts.id"), nullable=True, index=True
    )
    assignment_id = db.Column(
        db.Integer, db.ForeignKey("client_assignments.id"), nullable=True, index=True
    )
    account_name = db.Column(db.String(120), nullable=False)
    missing_skills = db.Column(db.Text, nullable=False)
    content_json = db.Column(db.Text, nullable=False)
    ai_provider = db.Column(db.String(50), nullable=False)
    progress = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    associate = db.relationship("AssociateProfile", back_populates="learning_plans")
    client_account = db.relationship("ClientAccount")
    assignment = db.relationship("ClientAssignment")


class AssessmentAttempt(db.Model):
    """AI-generated technical MCQ assessment scoped to an associate and client assignment."""

    __tablename__ = "assessment_attempts"

    id = db.Column(db.Integer, primary_key=True)
    associate_id = db.Column(
        db.Integer, db.ForeignKey("associate_profiles.id"), nullable=False, index=True
    )
    client_account_id = db.Column(
        db.Integer, db.ForeignKey("client_accounts.id"), nullable=True, index=True
    )
    assignment_id = db.Column(
        db.Integer, db.ForeignKey("client_assignments.id"), nullable=True, index=True
    )
    questions_json = db.Column(db.Text, nullable=False)
    answers_json = db.Column(db.Text, nullable=False)
    score = db.Column(db.Float, nullable=False)
    ai_feedback = db.Column(db.Text, nullable=False, default="")
    ai_provider = db.Column(db.String(50), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="COMPLETED")
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)
    completed_at = db.Column(db.DateTime, default=utc_now, nullable=True)

    associate = db.relationship("AssociateProfile", back_populates="assessments")
    client_account = db.relationship("ClientAccount")
    assignment = db.relationship("ClientAssignment")


class MockInterview(db.Model):
    """Persisted mock interview shared between assigned TRAINER and ASSOCIATE."""

    __tablename__ = "mock_interviews"

    id = db.Column(db.Integer, primary_key=True)
    associate_id = db.Column(
        db.Integer, db.ForeignKey("associate_profiles.id"), nullable=False, index=True
    )
    trainer_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False, index=True
    )
    client_account_id = db.Column(
        db.Integer, db.ForeignKey("client_accounts.id"), nullable=True, index=True
    )
    assignment_id = db.Column(
        db.Integer, db.ForeignKey("client_assignments.id"), nullable=True, index=True
    )
    questions_json = db.Column(db.Text, nullable=False)
    responses_json = db.Column(db.Text, nullable=False, default="[]")
    score = db.Column(db.Float, nullable=True)
    ai_suggested_score = db.Column(db.Float, nullable=True)
    trainer_notes = db.Column(db.Text, nullable=False, default="")
    trainer_feedback = db.Column(db.Text, nullable=False, default="")
    ai_feedback = db.Column(db.Text, nullable=False, default="")
    ai_provider = db.Column(db.String(50), nullable=False, default="demo-fallback")
    status = db.Column(db.String(20), nullable=False, default="DRAFT", index=True)
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)
    updated_at = db.Column(db.DateTime, default=utc_now, onupdate=utc_now, nullable=False)
    scheduled_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    evaluation_published_at = db.Column(db.DateTime, nullable=True)

    associate = db.relationship("AssociateProfile", back_populates="interviews")
    trainer = db.relationship("User", foreign_keys=[trainer_id])
    client_account = db.relationship("ClientAccount")
    assignment = db.relationship("ClientAssignment")

    def get_questions(self) -> list[dict]:
        return json.loads(self.questions_json or "[]")

    def get_responses(self) -> list[dict]:
        return json.loads(self.responses_json or "[]")


class CodingActivity(db.Model):
    """Optional coding practice/evaluation record contributing to Readiness DNA."""

    __tablename__ = "coding_activities"

    id = db.Column(db.Integer, primary_key=True)
    associate_id = db.Column(
        db.Integer, db.ForeignKey("associate_profiles.id"), nullable=False, index=True
    )
    client_account_id = db.Column(
        db.Integer, db.ForeignKey("client_accounts.id"), nullable=True, index=True
    )
    title = db.Column(db.String(160), nullable=False)
    language = db.Column(db.String(50), nullable=False, default="Python")
    solution_notes = db.Column(db.Text, nullable=False, default="")
    score = db.Column(db.Float, nullable=True)
    evaluated_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)


class ReadinessConfig(db.Model):
    """Admin-configurable weights for Readiness DNA (must sum to 100%)."""

    __tablename__ = "readiness_configs"

    id = db.Column(db.Integer, primary_key=True)
    version = db.Column(db.Integer, nullable=False, default=1)
    weight_skill_match = db.Column(db.Float, nullable=False, default=25.0)
    weight_assessment = db.Column(db.Float, nullable=False, default=20.0)
    weight_interview = db.Column(db.Float, nullable=False, default=20.0)
    weight_coding = db.Column(db.Float, nullable=False, default=15.0)
    weight_learning = db.Column(db.Float, nullable=False, default=10.0)
    weight_trend = db.Column(db.Float, nullable=False, default=10.0)
    updated_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    updated_at = db.Column(db.DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class ReadinessReport(db.Model):
    """Snapshot of Deployment Readiness DNA for an associate's client assignment."""

    __tablename__ = "readiness_reports"

    id = db.Column(db.Integer, primary_key=True)
    associate_id = db.Column(
        db.Integer, db.ForeignKey("associate_profiles.id"), nullable=False, index=True
    )
    client_account_id = db.Column(
        db.Integer, db.ForeignKey("client_accounts.id"), nullable=False, index=True
    )
    assignment_id = db.Column(
        db.Integer, db.ForeignKey("client_assignments.id"), nullable=True, index=True
    )
    assessment_score = db.Column(db.Float, nullable=True)
    interview_score = db.Column(db.Float, nullable=True)
    skill_match_percentage = db.Column(db.Float, nullable=False, default=0.0)
    overall_score = db.Column(db.Float, nullable=False, default=0.0)
    dimension_scores_json = db.Column(db.Text, nullable=False, default="{}")
    missing_evidence_json = db.Column(db.Text, nullable=False, default="[]")
    critical_risks_json = db.Column(db.Text, nullable=False, default="[]")
    confidence_level = db.Column(db.String(30), nullable=False, default="INSUFFICIENT_EVIDENCE")
    readiness_status = db.Column(db.String(40), nullable=False)
    missing_requirements = db.Column(db.Text, nullable=False, default="[]")
    calculation_reason = db.Column(db.Text, nullable=False, default="")
    explanation = db.Column(db.Text, nullable=False, default="")
    config_version = db.Column(db.Integer, nullable=False, default=1)
    generated_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    associate = db.relationship("AssociateProfile", back_populates="readiness_reports")
    client_account = db.relationship("ClientAccount")
    assignment = db.relationship("ClientAssignment")


class VirtualMission(db.Model):
    """Client Digital Twin virtual mission scenario."""

    __tablename__ = "virtual_missions"

    id = db.Column(db.Integer, primary_key=True)
    client_account_id = db.Column(
        db.Integer, db.ForeignKey("client_accounts.id"), nullable=False, index=True
    )
    title = db.Column(db.String(180), nullable=False)
    mission_type = db.Column(db.String(60), nullable=False, default="Scenario")
    difficulty = db.Column(db.String(30), nullable=False, default="Medium")
    scenario_description = db.Column(db.Text, nullable=False)
    evaluation_criteria_json = db.Column(db.Text, nullable=False, default="[]")
    status = db.Column(db.String(20), nullable=False, default="DRAFT", index=True)
    is_ai_generated = db.Column(db.Boolean, nullable=False, default=False)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    approved_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    client_account = db.relationship("ClientAccount", back_populates="missions")
    submissions = db.relationship(
        "MissionSubmission", back_populates="mission", cascade="all, delete-orphan"
    )

    def get_criteria(self) -> list[str]:
        return json.loads(self.evaluation_criteria_json or "[]")


class MissionSubmission(db.Model):
    """Associate submission and AI/Trainer evaluation for a Digital Twin mission."""

    __tablename__ = "mission_submissions"

    id = db.Column(db.Integer, primary_key=True)
    mission_id = db.Column(
        db.Integer, db.ForeignKey("virtual_missions.id"), nullable=False, index=True
    )
    associate_id = db.Column(
        db.Integer, db.ForeignKey("associate_profiles.id"), nullable=False, index=True
    )
    client_account_id = db.Column(
        db.Integer, db.ForeignKey("client_accounts.id"), nullable=False, index=True
    )
    assignment_id = db.Column(
        db.Integer, db.ForeignKey("client_assignments.id"), nullable=True, index=True
    )
    response_text = db.Column(db.Text, nullable=False)
    ai_score = db.Column(db.Float, nullable=True)
    ai_feedback = db.Column(db.Text, nullable=False, default="")
    trainer_score = db.Column(db.Float, nullable=True)
    trainer_feedback = db.Column(db.Text, nullable=False, default="")
    evaluation_source = db.Column(db.String(30), nullable=False, default="PENDING")
    status = db.Column(db.String(20), nullable=False, default="SUBMITTED", index=True)
    submitted_at = db.Column(db.DateTime, default=utc_now, nullable=False)
    evaluated_at = db.Column(db.DateTime, nullable=True)

    mission = db.relationship("VirtualMission", back_populates="submissions")
    associate = db.relationship("AssociateProfile")
    client_account = db.relationship("ClientAccount")


class AssessmentReport(db.Model):
    """Automated performance report generated once per completed AssessmentAttempt."""

    __tablename__ = "assessment_reports"

    id = db.Column(db.Integer, primary_key=True)
    attempt_id = db.Column(
        db.Integer, db.ForeignKey("assessment_attempts.id"), unique=True, nullable=False, index=True
    )
    associate_id = db.Column(
        db.Integer, db.ForeignKey("associate_profiles.id"), nullable=False, index=True
    )
    client_account_id = db.Column(
        db.Integer, db.ForeignKey("client_accounts.id"), nullable=True, index=True
    )
    report_ref = db.Column(db.String(64), unique=True, nullable=False, index=True)
    readiness_before = db.Column(db.Float, nullable=False, default=0.0)
    readiness_after = db.Column(db.Float, nullable=False, default=0.0)
    readiness_delta = db.Column(db.Float, nullable=False, default=0.0)
    topic_performance_json = db.Column(db.Text, nullable=False, default="{}")
    recommended_action = db.Column(db.Text, nullable=False, default="")
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    attempt = db.relationship("AssessmentAttempt")
    associate = db.relationship("AssociateProfile")
    client_account = db.relationship("ClientAccount")


class NotificationRecord(db.Model):
    """Email notification log with idempotent event_key duplicate prevention."""

    __tablename__ = "notification_records"

    id = db.Column(db.Integer, primary_key=True)
    event_key = db.Column(db.String(120), unique=True, nullable=False, index=True)
    event_type = db.Column(db.String(50), nullable=False, index=True)
    recipient_email = db.Column(db.String(200), nullable=False)
    subject = db.Column(db.String(250), nullable=False)
    html_body = db.Column(db.Text, nullable=False)
    text_body = db.Column(db.Text, nullable=False, default="")
    attachment_path = db.Column(db.String(255), nullable=True)
    related_entity_type = db.Column(db.String(50), nullable=False)
    related_entity_id = db.Column(db.Integer, nullable=False)
    associate_id = db.Column(db.Integer, nullable=True, index=True)
    assignment_id = db.Column(db.Integer, nullable=True, index=True)
    assessment_id = db.Column(db.Integer, nullable=True, index=True)
    status = db.Column(db.String(30), nullable=False, default="PENDING", index=True)  # PENDING, PROCESSING, SENT, RETRYING, FAILED
    attempts = db.Column(db.Integer, nullable=False, default=0)
    max_retries = db.Column(db.Integer, nullable=False, default=3)
    next_retry_at = db.Column(db.DateTime, nullable=True, index=True)
    error_message = db.Column(db.Text, nullable=False, default="")
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)
    sent_at = db.Column(db.DateTime, nullable=True)


class AutomationEvent(db.Model):
    """Centralized automation event log for the Admin Automation Center."""

    __tablename__ = "automation_events"

    id = db.Column(db.Integer, primary_key=True)
    event_type = db.Column(db.String(60), nullable=False, index=True)
    entity_type = db.Column(db.String(50), nullable=False)
    entity_id = db.Column(db.Integer, nullable=True)
    associate_id = db.Column(db.Integer, nullable=True, index=True)
    client_id = db.Column(db.Integer, nullable=True, index=True)
    trainer_id = db.Column(db.Integer, nullable=True, index=True)
    associate_name = db.Column(db.String(120), nullable=False, default="")
    client_name = db.Column(db.String(120), nullable=False, default="")
    trainer_name = db.Column(db.String(120), nullable=False, default="")
    compatibility_score = db.Column(db.Float, nullable=True)
    actor = db.Column(db.String(120), nullable=False, default="SYSTEM")
    status = db.Column(db.String(20), nullable=False, default="SUCCESS", index=True)
    trigger_reason = db.Column(db.String(200), nullable=False, default="")
    details = db.Column(db.Text, nullable=False, default="")
    error_message = db.Column(db.Text, nullable=False, default="")
    attempt_count = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False, index=True)


class AuditLog(db.Model):
    """Append-only audit trail for configuration, assignment, and evaluation changes."""

    __tablename__ = "audit_logs"

    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    actor_name = db.Column(db.String(120), nullable=False, default="SYSTEM")
    action = db.Column(db.String(80), nullable=False, index=True)
    entity_type = db.Column(db.String(50), nullable=False)
    entity_id = db.Column(db.Integer, nullable=True)
    summary = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False, index=True)


class AutomationSettings(db.Model):
    """Admin-controlled global automation toggles and notification recipients."""

    __tablename__ = "automation_settings"

    id = db.Column(db.Integer, primary_key=True)
    auto_assignment_enabled = db.Column(db.Boolean, nullable=False, default=True)
    email_notifications_enabled = db.Column(db.Boolean, nullable=False, default=True)
    admin_report_recipients = db.Column(
        db.Text, nullable=False, default="admin@prepdeploy.local"
    )
    updated_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    updated_at = db.Column(db.DateTime, default=utc_now, onupdate=utc_now, nullable=False)
