"""End-to-end browser speech planner smoke, using public routes only."""
import argparse
import json
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

from backend.schemas import IST, hour, now_utc

URL = "https://main.d31c1k7xsau0zd.amplifyapp.com/"
FAKE = """() => {
  class FixtureRecognition {
    start() {
      setTimeout(() => {
        this.onresult?.({results: [{0: {transcript: 'I want to go walking in Bengaluru.'}, isFinal: true}]});
        this.onend?.();
      }, 80);
    }
    abort() {}
    stop() {}
  }
  window.SpeechRecognition = FixtureRecognition;
}"""


def post(page, path, action):
    with page.expect_response(lambda r: urlparse(r.url).path.endswith(path) and r.request.method == "POST",
                              timeout=45000) as pending:
        action()
    response = pending.value
    assert response.ok, (path, response.status)
    return response.json()


def run(channel, mode, audio):
    now = hour(now_utc()).astimezone(IST)
    start = now + timedelta(hours=1)
    end = start + timedelta(hours=3)
    availability = f"For one hour on {start:%Y-%m-%d}, between {start:%H:%M} and {end:%H:%M}."
    with sync_playwright() as playwright:
        flags = [] if mode == "fixture" else ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
                                              f"--use-file-for-fake-audio-capture={audio.resolve()}"]
        browser = playwright.chromium.launch(channel=channel, args=flags, headless=True)
        context = browser.new_context(permissions=["microphone"])
        if mode == "fixture":
            context.add_init_script(FAKE)
        page = context.new_page()
        page.set_default_timeout(20000)
        page.goto(URL)
        page.get_by_role("button", name="Plan by voice or text", exact=True).click()
        expect(page.get_by_role("heading", name="Plan by voice or text")).to_be_visible()
        assert page.url.startswith(URL)
        output = {}
        for city, place, expected in (("Delhi", "Yamuna Sports Complex Delhi", "local_ml_estimate"),
                                      ("Bengaluru", "Kanteerava outdoor stadium Bengaluru", "regional_api_fallback")):
            if city == "Bengaluru":
                page.get_by_role("button", name="Start over").click()
                page.get_by_role("button", name="Use microphone").click()
                field = page.get_by_label("Message or transcript")
                try:
                    expect(field).not_to_have_value("", timeout=22000)
                except AssertionError:
                    raise RuntimeError(f"Native speech unavailable: {page.get_by_role('alert').all_text_contents()}") from None
                # The transcript remains editable. Normalize the two usual spellings for the venue search.
                assert any(name in field.input_value().lower() for name in ("bengaluru", "bangalore"))
            else:
                page.get_by_label("Message or transcript").fill("I want to play cricket in Delhi.")
            button = page.get_by_role("button", name="Send message")
            first = post(page, "/public/api/v1/intent/parse", button.click)
            assert not first["all_fields_present"]
            page.get_by_label("Message or transcript").fill(availability)
            full = post(page, "/public/api/v1/intent/parse", button.click)
            assert full["all_fields_present"], full["data"]["missing_fields"]
            page.get_by_role("button", name="Choose grounds").click()
            page.get_by_label("Campus, area or city").fill(place)
            page.get_by_role("button", name="Search", exact=True).click()
            page.locator(".search-results button").first.click()
            grounds = page.locator(".ground-select")
            grounds.first.wait_for()
            candidates = grounds.filter(has_text="Yamuna Sports Complex") if city == "Delhi" else grounds.filter(has_text="Kanteerava")
            (candidates.first if candidates.count() else grounds.first).click()
            page.get_by_role("button", name="Continue with 1 ground").click()
            rec = post(page, "/public/api/v1/recommendations", page.get_by_role("button", name="Confirm and compare").click)
            assert any(row["forecast_source"] == expected for row in rec["rankings"]), (city, rec["status"])
            answer = post(page, "/public/api/v1/recommendations/explain", page.get_by_role("button", name="Generate AI insights").click)
            output[city] = {"forecast_source": expected, "windows": rec["eligible_window_count"],
                            "explanation": answer["explanation_source"]}
            if city == "Delhi":
                page.get_by_role("button", name="Edit your plan").click()
        browser.close()
        return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("channel", choices=("chrome", "msedge"))
    parser.add_argument("--mode", choices=("native", "fixture"), default="fixture")
    parser.add_argument("--audio", type=Path)
    args = parser.parse_args()
    if args.mode == "native" and args.audio is None:
        parser.error("--audio must contain a short Bengaluru walking request")
    result = run(args.channel, args.mode, args.audio)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
