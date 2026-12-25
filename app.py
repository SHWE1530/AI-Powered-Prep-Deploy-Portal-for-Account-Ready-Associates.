import os
from datetime import datetime, timezone
from flask import Flask, render_template

from auth_utils import load_current_user
from blueprints.admin import admin_bp
from blueprints.associate import associate_bp
from blueprints.auth import auth_bp
from blueprints.main import main_bp
from blueprints.trainer import trainer_bp
from config import Config
from extensions import db
from migrate_db import run_migration
from models import (
    AssociateProfile,
    AutomationSettings,
    ClientAccount,
    ClientAssignment,
    ReadinessConfig,
    TrainerAssignment,
    TrainerProfile,
    User,
    VirtualMission,
)
from services.event_handlers import register_event_handlers
from services.worker import start_background_worker


def seed_initial_data() -> None:
    """Seed demo ClientAccounts, users (ADMIN, TRAINER, ASSOCIATE), and defaults."""
    if ClientAccount.query.count() == 0:
        acc1 = ClientAccount(
            name="FinTech Java Core",
            industry_domain="FinTech & Digital Payments",
            target_role="Backend Java Developer",
            competencies="Clean OOP, Spring Boot REST services, SQL query tuning, Fault-tolerant Microservices",
            interview_standards="Must explain architectural trade-offs, exception handling, and database indexing clearly.",
            pass_mark=70.0,
            capacity=10,
            priority=1,
            is_active=True,
        )
        acc1.set_technologies(["Java", "Spring Boot", "REST API", "SQL", "Microservices"])
        acc1.set_critical_skills(["Java", "Spring Boot", "SQL"])

        acc2 = ClientAccount(
            name="Cloud Commerce API",
            industry_domain="E-Commerce & Cloud",
            target_role="Cloud Microservices Engineer",
            competencies="Distributed APIs, Event-driven Microservices, Containerization",
            interview_standards="Strong focus on idempotency, circuit breakers, and high-throughput API design.",
            pass_mark=75.0,
            capacity=10,
            priority=2,
            is_active=True,
        )
        acc2.set_technologies(["Java", "Spring Boot", "REST API", "Microservices", "Docker"])
        acc2.set_critical_skills(["Spring Boot", "Docker"])

        db.session.add_all([acc1, acc2])
        db.session.flush()
    else:
        acc1 = ClientAccount.query.first()

    if User.query.count() == 0:
        admin = User(name="System Admin", email="admin@prepdeploy.local", role="ADMIN")
        admin.set_password("admin123")

        trainer = User(name="Meera Krishnan", email="trainer@prepdeploy.local", role="TRAINER")
        trainer.set_password("trainer123")

        associate = User(name="Aarav Sharma", email="associate@prepdeploy.local", role="ASSOCIATE")
        associate.set_password("associate123")

        db.session.add_all([admin, trainer, associate])
        db.session.flush()

        tp = TrainerProfile(
            user_id=trainer.id,
            specialization="Java, Spring Boot & Cloud Microservices",
            max_workload=5,
            is_available=True,
            is_active=True,
        )
        tp.set_supported_skills(["Java", "Spring Boot", "REST API", "SQL", "Microservices", "Docker"])
        tp.set_supported_domains(["FinTech", "E-Commerce", "Enterprise Technology"])
        db.session.add(tp)

        profile = AssociateProfile(user_id=associate.id, account_id=acc1.id if acc1 else None)
        profile.set_skills(["Java", "SQL"])
        db.session.add(profile)
        db.session.flush()

        now = datetime.now(timezone.utc)
        if acc1:
            db.session.add(
                ClientAssignment(
                    associate_id=profile.id,
                    client_account_id=acc1.id,
                    assigned_by=admin.id,
                    status="ACTIVE",
                    assignment_source="ADMIN_OVERRIDE",
                    assignment_reason="Initial seeded assignment",
                    assigned_at=now,
                )
            )
        db.session.add(
            TrainerAssignment(
                associate_id=profile.id,
                trainer_id=trainer.id,
                assigned_by=admin.id,
                status="ACTIVE",
                assigned_at=now,
            )
        )

    if ReadinessConfig.query.count() == 0:
        db.session.add(ReadinessConfig(version=1))

    if AutomationSettings.query.count() == 0:
        db.session.add(
            AutomationSettings(
                auto_assignment_enabled=True,
                email_notifications_enabled=True,
                admin_report_recipients="admin@prepdeploy.local",
            )
        )

    if VirtualMission.query.count() == 0 and acc1:
        admin_user = User.query.filter_by(role="ADMIN").first()
        if admin_user:
            db.session.add(
                VirtualMission(
                    client_account_id=acc1.id,
                    title="Idempotent Payment Retry Safeguard",
                    mission_type="API Design",
                    difficulty="Hard",
                    scenario_description=(
                        "A payment request in FinTech Java Core has been submitted twice due to a client network retry. "
                        "Identify the root cause of duplicate ledger entries and propose a safe idempotency-key and database constraint design."
                    ),
                    evaluation_criteria_json='["Technical understanding", "Root-cause analysis", "Database consistency", "Error handling"]',
                    status="PUBLISHED",
                    is_ai_generated=False,
                    created_by=admin_user.id,
                    approved_by=admin_user.id,
                )
            )

    db.session.commit()


def create_app(test_config: dict | None = None) -> Flask:
    """Flask application factory for PrepDeployPortal."""
    app = Flask(__name__)
    app.config.from_object(Config)

    if test_config:
        app.config.update(test_config)

    db_uri = app.config.get("SQLALCHEMY_DATABASE_URI", "")
    if db_uri.startswith("sqlite:///"):
        db_file = db_uri.replace("sqlite:///", "", 1)
        if db_file != ":memory:":
            parent = os.path.dirname(db_file)
            if parent:
                os.makedirs(parent, exist_ok=True)
            if os.path.exists(db_file):
                run_migration(db_uri=db_uri, create_backup=False)

    db.init_app(app)

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(associate_bp)
    app.register_blueprint(trainer_bp)

    @app.context_processor
    def inject_user():
        return {"current_user": load_current_user()}

    @app.errorhandler(403)
    def forbidden(error):
        return (
            render_template(
                "error.html",
                code=403,
                title="Access Denied",
                message="You do not have permission to access this resource.",
            ),
            403,
        )

    @app.errorhandler(404)
    def not_found(error):
        return (
            render_template(
                "error.html",
                code=404,
                title="Page Not Found",
                message="The requested page could not be found.",
            ),
            404,
        )

    with app.app_context():
        db.create_all()
        seed_initial_data()
        register_event_handlers()

    start_background_worker(app)

    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5001))
    app.run(host="0.0.0.0", port=port, debug=False)
