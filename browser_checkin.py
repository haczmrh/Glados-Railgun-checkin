"""Check the official daily ledger and use the site's enabled check-in button."""
import re
from datetime import datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from playwright.sync_api import TimeoutError as PlaywrightTimeout, sync_playwright


class VerificationRequired(Exception):
    pass


class CheckinPageError(Exception):
    pass


def session_cookies(raw, origin):
    allowed = {"koa:sess", "koa:sess.sig", "gld:sess", "gld:sess.sig"}
    cookies = {}
    for pair in raw.split(";"):
        name, separator, value = pair.strip().partition("=")
        if separator and name in allowed and value:
            cookies[name] = {"name": name, "value": value, "url": origin + "/",
                             "secure": True, "httpOnly": True}
    if not cookies:
        raise CheckinPageError("登录 Cookie 中缺少 GLaDOS 会话。")
    return list(cookies.values())


def check_page(page, origin, timeout=60000):
    """Return (newly submitted, points) only after seeing today's ledger entry."""
    url = origin + "/console/checkin"
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    day = f"{now.month}/{now.day}"
    recorded = page.locator(f'main [title^="{day} ✓"]')
    missing = page.locator(f'main [title="{day}"]')
    login = page.locator('a[href="/authenticate"]:visible, input[type="email"]:visible').first
    for attempt in range(2):
        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            if response and response.headers.get("cf-mitigated") == "challenge":
                raise VerificationRequired()
            recorded.or_(missing).or_(login).first.wait_for(timeout=timeout)
            break
        except PlaywrightTimeout:
            if page.title().lower().startswith("just a moment"):
                raise VerificationRequired() from None
            if attempt:
                raise CheckinPageError("官网签到页加载超时，两次打开都未能读取当天记录。") from None
    if login.is_visible() or urlsplit(page.url).hostname != urlsplit(origin).hostname:
        raise CheckinPageError("官网要求重新登录，请更新 GitHub Secret GLADOS_COOKIES。")
    # During startup the site briefly renders an unauthenticated placeholder button.
    signed_in = page.locator('body:has(a[href="/console/checkin"]) main')
    button = signed_in.get_by_role("button", name="Checkin", exact=True).and_(page.locator("button:enabled"))
    submitted = False
    if not recorded.is_visible():
        try:
            recorded.or_(button).first.wait_for(timeout=timeout)
        except PlaywrightTimeout:
            if page.get_by_role("button", name="Verification required", exact=True).is_visible():
                raise VerificationRequired() from None
            raise CheckinPageError("官网未显示可用的签到按钮。") from None
        if not recorded.is_visible():
            button.click(timeout=timeout)
            submitted = True
            try:
                recorded.wait_for(timeout=timeout)
            except PlaywrightTimeout:
                # A refresh only reads the ledger. Never submit twice on a timeout.
                page.reload(wait_until="domcontentloaded", timeout=timeout)
                recorded.or_(missing).or_(login).first.wait_for(timeout=timeout)
                if not recorded.is_visible():
                    if page.get_by_role("button", name="Verification required", exact=True).is_visible():
                        raise VerificationRequired() from None
                    raise CheckinPageError("提交后官网未确认当天签到入账。") from None
    label = recorded.get_attribute("title")
    match = re.fullmatch(re.escape(day) + r" ✓\s*\+(\d+)", label or "")
    if not match:
        raise CheckinPageError("无法确认当天签到的积分记录。")
    return submitted, match.group(1)


def check_in_browser(domain, cookie):
    origin = "https://" + domain
    cookies = session_cookies(cookie, origin)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        try:
            context = browser.new_context(locale="en-US", timezone_id="Asia/Shanghai")
            context.add_cookies(cookies)
            return check_page(context.new_page(), origin)
        finally:
            browser.close()
