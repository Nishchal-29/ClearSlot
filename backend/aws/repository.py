"""DynamoDB implementation with strongly consistent issue-time reads."""

from datetime import timedelta
from itertools import islice
import json
import random
from time import sleep

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

from backend.schemas import Forecast, Observation, Station, now_utc, stamp, utc
from backend.storage import next_observation


class RepositoryConflict(RuntimeError):
    """A conditional operation could not complete within its retry budget."""


def values(fields):
    serializer = TypeSerializer()
    return {key: serializer.serialize(value) for key, value in fields.items()}


def decoded(item):
    deserializer = TypeDeserializer()
    return {key: deserializer.deserialize(value) for key, value in item.items()}


def condition_failed(error):
    return error.response["Error"]["Code"] == "ConditionalCheckFailedException"


class DynamoRepository:
    def __init__(self, client, *, stations, observations, forecasts, jobs,
                 observation_days=30, forecast_days=7, clock=now_utc):
        self.client = client
        self.station_table, self.observation_table, self.forecast_table, self.job_table = (
            stations, observations, forecasts, jobs,
        )
        self.observation_days, self.forecast_days, self.clock = observation_days, forecast_days, clock

    def expiry(self, when, days):
        return int((utc(when) + timedelta(days=days)).timestamp())

    def rows(self, table, **query):
        """Continue even when a filter produces an empty page."""
        params = {"TableName": table, **query}
        while True:
            page = self.client.query(**params)
            for item in page.get("Items", []):
                yield decoded(item)
            if not page.get("LastEvaluatedKey"):
                return
            params["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def item(self, table, key):
        response = self.client.get_item(TableName=table, Key=values(key), ConsistentRead=True)
        return decoded(response.get("Item", {}))

    def ping(self):
        return all(self.client.describe_table(TableName=table)["Table"]["TableStatus"] == "ACTIVE"
                   for table in (self.station_table, self.observation_table, self.forecast_table, self.job_table))

    def put_station(self, station):
        bindings = {":payload": station.model_dump_json(), ":registry": "stations"}
        update = "SET payload=:payload, directory=:registry"
        if station.last_fetch_at is not None:
            bindings[":fetch"] = stamp(station.last_fetch_at)
            update += ", last_fetch_at=if_not_exists(last_fetch_at,:fetch)"
        self.client.update_item(TableName=self.station_table, Key=values({"station_id": station.station_id}),
                                UpdateExpression=update, ExpressionAttributeValues=values(bindings))

    @staticmethod
    def station_payload(record):
        return Station.model_validate(json.loads(record["payload"]) |
                                      {"last_fetch_at": record.get("last_fetch_at")})

    def station(self, station_id):
        record = self.item(self.station_table, {"station_id": station_id})
        return self.station_payload(record) if record else None

    def stations(self):
        # The index carries keys only. Read current payloads with bounded BatchGetItem.
        keys = list(self.rows(self.station_table, IndexName="station-directory",
                              KeyConditionExpression="directory=:directory",
                              ExpressionAttributeValues=values({":directory": "stations"})))
        loaded = {}
        for start in range(0, len(keys), 100):
            batch = [values({"station_id": row["station_id"]}) for row in keys[start:start + 100]]
            pending = {self.station_table: {"Keys": batch, "ConsistentRead": True}}
            for attempt in range(5):
                result = self.client.batch_get_item(RequestItems=pending)
                for raw in result.get("Responses", {}).get(self.station_table, []):
                    record = decoded(raw)
                    loaded[record["station_id"]] = self.station_payload(record)
                pending = result.get("UnprocessedKeys")
                if not pending:
                    break
                sleep(random.uniform(0, 0.02 * 2**attempt))
            else:
                raise RepositoryConflict("Station directory read retry budget exhausted")
        return [loaded[key] for key in sorted(loaded)]

    def mark_fetch(self, station_id, at):
        try:
            self.client.update_item(TableName=self.station_table, Key=values({"station_id": station_id}),
                                    UpdateExpression="SET last_fetch_at=:at",
                                    ConditionExpression="attribute_exists(payload) AND "
                                                        "(attribute_not_exists(last_fetch_at) OR last_fetch_at < :at)",
                                    ExpressionAttributeValues=values({":at": stamp(at)}))
        except ClientError as error:
            if not condition_failed(error):
                raise

    def claim_spatial_refresh(self, station_id, now, cooldown_seconds):
        current = int(utc(now).timestamp())
        try:
            self.client.update_item(
                TableName=self.station_table, Key=values({"station_id": station_id}),
                UpdateExpression="SET spatial_refresh_after=:next",
                ConditionExpression="attribute_exists(payload) AND "
                                    "(attribute_not_exists(spatial_refresh_after) OR spatial_refresh_after<=:now)",
                ExpressionAttributeValues=values({":next": current + cooldown_seconds, ":now": current}),
            )
        except ClientError as error:
            if condition_failed(error):
                return False
            raise
        return True

    def write_observation(self, incoming):
        partition = f"{incoming.station_id}#{incoming.pollutant}"
        prefix = f"{stamp(incoming.observed_at)}#{incoming.sensor_id:020d}#"
        head = {"pk": partition, "sk": prefix + "HEAD"}
        for attempt in range(8):
            existing = self.item(self.observation_table, head)
            prior = Observation.model_validate_json(existing["payload"]) if existing else None
            obs = next_observation(incoming, prior)
            if obs is None:
                return "duplicates"
            expires = self.expiry(obs.observed_at, self.observation_days)
            if expires <= self.clock().timestamp():
                return "expired"
            data = {"payload": obs.model_dump_json(), "revision": obs.revision, "expires_at": expires}
            revision = {"pk": partition, "sk": prefix + f"REV#{obs.revision:012d}", **data,
                        "sensor_id": obs.sensor_id, "available_at": stamp(obs.available_at), "kind": "reading"}
            update = {"TableName": self.observation_table, "Item": values(head | data),
                      "ConditionExpression": "attribute_not_exists(pk)" if prior is None else "revision=:previous"}
            if prior:
                update["ExpressionAttributeValues"] = values({":previous": prior.revision})
            try:
                self.client.transact_write_items(TransactItems=[
                    {"Put": update},
                    {"Put": {"TableName": self.observation_table, "Item": values(revision),
                             "ConditionExpression": "attribute_not_exists(pk)"}},
                ])
                return "revisions" if prior else "inserted"
            except ClientError as error:
                code = error.response["Error"]["Code"]
                reasons = {item.get("Code") for item in error.response.get("CancellationReasons", [])}
                if code not in ("TransactionCanceledException", "TransactionConflictException") or (
                    reasons - {"None", None, "ConditionalCheckFailed", "TransactionConflict"}
                ):
                    raise
                sleep(random.uniform(0, 0.01 * 2**attempt))
        raise RepositoryConflict("Observation revision retry budget exhausted")

    def add_observations(self, observations):
        counts = dict(inserted=0, duplicates=0, revisions=0)
        for incoming in observations:
            outcome = self.write_observation(incoming)
            if outcome != "expired":
                counts[outcome] += 1
        return counts

    def readings(self, station_id, pollutant, start, end, as_of, sensor_id=None):
        params = {
            ":pk": f"{station_id}#{pollutant}", ":from": stamp(start) + "#",
            ":to": stamp(end) + "#~", ":now": int(self.clock().timestamp()), ":reading": "reading",
        }
        filters = "expires_at>:now AND kind=:reading"
        if as_of is not None:
            filters += " AND available_at<=:available"
            params[":available"] = stamp(as_of)
        if sensor_id is not None:
            filters += " AND sensor_id=:sensor"
            params[":sensor"] = sensor_id
        previous = None
        # Descending key order places highest revision first for each meter and hour.
        for row in self.rows(self.observation_table, KeyConditionExpression="pk=:pk AND sk BETWEEN :from AND :to",
                             FilterExpression=filters, ExpressionAttributeValues=values(params),
                             ScanIndexForward=False, ConsistentRead=True):
            prefix = row["sk"].split("#REV#", 1)[0]
            if prefix != previous:
                yield Observation.model_validate_json(row["payload"])
            previous = prefix

    def history(self, station_id, start, end, *, as_of=None, pollutant=None, limit=None, offset=0):
        if start > end:
            return []
        results = [row for kind in ([pollutant] if pollutant else ["pm25", "pm10"])
                   for row in self.readings(station_id, kind, start, end, as_of)]
        results.sort(key=lambda row: (-row.observed_at.timestamp(), row.pollutant, row.sensor_id))
        return list(islice(results, offset, None if limit is None else offset + limit))

    def latest(self, station_id, pollutant, sensor_id, *, as_of=None, end=None):
        end = end or self.clock()
        start = self.clock() - timedelta(days=self.observation_days)
        if end < start:
            return None
        return next(self.readings(station_id, pollutant, start, end, as_of, sensor_id), None)

    @staticmethod
    def forecast_key(station_id, model, digest, issue, mode):
        return {"pk": f"{station_id}#{model}#{digest}", "sk": f"{stamp(issue)}#{mode}"}

    def forecast(self, station_id, model, digest, issue, mode):
        record = self.item(self.forecast_table, self.forecast_key(station_id, model, digest, issue, mode))
        if record and record["expires_at"] > self.clock().timestamp():
            return Forecast.model_validate_json(record["payload"])
        return None

    def put_forecast(self, forecast):
        args = (forecast.station_id, forecast.model_version, forecast.artifact_sha256,
                forecast.forecast_issue_at, forecast.mode)
        record = self.forecast_key(*args) | {
            "payload": forecast.model_dump_json(), "status": forecast.status, "mode": forecast.mode,
            "expires_at": self.expiry(forecast.forecast_issue_at, self.forecast_days),
        }
        condition = {"ConditionExpression": "attribute_not_exists(pk)"} if forecast.mode == "live" else {}
        try:
            self.client.put_item(TableName=self.forecast_table, Item=values(record), **condition)
        except ClientError as error:
            if not condition_failed(error):
                raise
            original = self.forecast(*args)
            if original is not None:
                return original
            raise RepositoryConflict("The live issue already exists outside retention") from error
        return forecast

    def latest_forecast(self, station_id, model, digest, issue, after):
        if issue <= after:
            return None
        params = {":pk": self.forecast_key(station_id, model, digest, issue, "live")["pk"],
                  ":from": stamp(after) + "#~", ":to": stamp(issue) + "#~",
                  ":mode": "live", ":state": "ok", ":now": int(self.clock().timestamp())}
        records = self.rows(self.forecast_table, KeyConditionExpression="pk=:pk AND sk BETWEEN :from AND :to",
                            FilterExpression="#mode=:mode AND #status=:state AND expires_at>:now",
                            ExpressionAttributeNames={"#mode": "mode", "#status": "status"},
                            ExpressionAttributeValues=values(params), ScanIndexForward=False, ConsistentRead=True)
        record = next(records, None)
        return Forecast.model_validate_json(record["payload"]) if record else None

    def save_job(self, record):
        audit = json.dumps(record, allow_nan=False, separators=(",", ":"))
        if len(audit.encode()) > 300_000:
            audit = json.dumps({k: v for k, v in record.items() if k != "results"} |
                               {"results_omitted": True}, allow_nan=False)
        try:
            self.client.put_item(TableName=self.job_table, ConditionExpression="attribute_not_exists(job_type)",
                                 Item=values({"job_type": record["job_type"],
                                              "run_key": f"{stamp(record.get('scheduled_at', record['execution_at']))}#{record['job_id']}",
                                              "payload": audit,
                                              "expires_at": self.expiry(record["execution_at"], self.observation_days)}))
        except ClientError as error:
            if not condition_failed(error):
                raise

    def get_recommendation_data(self, category, key):
        record = self.item(self.job_table, {"job_type":category,"run_key":key})
        if record and record["expires_at"] > now_utc().timestamp():
            return {"expires_at":int(record["expires_at"]),"data":json.loads(record["payload"])}
        return None

    def put_recommendation_data(self, category, key, data, expires_at):
        try:
            self.client.put_item(TableName=self.job_table,ConditionExpression=(
                "attribute_not_exists(job_type) OR expires_at<=:now"),
                ExpressionAttributeValues=values({":now":int(now_utc().timestamp())}),
                Item=values({"job_type":category,"run_key":key,"expires_at":expires_at,
                             "payload":json.dumps(data,allow_nan=False,separators=(",",":"))}))
        except ClientError as error:
            if condition_failed(error):
                return False
            raise
        return True

    def prune(self, observation_before, forecast_before):
        # The expiry timestamps set on writes govern logical reads and DynamoDB's asynchronous TTL deletion.
        return {"observations": 0, "forecasts": 0, "jobs": 0}

    def claim_job(self, job_type, job_id, owner, *, lease_seconds=480):
        now = int(self.clock().timestamp())
        try:
            self.client.put_item(TableName=self.job_table,
                                 Item=values({"job_type": job_type, "run_key": "LOCK#" + job_id,
                                              "owner": owner, "expires_at": now + lease_seconds}),
                                 ConditionExpression="attribute_not_exists(job_type) OR expires_at<=:now",
                                 ExpressionAttributeValues=values({":now": now}))
            return True
        except ClientError as error:
            if condition_failed(error):
                return False
            raise

    def finish_job(self, job_type, job_id, owner, *, succeeded):
        # Keep successful event keys for retry deduplication. On failure, release our lease.
        request = dict(TableName=self.job_table, Key=values({"job_type": job_type, "run_key": "LOCK#" + job_id}),
                       ConditionExpression="#owner=:owner", ExpressionAttributeNames={"#owner": "owner"})
        try:
            if succeeded:
                self.client.update_item(**request, UpdateExpression="SET expires_at=:expires",
                                        ExpressionAttributeValues=values({
                                            ":owner": owner, ":expires": self.expiry(self.clock(), 7),
                                        }))
            else:
                self.client.delete_item(**request, ExpressionAttributeValues=values({":owner": owner}))
        except ClientError as error:
            if not condition_failed(error):
                raise
