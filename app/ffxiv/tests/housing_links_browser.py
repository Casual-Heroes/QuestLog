"""Run with Django configured and Playwright Chromium installed. All requests are local fixtures."""

from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from django.template import Context, Engine
from playwright.sync_api import expect, sync_playwright


def main() -> None:
    shell = {
        "questlog_web/base_web.html": "{% block web_content %}{% endblock %}",
        "questlog_web/partials/ffxiv_hub_style.html": "",
        "questlog_web/partials/ffxiv_navigation.html": "",
    }
    engine = Engine(
        loaders=[("django.template.loaders.locmem.Loader", shell)],
        libraries={"static": "django.templatetags.static"},
    )
    template = Path(__file__).parents[1] / "templates/questlog_web/ffxiv_housing.html"
    html = engine.from_string(template.read_text(encoding="utf-8")).render(Context({
        "housing_character_default": {"datacenter": "Crystal", "world": "Goblin"},
    }))
    url = "https://fixture.invalid/ffxiv/tools/housing/?keep=1"
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", lambda route: route.fulfill(
            content_type="text/html", body=html
        ) if route.request.is_navigation_request() else route.abort())
        page.add_init_script("""
            window.plots = [];
            window.fetch = async path => {
              if (path === '/api/ffxiv/housing/worlds/') {
                return {json: async () => ({datacenters: [
                  {datacenter: 'Crystal', worlds: [{name: 'Goblin', id: 1}]},
                  {datacenter: 'Aether', worlds: [{name: 'Siren', id: 2}]}
                ]})};
              }
              plots.push(path);
              return {json: async () => ({never_synced: true})};
            };
        """)
        page.goto(url)
        dc = page.locator("#dc-select")
        world = page.locator("#world-select")
        expect(world).to_have_value("1")
        dc.select_option("Aether")
        world.select_option("2")
        filters = {"district": "The Lavender Beds", "size": "M",
                   "buyer": "personal_eligible", "phase": "2"}
        for key, value in filters.items():
            page.locator(f'[data-filter="{key}"][data-value="{value}"]').click()
        shared = page.url
        assert shared.startswith(url + "#")
        assert dict(parse_qsl(urlsplit(shared).fragment)) == {
            "dc": "Aether", "world": "2", **filters,
        }
        page.reload()
        expect(world).to_have_value("2")
        for key, value in filters.items():
            button = page.locator(f'[data-filter="{key}"][data-value="{value}"]')
            expect(button).to_have_attribute("aria-pressed", "true")
        page.locator("#clear-filters").click()
        assert dict(parse_qsl(urlsplit(page.url).fragment)) == {"dc": "Aether", "world": "2"}
        page.evaluate("location.hash = 'dc=__proto__&world=../bad&size=bogus'")
        expect(world).to_have_value("")
        expect(page.locator('[data-filter="size"][data-value=""]')).to_have_attribute(
            "aria-pressed", "true"
        )
        assert page.evaluate("plots") == ["/api/ffxiv/housing/plots/2/"]
        page.evaluate("location.hash = ''")
        expect(world).to_have_value("1")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
