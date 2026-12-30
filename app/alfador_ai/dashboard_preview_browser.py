"""Run with Django and Playwright Chromium in isolated test settings.

    QUESTLOG_ENVIRONMENT=test python -m app.alfador_ai.dashboard_preview_browser

Uses only checked-in assets and synthetic owner data. No server is started.
"""
import os
import secrets
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import django
from django.conf import settings
from django.test import RequestFactory
from django.urls import reverse
from playwright.sync_api import Route, expect, sync_playwright

APP = Path(__file__).resolve().parents[1]
STATIC = APP / "questlog_web/static"
ORIGIN = "https://preview.invalid"


def main() -> None:
    from . import web_body
    from .dashboard_preview import dashboard_preview

    path = reverse("alfador_dashboard_preview")
    assert path == "/elric/dashboard/preview/"
    request = RequestFactory().get(path)
    request.session = {"web_user_id": 7}
    with (
        patch.dict(os.environ, ALFADOR_WEB_OWNER_ID="7"),
        patch.object(web_body, "get_web_user", return_value=SimpleNamespace(id=7, is_admin=True)),
        patch.object(web_body, "upstream") as upstream,
    ):
        response = dashboard_preview(request)
        upstream.assert_not_called()
    assert response.status_code == 200
    assert "connect-src 'none'" in response["Content-Security-Policy"]
    assert "microphone=()" in response["Permissions-Policy"]
    errors = []

    def serve(route: Route) -> None:
        req = route.request
        url = urlsplit(req.url)
        if req.method == "GET" and req.url == ORIGIN + path:
            route.fulfill(body=response.content, headers=dict(response.headers))
            return
        if (req.method == "GET" and url.scheme == "https" and url.netloc == "preview.invalid"
                and url.path.startswith("/static/")):
            for root in (STATIC, APP / "ffxiv/static", APP / "static"):
                file = (root / url.path.removeprefix("/static/")).resolve()
                if file.is_relative_to(root) and file.is_file():
                    route.fulfill(path=file)
                    return
        errors.append(f"Unexpected request to {url.path}")
        route.abort()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for width in (390, 1440):
            page = browser.new_page(viewport={"width": width, "height": 900},
                                    reduced_motion="reduce", service_workers="block")
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
            page.route("**/*", serve)
            page.goto(ORIGIN + path)
            expect(page).to_have_title("Elric · Dashboard preview")
            portrait = page.locator("#elric-portrait .elric-mustang")
            expect(portrait).to_be_visible()
            expect(portrait.locator("img")).to_have_count(4)
            portrait.locator("img").evaluate_all("imgs => Promise.all(imgs.map(img => img.decode()))")
            for voice, mood in (("listening", "summoned"), ("chatting", "speaking"), ("idle", "idle")):
                page.evaluate("""value => document.dispatchEvent(
                    new CustomEvent('alfador-voice-state', {detail: value}))""", voice)
                expect(portrait).to_have_attribute("aria-label", f"Elric and Mustang, {mood}")
                expect(portrait).to_have_attribute("data-portrait-state", mood)
            for view in ("personal", "creator", "security", "overview"):
                button = page.locator("#view-" + view)
                button.click()
                expect(button).to_have_attribute("aria-pressed", "true")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.get_by_label("Message Elric").fill("Preview only")
            page.locator("#companion-form button").click()
            expect(page.locator("#companion-history")).to_contain_text("Preview only")
            page.close()
            assert not errors, errors
            print(f"Dashboard preview passed at {width}px")
        browser.close()


if __name__ == "__main__":
    if not __debug__ or os.getenv("QUESTLOG_ENVIRONMENT") != "test":
        raise SystemExit("Use test settings with assertions enabled")
    settings.configure(
        SECRET_KEY=secrets.token_hex(48),
        ALLOWED_HOSTS=["testserver"],
        STATIC_ROOT=str(STATIC),
        STATIC_URL="/static/",
        ROOT_URLCONF="app.alfador_ai.urls",
        TEMPLATES=[{"BACKEND": "django.template.backends.django.DjangoTemplates",
                    "DIRS": [APP / "questlog_web/templates"]}],
    )
    browser_env = {key: os.environ[key] for key in (
        "HOME", "TMPDIR", "PATH", "LD_LIBRARY_PATH", "PLAYWRIGHT_BROWSERS_PATH"
    ) if key in os.environ}
    browser_env.update(AUDIT_LOG_SALT=secrets.token_hex(32), DB_HOST="offline.invalid",
                       DB_USERNAME="fixture", DB_PASSWORD=secrets.token_hex(32))
    with patch.dict(os.environ, browser_env, clear=True):
        django.setup()
        main()
