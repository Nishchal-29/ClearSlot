import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import boto3
from botocore.exceptions import ClientError
import httpx
from moto import mock_aws

from backend.app import build_services
from backend.aws import entrypoints, public_access
from backend.aws.rate_limit import DynamoRateGate
from backend.aws.repository import DynamoRepository
from backend.aws.service_factory import CloudConfigurationError, provider_key, validate_settings
from backend.config import load_settings
from backend.model import ModelService
from backend.schemas import Forecast, Observation, Station, utc
from backend.spatial.acquisition import acquire_history
from backend.spatial.config import SpatialSettings
from backend.storage import SQLite

from test_online import Clock, ISSUE, STATION, mock_response


REGION = "ap-southeast-2"
NAMES = {"stations": "TestStations", "observations": "TestObservations", "forecasts": "TestForecasts", "jobs": "TestJobs"}
SECRET = "arn:aws:secretsmanager:ap-southeast-2:000000000000:secret:clear-air-window/dev/openaq-a1B2c3"
STATION_FIXTURE = Station(station_id=STATION, name="Anand Vihar", latitude=28.647622,
                          longitude=77.315809, sensors={"pm25": 55, "pm10": 56})


def tables(client):
    for table, partition, sort in (
        (NAMES["stations"], "station_id", None), (NAMES["observations"], "pk", "sk"),
        (NAMES["forecasts"], "pk", "sk"), (NAMES["jobs"], "job_type", "run_key"),
    ):
        keys = [{"AttributeName": partition, "KeyType": "HASH"}]
        if sort:
            keys.append({"AttributeName": sort, "KeyType": "RANGE"})
        definitions = [{"AttributeName": key, "AttributeType": "S"} for key in [partition, sort or "directory"]]
        options = {}
        if not sort:
            options["GlobalSecondaryIndexes"] = [{
                "IndexName": "station-directory", "KeySchema": [
                    {"AttributeName": "directory", "KeyType": "HASH"},
                    {"AttributeName": "station_id", "KeyType": "RANGE"},
                ], "Projection": {"ProjectionType": "KEYS_ONLY"},
            }]
        client.create_table(TableName=table, BillingMode="PAY_PER_REQUEST", KeySchema=keys,
                            AttributeDefinitions=definitions, **options)


def website_event(path, method="GET", payload=None, *, stage_prefix=True):
    stage = "dev"
    return {
        "version": "2.0", "routeKey": "ANY /{proxy+}", "rawPath": path, "rawQueryString": "",
        "headers": {"host": "example.execute-api.ap-southeast-2.amazonaws.com", "content-type": "application/json"},
        "requestContext": {"stage": stage, "http": {
            "method": method, "path": f"/{stage}{path}" if stage_prefix else path, "sourceIp": "127.0.0.1",
        }},
        "body": json.dumps(payload) if payload else None, "isBase64Encoded": False,
    }


class AwsTests(unittest.TestCase):
    def test_public_routes_forward_only_allowlisted_operations(self):
        event = {"headers": {"x-clearslot-session": "1" * 64}}
        self.assertEqual(public_access.dispatch(event, "/public/api/v1/recommendations", "POST"), "/api/v1/recommendations")
        for path, method in (("/public/api/v1/stations/openaq:235/observations", "GET"),
                             ("/public/api/v1/forecasts/replay", "POST"), ("/public/ready", "POST")):
            self.assertEqual(public_access.dispatch(event, path, method)["statusCode"], 404)
        self.assertEqual(public_access.dispatch({}, "/public/api/v1/recommendations/explain", "POST")["statusCode"], 400)

    def test_public_places_bound_provider_scope_and_filter_response(self):
        with patch.object(public_access, "place_client") as client:
            client.return_value.search_nearby.return_value = {"ResultItems": [{
                "Title": "Field", "Position": [77.2, 28.6], "Address": {"Label": "Field", "Street": "Omitted"},
                "Contacts": ["omitted"],
            }]}
            invalid = public_access.places("/places/search-nearby", {"body": '{"position":[77.2,28.6],"radius":10001}'})
            self.assertEqual(invalid["statusCode"], 422)
            client.assert_not_called()
            result = public_access.places("/places/search-nearby", {"body": '{"position":[77.2,28.6],"radius":5000}'})
            self.assertEqual(json.loads(result["body"])["ResultItems"], [{
                "Title": "Field", "Position": [77.2, 28.6], "Address": {"Label": "Field"},
            }])
            self.assertEqual(client.return_value.search_nearby.call_args.kwargs["IntendedUse"], "SingleUse")

    def test_hosted_preflight_does_not_start_model_or_repository(self):
        event = {"version": "2.0", "requestContext": {"http": {"method": "OPTIONS"}}}
        with patch.object(entrypoints, "api_adapter") as adapter:
            self.assertEqual(entrypoints.api_handler(event, None), {"statusCode": 204, "body": ""})
        adapter.assert_not_called()

    @classmethod
    def setUpClass(cls):
        cls.settings = load_settings().model_copy(update={
            "environment": "aws", "storage_backend": "dynamodb", "aws_region": REGION, "openaq_secret_arn": SECRET,
            **{f"{key}_table": value for key, value in NAMES.items()},
        })
        cls.model = ModelService(cls.settings)

    def setUp(self):
        sandbox = mock_aws()
        sandbox.start()
        self.addCleanup(sandbox.stop)
        client = boto3.client("dynamodb", region_name=REGION)
        tables(client)
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.clock = Clock(ISSUE + timedelta(minutes=5))
        self.repo = DynamoRepository(client, clock=self.clock, **NAMES)
        self.sqlite = SQLite(Path(temporary.name) / "contract.sqlite")
        for repo in (self.repo, self.sqlite):
            repo.put_station(STATION_FIXTURE)

    def reading(self, value, *, hours=1, late=-3, pollutant="pm25", sensor=55):
        observed = ISSUE - timedelta(hours=hours)
        received = ISSUE + timedelta(minutes=late)
        return Observation(station_id=STATION, pollutant=pollutant, sensor_id=sensor, value=value,
                           observed_at=observed, period_start_at=observed - timedelta(hours=1),
                           first_seen_at=received, ingested_at=received)

    def make_service(self, repo, transport=None):
        return build_services(self.settings, model=self.model, repo=repo, clock=self.clock, transport=transport)

    def test_spatial_refresh_handoff_and_persistent_cooldown(self):
        config = self.settings.model_copy(update={"spatial_ingestion_function":"existing-ingestion"})
        services = SimpleNamespace(config=config, repo=self.repo)
        policy = SpatialSettings(bootstrap_cooldown_seconds=900)
        invoke = Mock(return_value={"StatusCode":202})
        client = SimpleNamespace(invoke=invoke)
        first = self.clock()

        async def exercise():
            outcomes = await asyncio.gather(*(acquire_history(services, STATION, policy, first)
                                                for _ in range(2)))
            self.assertCountEqual(outcomes, ["queued", "cooldown"])
            self.assertEqual(await acquire_history(services, STATION, policy, first+timedelta(minutes=14)),
                             "cooldown")
            self.assertEqual(await acquire_history(services, STATION, policy, first+timedelta(minutes=15)),
                             "queued")

        with patch("backend.aws.service_factory.aws_client", return_value=client):
            asyncio.run(exercise())
        self.assertEqual(invoke.call_count,2)
        first_call, second_call = [record.kwargs for record in invoke.call_args_list]
        self.assertEqual(first_call["FunctionName"],"existing-ingestion")
        self.assertEqual(first_call["InvocationType"],"Event")
        self.assertEqual(json.loads(first_call["Payload"])["station_ids"],[STATION])
        self.assertNotEqual(json.loads(first_call["Payload"])["job_id"],json.loads(second_call["Payload"])["job_id"])
        self.assertIsNone(self.repo.station(STATION).last_fetch_at)

    def test_repository_contract_time_and_pagination(self):
        rows = [self.reading(81.125), self.reading(82, late=1), self.reading(82, late=2),
                self.reading(100, late=1, pollutant="pm10", sensor=56), self.reading(51, hours=2)]
        self.assertEqual(self.repo.add_observations(rows), self.sqlite.add_observations(rows))
        for repo in (self.repo, self.sqlite):
            repo.mark_fetch(STATION, self.clock())
            repo.mark_fetch(STATION, ISSUE)
        self.assertEqual(self.repo.stations(), self.sqlite.stations())
        original = self.repo.client.query
        with patch.object(self.repo.client, "query", side_effect=lambda **args: original(Limit=1, **args)):
            for as_of in (None, ISSUE):
                for limit, offset in ((None, 0), (1, 1), (4, 3)):
                    args = dict(as_of=as_of, limit=limit, offset=offset)
                    self.assertEqual(self.repo.history(STATION, ISSUE - timedelta(hours=3), ISSUE, **args),
                                     self.sqlite.history(STATION, ISSUE - timedelta(hours=3), ISSUE, **args))
            self.assertEqual(self.repo.latest(STATION, "pm25", 55, as_of=ISSUE).value, 81.125)
        self.assertTrue(self.repo.ping())
        self.clock.time += timedelta(days=31)
        self.assertIsNone(self.repo.latest(STATION, "pm25", 55, end=ISSUE))
        self.assertEqual(self.repo.history(STATION, ISSUE - timedelta(hours=3), ISSUE), [])

    def test_competing_observation_transactions(self):
        first = self.reading(81)
        second = self.reading(85, late=2)
        contender = DynamoRepository(boto3.client("dynamodb", region_name=REGION), clock=self.clock, **NAMES)
        self.repo.add_observations([first])
        transaction = self.repo.client.transact_write_items
        injected = False

        def commit(**args):
            nonlocal injected
            if not injected:
                injected = True
                contender.add_observations([self.reading(83, late=1)])
            return transaction(**args)

        with patch.object(self.repo.client, "transact_write_items", side_effect=commit):
            self.assertEqual(self.repo.add_observations([second])["revisions"], 1)
        for minutes, expected in [(0, 81), (1, 83), (2, 85)]:
            row = self.repo.latest(STATION, "pm25", 55, as_of=ISSUE + timedelta(minutes=minutes))
            self.assertEqual((row.value, row.revision, row.first_seen_at), (expected, minutes + 1, first.first_seen_at))

    def test_forecast_mode_immutability_and_logical_ttl(self):
        first = Forecast(station_id=STATION, forecast_issue_at=ISSUE, generated_at=ISSUE,
                         model_version="v2", artifact_sha256="digest", mode="live", status="insufficient_data")
        second = first.model_copy(update={"generated_at": self.clock()})
        with ThreadPoolExecutor(max_workers=2) as workers:
            outcomes = list(workers.map(self.repo.put_forecast, [first, second]))
        self.assertEqual(outcomes[0], outcomes[1])
        replay = second.model_copy(update={"mode": "historical_replay"})
        self.repo.put_forecast(replay)
        self.assertEqual(self.repo.forecast(STATION, "v2", "digest", ISSUE, "historical_replay"), replay)
        self.clock.time += timedelta(days=7)
        self.assertIsNone(self.repo.forecast(STATION, "v2", "digest", ISSUE, "live"))

    def test_equivalent_model_inputs_and_predictions(self):
        rows = [self.reading(51 + i, hours=i) for i in range(1, 31)]
        rows += [self.reading(121, hours=2, pollutant="pm10", sensor=56, late=1)]
        for repo in (self.repo, self.sqlite):
            repo.add_observations(rows)
        sqlite, dynamo = [self.make_service(repo) for repo in (self.sqlite, self.repo)]

        async def compare():
            try:
                self.assertEqual(sqlite.history_context(STATION_FIXTURE, ISSUE, "live"),
                                 dynamo.history_context(STATION_FIXTURE, ISSUE, "live"))
                local = await sqlite.forecast_station(STATION, issue=ISSUE)
                cloud = await dynamo.forecast_station(STATION, issue=ISSUE)
                self.assertEqual(local, cloud)
                self.assertEqual(cloud.forecast.status, "ok")
                self.assertEqual(len(cloud.forecast.forecasts), 6)
                self.assertTrue((await dynamo.forecast_station(STATION, issue=ISSUE)).cache_hit)
            finally:
                await asyncio.gather(sqlite.close(), dynamo.close())

        asyncio.run(compare())

    def test_scheduled_late_delivery_duplicate_and_partial_forecast(self):
        self.clock.time = ISSUE + timedelta(hours=1, minutes=5)
        late = self.reading(60, late=3)
        self.repo.add_observations([late])
        event = {"station_ids": [STATION, "openaq:999"], "scheduled_at": (ISSUE + timedelta(minutes=5)).isoformat()}
        with patch.object(entrypoints, "create_aws_services", side_effect=lambda **kw: self.make_service(self.repo)):
            result = entrypoints.forecast_handler(event)
            self.assertEqual(utc(result["forecast_issue_at"]), ISSUE)
            self.assertEqual([row["forecast"]["status"] for row in result["results"]],
                             ["awaiting_issue_time", "unknown_station"])
            self.assertEqual(entrypoints.forecast_handler(event)["status"], "duplicate")
            self.assertEqual(entrypoints.forecast_handler(event | {"issue_at": ISSUE.isoformat()[:-6]})["status"],
                             "invalid_input")

    def test_ingestion_bootstrap_provider_failure_is_reported_per_station(self):
        def fixture(request):
            return mock_response(request) if request.url.path != "/v3/locations/999" else httpx.Response(404)

        async def skip_local_pacing():
            pass

        def build(**kw):
            services = self.make_service(self.repo, httpx.MockTransport(fixture))
            services.provider.client.headers["X-API-Key"] = "test-fixture"
            services.provider.configured = True
            services.provider.pace = skip_local_pacing
            return services

        # Moto deep-copies its observation table for rollback. Concurrent mock queries
        # can also mutate its backing dictionaries during that copy.
        serialize = Lock()

        def locked(operation):
            def call(*args, **kwargs):
                with serialize:
                    return operation(*args, **kwargs)
            return call

        with (patch.object(entrypoints, "create_aws_services", side_effect=build),
              patch.object(self.repo, "add_observations", side_effect=locked(self.repo.add_observations)),
              patch.object(self.repo, "latest", side_effect=locked(self.repo.latest))):
            result = entrypoints.ingestion_handler({"bootstrap_location_ids": [235, 999], "job_id": "bootstrap"})
            self.assertEqual((result["successes"], result["failures"]), (1, 1))
            self.assertEqual(result["results"][1]["error"], "openaq_not_found")
            self.assertEqual(self.repo.latest(STATION, "pm25", 55).available_at, self.clock())

    def test_worker_cohorts_exceed_the_public_batch_limit(self):
        ids = [f"openaq:{number}" for number in range(800, 812)]

        def build(**kwargs):
            service = self.make_service(self.repo)
            service.config = service.config.model_copy(update={"max_batch": 5})
            return service

        with patch.object(entrypoints, "create_aws_services", side_effect=build):
            ingestion = entrypoints.ingestion_handler({"station_ids": ids})
            forecast = entrypoints.forecast_handler({"station_ids": ids[:10]})
            self.assertEqual(ingestion["stations"], 12)
            self.assertEqual(forecast["stations"], 10)
            self.assertEqual(entrypoints.forecast_handler({"station_ids": ids})["status"], "invalid_input")

    def test_mangum_lifespan_and_restricted_routes(self):
        ctx = SimpleNamespace(aws_request_id="test")
        entrypoints.api_adapter.cache_clear()
        self.addCleanup(entrypoints.api_adapter.cache_clear)
        with patch.object(entrypoints, "aws_settings", return_value=self.settings), patch.object(
            entrypoints, "create_aws_services", side_effect=lambda cfg: self.make_service(self.repo),
        ) as factory:
            ready = entrypoints.api_handler(website_event("/ready"), ctx)
            self.assertEqual(ready["statusCode"], 200)
            self.assertEqual(json.loads(ready["body"])["horizons"], [1, 2, 3, 4, 5, 6])
            self.assertEqual(entrypoints.api_handler(website_event("/health", stage_prefix=False), ctx)["statusCode"], 200)
            self.assertEqual(entrypoints.api_handler(website_event("/docs"), ctx)["statusCode"], 404)
            replay = website_event("/api/v1/forecasts/replay", "POST", {
                "station_ids": [STATION], "issue_at": ISSUE.isoformat(),
            })
            response = entrypoints.api_handler(replay, ctx)
            self.assertEqual(response["statusCode"], 404)
            self.assertEqual(json.loads(response["body"])["error"]["code"], "replay_disabled")
            self.assertEqual(factory.call_count, 4)

    def test_shared_quota_and_provider_cooldown(self):
        elapsed = [100.0]
        async def wait(seconds):
            elapsed[0] += seconds
        gates = [DynamoRateGate(self.repo, 30, clock=lambda: elapsed[0], wait=wait) for _ in range(2)]

        async def sequence():
            await gates[0].acquire()
            await gates[1].acquire()
            self.assertEqual(elapsed[0], 102)
            await gates[0].pause(10)
            await gates[1].pause(4)
            await gates[1].acquire()
            self.assertEqual(elapsed[0], 112)

        asyncio.run(sequence())
        self.assertEqual(self.repo.stations(), [STATION_FIXTURE])

    def test_aws_configuration_and_secret_cache(self):
        validate_settings(self.settings, with_provider=True)
        with self.assertRaises(CloudConfigurationError):
            validate_settings(self.settings.model_copy(update={"aws_region": "us-east-1"}), with_provider=True)
        with self.assertRaises(CloudConfigurationError):
            validate_settings(self.settings.model_copy(update={"jobs_table": self.settings.forecasts_table}), with_provider=False)
        client = Mock()
        client.get_secret_value.return_value = {"SecretString": '{"OPENAQ_API_KEY":"test-key"}'}
        self.assertEqual(provider_key(client, SECRET).get_secret_value(), "test-key")
        provider_key(client, SECRET)
        client.get_secret_value.assert_called_once_with(SecretId=SECRET, VersionStage="AWSCURRENT")


if __name__ == "__main__":
    unittest.main()
