import pytest

from apps.roster.models import ClassRole, RoomBinding
from apps.workflows.desktop_binding import bind_selected


@pytest.mark.django_db
def test_one_account_preserves_class_scoped_publishers_on_rebind():
    rooms = {"101@chatroom": "一班", "102@chatroom": "二班"}
    selected = dict.fromkeys(rooms)
    teachers = {"101@chatroom": ["teacher_a"], "102@chatroom": ["teacher_b"]}
    bot, _, _ = bind_selected("test_account", rooms, selected, teachers)
    bind_selected("test_account", rooms, selected, teachers)
    bindings = RoomBinding.objects.filter(bot__bot_key=bot)
    assert bindings.count() == 2
    for binding in bindings:
        roles = ClassRole.objects.filter(classroom=binding.classroom, bot=binding.bot)
        assert list(roles.values_list("sender_key", flat=True)) == teachers[binding.room_key]
