import argparse
from datetime import timedelta
import json
from pathlib import Path
import secrets

from urllib.parse import urlparse


import boto3
from playwright.sync_api import sync_playwright, expect
from backend.schemas import now_utc, hour, IST
from infrastructure.aws_operator import PROFILE, REGION

p=argparse.ArgumentParser()
p.add_argument("--hosted", action="store_true")
p.add_argument("--audio", type=Path, required=True, help="A short recording asking to walk in Bengaluru")
a=p.parse_args()
base="https://main.d31c1k7xsau0zd.amplifyapp.com/" if a.hosted else "http://127.0.0.1:4173/"
now=now_utc()
start=(hour(now)+timedelta(hours=1)).astimezone(IST)
end=start+timedelta(hours=3)
availability=f"At {start:%H:%M} on {start:%Y-%m-%d}, I can start. I must finish by {end:%H:%M}. I need one hour."
report={"mode":"hosted" if a.hosted else "local", "cases":[]}
pool=None
identity=None
client=None

def click(page, text):
    page.get_by_role("button",name=text,exact=True).click()

def call(page,path,action,prefix=None,read_json=True):
    with page.expect_response(lambda r: urlparse(r.url).path.endswith(path) and
                              (prefix is None or prefix in urlparse(r.url).path) and r.request.method=="POST",
                              timeout=55_000) as box:
        action()
    response=box.value
    if not response.ok:
        raise RuntimeError(f"{path} HTTP {response.status} {response.text()[:300]}")
    return response.json() if read_json else response.status

def message(page,text=None):
    if text is not None: page.get_by_label("Message or transcript").fill(text)
    return call(page,"/intent/parse",lambda:click(page,"Send message"))

def choose(page, target):
    click(page,"Choose grounds")
    page.get_by_label("Campus, area or city").fill(target)
    click(page,"Search")
    result=page.locator(".search-results button").first
    result.click(timeout=20_000)
    closest=page.locator(".ground-select").first
    closest.wait_for(timeout=18_000)
    label=closest.inner_text().splitlines()[0]
    closest.click()
    page.get_by_role("button",name="Continue with 1 ground").click()
    return label

try:
    if a.hosted:
        session=boto3.Session(profile_name=PROFILE,region_name=REGION)
        stack=session.client("cloudformation").describe_stacks(StackName="clear-air-window-web-auth-dev")["Stacks"][0]
        pool=next(item["OutputValue"] for item in stack["Outputs"] if item["OutputKey"]=="VITECOGNITOUSERPOOLID")
        client=session.client("cognito-idp")
        identity=f"phase61-test-{secrets.token_hex(6)}@example.com"
        password=secrets.token_urlsafe(24)+"-aA4!"
        client.admin_create_user(UserPoolId=pool,Username=identity,MessageAction="SUPPRESS",
                                 UserAttributes=[{"Name":"email","Value":identity},{"Name":"email_verified","Value":"true"}])
        client.admin_set_user_password(UserPoolId=pool,Username=identity,Password=password,Permanent=True)
    with sync_playwright() as driver:
        browser=driver.chromium.launch(channel="chrome",headless=True)
        page=browser.new_page()
        page.set_default_timeout(20_000)
        page.goto(base)
        expect(page.get_by_role("button",name="Plan an activity")).to_be_visible()
        click(page,"Plan by voice or text")
        if a.hosted:
            page.wait_for_url("**.amazoncognito.com/**",timeout=25_000)
            page.locator("input[name=username]:visible").fill(identity)
            page.locator("input[name=password]:visible").fill(password)
            page.locator('input[type=submit]:visible, button[type=submit]:visible').first.click()
        expect(page.get_by_role("heading",name="Plan by voice or text")).to_be_visible(timeout=30_000)
        step=message(page,"I want to play cricket in Delhi.")
        assert not step["all_fields_present"] and "duration_minutes" in step["data"]["missing_fields"]
        final=message(page,availability)
        assert final["all_fields_present"]
        corrected=message(page,"Actually, make it football.")
        assert corrected["all_fields_present"] and corrected["data"]["activity_type"]=="football"
        ground=choose(page,"Yamuna Sports Complex Delhi")
        rec=call(page,"/api/v1/recommendations",lambda: click(page,"Confirm and compare"),"/public/" if a.hosted else "/bridge/")
        expect(page.get_by_role("heading",name="Available options",exact=True)).to_be_visible()
        exp=call(page,"/api/v1/recommendations/explain",lambda: click(page,"Generate AI insights"),"/public/" if a.hosted else "/bridge/")
        report["cases"].append(dict(case="Delhi text clarification and correction",ground=ground,
                   source=[r["forecast_source"] for r in rec["rankings"]],windows=rec["eligible_window_count"],
                   explanation=exp["explanation_source"]))
        click(page,"Edit your plan")
        click(page,"Start over")
        fixture=a.audio
        voice=call(page,"/voice/transcribe",lambda:page.get_by_label("Upload audio").set_input_files(str(fixture.resolve())),read_json=False)
        expect(page.get_by_label("Message or transcript")).not_to_have_value("")
        voice_plan=message(page)
        assert voice_plan["data"]["city"] and any(name in voice_plan["data"]["city"].lower() for name in ("bengaluru","bangalore")),voice_plan["data"]["city"]
        final=message(page,availability)
        assert final["all_fields_present"]
        ground=choose(page,"Sree Kanteerava Stadium Bengaluru")
        rec=call(page,"/api/v1/recommendations",lambda: click(page,"Confirm and compare"),"/public/" if a.hosted else "/bridge/")
        report["cases"].append(dict(case="Bengaluru voice and text",ground=ground,transcription_http=voice,source=[r["forecast_source"] for r in rec["rankings"]],
                  windows=rec["eligible_window_count"]))
        assert report["cases"][0]["source"]==["local_ml_estimate"],report
        assert report["cases"][1]["source"]==["regional_api_fallback"],report
        browser.close()
finally:
    if identity and client:
        try: client.admin_delete_user(UserPoolId=pool,Username=identity)
        except client.exceptions.UserNotFoundException: pass
    Path(f"reports/phase61_browser_{report['mode']}.json").write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
