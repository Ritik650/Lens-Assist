import json
import os
from pathlib import Path
from types import SimpleNamespace

# Configure the app before it is imported: in-memory DB, dummy secrets, no real API key.
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["ANTHROPIC_API_KEY"] = "test-key"
os.environ["SECRET_KEY"] = "test-secret"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.database import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import payable, profile, scan, user  # noqa: E402, F401
from app.models.scan import Expense, Scan  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services import ai_engine  # noqa: E402
from app.services.auth import create_access_token  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def fixture_json(name: str) -> dict:
    return json.loads(load_fixture(name))


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.clear()


def make_user(db, email: str) -> str:
    u = User(email=email, hashed_password="unused-in-tests")
    db.add(u)
    db.commit()
    return u.id


def auth_header(user_id: str) -> dict:
    return {"Authorization": f"Bearer {create_access_token({'sub': user_id})}"}


@pytest.fixture
def user_id(db) -> str:
    return make_user(db, "alice@example.com")


@pytest.fixture
def auth(user_id) -> dict:
    return auth_header(user_id)


@pytest.fixture
def make_scan(db, user_id):
    def _make(detected_type: str = "receipt") -> Scan:
        s = Scan(user_id=user_id, scan_mode=detected_type, detected_type=detected_type, result_json="{}")
        db.add(s)
        db.commit()
        return s

    return _make


@pytest.fixture
def add_expense(db, user_id):
    def _add(owner: str = None, **fields) -> Expense:
        data = {"store_name": "Test Store", "date": "2026-03-01", "total": 100.0, "category": "food"}
        data.update(fields)
        e = Expense(user_id=owner or user_id, **data)
        db.add(e)
        db.commit()
        return e

    return _add


@pytest.fixture
def mock_claude(monkeypatch):
    """Swap the Anthropic call for a saved sample response. Records each request's kwargs."""
    state = SimpleNamespace(calls=[], text=load_fixture("claude_receipt_response.json"))

    def fake_create(**kwargs):
        state.calls.append(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=state.text)])

    monkeypatch.setattr(ai_engine.client.messages, "create", fake_create)
    return state
