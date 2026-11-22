"""微信连接与本地应用服务运行在子进程，桌面窗口可以独立报告故障。"""
import os
import re
import socket
import subprocess
import sys
from pathlib import Path
from queue import Empty

ROOT = Path(__file__).resolve().parents[1]


def connection_hint():
    probe = Path(__file__).with_name("weixin_window_state.ps1")
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", probe.read_text(encoding="utf-8-sig")],
            capture_output=True, text=True, timeout=5, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        state = result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        state = "unknown"
    return {
        "closed": "请点击“打开微信登录”，启动本机新版微信。",
        "login": "微信正在登录界面，请用手机完成登录，然后保持微信打开。",
        "desktop": "微信窗口已打开。当前无法读取聊天控件，群消息接入服务也未连接；重复登录无法解决此状态。",
        "main": "已检测到微信主窗口。当前缺少可用的群消息接入服务（本机 10086），群同步尚未启动。",
    }.get(state, "等待微信接入服务（本机 10086）。请打开微信聊天主界面。")


def desktop_worker(state, messages, commands, stop):
    sys.path[:0] = [str(ROOT / "server"), str(ROOT / "gateway")]
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
    os.environ["DATABASE_URL"] = "sqlite:" + str(ROOT / "server/db.sqlite3")
    os.environ["ALLOWED_HOSTS"] = "127.0.0.1,localhost"
    os.environ["DJANGO_DEBUG"] = "0"
    base = "http://127.0.0.1:8000"
    db_connections = None
    transport = journal = None
    try:
        from class_gateway.adapters.wechatferry import WechatFerryAdapter

        while not stop.is_set():
            try:
                with socket.create_connection(("127.0.0.1", 10086), timeout=0.4):
                    break
            except OSError:
                messages.put(("status", connection_hint()))
                stop.wait(4)
        if stop.is_set():
            return
        adapter = WechatFerryAdapter.connect("")
        qr_sent = False
        while not stop.is_set() and not adapter.get_login_status().logged_in:
            if not qr_sent:
                url = adapter.wcf.get_qrcode()
                if url.startswith(("https://", "http://")):
                    messages.put(("qr", url))
                    qr_sent = True
            messages.put(("status", "请在微信中确认登录；二维码过期时点击重新连接。"))
            stop.wait(2)
        if stop.is_set():
            return
        account = adapter.self_id
        import django
        django.setup()
        from class_gateway.config import GatewayConfig
        from class_gateway.journal import Journal
        from class_gateway.main import GatewayRunner
        from class_gateway.transport import Transport
        from django.db import close_old_connections, connections
        db_connections = connections

        import httpx

        from apps.roster.models import ClassRole, Classroom, RoomBinding
        from apps.workflows.desktop_binding import bind_selected
        try:
            check = httpx.get(base + "/api/gateway/v1/heartbeat", timeout=4, follow_redirects=False)
            if check.status_code != 405 or "POST" not in check.headers.get("allow", ""):
                raise ValueError("8000 端口上的服务与班务网关接口不匹配。")
        except httpx.RequestError as exc:
            raise ValueError("连接本机 8000 网站失败，请启动班务网站后重试。") from exc
        def rooms():
            return {c["wxid"]: c.get("name") or c["wxid"] for c in adapter.wcf.get_contacts()
                    if re.fullmatch(r"[0-9]+@chatroom", c.get("wxid", ""))}
        while not stop.is_set():
            available = rooms()
            linked = dict(RoomBinding.objects.filter(bot__account_fingerprint=account, active=True)
                          .values_list("room_key", "classroom__name"))
            classes = [(str(c.pk), c.name, c.short_prefix) for c in Classroom.objects.order_by("name")]
            messages.put(("groups", (available, linked, classes)))
            while not stop.is_set():
                try:
                    selected = commands.get(timeout=0.5)
                    break
                except Empty:
                    continue
            if stop.is_set():
                return
            if selected is None:
                continue
            if adapter.get_login_status().fingerprint != account:
                raise ValueError("登录账号已切换，请重新连接。")
            try:
                publishers = {}
                for room, class_id in selected.items():
                    current = RoomBinding.objects.filter(bot__account_fingerprint=account, room_key=room,
                                                         active=True).first()
                    target = current.classroom_id if current else class_id
                    if target and ClassRole.objects.filter(classroom_id=target, bot__account_fingerprint=account).exclude(sender_key="").exists():
                        continue
                    members = [(m["contact_key"], m["nickname"]) for m in adapter.list_room_members(room)
                               if m["contact_key"] != account]
                    if not members:
                        raise ValueError(f"未取得「{available[room]}」的群成员，请刷新后重试。")
                    messages.put(("publisher", (available[room], members)))
                    while not stop.is_set():
                        try:
                            chosen = commands.get(timeout=0.5)
                            break
                        except Empty:
                            continue
                    if stop.is_set():
                        return
                    if not chosen or not set(chosen).issubset(dict(members)):
                        raise ValueError("请选择本群成员。")
                    publishers[room] = chosen
                if adapter.get_login_status().fingerprint != account:
                    raise ValueError("登录账号已切换，请重新连接。")
                bot, token, names = bind_selected(account, rooms(), selected, publishers)
            except (ValueError, Classroom.DoesNotExist) as exc:
                messages.put(("status", str(exc)))
                continue
            break
        if stop.is_set():
            return
        cfg = GatewayConfig(base_url=base, token=token, bot_key=bot, adapter_mode="wechatferry")
        adapter.bot_key = bot
        transport = Transport(base, token)
        journal = Journal(str(Path(state) / (bot + ".sqlite3")))
        runner = GatewayRunner(cfg, adapter, transport, journal)
        while not stop.is_set():
            if adapter.get_login_status().fingerprint != account:
                raise ValueError("微信已退出或切换账号，已停止同步。")
            if runner.tick_heartbeat() and not runner.paused:
                runner.recover_unfinished()
                runner.tick_events()
                runner.tick_commands()
                messages.put(("running", ("、".join(names), base + "/classes/")))
            else:
                messages.put(("status", "群绑定已保存，正在等待网关心跳确认。"))
            close_old_connections()
            stop.wait(3)
    except Exception as exc:
        messages.put(("error", f"{type(exc).__name__}：{exc}"))
    finally:
        if transport:
            transport.close()
        if journal:
            journal.close()

        if db_connections is not None:
            db_connections.close_all()
