"""BloodLine Flask application factory."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request

from bloodline import db
from bloodline.routes.auth import auth_bp
from bloodline.routes.dashboards import dashboards_bp
from bloodline.routes.public import public_bp
from bloodline.security import enforce_csrf, generate_csrf_token, load_current_user
from config import CONFIG_MAP


def create_app(
    config_name: str | None = None,
    test_config: dict[str, Any] | None = None,
) -> Flask:
    """Create and configure the BloodLine Flask application."""
    app = Flask(
        __name__,
        instance_relative_config=True,
    )

    env_name = config_name or "development"
    config_cls = CONFIG_MAP.get(env_name, CONFIG_MAP["development"])
    app.config.from_object(config_cls() if env_name == "production" else config_cls)

    if test_config:
        app.config.update(test_config)

    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    db.init_app(app)

    app.jinja_env.globals["csrf_token"] = generate_csrf_token

    @app.before_request
    def _security_before_request() -> None:
        load_current_user()
        enforce_csrf()

    @app.after_request
    def _apply_security_headers(response: Response) -> Response:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        response.headers.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
        )
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'self'; form-action 'self';",
        )
        return response

    app.register_blueprint(public_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboards_bp)

    @app.errorhandler(403)
    def forbidden(error):
        if request.path.startswith("/test/") and request.accept_mimetypes.best == "application/json":
            return jsonify({"error": str(error.description)}), 403
        return render_template("errors/403.html", description=error.description), 403

    @app.errorhandler(404)
    def not_found(error):
        return render_template("errors/404.html"), 404

    @app.get("/health")
    def health_check() -> tuple[Response, int]:
        return jsonify({"status": "ok", "app": app.config["APP_NAME"]}), 200

    return app
