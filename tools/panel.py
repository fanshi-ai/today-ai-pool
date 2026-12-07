# -*- coding: utf-8 -*-
"""Today 多账号面板 —— 手动切号 + 状态一览。

设计原则：
  * 只做手动切换，不做自动轮换、不做自动监控。
  * 切换沿用 snapshot.py 的 switch 逻辑（先回存当前号，再写入目标号，全程不 signOut）。
  * 当前登录账号的额度自动从官方只读接口读取；其他账号显示最后一次读到的数值。
  * 深色主题，与 Flow Launcher 观感一致。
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


def _discover_accounts():
    """按快照目录自动发现账号，新增 acc-04 后重启面板即可出现，无需改代码。"""
    names = []
    try:
        for f in os.listdir(snap.STORE):
            if not f.endswith(".snap"):
                continue
            stem = f[:-5]
            if stem.startswith(("_auto", "_unknown")):
                continue
            names.append(stem)
    except Exception:
        pass
    if not names:
        return [("acc-01", "号1"), ("acc-02", "号2"), ("acc-03", "号3")]
    names.sort()
    out = []
    for n in names:
        tail = n.split("-")[-1]
        label = "号" + str(int(tail)) if tail.isdigit() else n
        out.append((n, label))
    return out


ACCOUNTS = _discover_accounts()
DATA = os.path.join(snap.STORE, "accounts.json")

# 深色配色
BG = "#16181d"
CARD = "#21252d"
CARD_LINE = "#2e333d"
TEXT = "#e9ecf1"
MUTED = "#8d97a6"
DIM = "#5d6675"
ACCENT = "#3b82f6"
ACCENT_DARK = "#2563eb"
OK = "#34d399"
WARN = "#fbbf24"
DANGER = "#f87171"
TRACK = "#2b313b"

FONT = "Microsoft YaHei UI"

# 用量明细里各项的显示名（接口 key → 中文）
COMPONENTS = {
    "tasks": "任务",
    "scheduled_tasks": "定时任务",
    "daily_brief": "每日简报",
    "memory_updates": "记忆更新",
}

# HAR 实测被锁的组件（0% 额度时仍可用普通聊天）
COMPONENTS.update({
    "chat.task.input": "任务",
    "today.briefEditor": "简报编辑",
    "recording.start": "录音",
})

# 用量明细的中文名：接口返回的 key 和 title 都是英文，两种都兜一下
COMPONENTS.update({
    "complex_tasks": "任务",
    "scheduled_tasks": "定时",
    "daily_brief": "简报",
    "memory_updates": "记忆",
    "cloud_computer": "云电脑",
})
TITLE_CN = {
    "Complex tasks": "任务",
    "高复杂度任务": "任务",
    "Scheduled Tasks": "定时",
    "Daily Brief": "简报",
    "Memory Updates": "记忆",
    "Cloud Computer": "云电脑",
}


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
        self.geometry("820x560")
        self.minsize(760, 460)
        self.buttons = []
        self.busy = False
        self.fetching = False
        self.fetch_started = 0.0
        self.force_quota = False
        self.rows = {}

        # 顶部标题栏
        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=22, pady=(18, 2))
        tk.Label(head, text="Today 多账号", bg=BG, fg=TEXT,
                 font=(FONT, 16, "bold")).pack(side="left")
        self.refresh_btn = tk.Button(
            head, text="刷新", command=self.manual_refresh, relief="flat", bd=0,
            bg=CARD, fg=TEXT, activebackground=CARD_LINE, activeforeground=TEXT,
            font=(FONT, 9), cursor="hand2", padx=12, pady=3)
        self.refresh_btn.pack(side="right")

        self.sub = tk.Label(self, bg=BG, fg=MUTED, font=(FONT, 9), anchor="w")
        self.sub.pack(fill="x", padx=23, pady=(6, 14))

        # 卡片区（不 expand：高度贴着内容走，底部不留一大片空白）
        self.body = tk.Frame(self, bg=BG)
        self.body.pack(fill="x", padx=18)

        # 底部状态栏
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=22, pady=(8, 12))
        self.status = tk.Label(bar, text="", bg=BG, fg=MUTED,
                               font=(FONT, 9), anchor="w")
        self.status.pack(side="left", fill="x", expand=True)

        self.build()
        self.refresh()
        self.update_idletasks()
        self.geometry(f"880x{self.winfo_reqheight()}")

    # ---------- UI ----------
    def build(self):
        for w in self.body.winfo_children():
            w.destroy()
        self.rows = {}
        self.buttons = [self.refresh_btn]

        for key, label in ACCOUNTS:
            card = tk.Frame(self.body, bg=CARD, highlightbackground=CARD_LINE,
                            highlightthickness=1)
            card.pack(fill="x", pady=6)
            card.columnconfigure(2, weight=1)

            # 左：状态点 + 名字 + 状态
            dot = tk.Label(card, text="●", bg=CARD, fg=DIM, font=(FONT, 14))
            dot.grid(row=0, column=0, rowspan=2, padx=(18, 12), pady=(16, 16))

            name = tk.Label(card, text=label, bg=CARD, fg=TEXT,
                            font=(FONT, 11, "bold"), anchor="w", width=6)
            name.grid(row=0, column=1, sticky="w", pady=(16, 0))

            state = tk.Label(card, text="", bg=CARD, fg=MUTED,
                             font=(FONT, 8), anchor="w", width=6)
            state.grid(row=1, column=1, sticky="w", pady=(2, 16))

            # 中：额度 + 进度条 + 元信息
            mid = tk.Frame(card, bg=CARD)
            mid.grid(row=0, column=2, rowspan=2, sticky="we", padx=(6, 12), pady=14)

            top = tk.Frame(mid, bg=CARD)
            top.pack(fill="x", anchor="w")
            quota = tk.Label(top, text="", bg=CARD, fg=TEXT,
                             font=(FONT, 13, "bold"))
            quota.pack(side="left")
            unit = tk.Label(top, text="", bg=CARD, fg=MUTED, font=(FONT, 8))
            unit.pack(side="left", padx=(4, 0))

            bar_cv = tk.Canvas(mid, width=200, height=5, bg=CARD,
                               highlightthickness=0, bd=0)
            bar_cv.pack(anchor="w", pady=(7, 6))

            meta = tk.Label(mid, text="", bg=CARD, fg=DIM, font=(FONT, 8),
                            anchor="w", justify="left")
            meta.pack(anchor="w")

            locked = tk.Label(mid, text="", bg=CARD, fg=WARN, font=(FONT, 8),
                              anchor="w", justify="left", wraplength=420)
            locked.pack(anchor="w", pady=(4, 0))

            # 右：操作区（固定宽高，两个按钮等宽，不和卡片边缘打架）
            act = tk.Frame(card, bg=CARD, width=104, height=68)
            act.grid(row=0, column=3, rowspan=2, sticky="e", padx=(0, 18), pady=12)
            act.pack_propagate(False)
            card.columnconfigure(3, minsize=112)

            btn = tk.Button(act, text="切到这个号", relief="flat", bd=0,
                            bg=ACCENT, fg="white", activebackground=ACCENT_DARK,
                            activeforeground="white", font=(FONT, 9),
                            cursor="hand2", padx=8, pady=6,
                            command=lambda k=key: self.do_switch(k))
            btn.pack(fill="x")

            edit = tk.Button(act, text="手动填额度", relief="flat", bd=0, bg=CARD,
                             fg=MUTED, activebackground=CARD, activeforeground=TEXT,
                             font=(FONT, 8), cursor="hand2",
                             command=lambda k=key: self.edit_quota(k))
            edit.pack(fill="x", pady=(4, 0), padx=1)

            self.buttons += [btn, edit]
            self.rows[key] = {"card": card, "dot": dot, "state": state,
                              "quota": quota, "unit": unit, "meta": meta,
                              "locked": locked, "btn": btn, "name": name,
                              "bar": bar_cv}

    def _draw_bar(self, cv, pct):
        """用两段矩形画进度条，比 ttk.Progressbar 更贴合深色。"""
        cv.delete("all")
        w = int(cv.cget("width"))
        cv.create_rectangle(0, 0, w, 5, fill=TRACK, width=0)
        if pct is None:
            return
        pct = max(0, min(100, pct))
        if pct <= 0:
            return
        color = DANGER if pct <= 0 else (WARN if pct < 30 else ACCENT)
        cv.create_rectangle(0, 0, max(3, int(w * pct / 100)), 5,
                            fill=color, width=0)

    def refresh(self):
        data = load_data()
        active = snap.load_state().get("active")
        running = snap.client_running()

        self.sub.config(
            text="客户端 " + ("运行中" if running else "已退出")
            + "    ·    当前 " + dict(ACCOUNTS).get(active, "未识别")
            + "    ·    快照 " + str(len(ACCOUNTS)) + " 个")

        for key, label in ACCOUNTS:
            r = self.rows[key]
            info = data.get(key, {})
            has_snap = os.path.isfile(os.path.join(snap.STORE, key + ".snap"))
            is_active = (key == active)

            if is_active:
                r["dot"].config(fg=OK)
                r["state"].config(text="当前" + ("在线" if running else "未启动"),
                                  fg=OK)
                r["btn"].config(text="当前", state="disabled",
                                bg=CARD_LINE, fg=MUTED,
                                disabledforeground=MUTED)
            elif has_snap:
                r["dot"].config(fg=DIM)
                r["state"].config(text="可切换", fg=MUTED)
                r["btn"].config(text="切到这个号", state="normal",
                                bg=ACCENT, fg="white")
            else:
                r["dot"].config(fg=TRACK)
                r["state"].config(text="无快照", fg=DIM)
                r["btn"].config(text="未采集", state="disabled",
                                bg=CARD_LINE, fg=MUTED,
                                disabledforeground=MUTED)

            q = info.get("quota")
            if q is None:
                r["quota"].config(text="—", fg=DIM)
                r["unit"].config(text="额度未知")
            else:
                color = DANGER if q <= 0 else (WARN if q < 30 else TEXT)
                r["quota"].config(text=f"{q}%", fg=color)
                r["unit"].config(text="剩余额度")
            self._draw_bar(r["bar"], q)

            parts = []
            if info.get("plan"):
                parts.append(info["plan"])
            if info.get("resetAt"):
                parts.append("重置 " + info["resetAt"])
            det = info.get("detail") or []
            nz = sorted([(TITLE_CN.get(t, COMPONENTS.get(t, t)), p)
                         for t, p in det if (p or 0) > 0],
                        key=lambda x: (x[1] or 0), reverse=True)[:2]
            if nz:
                parts.append("用量 " + " · ".join(f"{t} {p}%" for t, p in nz))
            if info.get("note"):
                parts.append(info["note"])
            line = "    ".join(parts) if parts else "点「手动填额度」补充"
            if len(line) > 62:
                line = line[:61] + "…"
            r["meta"].config(text=line)

            lk = info.get("locked") or []
            if lk:
                names = [COMPONENTS.get(x, x) for x in lk]
                r["locked"].config(text="被锁 " + " / ".join(names), fg=WARN)
            elif q == 0:
                r["locked"].config(text="被锁 任务 · 简报 · 录音（聊天仍可用）", fg=WARN)
            else:
                r["locked"].config(text="", fg=WARN)

        self.maybe_fetch_quota()

    # ---------- 额度自动读取 ----------
    def manual_refresh(self):
        """点「刷新」= 强制重读，不受 60 秒冷却限制（失败后要能立刻再试）。"""
        self.force_quota = True
        self.say("正在刷新 ...", ACCENT)
        self.refresh()

    def maybe_fetch_quota(self):
        """当前登录账号的额度自动读一次（60 秒内不重复）。只读，不改任何服务端数据。"""
        active = snap.load_state().get("active")
        if not active:
            return

        # 看门狗：线程若因不可预期原因挂住，超 45 秒就当它已经结束，避免刷新能力被永久锁死
        if self.fetching and time.time() - self.fetch_started > 45:
            self.fetching = False

        if self.fetching:
            return

        force = self.force_quota
        self.force_quota = False
        info = load_data().get(active, {})
        if not force and time.time() - info.get("quotaFetchedAt", 0) < 60:
            return
        self.fetching = True
        self.fetch_started = time.time()

        def work():
            r = None
            try:
                r = quota_reader.read_quota(None)
            except Exception as e:  # noqa: BLE001
                r = {"ok": False, "kind": "crash",
                     "error": f"读取异常（{type(e).__name__}: {e}）"}
            finally:
                if not isinstance(r, dict):
                    r = {"ok": False, "kind": "crash", "error": "读取异常（无返回）"}
                try:
                    self.after(0, lambda: self.done_quota(active, r))
                except Exception:  # 窗口已销毁等：至少把锁放开
                    self.fetching = False

        threading.Thread(target=work, daemon=True).start()

    def done_quota(self, key, r):
        # 无论成功失败都复位，否则面板再也刷不了额度
        self.fetching = False
        self.force_quota = False

        if not r.get("ok"):
            # 失败不动旧数据，只把「最后成功时间」报出来
            info = load_data().get(key, {})
            last = info.get("quotaFetchedAt")
            ago = ""
            if last:
                mins = int((time.time() - last) // 60)
                ago = "｜上次成功 " + ("刚刚" if mins < 1 else f"{mins} 分钟前")
            self.say("额度读取失败：" + str(r.get("error") or "未知原因") + ago
                     + "（已保留上次数据，点刷新可重试）", WARN)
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
            [COMPONENTS.get(it.get("key"))
             or TITLE_CN.get(it.get("title"))
             or it.get("title") or it.get("key"),
             it.get("usedPercent")]
            for it in r.get("items", [])
        ]
        info["quotaFetchedAt"] = time.time()
        data[key] = info
        save_data(data)
        self.refresh()
        note = r.get("subtitle") or ""
        for en, cn in (("Limit reached", "额度已用尽"), ("Resets", "重置")):
            note = note.replace(en, cn)
        note = note.replace(", ", "，").strip(" .")
        self.say(f"额度已更新：剩余 {r.get('remainingPercent')}%"
                 + (f"（{note}）" if note else ""), OK)

    # ---------- actions ----------
    def say(self, msg, color=MUTED):
        self.status.config(text=msg, fg=color)

    def set_busy(self, busy):
        self.busy = busy
        for b in self.buttons:
            try:
                b.configure(state="disabled" if busy else "normal")
            except tk.TclError:
                pass

    def do_switch(self, key):
        if self.busy:
            return
        active = snap.load_state().get("active")
        if key == active:
            if snap.client_running():
                self.say("已经在这个号上了，客户端正在运行。")
                return
            # 客户端没开时不能直接 return：用户点了没反应，看起来就像闪退
            key_label = dict(ACCOUNTS)[key]
            self.set_busy(True)
            self.say(f"已在这个号上，但客户端没开，正在启动{key_label} ...", ACCENT)

            def boot():
                err = None
                try:
                    if snap.cmd_switch(key) != 0:
                        err = "客户端启动失败"
                except Exception as e:  # noqa: BLE001
                    err = f"启动异常：{e}"
                self.after(0, lambda: self.done_switch(key, key_label, err))

            threading.Thread(target=boot, daemon=True).start()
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


def _enable_dpi_awareness():
    """声明 DPI 感知，否则在 125%/150% 缩放下整个界面会被系统拉伸成糊的。"""
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # 系统级
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _log_exception(exc_type, exc, tb):
    """pythonw 没有控制台，异常必须落盘，否则表现就是"窗口一闪就没了"。"""
    import traceback
    try:
        d = os.path.join(os.path.dirname(snap.STORE), "logs")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "panel-error.log"), "a", encoding="utf-8") as f:
            f.write("\n===== " + time.strftime("%Y-%m-%d %H:%M:%S") + " =====\n")
            traceback.print_exception(exc_type, exc, tb, file=f)
    except Exception:
        pass


sys.excepthook = _log_exception

_MUTEX = None


def _already_running():
    """单实例：重复双击只把已有窗口唤到前台，不再叠一堆窗口。"""
    global _MUTEX
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        _MUTEX = k32.CreateMutexW(None, False, "Local\\TodayProfiles-Panel")
        return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return False


def _focus_existing():
    try:
        import ctypes
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        hwnd = u32.FindWindowW(None, "Today 多账号")
        if hwnd:
            u32.ShowWindow(hwnd, 9)  # SW_RESTORE
            u32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        pass
    return False


if __name__ == "__main__":
    # 无窗口模式：pythonw panel.py --switch acc-01
    # 给外部启动器（Flow Launcher 等）调用，不弹控制台、不显示面板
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

    _enable_dpi_awareness()
    if _already_running():
        _focus_existing()
        sys.exit(0)
    Panel().mainloop()
