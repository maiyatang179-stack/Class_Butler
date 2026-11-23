"""阶段 1 验收：两个群同名、一个学生跨班，导入后授权查询互不越界。"""

import pytest

pytestmark = pytest.mark.django_db


def test_roster_import_preserves_leading_zero(two_classes):
    from apps.roster.models import Student

    student = Student.objects.get(student_no="007")
    assert student.name == "陈小零"
    membership = two_classes.class_a.membership_set.get(student=student)
    assert membership.group_key == "第一组"


def test_cross_class_student_reused(two_classes):
    from apps.roster.models import Membership, Student

    student = Student.objects.get(student_no="X001")
    in_a = Membership.objects.filter(classroom=two_classes.class_a, student=student, active=True).exists()
    in_b = Membership.objects.filter(classroom=two_classes.class_b, student=student, active=True).exists()
    assert in_a and in_b, "同一学生跨班导入应复用同一 Student 实体"


def test_problem_csv_reports_lines_without_writing(two_classes):
    from apps.roster.csv_import import parse_roster_csv
    from apps.roster.models import Membership

    bad_csv = "student_no,name,group_key\nS001,重复学号,第一组\nS001,重复学号,第二组\n,空学号,第一组\nS900,新人,不存在的组\n"
    before = Membership.objects.count()
    preview = parse_roster_csv(bad_csv, known_groups=["第一组", "第二组", "第三组"])
    assert {e["line"] for e in preview["errors"]} == {3, 4, 5}
    assert Membership.objects.count() == before, "预览阶段不得落库"


def test_malformed_header_rejected_wholesale(two_classes):
    from apps.roster.csv_import import RosterFormatError, parse_roster_csv

    with pytest.raises(RosterFormatError):
        parse_roster_csv("name,student_no\n张三,S1\n")


def test_commit_roster_creates_memberships(two_classes):
    from apps.roster.csv_import import commit_roster, parse_roster_csv

    csv = "student_no,name,group_key\nS950,新转学生,第二组\n"
    preview = parse_roster_csv(csv)
    assert preview["rows"] and not preview["errors"]
    count = commit_roster(two_classes.class_a, preview["rows"])
    assert count == 1
    assert two_classes.class_a.membership_set.filter(student__student_no="S950").exists()


def test_expired_or_mismatched_bind_code_rejected(two_classes):
    from apps.roster import services as roster_services
    from apps.roster.services import BindCodeError

    code = roster_services.create_bind_code(two_classes.class_a)
    with pytest.raises(BindCodeError) as e:
        roster_services.verify_bind_code(code, two_classes.class_b)
    assert e.value.code == "BIND_CODE_MISMATCH"
    with pytest.raises(BindCodeError) as e:
        roster_services.verify_bind_code(code, two_classes.class_a, max_age=-1)
    assert e.value.code == "BIND_CODE_EXPIRED"


