import uuid

from django.conf import settings
from django.db import models


class Department(models.Model):
    """第 19 批：院系（学院/系部），班级的上一级。各校叫法不同，统一叫“院系”。"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Classroom(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=128)
    short_prefix = models.CharField(max_length=8, unique=True)
    timezone = models.CharField(max_length=64, default="Asia/Shanghai")
    next_seq = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    # 第 19 批：归属都可以不填，兼容只有“院系—班级”或“院系—专业—年级—班级”等各种学校
    department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="classrooms", verbose_name="院系")
    major = models.CharField(max_length=64, blank=True, default="", verbose_name="专业")
    grade = models.CharField(max_length=32, blank=True, default="", verbose_name="年级")

    def __str__(self):
        return f"{self.name}({self.short_prefix})"


class Student(models.Model):
    web_user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="student_profile")
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student_no = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name}({self.student_no})"


class Membership(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    classroom = models.ForeignKey(Classroom, on_delete=models.PROTECT)
    student = models.ForeignKey(Student, on_delete=models.PROTECT)

    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["classroom", "student"], name="uniq_membership_per_class")
        ]

    def __str__(self):
        return f"{self.classroom.short_prefix}:{self.student.student_no}"


class ClassRole(models.Model):
    ROLE_TEACHER = "teacher"
    ROLE_MONITOR = "monitor"
    ROLE_CHOICES = [(ROLE_TEACHER, "老师"), (ROLE_MONITOR, "学委")]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    classroom = models.ForeignKey(Classroom, on_delete=models.PROTECT)
    web_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    role = models.CharField(max_length=16, choices=ROLE_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["classroom", "web_user"], name="uniq_class_web_user"),
        ]

    def __str__(self):
        return f"{self.classroom.short_prefix}:{self.web_user}({self.role})"


class AuditEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.CharField(max_length=128)
    classroom = models.ForeignKey(Classroom, on_delete=models.PROTECT, null=True, blank=True)
    action = models.CharField(max_length=64)
    object_ref = models.CharField(max_length=255, blank=True)
    trace_id = models.CharField(max_length=64, blank=True)
    summary = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["classroom", "action"])]

    def __str__(self):
        return f"{self.action}:{self.object_ref}"



class TeamPlan(models.Model):
    """小组方案（6A）：scope=class 为班级长期小组，notice 为临时组队（6B）。"""

    SCOPE_CLASS = "class"
    SCOPE_NOTICE = "notice"
    SCOPE_CHOICES = [(SCOPE_CLASS, "班级长期小组"), (SCOPE_NOTICE, "临时组队")]
    MODE_SELF = "self"
    MODE_FIXED = "fixed"
    MODE_RANDOM = "random"
    MODE_CHOICES = [
        (MODE_SELF, "学生自选"),
        (MODE_FIXED, "老师指定"),
        (MODE_RANDOM, "系统随机"),
    ]

    classroom = models.ForeignKey(Classroom, on_delete=models.PROTECT)
    scope = models.CharField(max_length=8, choices=SCOPE_CHOICES, default=SCOPE_CLASS)
    title = models.CharField(max_length=100)
    mode = models.CharField(max_length=12, choices=MODE_CHOICES)
    active = models.BooleanField(default=True)
    team_size = models.IntegerField(null=True, blank=True, verbose_name="每组人数")
    join_deadline = models.DateTimeField(null=True, blank=True, verbose_name="组队截止时间")
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["classroom"], condition=models.Q(scope="class", active=True),
                name="one_active_team_plan",
            ),
        ]

    def __str__(self):
        return f"{self.classroom.short_prefix}:{self.title}"


class Team(models.Model):
    """方案内的小组；sort 保留创建时的顺序。"""

    plan = models.ForeignKey(TeamPlan, on_delete=models.PROTECT)
    name = models.CharField(max_length=64)
    sort = models.IntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["plan", "name"], name="uniq_team_name_per_plan"),
        ]
        ordering = ["sort", "pk"]

    def __str__(self):
        return f"{self.plan.title}:{self.name}"


class TeamMember(models.Model):
    """组员：plan 为冗余字段，支撑“同一方案内一个学生只能在一个组”约束。"""

    plan = models.ForeignKey(TeamPlan, on_delete=models.PROTECT)
    team = models.ForeignKey(Team, on_delete=models.PROTECT)
    membership = models.ForeignKey(Membership, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["plan", "membership"], name="uniq_teammember_per_plan"),
        ]

    def __str__(self):
        return f"{self.plan_id}:{self.membership_id}"
