"""Thin DynamoDB / S3 helpers shared by the core Lambdas (single-table design).

The table name and bucket are read from the environment at call time (not import time),
so tests can set TABLE_NAME / DATA_BUCKET before or after importing this module."""
import json
import os
import time
from decimal import Decimal

import boto3

_options_cache = None
_options_cache_key = None


def table_name() -> str:
    return os.environ.get("TABLE_NAME", "converge-local")


def bucket() -> str:
    return os.environ.get("DATA_BUCKET", "")


def table():
    """DynamoDB Table for the current TABLE_NAME."""
    return boto3.resource("dynamodb").Table(table_name())


def __getattr__(name):
    # Backwards compatibility: `store.TABLE` / `store.BUCKET` still work, resolved per access.
    if name == "TABLE":
        return table()
    if name == "BUCKET":
        return bucket()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def pk(group_id: str) -> str:
    return f"GROUP#{group_id}"


def now() -> int:
    return int(time.time())


def to_ddb(obj):
    """JSON-round-trip so floats become Decimals (DynamoDB has no float type)."""
    return json.loads(json.dumps(obj), parse_float=Decimal)


def from_ddb(obj):
    return json.loads(json.dumps(obj, default=lambda d: float(d) if isinstance(d, Decimal) else str(d)))


def get(group_id: str, sk: str):
    item = table().get_item(Key={"PK": pk(group_id), "SK": sk}).get("Item")
    return from_ddb(item) if item else None


def put(group_id: str, sk: str, data: dict, ttl_days: int | None = None, condition: str | None = None):
    item = {"PK": pk(group_id), "SK": sk, **to_ddb(data)}
    if ttl_days:
        item["ttl"] = now() + ttl_days * 86400
    kwargs = {"Item": item}
    if condition:
        kwargs["ConditionExpression"] = condition
    table().put_item(**kwargs)


def query(group_id: str, prefix: str) -> list[dict]:
    from boto3.dynamodb.conditions import Key
    resp = table().query(KeyConditionExpression=Key("PK").eq(pk(group_id)) & Key("SK").begins_with(prefix))
    return [from_ddb(i) for i in resp.get("Items", [])]


def members(group_id: str) -> dict:
    return {m["memberId"]: m for m in query(group_id, "MEMBER#") if m.get("status") == "SUBMITTED"}


def load_options() -> list[dict]:
    """Mock timetable/fare data from S3 (data/options.json), cached per container (per bucket)."""
    global _options_cache, _options_cache_key
    b = bucket()
    if _options_cache is None or _options_cache_key != b:
        body = boto3.client("s3").get_object(Bucket=b, Key="data/options.json")["Body"].read()
        _options_cache, _options_cache_key = json.loads(body), b
    return _options_cache
