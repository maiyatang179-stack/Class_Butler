"""统一的"返回上一级"计算（第 13 批）。

下级页面标题栏返回箭头的来源判断都集中在这里：
- 来源只认白名单（chat / classes / tasks / assistant / notices），其他
  值一律按"没传"处理；
- "班级"这一级的地址与左侧导航"班级"完全一致：复用
  manages_any_class（即 context.workspace 的 nav_is_student_view 同源），
  管理者回班级总览 /classes/，学生回我的班级 /my-classes/。
"""

from django.urls import reverse

from apps.roster.permissions import manages_any_class

FROM_VALUES = ("chat", "classes", "tasks", "assistant", "notices")


def from_value(request, allowed=None) -> str:
    """解析 ?from= 来源：只认白名单（或调用方给定的子集），其他当没传。"""
    allowed = tuple(allowed) if allowed is not None else FROM_VALUES
    value = request.GET.get("from", "")
    return value if value in allowed else ""


def classes_home(user) -> str:
    """左侧导航"班级"的地址：管理者班级总览，学生我的班级。"""
    if manages_any_class(user):
        return reverse("console-overview")
    return reverse("my-classes")


def chat_anchor_url(classroom, message_id=None) -> str:
    """该班群聊地址；带消息 id 时定位到那条消息（与"返回群内原通知"写法一致）。"""
    url = reverse("class-chat", args=[classroom.pk])
    if message_id is not None:
        url += f"?at={message_id}#m{message_id}"
    return url


def classes_home_label(user) -> str:
    return "返回班级" if manages_any_class(user) else "返回我的班级"


def back_context(request, classroom, default, allowed=None):
    """给定 request、当前班级、页面默认上一级，返回 (back_url, back_label, from_value)。

    default 是 (url, label) 二元组：来源没传或不认识时的返回目标。
    from=chat 且有班级时返回该班群聊；from=classes 时返回"班级"一级
    （与左侧导航同源）。调用方只需要来源子集时传 allowed（如班级小组
    只认 chat / classes，保持第 12 批行为）。
    """
    value = from_value(request, allowed)
    if value == "chat" and classroom is not None:
        return chat_anchor_url(classroom), "返回群聊", "chat"
    if value == "classes":
        # 第 19 批：管理员从院系页进来的，回到这个班所在的院系页
        if classroom is not None and request.user.is_superuser:
            key = str(classroom.department_id) if classroom.department_id else "none"
            return reverse("console-department", args=[key]), "返回院系", "classes"
        return classes_home(request.user), classes_home_label(request.user), "classes"
    return default[0], default[1], value
