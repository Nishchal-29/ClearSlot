"""Shared, fail-closed request budget for anonymous intent extraction."""

from hashlib import sha256
from ipaddress import ip_address
from time import time

from botocore.exceptions import ClientError

from .repository import values


def claim(repo, address, now=None):
    client_ip = ip_address(address)
    if client_ip.version == 6:
        # Prevent rotating addresses inside a single IPv6 /64 to evade the budget.
        client_ip = int(client_ip) >> 64
    client = sha256(str(client_ip).encode()).hexdigest()
    second = int(time() if now is None else now)
    minute, day = second // 60, second // 86400
    updates = []
    for key, limit, expiration in (
        (f"ip#{minute}#{client}", 10, (minute + 2) * 60),
        (f"minute#{minute}", 20, (minute + 2) * 60),
        (f"day#{day}", 250, (day + 2) * 86400),
    ):
        updates.append({"Update": {
            "TableName": repo.job_table, "Key": values({"job_type": "guest_intent_quota", "run_key": key}),
            "UpdateExpression": "SET expires_at = :expiry ADD requests :one",
            "ConditionExpression": "attribute_not_exists(requests) OR requests < :limit",
            "ExpressionAttributeValues": values({":expiry": expiration, ":one": 1, ":limit": limit}),
        }})
    try:
        repo.client.transact_write_items(TransactItems=updates)
    except ClientError as error:
        if error.response["Error"]["Code"] == "TransactionCanceledException" and any(
            item.get("Code") == "ConditionalCheckFailed" for item in error.response.get("CancellationReasons", [])
        ):
            return False
        raise
    return True
