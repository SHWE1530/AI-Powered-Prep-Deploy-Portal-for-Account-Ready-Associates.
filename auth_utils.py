from functools import wraps
from flask import abort, flash, g, redirect, session, url_for

from models import User


def login_user_session(user: User) -> None:
    """Store authenticated user ID and role in the signed Flask session."""
    session.clear()
    session["user_id"] = user.id
    session["user_role"] = user.role


def logout_user_session() -> None:
    """Clear the authenticated session."""
    session.clear()


def load_current_user() -> User | None:
    """Load the logged-in User into flask.g for the current request."""
    user_id = session.get("user_id")
    if user_id is None:
        g.current_user = None
        return None
    user = User.query.get(user_id)
    if user is None:
        session.clear()
    g.current_user = user
    return user


def role_required(*allowed_roles: str):
    """Restrict a route to authenticated users holding one of allowed_roles."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            user = load_current_user()
            if user is None:
                flash("Please sign in to continue.", "warning")
                return redirect(url_for("main.landing"))
            if allowed_roles and user.role not in allowed_roles:
                abort(403)
            return view_func(*args, **kwargs)

        return wrapped

    return decorator
