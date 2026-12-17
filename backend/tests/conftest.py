"""Shared pytest setup for the Converge backend.

Lambda code is imported by module name (as it is inside Lambda), so the layer and each function's
source folder go on sys.path. Note: core and agents both define `handlers`; core wins by path order,
so agent tests should load theirs explicitly (e.g. importlib) if they need it.
"""
import contextlib
import importlib.util
import io
import json
import os
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent

# Precedence on sys.path: layers/common, core, api, agents.
for p in reversed(("layers/common", "src/core", "src/api", "src/agents")):
    path = str(BACKEND / p)
    if path not in sys.path:
        sys.path.insert(0, path)

os.environ.update({
    "AWS_DEFAULT_REGION": "ap-south-1",
    "AWS_ACCESS_KEY_ID": "testing",
    "AWS_SECRET_ACCESS_KEY": "testing",
    "AWS_SECURITY_TOKEN": "testing",
    "AWS_SESSION_TOKEN": "testing",
    "TABLE_NAME": "converge-test",
    "DATA_BUCKET": "converge-test-data",
    "ALERTS_TOPIC_ARN": "arn:aws:sns:ap-south-1:123456789012:alerts",
})

FIXTURES = REPO / "shared" / "contracts" / "fixtures"


@pytest.fixture
def ddb_table():
    """Moto-backed single table (PK/SK string keys) named $TABLE_NAME."""
    import boto3
    from moto import mock_aws

    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name=os.environ["AWS_DEFAULT_REGION"])
        table = ddb.create_table(
            TableName=os.environ["TABLE_NAME"],
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                                  {"AttributeName": "SK", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"},
                       {"AttributeName": "SK", "KeyType": "RANGE"}],
        )
        yield table


@pytest.fixture(scope="session")
def options():
    """The MOCK options dataset, generated in-process by tools/mockdata/make_mock_data.py."""
    spec = importlib.util.spec_from_file_location("make_mock_data", REPO / "tools" / "mockdata" / "make_mock_data.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)          # fresh module => fresh seeded RNG => deterministic data
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        mod.main()
    return json.loads(buf.getvalue())


@pytest.fixture(scope="session")
def group_fixture():
    return json.loads((FIXTURES / "group.json").read_text(encoding="utf-8"))
