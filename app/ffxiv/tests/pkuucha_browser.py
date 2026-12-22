"""Run with Django configured and Playwright Chromium installed. No live calls."""

from pathlib import Path

from django.template import Context, Engine
from playwright.sync_api import sync_playwright

from app.ffxiv import views_ffxiv_hunts as hunts


def main() -> None:
    template = Path(__file__).parents[1] / 'templates/questlog_web/ffxiv_hunt_board.html'
    shell = {
        'questlog_web/base_web.html': '{% block web_content %}{% endblock %}',
        'questlog_web/partials/ffxiv_hub_style.html': '',
        'questlog_web/partials/ffxiv_tool_header.html': '',
    }
    engine = Engine(loaders=[('django.template.loaders.locmem.Loader', shell)],
                    libraries={'static': 'django.templatetags.static'})
    html = engine.from_string(template.read_text()).render(Context({
        'tod_map': {'a_pkuucha:Halicarnassus': {'event_type': 'sight', 'reported_at': 1000}},
        'dc_worlds': hunts.DC_WORLDS, 'data_centers': hunts.DATA_CENTERS,
        'hunt_marks': hunts.HUNT_MARKS, 'notable_events': hunts.NOTABLE_EVENTS,
    }))
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.route('**/*', lambda route: route.fulfill(content_type='text/html; charset=utf-8', body=html))
        page.add_init_script("""
            window.pending = [];
            window.fetch = (url, options) => new Promise(resolve => {
              pending.push({url, options, resolve});
            });
            window.reply = (kind, age = 1, code = 200, world = 'Halicarnassus') => {
              const item = pending.shift();
              item.resolve({status: code, ok: code === 200, json: async () => ({
                mark: 'Pkuucha', world, zone: "Kozama'uka", source: 'community',
                status: kind ? 'recent_report' : 'unknown', kind,
                reported_at: 1000, server_time: 1000 + age, expires_at: 1120,
              })});
            };
        """)
        page.clock.install()
        page.goto('https://fixture.invalid/ffxiv/tools/hunt-board/')
        assert not errors, errors
        status = page.locator('#pkuucha-status')
        panel = page.locator('#pkuucha-lookup')
        page.fill('#searchInput', 'Kozama’uka')
        assert panel.is_visible()
        assert page.evaluate("getReportsForMark('a_pkuucha').length === 0")
        marks = page.locator('#hunts-container').text_content()
        assert 'Pkuucha' in marks and "Kozama'uka" in marks
        assert page.evaluate("""pending.length === 1 &&
          pending[0].url === '/api/ffxiv/hunt/halicarnassus/pkuucha/' &&
          pending[0].options.cache === 'no-store' && pending[0].options.credentials === 'omit'""")
        page.evaluate("reply('sight',119)")
        assert status.inner_text().startswith('Sighting reported')
        page.clock.fast_forward(1100)
        assert status.inner_text() == 'Unknown'
        page.select_option('#filterWorld', 'Cactuar')
        assert not panel.is_visible()
        page.select_option('#filterWorld', 'Halicarnassus')
        page.select_option('#filterWorld', 'Cactuar')
        page.select_option('#filterWorld', 'Halicarnassus')
        page.evaluate("reply('kill')")
        assert status.inner_text() == 'Unknown'
        page.evaluate("reply('pull')")
        assert status.inner_text().startswith('Pull reported')
        page.clock.fast_forward(15100)
        page.evaluate("reply('sight',1,503)")
        assert status.inner_text() == 'Unknown'
        page.clock.fast_forward(15100)
        page.evaluate("reply('sight',1,200,'Cactuar')")
        assert status.inner_text() == 'Unknown'
        page.clock.fast_forward(15100)
        page.clock.fast_forward(1500)
        page.evaluate("reply('sight',119)")
        assert status.inner_text() == 'Unknown'
        page.clock.fast_forward(15100)
        page.evaluate("reply('kill')")
        assert status.inner_text().startswith('Kill reported')
        page.clock.fast_forward(15100)
        page.evaluate("reply(null,1,429)")
        assert status.inner_text() == 'Unknown'
        page.select_option('#filterWorld', 'Cactuar')
        page.select_option('#filterWorld', 'Halicarnassus')
        page.clock.fast_forward(59000)
        assert page.evaluate('pending.length') == 0
        page.clock.fast_forward(1100)
        page.evaluate("reply('sight')")
        assert status.inner_text().startswith('Sighting reported')
        page.evaluate("window.dispatchEvent(new Event('offline'))")
        assert status.inner_text() == 'Unknown'
        assert not errors, errors
        browser.close()
        print('PASS browser lookup, filtering, stale replies, expiry, failure and offline')


if __name__ == '__main__':
    main()
