import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from eaedit.mcp.models import Models
from eaedit.mcp.workspace import Config
from eaedit.ui.app import create_app

DATA = Path(__file__).parent.parent / "data" / "nafv4.qea"


@pytest.fixture
def model_copy(tmp_path) -> Path:
    dest = tmp_path / "nafv4.qea"
    shutil.copy(DATA, dest)
    return dest


@pytest.fixture
def app(model_copy):
    models = Models()
    models.add(Config(model=model_copy), name="nafv4", default=True)
    return create_app(models, "t")


@pytest.fixture
def client(app):
    c = TestClient(app, headers={"X-Eaedit": "1"})
    c.cookies.set(app.state.cookie, "t")
    return c
