"""中文 404/403/500 错误页：DEBUG=False 下 404 有中文说明与返回首页链接。"""

import pytest
from django.template.loader import render_to_string

pytestmark = pytest.mark.django_db


def test_404_page_returns_chinese_text(client):
    response = client.get("/not-exist-page-404/")
    assert response.status_code == 404
    body = response.content.decode("utf-8")
    assert "页面不存在或你没有权限查看" in body
    assert "返回首页" in body
    assert 'href="/"' in body


def test_403_template_renders():
    html = render_to_string("403.html")
    assert "你没有权限进行此操作" in html
    assert "返回首页" in html
    assert 'href="/"' in html


def test_500_template_renders_without_context():
    from django.template.loader import get_template

    html = get_template("500.html").render({})
    assert "服务出了点问题，请稍后重试" in html
    assert "返回首页" in html
    assert 'href="/"' in html


def _playwright_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            browser.close()
    except Exception:
        return False
    return True


_browser = pytest.mark.skipif(not _playwright_available(), reason="当前环境无法启动浏览器")


@_browser
def test_404_mobile_layout(live_server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        page = ctx.new_page()
        page.goto(live_server.url + "/not-exist-404/", wait_until="domcontentloaded")
        page.wait_for_timeout(300)

        overflow = page.evaluate(
            "() => document.documentElement.scrollWidth - window.innerWidth"
        )
        assert overflow == 0, f"404 页不应有横向滚动，超出 {overflow}px"
        btn = page.query_selector("a.btn")
        assert btn is not None, "应存在返回首页按钮"
        box = btn.bounding_box()
        assert box is not None and box["width"] > box["height"], "按钮不应被挤成竖排"
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390, (
            f"按钮应完整显示在视口内，实际 {box}"
        )
        assert "返回首页" in btn.inner_text()
        ctx.close()
        browser.close()
