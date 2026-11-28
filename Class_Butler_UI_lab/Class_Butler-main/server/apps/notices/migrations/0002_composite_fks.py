from django.db import connection, migrations


def _forward_postgresql(cursor) -> None:
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uniq_notice_id_classroom "
        "ON notices_notice (id, classroom_id)"
    )
    cursor.execute(
        "ALTER TABLE notices_assignment "
        "ADD CONSTRAINT fk_assignment_notice_class "
        "FOREIGN KEY (notice_id, classroom_id) "
        "REFERENCES notices_notice (id, classroom_id) DEFERRABLE INITIALLY DEFERRED"
    )
    cursor.execute(
        "ALTER TABLE notices_assignment "
        "ADD CONSTRAINT fk_assignment_membership_class "
        "FOREIGN KEY (classroom_id, student_id) "
        "REFERENCES roster_membership (classroom_id, student_id) DEFERRABLE INITIALLY DEFERRED"
    )


def _reverse_postgresql(cursor) -> None:
    cursor.execute("ALTER TABLE notices_assignment DROP CONSTRAINT IF EXISTS fk_assignment_notice_class")
    cursor.execute("ALTER TABLE notices_assignment DROP CONSTRAINT IF EXISTS fk_assignment_membership_class")
    cursor.execute("DROP INDEX IF EXISTS uniq_notice_id_classroom")


def add_composite_fks(apps, schema_editor) -> None:
    """assignment 冗余 class_id 的双复合外键。

    PostgreSQL 上由数据库强制跨班写入拒绝；SQLite 不支持 ALTER TABLE ADD CONSTRAINT，
    由发布事务中的业务层校验（publish_notice 验证收件人来自本班有效 membership）保证同等约束。
    """
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        _forward_postgresql(cursor)


def remove_composite_fks(apps, schema_editor) -> None:
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        _reverse_postgresql(cursor)


class Migration(migrations.Migration):
    dependencies = [
        ("notices", "0001_initial"),
        ("roster", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(add_composite_fks, remove_composite_fks),
    ]
