"""Check the browser signing bridge trust boundary without external requests."""

import io
from threading import Lock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from frontend.server.signing_proxy import Bridge, allowed, verify_origin


class SigningBridgeTests(unittest.TestCase):
    def test_blocks_unapproved_methods_encoded_paths_queries_and_credential_endpoints(self):
        self.assertTrue(allowed("POST","/api/v1/recommendations/explain"))
        self.assertTrue(allowed("GET","/api/v1/stations/openaq:235"))
        self.assertTrue(allowed("POST","/places/search-nearby"))
        for method,path in (("GET","/api/v1/stations/openaq:235/forecast"),("GET","/ready?next=/secrets"),
                            ("GET","/places/search-nearby"),("POST","/places/search-nearby?url=elsewhere"),
                            ("POST","/api/v1/forecasts/replay"),("GET","//169.254.169.254/latest"),
                            ("GET","/api/v1/stations/openaq:235%2Fobservations"),("DELETE","/ready")):
            self.assertFalse(allowed(method,path))

    def test_upstream_restricted_to_https_sydney_dev_stage(self):
        good="https://example123.execute-api.ap-southeast-2.amazonaws.com/dev"
        self.assertEqual(verify_origin(good+"/"),good)
        for bad in (good+"?x=1",good.replace("https","http"),good.replace("dev","prod"),
                    good.replace("ap-southeast-2","us-east-1"),good.replace("example123.","evil.org@")):
            with self.assertRaises(ValueError):
                verify_origin(bad)

    def test_origin_header_and_exact_body_forwarded(self):
        body=b'{ "activity_type": "cricket" }\n'
        for host,origin,header,expected in (
            ("evil.local:8787","http://127.0.0.1:4173","1",403),
            ("127.0.0.1:8787","https://elsewhere.example","1",403),
            ("127.0.0.1:8787","http://127.0.0.1:4173","0",403),
            ("127.0.0.1:8787","http://127.0.0.1:4173","1",200),
        ):
            request=object.__new__(Bridge)
            request.command="POST";request.path="/api/v1/recommendations";request.rfile=io.BytesIO(body)
            request.headers=Mock()
            request.headers.get.side_effect={"Host":host,"Origin":origin,"X-CAW-Frontend":header,
                "Content-Length":str(len(body))}.get
            request.headers.get_content_type.return_value="application/json"
            credential=SimpleNamespace(access_key="mock",secret_key="mock",token="mock")
            client=Mock()
            client.request.return_value=SimpleNamespace(status_code=200,content=b'{}',headers={"X-Request-ID":"test"})
            request.server=SimpleNamespace(server_port=8787,base="https://abcdef.execute-api.ap-southeast-2.amazonaws.com/dev",
                client=client,credential_lock=Lock(),session=Mock())
            request.server.session.get_credentials.return_value.get_frozen_credentials.return_value=credential
            request.respond=Mock()
            request.forward()
            self.assertEqual(request.respond.call_args.args[0],expected)
            if expected==200:
                call=client.request.call_args
                self.assertEqual(call.kwargs["content"],body)
                self.assertIn("Authorization",call.kwargs["headers"])
            else:
                client.request.assert_not_called()
