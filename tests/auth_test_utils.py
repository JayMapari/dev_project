"""Small auth bypass for legacy workflow tests; auth behavior has dedicated tests."""
from api.auth import require_user
from api.main import create_app


TEST_USER = {
    # Legacy workflow tests focus on report/research behavior, not account storage.
    # A null owner exercises the app's backward-compatible legacy session path.
    "user_id": None,
    "full_name": "Workflow Test User",
    "email": "workflow-test@example.test",
}


def authenticated_app():
    app = create_app()
    app.dependency_overrides[require_user] = lambda: dict(TEST_USER)
    return app
