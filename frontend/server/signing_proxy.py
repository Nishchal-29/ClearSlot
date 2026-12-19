"""Local, same-origin SigV4 bridge for the ClearSlot dashboard."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from threading import Lock
from urllib.parse import urlsplit

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.exceptions import BotoCoreError, ClientError
import httpx

REGION = "ap-southeast-2"
READ = {"/ready", "/api/v1/analytics/summary", "/api/v1/analytics/spatial",
        "/api/v1/analytics/recommendations"}
WRITE = {"/api/v1/recommendations", "/api/v1/recommendations/explain",
         "/api/v1/locations/forecast", "/api/v1/locations/forecast/batch", "/api/v1/intent/parse"}
PLACE_ROUTES = {f"/places/{operation}": f"/v2/{operation}" for operation in
                ("search-text", "reverse-geocode", "search-nearby")}
STATION = re.compile(r"/api/v1/stations/[a-z][a-z0-9_-]{1,20}:(?:[a-zA-Z0-9_-]{1,60})")
MAX_BODY = 32_768
SITE_ORIGINS = {f"http://{host}:{port}" for host in ("127.0.0.1","localhost") for port in (5173,4173)}


def allowed(method, path):
    return (method == "GET" and (path in READ or STATION.fullmatch(path) is not None)
            or method == "POST" and (path in WRITE or path in PLACE_ROUTES))


def verify_origin(base):
    uri = urlsplit(base)
    if not re.fullmatch(r"[a-z0-9]+\.execute-api\.ap-southeast-2\.amazonaws\.com", uri.netloc):
        raise ValueError("Expected the Sydney API Gateway hostname from the stack.")
    if uri.scheme != "https" or uri.path.rstrip("/") != "/dev" or uri.query or uri.fragment:
        raise ValueError("Expected the HTTPS dev stage URL.")
    return base.rstrip("/")


class Bridge(BaseHTTPRequestHandler):
    server_version = "CAW-LocalBridge"

    def do_GET(self):
        self.forward()

    def do_POST(self):
        self.forward()

    def send_json(self, status, code):
        self.respond(status, json.dumps({"error":{"code":code}}).encode(), "application/json")

    def respond(self, status, body, content_type, request_id=None):
        self.send_response(status)
        self.send_header("Content-Type",content_type)
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(body)))
        if request_id:
            self.send_header("X-Request-ID",request_id)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            return

    def forward(self):
        host = self.headers.get("Host")
        port = self.server.server_port
        origin = self.headers.get("Origin")
        if (host not in {f"127.0.0.1:{port}",f"localhost:{port}"} or
            (origin and origin not in SITE_ORIGINS) or self.headers.get("X-CAW-Frontend")!="1"):
            return self.send_json(403,"local_origin_denied")
        if not allowed(self.command,self.path):
            return self.send_json(404,"route_not_allowed")
        body = None
        headers = {"Accept":"application/json"}
        if self.command == "POST":
            if self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != "application/json":
                return self.send_json(415,"json_body_required")
            length = self.headers.get("Content-Length","")
            if not length.isdecimal() or len(length)>6 or not 0 < int(length) <= MAX_BODY:
                return self.send_json(413,"request_size_invalid")
            body = self.rfile.read(int(length))
            if len(body) != int(length):
                return self.send_json(400,"incomplete_body")
            headers["Content-Type"] = "application/json"
        place_route = PLACE_ROUTES.get(self.path)
        url = "https://places.geo.ap-southeast-2.amazonaws.com" + place_route if place_route else self.server.base + self.path
        request = AWSRequest(method=self.command,url=url,headers=headers,data=body)
        try:
            with self.server.credential_lock:
                credentials = self.server.session.get_credentials()
                if not credentials:
                    return self.send_json(401,"aws_sign_in_required")
                signing = credentials.get_frozen_credentials()
            SigV4Auth(signing,"geo-places" if place_route else "execute-api",REGION).add_auth(request)
        except (BotoCoreError,ClientError):
            return self.send_json(401,"aws_sign_in_required")
        try:
            reply = self.server.client.request(request.method,request.url,headers=dict(request.headers),content=body)
        except httpx.TimeoutException:
            return self.send_json(504,"upstream_timeout")
        except httpx.HTTPError:
            return self.send_json(502,"upstream_unreachable")
        self.respond(reply.status_code,reply.content,reply.headers.get("Content-Type","application/json"),
                     reply.headers.get("X-Request-ID"))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile",default="clear-air-window")
    parser.add_argument("--stack",default="clear-air-window-dev")
    parser.add_argument("--api-url",help="Trusted stack ApiBaseUrl, allowing startup without CloudFormation read access.")
    parser.add_argument("--port",type=int,default=8787)
    opts=parser.parse_args()
    session=boto3.Session(profile_name=opts.profile,region_name=REGION)
    base=opts.api_url
    if not base:
        response=session.client("cloudformation").describe_stacks(StackName=opts.stack)["Stacks"][0]
        base=next(value["OutputValue"] for value in response["Outputs"] if value["OutputKey"]=="ApiBaseUrl")
    with (httpx.Client(timeout=httpx.Timeout(33,connect=4),follow_redirects=False,trust_env=False) as client,
          ThreadingHTTPServer(("127.0.0.1",opts.port),Bridge) as server):
        server.base=verify_origin(base)
        server.session=session
        server.client=client
        server.credential_lock=Lock()
        print(f"Local AWS signing bridge on http://127.0.0.1:{opts.port}",flush=True)
        server.serve_forever()


if __name__=="__main__":
    main()
