"""Offline Chromium regression for the Studio picker. Run with Django and Playwright installed."""
from hashlib import sha256
from pathlib import Path

from django.template import Context, Engine
from playwright.sync_api import Page, sync_playwright

APP = Path(__file__).resolve().parents[1] / "app/communities_social"


def fixture(member: int) -> str:
    template = (APP / "templates/questlog_web/creator_register.html").read_text(encoding="utf-8")
    start = template.index('<fieldset class="cp-theme"')
    end = template.index("</script>", start) + len("</script>")
    picker = Engine().from_string(template[start:end]).render(
        Context({"web_user": {"id": member}, "request": {"csp_nonce": "fixture"}}, use_l10n=False)
    )
    stylesheet = APP / "static/creator_profile/creator-profile.css"
    version = sha256(stylesheet.read_bytes()).hexdigest()[:16]
    link = "{% static 'creator_profile/creator-profile.css' %}?v=" + version
    assert f'href="{link}"' in template, "Refresh the Studio CSS version when its bytes change"
    css = stylesheet.read_text(encoding="utf-8")
    return f"""<!doctype html><style>{css}</style>
        <div class="cp-shell cp-studio"><main class="cp-studio-content">
        {picker}<form class="cp-form-panel"><textarea></textarea></form></main></div>"""


def check_theme(page: Page, theme: str) -> None:
    assert page.get_by_role("radio", name=theme, exact=True).is_checked()
    assert page.locator("textarea").evaluate("el => getComputedStyle(el).colorScheme") == theme.lower()


def main() -> None:
    pages = {f"https://studio.invalid/{i}": fixture(i) for i in (1, 2)}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(
            body=pages[route.request.url], content_type="text/html",
            headers={"Content-Security-Policy": "script-src 'nonce-fixture'"},
        ) if route.request.url in pages else route.abort())
        page.goto("https://studio.invalid/1")
        check_theme(page, "Light")
        page.locator("textarea").fill("Draft")
        page.get_by_role("radio", name="Light").press("ArrowRight")
        check_theme(page, "Dark")
        assert page.locator("textarea").input_value() == "Draft"
        page.goto("https://studio.invalid/2")
        check_theme(page, "Light")
        page.goto("https://studio.invalid/1")
        check_theme(page, "Dark")
        page.get_by_text("Light", exact=True).click()
        page.reload()
        check_theme(page, "Light")
        page.add_init_script("""Object.defineProperty(window, 'localStorage', {
            get() { throw new DOMException('Storage unavailable', 'SecurityError'); }
        });""")
        page.reload()
        page.get_by_text("Dark", exact=True).click()
        check_theme(page, "Dark")
        browser.close()
    print("PASS Studio themes, draft preservation, member isolation and blocked storage")


if __name__ == "__main__":
    main()
