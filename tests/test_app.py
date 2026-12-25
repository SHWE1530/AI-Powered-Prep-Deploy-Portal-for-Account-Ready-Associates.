import sqlite3
import pytest

from app import create_app
from extensions import db
from migrate_db import run_migration
from models import (
    AssessmentAttempt,
    AssessmentReport,
    AssociateProfile,
    AutomationEvent,
    ClientAccount,
    LearningPlan,
    MissionSubmission,
    MockInterview,
    NotificationRecord,
    ReadinessConfig,
    TrainerProfile,
    User,
    VirtualMission,
)
from services.ai_service import (
    AIConfigError,
    AIRateLimitError,
    AIResponseFormatError,
    AIServiceError,
    AITimeoutError,
    _extract_json,
    ai_service,
)


@pytest.fixture()
def app(tmp_path):
    db_file = tmp_path / "test_portal.db"
    flask_app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file}",
            "GEMINI_API_KEY": "",
            "OPENAI_API_KEY": "",
        }
    )
    return flask_app


@pytest.fixture()
def client(app):
    return app.test_client()


def login_as(client, portal: str, email: str, password: str):
    return client.post(
        f"/auth/login/{portal}",
        data={"email": email, "password": password},
        follow_redirects=False,
    )


def create_user(app, name: str, email: str, password: str, role: str, skills=None):
    with app.app_context():
        u = User(name=name, email=email, role=role)
        u.set_password(password)
        db.session.add(u)
        db.session.flush()
        prof_id = None
        if role == "ASSOCIATE":
            prof = AssociateProfile(user_id=u.id, account_id=None)
            prof.set_skills(skills or ["Java"])
            db.session.add(prof)
            db.session.flush()
            prof_id = prof.id
        db.session.commit()
        return u.id, prof_id


# TEST 1 & TEST 4: Associate cannot self-assign or modify account_id
def test_associate_cannot_self_assign_or_modify_account_id(client):
    login_as(client, "associate", "associate@prepdeploy.local", "associate123")
    res_form = client.post("/associate/profile", data={"skills": "Java", "account_id": "2"})
    assert res_form.status_code == 403

    res_json = client.post("/associate/profile", json={"skills": "Java", "account_id": 2})
    assert res_json.status_code == 403


# TEST 2 & TEST 3: Admin assigns distinct clients to distinct associates
def test_admin_assigns_clients_and_associates_see_only_theirs(app, client):
    _, prof2_id = create_user(app, "Priya Nair", "priya@example.com", "pass123", "ASSOCIATE")

    login_as(client, "admin", "admin@prepdeploy.local", "admin123")
    res = client.post(
        "/admin/assign-client",
        data={"associate_id": prof2_id, "client_account_id": 2},
        follow_redirects=True,
    )
    assert res.status_code == 200
    client.get("/auth/logout")

    # Aarav sees FinTech Java Core (id=1)
    login_as(client, "associate", "associate@prepdeploy.local", "associate123")
    aarav_dash = client.get("/associate/dashboard").get_data(as_text=True)
    assert "FinTech Java Core" in aarav_dash
    assert "Cloud Commerce API" not in aarav_dash
    client.get("/auth/logout")

    # Priya sees Cloud Commerce API (id=2)
    login_as(client, "associate", "priya@example.com", "pass123")
    priya_dash = client.get("/associate/dashboard").get_data(as_text=True)
    assert "Cloud Commerce API" in priya_dash


# TEST 5 & TEST 6: Learning plan & assessment use active assigned client
def test_learning_plan_and_assessment_use_assigned_client(app, client):
    login_as(client, "associate", "associate@prepdeploy.local", "associate123")
    plan_res = client.post("/associate/learning/generate", follow_redirects=True)
    assert plan_res.status_code == 200
    assert "FinTech Java Core" in plan_res.get_data(as_text=True)

    start_res = client.post("/associate/assessment/start")
    assert start_res.status_code == 200
    assert len(start_res.get_json()["questions"]) == 5

    submit_res = client.post(
        "/associate/assessment/submit",
        json={"answers": {"1": "B", "2": "B", "3": "B", "4": "C", "5": "B"}},
    )
    assert submit_res.status_code == 201
    assert submit_res.get_json()["score"] == 100.0

    with app.app_context():
        plan = LearningPlan.query.first()
        attempt = AssessmentAttempt.query.first()
        assert plan.client_account_id == 1
        assert attempt.client_account_id == 1


# TEST 7, 8, 22: Trainer assignment, unassigned trainer denial, invalid trainer role
def test_trainer_assignment_and_access_control(app, client):
    other_trainer_id, _ = create_user(app, "Other Trainer", "other@trainer.com", "pass123", "TRAINER")
    assoc_user_id, _ = create_user(app, "Not A Trainer", "not@trainer.com", "pass123", "ASSOCIATE")

    login_as(client, "admin", "admin@prepdeploy.local", "admin123")
    # TEST 22: Invalid role assignment rejected
    bad_assign = client.post(
        "/admin/assign-trainer",
        data={"associate_id": 1, "trainer_id": assoc_user_id},
    )
    assert bad_assign.status_code == 400
    client.get("/auth/logout")

    # TEST 7: Assigned trainer (Meera) can view Aarav
    login_as(client, "trainer", "trainer@prepdeploy.local", "trainer123")
    meera_dash = client.get("/trainer/dashboard")
    assert meera_dash.status_code == 200
    assert "Aarav Sharma" in meera_dash.get_data(as_text=True)
    client.get("/auth/logout")

    # TEST 8: Unassigned trainer cannot see Aarav or generate interview for Aarav
    login_as(client, "trainer", "other@trainer.com", "pass123")
    other_dash = client.get("/trainer/dashboard")
    assert "Aarav Sharma" not in other_dash.get_data(as_text=True)
    denied = client.post("/trainer/interview/generate", data={"associate_id": 1})
    assert denied.status_code == 403


# TEST 9, 10, 11, 12, 13, 14, 15, 16, 17: Full Mock Interview lifecycle & visibility
def test_mock_interview_lifecycle_visibility_and_ownership(app, client):
    _, other_prof_id = create_user(app, "Other Assoc", "other@assoc.com", "pass123", "ASSOCIATE")

    # Trainer generates DRAFT interview (TEST 9)
    login_as(client, "trainer", "trainer@prepdeploy.local", "trainer123")
    gen_res = client.post("/trainer/interview/generate", data={"associate_id": 1}, follow_redirects=False)
    assert gen_res.status_code == 302
    with app.app_context():
        iv = MockInterview.query.first()
        iv_id = iv.id
        stored_questions = iv.get_questions()
        assert iv.status == "DRAFT"
    client.get("/auth/logout")

    # TEST 11: Associate cannot see DRAFT interview
    login_as(client, "associate", "associate@prepdeploy.local", "associate123")
    assert client.get(f"/associate/interviews/{iv_id}").status_code == 403
    client.get("/auth/logout")

    # Trainer publishes questions
    login_as(client, "trainer", "trainer@prepdeploy.local", "trainer123")
    client.post(f"/trainer/interview/{iv_id}/publish")
    # TEST 14: Refreshing trainer interview detail does NOT regenerate questions
    detail_html = client.get(f"/trainer/interview/{iv_id}").get_data(as_text=True)
    assert stored_questions[0]["question"] in detail_html
    client.get("/auth/logout")

    # TEST 10 & 13: Correct associate sees the exact same persisted questions
    login_as(client, "associate", "associate@prepdeploy.local", "associate123")
    assoc_dash = client.get("/associate/dashboard").get_data(as_text=True)
    assert f"Interview #{iv_id}" in assoc_dash
    iv_page = client.get(f"/associate/interviews/{iv_id}").get_data(as_text=True)
    assert stored_questions[0]["question"] in iv_page

    # TEST 15: Associate submits answers
    sub_res = client.post(
        f"/associate/interviews/{iv_id}/submit",
        data={f"answer_{q['id']}": f"Answer for {q['topic']}" for q in stored_questions},
        follow_redirects=True,
    )
    assert sub_res.status_code == 200
    assert "SUBMITTED" in sub_res.get_data(as_text=True)
    client.get("/auth/logout")

    # TEST 12: Another associate cannot access Aarav's interview by URL
    login_as(client, "associate", "other@assoc.com", "pass123")
    assert client.get(f"/associate/interviews/{iv_id}").status_code == 403
    client.get("/auth/logout")

    # TEST 17: Unpublished evaluation & private notes are hidden from associate
    login_as(client, "trainer", "trainer@prepdeploy.local", "trainer123")
    client.post(
        f"/trainer/interview/{iv_id}/evaluate",
        data={
            "trainer_score": "88",
            "trainer_feedback": "Draft feedback",
            "trainer_notes": "SECRET_PRIVATE_NOTE",
            # publish_evaluation omitted
        },
    )
    client.get("/auth/logout")

    login_as(client, "associate", "associate@prepdeploy.local", "associate123")
    unpublished_html = client.get(f"/associate/interviews/{iv_id}").get_data(as_text=True)
    assert "SECRET_PRIVATE_NOTE" not in unpublished_html
    assert "Draft feedback" not in unpublished_html
    client.get("/auth/logout")

    # TEST 16: Published evaluation appears on associate profile, private notes still hidden
    login_as(client, "trainer", "trainer@prepdeploy.local", "trainer123")
    client.post(
        f"/trainer/interview/{iv_id}/evaluate",
        data={
            "trainer_score": "88",
            "trainer_feedback": "Great Spring Boot depth!",
            "trainer_notes": "SECRET_PRIVATE_NOTE",
            "publish_evaluation": "on",
        },
    )
    client.get("/auth/logout")

    login_as(client, "associate", "associate@prepdeploy.local", "associate123")
    published_html = client.get(f"/associate/interviews/{iv_id}").get_data(as_text=True)
    assert "88.0%" in published_html
    assert "Great Spring Boot depth!" in published_html
    assert "SECRET_PRIVATE_NOTE" not in published_html


# TEST 18 & 19: Admin reassignment preserves history and isolates cross-account readiness
def test_admin_reassignment_preserves_history_and_isolates_readiness(app, client):
    # Complete assessment under client 1 (FinTech Java Core)
    login_as(client, "associate", "associate@prepdeploy.local", "associate123")
    client.post("/associate/assessment/start")
    client.post(
        "/associate/assessment/submit",
        json={"answers": {"1": "B", "2": "B", "3": "B", "4": "C", "5": "B"}},
    )
    client.get("/auth/logout")

    # Admin reassigns Aarav to Cloud Commerce API (id=2)
    login_as(client, "admin", "admin@prepdeploy.local", "admin123")
    client.post("/admin/assign-client", data={"associate_id": 1, "client_account_id": 2})
    client.get("/auth/logout")

    login_as(client, "associate", "associate@prepdeploy.local", "associate123")
    dash_html = client.get("/associate/dashboard").get_data(as_text=True)
    assert "Cloud Commerce API" in dash_html
    assert "Previous Client Assignment History" in dash_html
    assert "Insufficient Evidence" in dash_html  # Previous 100% score NOT counted toward new client


# TEST 20: Unassigned associate cannot generate client-specific content
def test_unassigned_associate_blocked_from_ai_generation(app, client):
    create_user(app, "Unassigned User", "unassigned@example.com", "pass123", "ASSOCIATE")
    login_as(client, "associate", "unassigned@example.com", "pass123")
    dash = client.get("/associate/dashboard").get_data(as_text=True)
    assert "No target client has been assigned yet" in dash

    assert client.post("/associate/learning/generate").status_code == 403
    assert client.post("/associate/assessment/start").status_code == 403


# TEST 21: Admin can view all assignments and automation events
def test_admin_can_view_all_records(client):
    login_as(client, "admin", "admin@prepdeploy.local", "admin123")
    res = client.get("/admin/dashboard")
    assert res.status_code == 200
    assert "Recent Automation Events" in res.get_data(as_text=True)
    ai_res = client.get("/admin/assignment-intelligence")
    assert ai_res.status_code == 200
    assert "Assignment History" in ai_res.get_data(as_text=True)


# TEST 23: Existing data migration preserves records
def test_safe_migration_preserves_existing_records(tmp_path):
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_db)
    conn.execute(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, email TEXT, password_hash TEXT, role TEXT, created_at TEXT);"
    )
    conn.execute(
        "CREATE TABLE client_accounts (id INTEGER PRIMARY KEY, name TEXT, required_technologies TEXT, competencies TEXT, interview_standards TEXT, pass_mark REAL, created_at TEXT);"
    )
    conn.execute(
        "CREATE TABLE associate_profiles (id INTEGER PRIMARY KEY, user_id INTEGER, account_id INTEGER, skills TEXT, updated_at TEXT);"
    )
    conn.execute(
        "INSERT INTO users VALUES (1, 'Legacy Admin', 'admin@legacy.com', 'hash', 'ADMIN', '2026-01-01');"
    )
    conn.execute(
        "INSERT INTO client_accounts VALUES (1, 'Legacy Client', '[\"Java\"]', '', '', 70.0, '2026-01-01');"
    )
    conn.execute("INSERT INTO associate_profiles VALUES (1, 2, 1, '[\"Java\"]', '2026-01-01');")
    conn.commit()
    conn.close()

    run_migration(db_uri=f"sqlite:///{legacy_db}", create_backup=True)
    assert (tmp_path / "legacy.db.bak").exists()

    conn = sqlite3.connect(legacy_db)
    active_ca = conn.execute(
        "SELECT client_account_id FROM client_assignments WHERE associate_id = 1 AND status = 'ACTIVE';"
    ).fetchone()
    assert active_ca is not None and active_ca[0] == 1
    conn.close()


# TEST 24: AI failure shows controlled error and does not persist fake records
def test_ai_failure_does_not_persist_fake_plan(app, client, monkeypatch):
    def broken_ai(*args, **kwargs):
        raise AIServiceError("Simulated Gemini timeout")

    monkeypatch.setattr(ai_service, "generate_learning_plan", broken_ai)

    login_as(client, "associate", "associate@prepdeploy.local", "associate123")
    res = client.post("/associate/learning/generate")
    assert res.status_code == 502

    with app.app_context():
        assert LearningPlan.query.count() == 0


# TEST 25: Health & registration regression (event-driven auto-assignment)
def test_associate_registration_regression(client):
    res = client.post(
        "/auth/register",
        data={
            "name": "New Hire",
            "email": "newhire@example.com",
            "password": "secret",
            "skills": "Python, SQL",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert "Automatic client and trainer matching has been triggered" in res.get_data(as_text=True)


# ISSUE 1 & 2 TESTS: Duplicate prevention, AI error classification, retries, malformed JSON
def test_duplicate_generate_and_publish_do_not_create_duplicate_records(app, client):
    login_as(client, "trainer", "trainer@prepdeploy.local", "trainer123")
    res1 = client.post("/trainer/interview/generate", json={"associate_id": 1})
    assert res1.status_code == 201
    iv_id = res1.get_json()["interview_id"]

    # Second click returns existing DRAFT without creating a duplicate row
    res2 = client.post("/trainer/interview/generate", json={"associate_id": 1})
    assert res2.status_code == 200
    assert res2.get_json()["interview_id"] == iv_id

    # Double publish is idempotent
    client.post(f"/trainer/interview/{iv_id}/publish")
    client.post(f"/trainer/interview/{iv_id}/publish")

    with app.app_context():
        assert MockInterview.query.count() == 1
        assert MockInterview.query.first().status == "PUBLISHED"


def test_ai_error_classification_and_malformed_json(app, client, monkeypatch):
    # 1. Invalid API key -> 401 AIConfigError
    def auth_fail(*args, **kwargs):
        raise AIConfigError("Gemini authentication failed.")

    monkeypatch.setattr(ai_service, "generate_interview_questions", auth_fail)
    login_as(client, "trainer", "trainer@prepdeploy.local", "trainer123")
    res_auth = client.post("/trainer/interview/generate", json={"associate_id": 1})
    assert res_auth.status_code == 401
    assert "authentication failed" in res_auth.get_json()["error"].lower()

    # 2. Rate limit -> 429 AIRateLimitError
    def rate_fail(*args, **kwargs):
        raise AIRateLimitError("Gemini rate limit exceeded.")

    monkeypatch.setattr(ai_service, "generate_interview_questions", rate_fail)
    res_rate = client.post("/trainer/interview/generate", json={"associate_id": 1})
    assert res_rate.status_code == 429
    assert "rate limit" in res_rate.get_json()["error"].lower()

    # 3. Timeout -> 504 AITimeoutError
    def timeout_fail(*args, **kwargs):
        raise AITimeoutError("Gemini request timed out.")

    monkeypatch.setattr(ai_service, "generate_interview_questions", timeout_fail)
    res_timeout = client.post("/trainer/interview/generate", json={"associate_id": 1})
    assert res_timeout.status_code == 504
    assert "timed out" in res_timeout.get_json()["error"].lower()

    # 4. Malformed JSON raises AIResponseFormatError without crashing
    with pytest.raises(AIResponseFormatError):
        _extract_json("not valid json {{{")

    with app.app_context():
        assert MockInterview.query.count() == 0


def test_legacy_mock_interviews_not_null_score_is_migrated(tmp_path):
    legacy_db = tmp_path / "legacy_mi.db"
    conn = sqlite3.connect(legacy_db)
    conn.execute(
        "CREATE TABLE mock_interviews (id INTEGER PRIMARY KEY, associate_id INTEGER NOT NULL, trainer_id INTEGER NOT NULL, questions_json TEXT NOT NULL, responses_json TEXT NOT NULL, score FLOAT NOT NULL, trainer_notes TEXT NOT NULL, ai_feedback TEXT NOT NULL, ai_provider TEXT NOT NULL, created_at DATETIME NOT NULL);"
    )
    conn.commit()
    conn.close()

    run_migration(db_uri=f"sqlite:///{legacy_db}", create_backup=False)
    conn = sqlite3.connect(legacy_db)
    cols = {r[1]: r[3] for r in conn.execute("PRAGMA table_info(mock_interviews);").fetchall()}
    assert cols["score"] == 0  # nullable
    conn.close()


# MASTER FEATURES TESTS (A - G)
def test_readiness_dna_weights_validation_and_missing_evidence(app, client):
    login_as(client, "admin", "admin@prepdeploy.local", "admin123")
    # Invalid sum (not 100%) should not create a new config version
    client.post(
        "/admin/settings",
        data={
            "form_type": "readiness",
            "weight_skill_match": "50",
            "weight_assessment": "50",
            "weight_interview": "10",
            "weight_coding": "0",
            "weight_learning": "0",
            "weight_trend": "0",
        },
    )
    with app.app_context():
        assert ReadinessConfig.query.count() == 1

    # Valid sum (100%) creates v2
    client.post(
        "/admin/settings",
        data={
            "form_type": "readiness",
            "weight_skill_match": "30",
            "weight_assessment": "20",
            "weight_interview": "20",
            "weight_coding": "10",
            "weight_learning": "10",
            "weight_trend": "10",
        },
    )
    with app.app_context():
        assert ReadinessConfig.query.count() == 2


def test_auto_assignment_capacity_workload_and_notifications(app, client, monkeypatch):
    from services import notification_service

    sent_emails = []
    monkeypatch.setattr(notification_service, "is_smtp_configured", lambda: True)
    monkeypatch.setattr(
        notification_service,
        "_deliver_smtp",
        lambda recipient, subject, html_body, text_body="", attachment_path=None: sent_emails.append((recipient, subject)),
    )

    _, prof2_id = create_user(
        app, "Auto Candidate", "auto@example.com", "pass123", "ASSOCIATE", skills=["Java", "Spring Boot", "SQL"]
    )
    login_as(client, "admin", "admin@prepdeploy.local", "admin123")

    res = client.post(f"/admin/auto-assign/{prof2_id}", follow_redirects=True)
    assert res.status_code == 200
    assert "Auto-assigned Auto Candidate" in res.get_data(as_text=True)

    with app.app_context():
        prof2 = AssociateProfile.query.get(prof2_id)
        assert prof2.account_id == 1  # Matched FinTech Java Core
        assert NotificationRecord.query.filter_by(status="SENT").count() >= 1
        assert len(sent_emails) >= 1


def test_notification_failure_does_not_rollback_assessment_and_supports_retry(app, client, monkeypatch):
    from services import notification_service

    monkeypatch.setattr(notification_service, "is_smtp_configured", lambda: True)

    def broken_smtp(*args, **kwargs):
        raise ConnectionRefusedError("SMTP down")

    monkeypatch.setattr(notification_service, "_deliver_smtp", broken_smtp)

    login_as(client, "associate", "associate@prepdeploy.local", "associate123")
    client.post("/associate/assessment/start")
    sub_res = client.post(
        "/associate/assessment/submit",
        json={"answers": {"1": "B", "2": "B", "3": "B", "4": "C", "5": "B"}},
    )
    assert sub_res.status_code == 201
    client.get("/auth/logout")

    with app.app_context():
        assert AssessmentAttempt.query.count() == 1
        assert AssessmentReport.query.count() == 1
        failed_notif = NotificationRecord.query.filter(
            NotificationRecord.status.in_(["RETRYING", "FAILED"])
        ).first()
        assert failed_notif is not None
        notif_id = failed_notif.id

    # Admin retries after SMTP recovers
    monkeypatch.setattr(notification_service, "_deliver_smtp", lambda *a, **kw: None)
    login_as(client, "admin", "admin@prepdeploy.local", "admin123")
    retry_res = client.post(f"/admin/notifications/{notif_id}/retry", follow_redirects=True)
    assert retry_res.status_code == 200
    with app.app_context():
        assert NotificationRecord.query.get(notif_id).status == "SENT"


def test_digital_twin_mission_workflow_and_isolation(app, client):
    _, prof2_id = create_user(app, "Cloud Assoc", "cloud@example.com", "pass123", "ASSOCIATE", skills=["Docker"])
    login_as(client, "admin", "admin@prepdeploy.local", "admin123")
    client.post("/admin/assign-client", data={"associate_id": prof2_id, "client_account_id": 2})
    client.get("/auth/logout")

    # Aarav (Client 1) sees Client 1 mission, submits, and gets AI evaluation
    login_as(client, "associate", "associate@prepdeploy.local", "associate123")
    dt_html = client.get("/associate/digital-twin").get_data(as_text=True)
    assert "Idempotent Payment Retry Safeguard" in dt_html

    sub_res = client.post(
        "/associate/digital-twin/missions/1/submit",
        data={"response_text": "Use an idempotency key header with a unique database constraint and transactional outbox."},
        follow_redirects=True,
    )
    assert sub_res.status_code == 200
    assert "AI Score:" in sub_res.get_data(as_text=True)
    client.get("/auth/logout")

    # Cloud Assoc (Client 2) is blocked from submitting to Client 1's mission
    login_as(client, "associate", "cloud@example.com", "pass123")
    assert client.post("/associate/digital-twin/missions/1/submit", data={"response_text": "hack"}).status_code == 403
    client.get("/auth/logout")

    # Trainer reviews Aarav's mission submission
    login_as(client, "trainer", "trainer@prepdeploy.local", "trainer123")
    with app.app_context():
        sub_id = MissionSubmission.query.first().id
    rev_res = client.post(
        f"/trainer/missions/{sub_id}/evaluate",
        data={"trainer_score": "92", "trainer_feedback": "Excellent idempotency design!"},
        follow_redirects=True,
    )
    assert rev_res.status_code == 200
    with app.app_context():
        assert MissionSubmission.query.get(sub_id).trainer_score == 92.0


def test_automation_center_and_bright_white_ui(client):
    login_as(client, "admin", "admin@prepdeploy.local", "admin123")
    ac_res = client.get("/admin/automation-center")
    assert ac_res.status_code == 200
    assert "Automation Control Center" in ac_res.get_data(as_text=True)

    css_res = client.get("/static/css/style.css")
    assert css_res.status_code == 200
    css_text = css_res.get_data(as_text=True)
    assert "#FFFFFF" in css_text
    assert "#F8FAFC" in css_text
    assert "#2563EB" in css_text


# ALGORITHMIC AUTOMATION & RETRY QUEUE TESTS
def test_event_driven_auto_assignment_on_registration_and_vacancy_recovery(app, client, monkeypatch):
    import smtplib
    from services import notification_service

    sent = []
    monkeypatch.setattr(notification_service, "is_smtp_configured", lambda: True)
    monkeypatch.setattr(
        notification_service,
        "_deliver_smtp",
        lambda recipient, subject, html_body, text_body="", attachment_path=None: sent.append(
            (recipient, subject, attachment_path)
        ),
    )

    # 1. Register associate with skills -> automatically assigned without admin clicking!
    res = client.post(
        "/auth/register",
        data={
            "name": "Auto Reg",
            "email": "autoreg@example.com",
            "password": "secret",
            "skills": "Java, Spring Boot, SQL",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert "FinTech Java Core" in res.get_data(as_text=True)
    assert any(
        r == "autoreg@example.com"
        and s == "Your Client and Trainer Assignment – Prep & Deploy Portal"
        for r, s, _ in sent
    )
    client.get("/auth/logout")

    # 2. Register associate with unmatched skill ("Rust") -> AWAITING_CLIENT
    client.post(
        "/auth/register",
        data={
            "name": "Rust Dev",
            "email": "rust@example.com",
            "password": "secret",
            "skills": "Rust, Kubernetes",
        },
    )
    with app.app_context():
        rust_prof = AssociateProfile.query.filter_by(assignment_status="AWAITING_CLIENT").first()
        assert rust_prof is not None
    client.get("/auth/logout")

    # 3. Admin creates a matching Rust client -> CLIENT_VACANCY_AVAILABLE auto-assigns Rust Dev!
    login_as(client, "admin", "admin@prepdeploy.local", "admin123")
    client.post(
        "/admin/accounts",
        data={
            "name": "Systems Rust Core",
            "industry_domain": "Cloud",
            "target_role": "Systems Engineer",
            "required_technologies": "Rust, Kubernetes",
            "pass_mark": "70",
            "capacity": "5",
        },
    )
    with app.app_context():
        rust_prof = AssociateProfile.query.join(User).filter(User.email == "rust@example.com").first()
        assert rust_prof.assignment_status == "ASSIGNED"
        assert rust_prof.account.name == "Systems Rust Core"


def test_email_exponential_backoff_retry_and_auth_failure(app, client, monkeypatch):
    import smtplib
    from services import notification_service
    from services.worker import process_pending_email_queue

    monkeypatch.setattr(notification_service, "is_smtp_configured", lambda: True)

    # 1. Transient TimeoutError -> RETRYING with next_retry_at set
    def timeout_smtp(*args, **kwargs):
        raise TimeoutError("SMTP timed out")

    monkeypatch.setattr(notification_service, "_deliver_smtp", timeout_smtp)
    login_as(client, "associate", "associate@prepdeploy.local", "associate123")
    client.post("/associate/assessment/start")
    client.post(
        "/associate/assessment/submit",
        json={"answers": {"1": "B", "2": "B", "3": "B", "4": "C", "5": "B"}},
    )
    client.get("/auth/logout")

    with app.app_context():
        rec = NotificationRecord.query.filter_by(status="RETRYING").first()
        assert rec is not None
        assert rec.attempts == 1
        assert rec.next_retry_at is not None
        assert rec.attachment_path and rec.attachment_path.endswith(".pdf")

        # Simulate retry time reached and SMTP recovered
        rec.next_retry_at = None
        db.session.commit()
        monkeypatch.setattr(notification_service, "_deliver_smtp", lambda *a, **kw: None)
        processed = process_pending_email_queue()
        assert processed >= 1
        assert NotificationRecord.query.get(rec.id).status == "SENT"

    # 2. Permanent SMTPAuthenticationError -> immediate FAILED (no RETRYING)
    def auth_err_smtp(*args, **kwargs):
        raise smtplib.SMTPAuthenticationError(535, b"Invalid credentials")

    monkeypatch.setattr(notification_service, "_deliver_smtp", auth_err_smtp)
    login_as(client, "associate", "associate@prepdeploy.local", "associate123")
    client.post("/associate/assessment/start")
    client.post(
        "/associate/assessment/submit",
        json={"answers": {"1": "B", "2": "B", "3": "B", "4": "C", "5": "B"}},
    )
    with app.app_context():
        failed = NotificationRecord.query.filter_by(status="FAILED").first()
        assert failed is not None
        assert "SMTPAuthenticationError" in failed.error_message


def test_usability_accessibility_and_responsive_fixes(client):
    # 1. Login preserves entered email on invalid password and has password toggle
    bad_login = client.post(
        "/auth/login/associate",
        data={"email": "wrong@example.com", "password": "bad"},
    )
    assert bad_login.status_code == 401
    html_login = bad_login.get_data(as_text=True)
    assert "wrong@example.com" in html_login
    assert "togglePasswordVisibility" in html_login
    assert "Skip to main content" in html_login

    # 2. Associate dashboard shows Next Recommended Action & aria-current="page"
    login_as(client, "associate", "associate@prepdeploy.local", "associate123")
    dash_html = client.get("/associate/dashboard").get_data(as_text=True)
    assert "Next Recommended Action" in dash_html
    assert 'aria-current="page"' in dash_html

    # 3. CSS includes responsive mobile grid & WCAG focus-visible
    css = client.get("/static/css/style.css").get_data(as_text=True)
    assert ":focus-visible" in css
    assert "minmax(min(100%, 300px), 1fr)" in css
    assert "min-height: 44px" in css

