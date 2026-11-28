import logging
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from apps.console.assistant import update_followups
from apps.console.reminders import send_pending
from apps.workflows.followups import send_due_reminders


class Command(BaseCommand):
    help = "投递网页端已订阅设备的待办通知与提醒"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        while True:
            close_old_connections()
            try:
                update_followups()
                send_due_reminders()
                send_pending()
            except Exception:
                logging.getLogger(__name__).exception("网站任务执行失败，将在下一轮恢复")
                if options["once"]:
                    raise
            if options["once"]:
                return
            time.sleep(15)
