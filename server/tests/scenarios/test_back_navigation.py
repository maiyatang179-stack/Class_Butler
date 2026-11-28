"""第13批：下级页面返回、来源保留，以及 Chrome 双视口真实路径。"""
from datetime import timedelta
from html.parser import HTMLParser
from uuid import uuid4

import pytest
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from apps.chat.models import ChatMessage
from apps.roster.models import Membership, Student
from apps.roster.teams import create_temp_plan
from apps.workflows.publish_notice import PublishItem, publish_notice

pytestmark = pytest.mark.django_db


class BackParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'div' and 'thread-head' in attrs.get('class', '').split():
            self.depth = 1
        elif tag == 'div' and self.depth:
            self.depth += 1
        if self.depth and tag == 'a' and 'back' in attrs.get('class', '').split():
            self.hrefs.append(attrs.get('href'))

    def handle_endtag(self, tag):
        if tag == 'div' and self.depth:
            self.depth -= 1


def back(response):
    assert response.status_code == 200
    parser = BackParser()
    parser.feed(response.content.decode())
    assert len(parser.hrefs) == 1 and parser.hrefs[0]
    return parser.hrefs[0]


@pytest.fixture
def nav(two_classes, django_user_model, frozen_now):
    from types import SimpleNamespace
    room, teacher = two_classes.class_a, two_classes.user_a
    student = django_user_model.objects.create_user('nav_student', password='pw')
    person = Student.objects.create(student_no='NAV13', name='导航学生', web_user=student)
    Membership.objects.create(classroom=room, student=person, active=True)
    plan = create_temp_plan(room, '导航组队', 2, 'self', frozen_now.now() + timedelta(days=1))
    notice = publish_notice(classroom=room, author=teacher,
        item=PublishItem('导航通知', 'class', '', frozen_now.now() - timedelta(hours=1), 60, '测试'),
        notice_team_plan=plan)
    message = ChatMessage.objects.create(classroom=room, author=teacher, text='导航通知',
                                        notice=notice, request_id=uuid4())
    return SimpleNamespace(room=room, teacher=teacher, student=student, notice=notice,
        message=message, detail=reverse('console-notice-detail', args=[room.pk, notice.short_code]),
        listing=reverse('console-notices', args=[room.pk]), chat=reverse('class-chat', args=[room.pk]))


@pytest.mark.parametrize('role', ['teacher', 'student'])
def test_all_subpages(client, nav, role):
    client.force_login(getattr(nav, role))
    urls = [nav.chat, reverse('class-groups', args=[nav.room.pk])]
    if role == 'teacher':
        urls.extend([nav.listing, nav.detail, reverse('console-roster', args=[nav.room.pk]),
                     reverse('console-roster-import', args=[nav.room.pk])])
    else:
        urls.append('/messages/assistant/')
        assignment = nav.notice.assignment_set.get(student__web_user=nav.student)
        urls.append(reverse('task-team', args=[assignment.pk]))
    for url in urls:
        back(client.get(url))


@pytest.mark.parametrize('role,home', [('teacher', '/classes/')])
def test_sources(client, nav, role, home):
    client.force_login(getattr(nav, role))
    for query, expected in [('', home), ('?from=classes', home), ('?from=chat', nav.chat),
                            ('?from=https://evil.example', home)]:
        assert back(client.get(nav.listing + query)) == expected
    for query, expected in [('', nav.listing), ('?from=evil', nav.listing),
        ('?from=chat', f'{nav.chat}?at={nav.message.pk}#m{nav.message.pk}'),
        ('?from=tasks', '/tasks/'), ('?from=assistant', '/assistant/'),
        ('?from=notices', nav.listing), ('?from=notices&list_from=chat', nav.listing+'?from=chat'),
        ('?from=notices&list_from=classes', nav.listing+'?from=classes'),
        ('?from=notices&list_from=evil', nav.listing)]:
        assert back(client.get(nav.detail + query)) == expected
    assert back(client.get(reverse('console-roster', args=[nav.room.pk]))) == home
    if role == 'teacher':
        assert back(client.get(reverse('console-roster-import', args=[nav.room.pk]))) == reverse(
            'console-roster', args=[nav.room.pk])
    nav.message.delete()
    assert back(client.get(nav.detail+'?from=chat')) == nav.chat


def test_admin_settings(client, django_user_model):
    admin = django_user_model.objects.create_superuser('nav_admin', password='pw')
    client.force_login(admin)
    assert back(client.get('/settings/ai/')) == '/classes/'


@pytest.mark.parametrize('query', ['from=chat', 'from=notices&list_from=classes'])
def test_remind_keeps_source(client, nav, query):
    client.force_login(nav.teacher)
    expected = back(client.get(nav.detail+'?'+query))
    response = client.post(reverse('console-notice-action', args=[nav.room.pk, nav.notice.short_code])
                           +'?'+query, {'action': 'remind'}, follow=True)
    assert response.redirect_chain == [(nav.detail+'?'+query, 302)]
    assert back(response) == expected


def check_layout(page):
    arrow = page.locator('.thread-head a.back')
    expect(arrow).to_be_visible()
    arrow.click(trial=True)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.parametrize('viewport', [{'width': 1280, 'height': 800}, {'width': 390, 'height': 844}])
def test_chrome_return_paths(live_server, client, nav, viewport):
    # live_server 使用 pytest 的隔离数据库，绝不写入本机业务库。
    client.force_login(nav.teacher)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome')
        context = browser.new_context(viewport=viewport)
        context.add_cookies([{'name': 'sessionid', 'value': client.cookies['sessionid'].value,
                             'url': live_server.url}])
        page = context.new_page()
        page.on('dialog', lambda dialog: dialog.accept())
        for origin, source in [(nav.chat, 'chat'), ('/classes/', 'classes')]:
            page.goto(live_server.url+origin)
            page.locator(f'a[href="{nav.listing}?from={source}"]').click()
            check_layout(page)
            page.locator(f'a[href="{nav.detail}?from=notices&list_from={source}"]').click()
            check_layout(page)
            if source == 'classes':
                with page.expect_response(lambda r: '/actions/' in r.url and r.request.method == 'POST'):
                    page.get_by_role('button', name='催办', exact=True).click()
                expect(page.locator('.ui-stable-status')).to_be_visible()
                expect(page.locator('.thread-head a.back')).to_have_attribute('href', nav.listing+'?from=classes')
            page.locator('.thread-head a.back').click()
            expect(page).to_have_url(live_server.url+nav.listing+'?from='+source)
            page.locator('.thread-head a.back').click()
            expect(page).to_have_url(live_server.url+origin)
        page.goto(live_server.url+'/tasks/')
        page.locator(f'a[href="{nav.detail}?from=tasks"]').click()
        check_layout(page)
        page.locator('.thread-head a.back').click()
        expect(page).to_have_url(live_server.url+'/tasks/')
        for url in [nav.chat, nav.listing, nav.detail,
                    reverse('console-roster', args=[nav.room.pk]),
                    reverse('console-roster-import', args=[nav.room.pk]),
                    reverse('class-groups', args=[nav.room.pk])]:
            page.goto(live_server.url+url)
            check_layout(page)
        context.close()
        browser.close()
