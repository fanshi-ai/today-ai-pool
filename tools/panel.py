# -*- coding: utf-8 -*-
"""Today 多账号面板 —— 手动切号 + 状态一览。

设计原则：
  * 只做手动切换，不做自动轮换、不做自动监控。
  * 切换沿用 snapshot.py 的 switch 逻辑（先回存当前号，再写入目标号，全程不 signOut）。
  * 当前登录账号的额度自动从官方只读接口读取；其他账号显示最后一次读到的数值。
"""
import json
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import simpledialog, messagebox

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import snapshot as snap  # noqa: E402
import quota as quota_reader  # noqa: E402

ACCOUNTS = [("acc-01", "号1"), ("acc-02", "号2"), ("acc-03", "号3")]
DATA = os.path.join(snap.STORE, "accounts.json")

BG = "#f4f5f7"
CARD = "#ffffff"
TEXT = "#1f2328"
MUTED = "#6b7280"
ACCENT = "#2563eb"
OK = "#16a34a"
WARN = "#d97706"
DANGER = "#dc2626"
LINE = "#e6e8eb"

# 用量明细里各项的显示名（接口 key → 中文）
COMPONENTS = {
    "tasks": "高复杂度任务",
    "scheduled_tasks": "定时任务",
    "daily_brief": "每日简报",
    "memory_updates": "记忆更新",
    "cloud_computer": "云电脑",
    "chat": "日常对话",
    "chat.task.input": "任务",
    "today.briefEditor": "简报编辑",
    "recording.start": "录音",
}

FONT = "Microsoft YaHei UI"


def load_data():
    if os.path.isfile(DATA):
        try:
            return json.load(open(DATA, encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_data(d):
    os.makedirs(snap.STORE, exist_ok=True)
    with open(DATA, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


class Panel(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Today 多账号")
        self.configure(bg=BG)
        self.geometry("760x430")
        self.minsize(700, 400)
        self.buttons = []
        self.busy = False
        self.fetching = False
        self.rows = {}

        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=20, pady=(18, 6))
        tk.Label(head, text="Today 多账号", bg=BG, fg=TEXT,
                 font=(FONT, 15, "bold")).pack(side="left")
        tk.Button(head, text="刷新", command=self.refresh, relief="flat", bg=BG,
                  fg=ACCENT, activebackground=BG, font=(FONT, 9),
                  cursor="hand2", bd=0).pack(side="right")

        self.sub = tk.Label(self, bg=BG, fg=MUTED, font=(FONT, 9), anchor="w")
        self.sub.pack(fill="x", padx=21, pady=(0, 12))

        self.body = tk.Frame(self, bg=BG)
        self.body.pack(fill="both", expand=True, padx=16)

        self.status = tk.Label(self, text="", bg=BG, fg=MUTED, font=(FONT, 9),
                               anchor="w")
        self.status.pack(fill="x", padx=20, pady=(6, 12))

        self.build()
        self.refresh()

    # ---------- UI ----------
    def build(self):
        for w in self.body.winfo_children():
            w.destroy()
        self.rows = {}
        self.buttons = []
        for key, label in ACCOUNTS:
            card = tk.Frame(self.body, bg=CARD, highlightbackground=LINE,
                            highlightthickness=1)
            card.pack(fill="x", pady=5)

            dot = tk.Label(card, text="●", bg=CARD, fg=MUTED, font=(FONT, 13))
            dot.grid(row=0, column=0, rowspan=2, padx=(14, 8), pady=12)

            name = tk.Label(card, text=label, bg=CARD, fg=TEXT,
                            font=(FONT, 11, "bold"), anchor="w")
            name.grid(row=0, column=1, sticky="w", pady=(12, 0))

            state = tk.Label(card, text="", bg=CARD, fg=MUTED, font=(FONT, 8),
                             anchor="w")
            state.grid(row=1, column=1, sticky="w", pady=(0, 12))

            mid = tk.Frame(card, bg=CARD)
            mid.grid(row=0, column=2, rowspan=2, sticky="w", padx=(10, 0))

            quota = tk.Label(mid, text="", bg=CARD, fg=TEXT,
                             font=(FONT, 9, "bold"), anchor="w")
            quota.pack(anchor="w")

            meta = tk.Label(mid, text="", bg=CARD, fg=MUTED, font=(FONT, 8),
                            anchor="w", justify="left")
            meta.pack(anchor="w")

            locked = tk.Label(card, text="", bg=CARD, fg=WARN, font=(FONT, 8),
                              anchor="w", justify="left")
            locked.grid(row=0, column=3, rowspan=2, sticky="w", padx=(18, 0))

            card.columnconfigure(2, weight=1)

            btn = tk.Button(card, text="切到这个号", relief="flat", bd=0,
                            bg=ACCENT, fg="white", activebackground="#1d4ed8",
                            activeforeground="white", font=(FONT, 9),
                            cursor="hand2", padx=14, pady=5,
                            command=lambda k=key: self.do_switch(k))
            btn.grid(row=0, column=4, rowspan=2, padx=(16, 14), pady=12)
            self.buttons.append(btn)

            edit = tk.Button(card, text="记额度", relief="flat", bd=0, bg=CARD,
                             fg=MUTED, activebackground=CARD, font=(FONT, 8),
                             cursor="hand2",
                             command=lambda k=key: self.edit_quota(k))
            edit.grid(row=1, column=4, sticky="e", padx=(0, 16), pady=(0, 8))
            self.buttons.append(edit)

            self.rows[key] = {"card": card, "dot": dot, "state": state,
                              "quota": quota, "meta": meta, "locked": locked,
                              "btn": btn, "name": name}

    def refresh(self):
        data = load_data()
        active = snap.load_state().get("active")
        running = snap.client_running()

        self.sub.config(
            text="客户端：" + ("运行中" if running else "已退出")
            + "    当前账号：" + (dict(ACCOUNTS).get(active, "未识别"))
            + "    快照目录：" + snap.STORE)

        for key, label in ACCOUNTS:
            r = self.rows[key]
            info = data.get(key, {})
            has_snap = os.path.isfile(os.path.join(snap.STORE, key + ".snap"))
            is_active = (key == active)

            if is_active:
                r["dot"].config(fg=OK)
                r["state"].config(text="当前使用" + ("（客户端运行中）" if running else "（客户端未启动）"),
                                  fg=OK)
                r["btn"].config(text="当前", state="disabled", bg="#c7cdd6")
            elif has_snap:
                r["dot"].config(fg="#9aa4b2")
                r["state"].config(text="已有快照，可切换", fg=MUTED)
                r["btn"].config(text="切到这个号", state="normal", bg=ACCENT)
            else:
                r["dot"].config(fg="#cbd2da")
                r["state"].config(text="尚未采集快照", fg=MUTED)
                r["btn"].config(text="未采集", state="disabled", bg="#c7cdd6")

            q = info.get("quota")
            if q is None:
                r["quota"].config(text="额度 未知", fg=MUTED)
            else:
                color = DANGER if q <= 0 else (WARN if q < 30 else TEXT)
                r["quota"].config(text=f"额度 {q}%", fg=color)

            parts = []
            if info.get("plan"):
                parts.append(info["plan"])
            if info.get("resetAt"):
                parts.append("重置 " + info["resetAt"])
            det = info.get("detail") or []
            nz = [f"{t} {p}%" for t, p in det if (p or 0) > 0]
            if nz:
                parts.append("用量 " + " / ".join(nz))
            if info.get("note"):
                parts.append(info["note"])
            r["meta"].config(text="   ".join(parts) if parts else "点「记额度」补充")

            lk = info.get("locked") or []
            if lk:
                names = [COMPONENTS.get(x, x) for x in lk]
                r["locked"].config(text="被锁：" + " / ".join(names), fg=WARN)
            elif q == 0:
                r["locked"].config(text="被锁：任务 / 简报编辑 / 录音\n（普通聊天仍可用）", fg=WARN)
            else:
                r["locked"].config(text="", fg=WARN)

            for w in (r["card"], r["name"], r["quota"], r["meta"]):
                w.configure(bg=CARD)

        self.maybe_fetch_quota()

    # ---------- 额度自动读取 ----------
    def maybe_fetch_quota(self):
        """当前登录账号的额度自动读一次（60 秒内不重复）。只读，不改任何服务端数据。"""
        active = snap.load_state().get("active")
        if not active or self.fetching:
            return
        info = load_data().get(active, {})
        if time.time() - info.get("quotaFetchedAt", 0) < 60:
            return
        self.fetching = True

        def work():
            r = quota_reader.read_quota(None)
            self.after(0, lambda: self.done_quota(active, r))

        threading.Thread(target=work, daemon=True).start()

    def done_quota(self, key, r):
        self.fetching = False
        if not r.get("ok"):
            self.say("额度读取失败：" + str(r.get("error")), WARN)
            return
        data = load_data()
        info = data.get(key, {})
        info["quota"] = r.get("remainingPercent")
        info["plan"] = r.get("plan")
        reset = r.get("resetAt") or ""
        if reset:
            info["resetAt"] = reset.replace("T", " ")[:16] + " UTC"
        info["locked"] = [
            it["key"] for it in r.get("items", [])
            if (it.get("usedPercent") or 0) >= 100
        ]
        info["detail"] = [
            [it.get("title") or it.get("key"), it.get("usedPercent")]
            for it in r.get("items", [])
        ]
        info["quotaFetchedAt"] = time.time()
        data[key] = info
        save_data(data)
        self.refresh()
        self.say(f"额度已更新：剩余 {r.get('remainingPercent')}%（"
                 + (r.get("subtitle") or "") + "）", OK)

    # ---------- actions ----------
    def say(self, msg, color=MUTED):
        self.status.config(text=msg, fg=color)

    def set_busy(self, busy):
        self.busy = busy
        for b in self.buttons:
            b.configure(state="disabled" if busy else "normal")

    def do_switch(self, key):
        if self.busy:
            return
        active = snap.load_state().get("active")
        if key == active:
            self.say("已经在这个号上了。")
            return
        label = dict(ACCOUNTS)[key]
        self.set_busy(True)
        self.say(f"正在切到{label}：关闭客户端 → 回存当前号 → 写入{label} → 启动 ...", ACCENT)

        def work():
            err = None
            try:
                rc = snap.cmd_switch(key)
                if rc != 0:
                    err = f"切换失败（返回码 {rc}）"
            except Exception as e:  # noqa: BLE001
                err = f"切换异常：{e}"
            self.after(0, lambda: self.done_switch(key, label, err))

        threading.Thread(target=work, daemon=True).start()

    def done_switch(self, key, label, err):
        self.set_busy(False)
        if err:
            self.say(err + "  详情见命令行。", DANGER)
        else:
            self.say(f"已切到{label}，客户端正在启动。", OK)
        self.refresh()

    def edit_quota(self, key):
        label = dict(ACCOUNTS)[key]
        data = load_data()
        info = data.get(key, {})

        cur = info.get("quota")
        val = simpledialog.askinteger(
            f"{label} 额度",
            f"{label} 当前额度百分比（0-100，看网页用量页）\n留空取消：",
            parent=self, initialvalue=(cur if cur is not None else 100),
            minvalue=0, maxvalue=100)
        if val is None:
            return
        reset = simpledialog.askstring(
            f"{label} 重置时间",
            "重置时间（例：12-13 17:34，可留空）：",
            parent=self, initialvalue=info.get("resetAt", ""))
        if reset is None:
            reset = info.get("resetAt", "")

        info["quota"] = val
        info["resetAt"] = reset.strip()
        if val == 0:
            info["locked"] = ["chat.task.input", "today.briefEditor", "recording.start"]
        else:
            info["locked"] = []
        data[key] = info
        save_data(data)
        self.refresh()
        self.say(f"{label} 额度已记录为 {val}%。", OK)


if __name__ == "__main__":
    # 无窗口模式：pythonw panel.py --switch acc-01
    # 给外部启动器（DawnLauncher 等）调用，不弹控制台、不显示面板
    if len(sys.argv) >= 3 and sys.argv[1] == "--switch":
        target = sys.argv[2]
        try:
            rc = snap.cmd_switch(target)
        except Exception as e:  # noqa: BLE001
            rc = 99
            err = str(e)
            messagebox.showerror("切换失败", err)
        if rc != 0 and rc != 99:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror(
                "切换失败",
                f"切换到 {target} 失败（返回码 {rc}）。\n"
                "常见原因：客户端没退干净，或该账号还没有快照。")
            root.destroy()
        sys.exit(0 if rc == 0 else rc)

    Panel().mainloop()
