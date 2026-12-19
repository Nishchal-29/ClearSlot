import unittest

import boto3
from moto import mock_aws

from backend.aws.guest_planning import claim
from backend.aws.public_access import GUEST_INTENT, dispatch
from backend.aws.repository import DynamoRepository


class GuestPlanningTests(unittest.TestCase):
    def test_guest_can_submit_only_the_allowlisted_operation(self):
        event = {"headers": {"x-clearslot-session": "a" * 64}}
        self.assertEqual(dispatch(event, "/public" + GUEST_INTENT, "POST"), GUEST_INTENT)
        self.assertEqual(dispatch({}, "/public" + GUEST_INTENT, "POST")["statusCode"], 400)
        self.assertEqual(dispatch(event, "/public/api/v1/voice/transcribe", "POST")["statusCode"], 404)
        self.assertEqual(dispatch(event, "/public" + GUEST_INTENT, "GET")["statusCode"], 404)

    @mock_aws
    def test_quota_shared_by_origin_and_capped_across_origins(self):
        client = boto3.client("dynamodb", region_name="ap-southeast-2")
        client.create_table(TableName="Jobs", BillingMode="PAY_PER_REQUEST",
                            KeySchema=[{"AttributeName": "job_type", "KeyType": "HASH"},
                                       {"AttributeName": "run_key", "KeyType": "RANGE"}],
                            AttributeDefinitions=[{"AttributeName": key, "AttributeType": "S"}
                                                  for key in ("job_type", "run_key")])
        repo = DynamoRepository(client, stations="Stations", observations="Observations", forecasts="Forecasts", jobs="Jobs")
        for _ in range(10):
            self.assertTrue(claim(repo, "2001:db8:1:2::1", now=60))
        self.assertFalse(claim(repo, "2001:db8:1:2::2", now=60))
        for _ in range(10):
            self.assertTrue(claim(repo, "192.0.2.2", now=60))
        self.assertFalse(claim(repo, "192.0.2.3", now=60))
        self.assertTrue(claim(repo, "192.0.2.3", now=120))
