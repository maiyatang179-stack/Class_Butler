"""班级权限判断：全项目唯一的权限入口，所有视图和后台任务都调用这里。

矩阵依据开发方案第三节：管理员全局放行；老师管班；学委可发布、催办、
看进度；学生凭有效班籍可查看。权限按“用户×班级”计算。
"""

from apps.roster.models import ClassRole, Classroom, Membership


def is_admin(user) -> bool:
    return user.is_superuser


def class_role_labels(user) -> str:
    """新界面 body 标签用：用户在各班的角色去重后空格连接，只查一次数据库。"""
    if not user.is_authenticated:
        return ""
    roles = set(ClassRole.objects.filter(web_user=user).values_list("role", flat=True))
    return " ".join(sorted(roles))


def is_teacher(user, classroom) -> bool:
    return ClassRole.objects.filter(
        classroom=classroom, web_user=user, role=ClassRole.ROLE_TEACHER
    ).exists()


def is_monitor(user, classroom) -> bool:
    return ClassRole.objects.filter(
        classroom=classroom, web_user=user, role=ClassRole.ROLE_MONITOR
    ).exists()


def can_view_class(user, classroom) -> bool:
    """查看班级：管理员、本班任意 ClassRole、或有效班籍。"""
    if user.is_superuser:
        return True
    if ClassRole.objects.filter(classroom=classroom, web_user=user).exists():
        return True
    return Membership.objects.filter(
        classroom=classroom, student__web_user=user, active=True
    ).exists()


def can_publish(user, classroom) -> bool:
    """发布通知：管理员、老师、学委。"""
    return user.is_superuser or ClassRole.objects.filter(classroom=classroom, web_user=user).exists()


def can_manage_class(user, classroom) -> bool:
    """管理班级：管理员、老师（名册导入、长期分组、修改/取消/归档、人工标记）。"""
    if user.is_superuser:
        return True
    return ClassRole.objects.filter(
        classroom=classroom, web_user=user, role=ClassRole.ROLE_TEACHER
    ).exists()


def can_remind(user, classroom) -> bool:
    """催办：管理员、老师、学委。"""
    return can_publish(user, classroom)


def managed_class_ids(user) -> set:
    """管理范围：管理员返回全部班级 id，其余返回有 ClassRole 的班级 id。"""
    if not user.is_authenticated:
        return set()
    if user.is_superuser:
        return set(Classroom.objects.values_list("id", flat=True))
    return set(ClassRole.objects.filter(web_user=user).values_list("classroom_id", flat=True))

def manages_any_class(user) -> bool:
    """是否管理任何班级：管理员直接 True，其余只查 ClassRole 是否存在。"""
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return ClassRole.objects.filter(web_user=user).exists()
