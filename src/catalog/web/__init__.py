"""HTTP-шар: blueprint-и та допоміжні декоратори."""
from __future__ import annotations

from functools import wraps

from flask import abort, g, redirect, request, url_for

from ..security import verify_csrf


def login_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if g.user is None:
            if request.path.startswith("/api/"):
                abort(401, description="Потрібно увійти в систему.")
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        return view(*a, **kw)
    return wrapped


def roles_required(*roles):
    def deco(view):
        @wraps(view)
        @login_required
        def wrapped(*a, **kw):
            if g.user["role"] not in roles:
                abort(403, description="Недостатньо прав для цієї дії.")
            return view(*a, **kw)
        return wrapped
    return deco


def csrf_protected(view):
    @wraps(view)
    def wrapped(*a, **kw):
        verify_csrf()
        return view(*a, **kw)
    return wrapped
