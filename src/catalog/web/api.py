"""Службові та JSON-маршрути (помилки — application/problem+json, RFC 9457)."""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request

from .. import repo
from ..db import get_db
from . import login_required

bp = Blueprint("api", __name__)


@bp.route("/health")
def health():
    db = get_db()
    db.execute("SELECT 1").fetchone()
    return jsonify(status="ok")


@bp.route("/api/materials")
@login_required
def materials():
    def i(name, default):
        try:
            return int(request.args.get(name, default))
        except (TypeError, ValueError):
            return default
    rows, total, page, pages = repo.search_materials(
        get_db(), g.user, q=request.args.get("q", ""), discipline_id=i("discipline", None) or None,
        category=request.args.get("category") or None, ext=request.args.get("ext") or None,
        page=i("page", 1), sort=request.args.get("sort", "new"))
    return jsonify(total=total, page=page, pages=pages, items=[
        {"id": r["id"], "title": r["title"], "discipline": r["dcode"], "category": r["ccode"],
         "version": r["version_no"], "file": r["original_name"], "ext": r["ext"], "size": r["size_bytes"],
         "updated_at": r["updated_at"]} for r in rows])
