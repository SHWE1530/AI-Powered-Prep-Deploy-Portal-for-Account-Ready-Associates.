from flask import Blueprint, flash, redirect, render_template, request, url_for

from auth_utils import login_user_session, logout_user_session
from extensions import db
from models import AssociateProfile, User
from services.event_bus import event_bus

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")

VALID_PORTALS = {"admin": "ADMIN", "associate": "ASSOCIATE", "trainer": "TRAINER"}

DEMO_CREDENTIALS = {
    "ADMIN": ("admin@prepdeploy.local", "admin123"),
    "ASSOCIATE": ("associate@prepdeploy.local", "associate123"),
    "TRAINER": ("trainer@prepdeploy.local", "trainer123"),
}


@auth_bp.route("/login/<portal>", methods=["GET", "POST"])
def login(portal: str):
    role = VALID_PORTALS.get(portal.lower())
    if not role:
        flash("Invalid login portal.", "danger")
        return redirect(url_for("main.landing"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        user = User.query.filter_by(email=email, role=role).first()
        if not user or not user.check_password(password):
            flash(f"Invalid {role.title()} email or password.", "danger")
            return (
                render_template(
                    "login.html",
                    portal=portal.lower(),
                    role=role,
                    demo=DEMO_CREDENTIALS[role],
                    entered_email=email,
                ),
                401,
            )

        login_user_session(user)
        flash(f"Welcome back, {user.name} ({role})!", "success")
        if role == "ADMIN":
            return redirect(url_for("admin.dashboard"))
        if role == "ASSOCIATE":
            return redirect(url_for("associate.dashboard"))
        return redirect(url_for("trainer.dashboard"))

    return render_template(
        "login.html",
        portal=portal.lower(),
        role=role,
        demo=DEMO_CREDENTIALS[role],
    )


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    """Register a new ASSOCIATE without client self-selection (admin assigns client)."""
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        skills_raw = request.form.get("skills", "")

        if not name or not email or not password:
            flash("Name, email, and password are required.", "danger")
            return render_template("register.html", form_data={"name": name, "email": email, "skills": skills_raw}), 400

        if User.query.filter_by(email=email).first():
            flash("An account with this email already exists.", "danger")
            return render_template("register.html", form_data={"name": name, "email": email, "skills": skills_raw}), 409

        user = User(name=name, email=email, role="ASSOCIATE")
        user.set_password(password)
        db.session.add(user)
        db.session.flush()

        skills = [s.strip() for s in skills_raw.split(",") if s.strip()]
        profile = AssociateProfile(user_id=user.id, account_id=None)
        profile.set_skills(skills)
        db.session.add(profile)
        db.session.commit()

        login_user_session(user)
        if skills:
            event_bus.publish(
                "ASSOCIATE_PROFILE_COMPLETED",
                {"associate_id": profile.id, "reason": "New associate registered with skills"},
            )
        flash(
            "Associate account created! Automatic client and trainer matching has been triggered.",
            "success",
        )
        return redirect(url_for("associate.dashboard"))

    return render_template("register.html")


@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    logout_user_session()
    flash("You have been signed out.", "info")
    return redirect(url_for("main.landing"))
