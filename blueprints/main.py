from flask import Blueprint, current_app, jsonify, redirect, render_template, url_for

from auth_utils import load_current_user
from extensions import db

main_bp = Blueprint("main", __name__)


@main_bp.get("/")
def landing():
    user = load_current_user()
    if user:
        if user.role == "ADMIN":
            return redirect(url_for("admin.dashboard"))
        if user.role == "ASSOCIATE":
            return redirect(url_for("associate.dashboard"))
        if user.role == "TRAINER":
            return redirect(url_for("trainer.dashboard"))
    return render_template("landing.html")


@main_bp.get("/health")
def health():
    db.session.execute(db.text("SELECT 1"))
    ai_mode = (
        "gemini"
        if current_app.config.get("GEMINI_API_KEY")
        else ("openai-compatible" if current_app.config.get("OPENAI_API_KEY") else "demo-fallback")
    )
    return (
        jsonify(
            {
                "status": "healthy",
                "service": "PrepDeployPortal",
                "database": "connected",
                "ai_mode": ai_mode,
            }
        ),
        200,
    )
