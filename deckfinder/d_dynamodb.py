"""DynamoDB table and lookups for drafts and published decks."""

import os

from boto3.dynamodb.conditions import Attr, Key
from fastapi import HTTPException

from .b_aws_clients import SESSION

TABLE_NAME = os.environ["DECK_TABLE"]
table = SESSION.resource("dynamodb").Table(TABLE_NAME)


def get_record(record_id):
    return table.get_item(Key={"id": record_id}, ConsistentRead=True).get("Item")


def list_owned_records(owner):
    params = {"IndexName": "owner", "KeyConditionExpression": Key("owner").eq(owner)}
    items = []
    while True:
        page = table.query(**params)
        items.extend(page["Items"])
        if "LastEvaluatedKey" not in page:
            break
        params["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    return sorted(items, key=lambda row: row["created_at"], reverse=True)


def fetch_decks(matches):
    if not matches:
        return {}
    keys = [{"id": row["deck_id"]} for row in matches]
    dynamo = SESSION.resource("dynamodb")
    pending = {table.name: {"Keys": keys}}
    records = {}
    for _ in range(4):
        if not pending:
            return records
        response = dynamo.batch_get_item(RequestItems=pending)
        records.update({row["id"]: row for row in response["Responses"].get(table.name, [])})
        pending = response.get("UnprocessedKeys", {})
    if pending:
        raise HTTPException(503, "The deck library is busy. Try again shortly.")
    return records


def list_ready_decks():
    # A scan reads the whole table. That is fine at demo size; a larger library would use an index.
    params = {"FilterExpression": Attr("status").eq("ready")}
    items = []
    while True:
        page = table.scan(**params)
        items.extend(page["Items"])
        if "LastEvaluatedKey" not in page:
            break
        params["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    return sorted(items, key=lambda row: row["created_at"], reverse=True)
