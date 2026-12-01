import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

from browser_checkin import CheckinPageError, VerificationRequired, check_page, session_cookies


class BrowserCheckinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        cls.browser = driver.chromium.launch(channel="chrome")
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        now = datetime.now(ZoneInfo("Asia/Shanghai"))
        self.day = f"{now.month}/{now.day}"
        self.origin = "https://glados.test"

    def check(self, body, timeout=5000):
        self.page.route(self.origin + "/**", lambda route: route.fulfill(
            content_type="text/html; charset=utf-8", body=f'<nav><a href="/console/checkin">Points</a></nav><main>{body}</main>'))
        return check_page(self.page, self.origin, timeout=timeout)

    def test_recorded_day_wins_even_when_verification_is_displayed(self):
        result = self.check(f'<div title="{self.day} ✓ +2">today</div>'
                            '<button disabled>Verification required</button>')
        self.assertEqual(result, (False, "2"))

    def test_ready_button_must_produce_a_ledger_entry(self):
        result = self.check(f'<div id="day" title="{self.day}">today</div>'
                            f'<button onclick="day.title=\'{self.day} ✓ +3\'">Checkin</button>')
        self.assertEqual(result, (True, "3"))

    def test_interactive_verification_stays_pending(self):
        with self.assertRaises(VerificationRequired):
            self.check(f'<div title="{self.day}">today</div>'
                       '<button disabled>Verification required</button>', 1500)

    def test_button_without_record_is_not_success(self):
        with self.assertRaisesRegex(CheckinPageError, "未确认"):
            self.check(f'<div title="{self.day}">today</div><button>Checkin</button>', 3000)

    def test_login_page(self):
        with self.assertRaisesRegex(CheckinPageError, "登录"):
            self.check('<a href="/authenticate">Log in</a>')

    def test_does_not_click_initial_placeholder_before_account_data(self):
        result = self.check(
            '<button onclick="document.body.dataset.clicked=1">Checkin</button>'
            f'<script>setTimeout(()=>document.querySelector("main").insertAdjacentHTML('
            f'\'beforeend\',\'<div title="{self.day} ✓ +4">today</div>\'),150)</script>')
        self.assertEqual(result, (False, "4"))
        self.assertIsNone(self.page.locator("body").get_attribute("data-clicked"))

    def test_blank_initial_load_recovers_without_submitting(self):
        bodies = iter(["<main></main>", f'<main><div title="{self.day} ✓ +2">today</div></main>'])
        self.page.route(self.origin + "/**", lambda route: route.fulfill(
            content_type="text/html; charset=utf-8", body=next(bodies)))
        self.assertEqual(check_page(self.page, self.origin, timeout=1500), (False, "2"))

    def test_only_application_session_cookies_are_used(self):
        cookies = session_cookies("koa:sess=abc==; gld:sess.sig=def; unused=value", self.origin)
        self.assertEqual([(c["name"], c["value"]) for c in cookies],
                         [("koa:sess", "abc=="), ("gld:sess.sig", "def")])
