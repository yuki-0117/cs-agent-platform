import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.platform import Platform  # noqa: E402


@pytest.fixture
def settings(tmp_path):
    return get_settings(data_dir=tmp_path / "data", mcp_transport="inprocess", llm_provider="offline",
                        guardrails=True, agent_mode="multi")


@pytest.fixture
def platform(settings):
    p = Platform(settings)
    yield p
    p.close()
