"""班务助手 Windows 登录与群绑定窗口。"""
import multiprocessing as mp
import os
import subprocess
import sys
import tkinter as tk
import webbrowser
from pathlib import Path
from queue import Empty
from tkinter import messagebox, ttk

from binding_runtime import desktop_worker


def open_wechat():
    finder = Path(__file__).with_name("find_weixin.ps1")
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", finder.read_text(encoding="utf-8-sig")],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8", check=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if result.stdout.strip():
            os.startfile(result.stdout.strip())
            return
    except (OSError, subprocess.SubprocessError) as exc:
        messagebox.showerror("微信登录", f"未能打开微信，请从开始菜单打开新版微信。\n{exc}")
        return
    messagebox.showinfo("微信登录", "未找到 Windows 微信 4.x 或更高版本。请安装新版微信，或先打开已安装的新版，再点此按钮。")


class Window:
    def __init__(self, root, state):
        self.root, self.state = root, state
        root.title("班务助手 · 微信绑定")
        root.geometry("680x550")
        self.frame = ttk.Frame(root, padding=24)
        self.frame.pack(fill="both", expand=True)
        ttk.Label(self.frame, text="微信班级群绑定", font=("Microsoft YaHei UI", 18)).pack(anchor="w")
        self.status = tk.StringVar(value="正在连接本机微信…")
        ttk.Label(self.frame, textvariable=self.status, wraplength=610).pack(anchor="w", pady=10)
        self.tools = ttk.Frame(self.frame)
        self.tools.pack(fill="x")
        ttk.Button(self.tools, text="打开微信登录", command=open_wechat).pack(side="left")
        ttk.Button(self.tools, text="重新连接", command=self.start).pack(side="left", padx=8)
        self.panel = ttk.Frame(self.frame)
        self.panel.pack(fill="both", expand=True, pady=12)
        self.process = None
        self.last_link = None
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.start()
        root.after(250, self.poll)

    def stop(self):
        if self.process:
            self.stop_event.set()
            self.process.join(1.2)
            if self.process.is_alive():
                self.process.terminate()
                self.process.join()
            self.process = None

    def reset_panel(self):
        for widget in self.panel.winfo_children():
            widget.destroy()
        self.last_link = None

    def start(self):
        self.stop()
        self.reset_panel()
        self.status.set("正在连接本机微信…")
        self.messages, self.commands, self.stop_event = mp.Queue(), mp.Queue(), mp.Event()
        self.process = mp.Process(target=desktop_worker,
                                  args=(self.state, self.messages, self.commands, self.stop_event))
        self.process.start()
        self.reported_error = False

    def poll(self):
        try:
            while True:
                kind, data = self.messages.get_nowait()
                if kind in ("status", "error"):
                    self.status.set(data)
                    self.reported_error = kind == "error"
                elif kind == "qr":
                    self.show_qr(data)
                elif kind == "groups":
                    self.show_groups(*data)
                elif kind == "publisher":
                    self.show_publishers(*data)
                elif kind == "running":
                    names, url = data
                    self.status.set("同步运行中 · " + names + "。保持此窗口打开。")
                    if self.last_link != url:
                        self.reset_panel()
                        self.last_link = url
                        ttk.Button(self.panel, text="打开班务后台",
                                   command=lambda link=url: webbrowser.open(link)).pack(anchor="w")
        except Empty:
            pass
        if self.process and self.process.exitcode is not None and not self.reported_error:
            self.status.set("微信连接已结束。请核对客户端与本机接入服务后点击重新连接。")
        self.root.after(250, self.poll)

    def show_publishers(self, room, members):
        self.reset_panel()
        self.status.set(f"请选择可以在「{room}」发布通知的老师或班委。按 Ctrl 可多选。")
        choices = tk.Listbox(self.panel, selectmode="extended")
        choices.pack(fill="both", expand=True)
        for key, name in members:
            choices.insert("end", f"{name}（{key}）")

        def confirm():
            selected = [members[i][0] for i in choices.curselection()]
            if selected:
                self.commands.put(selected)
                self.reset_panel()
                self.status.set("正在保存授权…")

        ttk.Button(self.panel, text="确认授权发布人", command=confirm).pack(anchor="e")

    def show_qr(self, url):
        import qrcode

        self.reset_panel()
        qr = qrcode.QRCode(border=4)
        qr.add_data(url)
        matrix = qr.get_matrix()
        size = 4 * len(matrix)
        canvas = tk.Canvas(self.panel, width=size, height=size, bg="white", highlightthickness=0)
        canvas.pack(anchor="w")
        for y, row in enumerate(matrix):
            for x, filled in enumerate(row):
                if filled:
                    canvas.create_rectangle(x*4, y*4, x*4+4, y*4+4, fill="black", outline="")

    def show_groups(self, rooms, linked, classes):
        self.reset_panel()
        self.status.set("已登录。已绑定群和唯一同名班级已预选；按 Ctrl 多选。此次操作可新增绑定，解绑请到后台。")
        group_list = ttk.Treeview(self.panel, columns=("group", "class"), show="headings", selectmode="extended")
        group_list.heading("group", text="微信群")
        group_list.heading("class", text="关联班级")
        group_list.pack(fill="both", expand=True)
        target_ids = {}
        suggested = []
        for key, name in sorted(rooms.items(), key=lambda item: item[1]):
            matches = [(cid, prefix) for cid, title, prefix in classes if title == name]
            label = linked.get(key, "新建同名班级")
            if key not in linked and len(matches) == 1 and list(rooms.values()).count(name) == 1:
                cid, prefix = matches[0]
                target_ids[key] = cid
                label = f"{name}（{prefix}）"
                suggested.append(key)
            group_list.insert("", "end", iid=key, values=(name, label))
        group_list.selection_set([key for key in linked if key in rooms] + suggested)
        self.class_choice = ttk.Combobox(self.panel, state="readonly",
            values=["新建同名班级"] + [f"{name}（{prefix}）" for _, name, prefix in classes])
        self.class_choice.current(0)
        self.class_choice.pack(fill="x", pady=(10, 4))
        def assign():
            index = self.class_choice.current()
            for key in group_list.selection():
                if key in linked:
                    continue
                target_ids[key] = classes[index-1][0] if index else None
                group_list.set(key, "class", self.class_choice.get())
        buttons = ttk.Frame(self.panel)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="应用班级到选中群", command=assign).pack(side="left")
        ttk.Button(buttons, text="刷新群列表", command=lambda: self.commands.put(None)).pack(side="left", padx=6)
        def submit():
            keys = group_list.selection()
            if not keys:
                messagebox.showinfo("选择群聊", "请选择至少一个群。按 Ctrl 可选择多个。")
                return
            self.commands.put({key: target_ids.get(key) for key in keys})
            self.reset_panel()
            self.status.set("正在保存绑定并连接后台…")
        ttk.Button(buttons, text="绑定并启动", command=submit).pack(side="right")

    def close(self):
        self.stop()
        self.root.destroy()


if __name__ == "__main__":
    import msvcrt

    state = Path(sys.argv[1])
    lock = (state / "binding.lock").open("a+b")
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        messagebox.showinfo("班务助手", "绑定向导已打开，请切换到已有窗口。")
        sys.exit()
    root = tk.Tk()
    window = Window(root, state)
    root.mainloop()

