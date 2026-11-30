import json
from pathlib import Path

import pytest

from twinci.models.expectations import ValidationExpectations
from twinci.models.ir import Topology

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


@pytest.fixture
def golden_data():
    return json.loads((FIXTURES / "golden_ir.json").read_text(encoding="utf-8"))


@pytest.fixture
def topology():
    return Topology.model_validate_json((FIXTURES / "golden_ir.json").read_text(encoding="utf-8"))


@pytest.fixture
def expectations():
    return ValidationExpectations.model_validate_json(
        (FIXTURES / "golden_expectations.json").read_text(encoding="utf-8")
    )
