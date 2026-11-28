"""第 11 批修复：确认按钮对比度与群聊通知正文字重（Playwright/chrome 实测）。

- 确认卡片主按钮（确认发布/确认/仍要发布）须用新界面主按钮深色渐变背景
  加白字，文字与背景对比度不低于 4.5（正常态与悬停态）。
- 全站可见按钮文字与背景对比度不低于 3。
- 群聊通知卡片长正文（渲染于 .notice-card h3）font-weight 不超过 500。
"""

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import sync_playwright

pytestmark = pytest.mark.django_db

_LONG_TITLE = (
    "通知：各位同学请注意，本学期社会实践登记表收取工作现已开始，"
    "请大家在下周五之前通过班级共享文件夹提交电子版，纸质版于下周一带到"
    "教室交给学委，逾期未交将影响学分认定，请务必互相转告。"
)


def _playwright_chrome_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            browser.close()
    except Exception:
        return False
    return True


_chrome = pytest.mark.skipif(
    not _playwright_chrome_available(), reason="当前环境无法启动 chrome"
)


def _login(page, url, username, password="pw"):
    page.goto(url + "/", wait_until="domcontentloaded")
    page.wait_for_selector('input[name="username"]', timeout=15000)
    page.fill('input[name="username"]', username)
    page.fill('input[name="password"]', password)
    page.click("form button")
    page.wait_for_load_state("domcontentloaded")


# WCAG 相对亮度对比度：按钮渐变背景按两端色分别计算，返回最差（最小）值。
_CONTRAST_JS = """
el => {
  const cs = getComputedStyle(el);
  const parse = s => { const m = s.match(/rgba?\\(([\\d.]+),\\s*([\\d.]+),\\s*([\\d.]+)(?:,\\s*([\\d.]+))?\\)/);
    if (!m) return null; const a = m[4] === undefined ? 1 : parseFloat(m[4]);
    return [parseFloat(m[1]), parseFloat(m[2]), parseFloat(m[3]), a]; };
  const lum = c => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const fg = parse(cs.color);
  if (!fg) return null;
  const bgs = [];
  const grads = (cs.backgroundImage || '').match(/rgba?\\([^)]+\\)/g);
  if (grads && grads.length >= 2) { bgs.push(parse(grads[0])); bgs.push(parse(grads[grads.length - 1])); }
  if (!bgs.length) { const bg = parse(cs.backgroundColor); if (bg && (bg[3] === undefined || bg[3] > 0)) bgs.push(bg); }
  if (!bgs.length) return null;
  const eff = bg => { const a = bg[3] === undefined ? 1 : bg[3];
    const mix = [0, 1, 2].map(i => bg[i] * a + 255 * (1 - a));
    const l1 = lum(mix), l2 = lum(fg.slice(0, 3));
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05); };
  return Math.min(...bgs.map(eff));
}
"""



@_chrome
def test_confirm_button_contrast(live_server, two_classes):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        page.on("dialog", lambda d: d.accept())
        _login(page, live_server.url, "owner_a")
        page.goto(live_server.url + "/assistant/", wait_until="domcontentloaded")
        page.wait_for_selector("#chat-text")
        page.fill("#chat-text", "交实验报告，明天18点截止")
        page.click("#compose .send")
        page.wait_for_selector(".confirm-card", timeout=15000)
        selector = ".confirm-actions form:first-child .btn"
        btn = page.query_selector(selector)
        assert btn is not None, "确认卡应有主按钮"
        color = page.eval_on_selector(selector, "el => getComputedStyle(el).color")
        background = page.eval_on_selector(
            selector, "el => getComputedStyle(el).backgroundImage")
        assert color == "rgb(255, 255, 255)", f"主按钮文字应为白色，实际 {color}"
        assert "gradient" in background and "rgb(40, 108, 159)" in background, (
            f"主按钮应用新界面深色渐变背景，实际 {background}"
        )
        contrast = page.eval_on_selector(selector, _CONTRAST_JS)
        assert contrast >= 4.5, f"主按钮正常态对比度应不低于 4.5，实际 {contrast:.2f}"
        btn.hover()
        page.wait_for_timeout(300)
        hover_contrast = page.eval_on_selector(selector, _CONTRAST_JS)
        assert hover_contrast >= 4.5, f"主按钮悬停态对比度应不低于 4.5，实际 {hover_contrast:.2f}"
        ctx.close()
        browser.close()


@_chrome
def test_all_buttons_contrast_at_least_3(live_server, two_classes, django_user_model):
    from apps.roster.models import Membership

    user = django_user_model.objects.create_user("ui_fix_student", password="pw")
    membership = Membership.objects.filter(
        classroom=two_classes.class_a, student__web_user__isnull=True
    ).first()
    membership.student.web_user = user
    membership.student.save()
    paths = ["/", "/tasks/", "/chats/", "/assistant/", "/my-classes/"]
    failures = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        page.on("dialog", lambda d: d.accept())
        page.goto(live_server.url + "/", wait_until="domcontentloaded")
        for path in paths:
            page.goto(live_server.url + path, wait_until="domcontentloaded")
            page.wait_for_timeout(400)

            for btn in page.query_selector_all("button, .btn, .send, .template-btn"):
                box = btn.bounding_box()
                if box is None or not box["width"] or not box["height"]:
                    continue
                contrast = btn.evaluate(_CONTRAST_JS.strip())
                if contrast is None:
                    continue
                text = (btn.inner_text() or "").strip()[:12]
                if contrast < 3:
                    failures.append(f"{path} 按钮[{text}] 对比度 {contrast:.2f}")
        ctx.close()
        browser.close()
    assert not failures, "存在对比度不足 3 的按钮：" + "；".join(failures)


@_chrome
def test_notice_body_font_weight(live_server, two_classes, django_user_model):
    from apps.chat.models import ChatMessage
    from apps.roster.models import Membership
    from apps.workflows.publish_notice import PublishItem, publish_notice

    notice = publish_notice(
        classroom=two_classes.class_a, author=two_classes.user_a,
        item=PublishItem(
            title=_LONG_TITLE, audience_type="class", audience_label="",
            due_at=datetime(2026, 12, 30, 18, tzinfo=ZoneInfo("Asia/Shanghai")),
            remind_before_minutes=120, evidence="交社会实践登记表"))
    ChatMessage.objects.create(
        classroom=two_classes.class_a, author=two_classes.user_a,
        text=f"发布了通知：{_LONG_TITLE}", request_id=uuid.uuid4(), notice=notice)
    user = django_user_model.objects.create_user("ui_fix_student2", password="pw")
    membership = Membership.objects.filter(
        classroom=two_classes.class_a, student__web_user__isnull=True
    ).first()
    membership.student.web_user = user
    membership.student.save()
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        page = ctx.new_page()
        page.on("dialog", lambda d: d.accept())
        _login(page, live_server.url, user.username)
        page.goto(
            live_server.url + f"/chats/{two_classes.class_a.pk}/",
            wait_until="domcontentloaded",
        )
        page.wait_for_selector(".notice-card h3")
        weight = page.eval_on_selector(
            ".notice-card h3", "el => parseInt(getComputedStyle(el).fontWeight)")
        assert weight <= 500, f"通知正文（长标题）字重应不超过 500，实际 {weight}"
        body_weight = page.eval_on_selector(
            ".notice-card p", "el => parseInt(getComputedStyle(el).fontWeight)")
        assert body_weight <= 500, f"通知正文段落字重应不超过 500，实际 {body_weight}"
        ctx.close()
        browser.close()
