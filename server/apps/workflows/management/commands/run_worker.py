import time

from django.core.management.base import BaseCommand

from apps.delivery.services import sweep_stale_leases
from apps.workflows.process_event import process_pending_events


class Command(BaseCommand):
    help = "业务 worker：处理入站事件、清扫过期租约（SELECT FOR UPDATE SKIP LOCKED 领单由网关 claim 接口触发）"

    def add_arguments(self, parser):
        parser.add_argument("--interval", type=float, default=5.0)
        parser.add_argument("--once", action="store_true", help="执行一轮后退出（测试用）")

    def handle(self, *args, **options):
        interval = options["interval"]
        while True:
            processed = process_pending_events()
            swept = sweep_stale_leases()
            if processed:
                self.stdout.write(f"processed {len(processed)} events")
            if swept:
                self.stdout.write(f"swept {swept} stale leases")
            if options["once"]:
                return
            time.sleep(interval)
