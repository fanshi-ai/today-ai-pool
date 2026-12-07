# -*- coding: utf-8 -*-
"""生成 Today 多账号的启动入口（桌面 bat + 开始菜单快捷方式）。

设计：
  * 账号列表按 C:\\TodayProfiles\\snapshots\\*.snap 自动发现，加号只需再跑一次本脚本。
  * 桌面保留 切到号N.bat（可双击、可给任何启动器调用）。
  * 开始菜单生成 Today-切到号N.lnk / Today-面板.lnk，供 Flow Launcher 的 Program 插件索引。
  * 不碰 snapshot.py / panel.py / 凭证快照。
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import snapshot as snap  # noqa: E402


def _python(exe_name="python.exe"):
    """优先用当前解释器，其次 PATH，最后常见安装位置。避免写死用户名。"""
    cand = os.path.join(os.path.dirname(sys.executable), exe_name)
    if os.path.isfile(cand):
        return cand
    found = shutil.which(exe_name)
    if found:
        return found
    return exe_name


PY = _python("python.exe")
PYW = _python("pythonw.exe")
DESKTOP = os.path.join(os.environ["USERPROFILE"], "Desktop")
STARTMENU = os.path.join(os.environ["APPDATA"],
                         r"Microsoft\Windows\Start Menu\Programs")
ICONS = os.path.join(os.path.dirname(HERE), "icons")

BAT_TPL = """@echo off
setlocal
title Today / {label}
"{py}" "{tools}\\snapshot.py" switch {name}
if errorlevel 1 goto fail
timeout /t 1 >nul
exit /b 0

:fail
echo.
echo [X] 切换失败，请把上面的文字截图给 WorkBuddy。
pause >nul
exit /b 1
"""

PANEL_BAT = """@echo off
start "" "{pyw}" "{tools}\\panel.py"
exit
"""


def discover():
    """返回 [(snapshot_name, 显示号)], 跳过自动备份。"""
    out = []
    try:
        for f in os.listdir(snap.STORE):
            if not f.endswith(".snap"):
                continue
            stem = f[:-5]
            if stem.startswith(("_auto", "_unknown")):
                continue
            out.append(stem)
    except FileNotFoundError:
        pass
    out.sort()
    res = []
    for name in out:
        tail = name.split("-")[-1]
        label = "号" + str(int(tail)) if tail.isdigit() else name
        res.append((name, label))
    return res


def write_bat(path, text):
    """cmd 只认 GBK + CRLF，存错就是一堆乱码和空变量。"""
    data = text.replace("\r\n", "\n").replace("\n", "\r\n").encode("gbk", "replace")
    with open(path, "wb") as f:
        f.write(data)
    return path


def ensure_icon(name, index):
    """给每个号一个独立图标；没有就现画一个（蓝→紫→青→橙 轮转）。"""
    os.makedirs(ICONS, exist_ok=True)
    path = os.path.join(ICONS, name + ".ico")
    if os.path.isfile(path):
        return path
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return None
    palette = [("#2563eb", "#1d4ed8"), ("#7c3aed", "#6d28d9"),
               ("#0d9488", "#0f766e"), ("#ea580c", "#c2410c"),
               ("#db2777", "#be185d"), ("#0891b2", "#0e7490")]
    top, bottom = palette[index % len(palette)]
    S = 256
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([8, 8, S - 8, S - 8], radius=58, fill=255)
    grad = Image.new("RGB", (1, S))
    t = tuple(int(top[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(bottom[i:i + 2], 16) for i in (1, 3, 5))
    for y in range(S):
        k = y / (S - 1)
        grad.putpixel((0, y), tuple(int(t[j] + (b[j] - t[j]) * k) for j in range(3)))
    img.paste(grad.resize((S, S)), (0, 0), mask)
    d = ImageDraw.Draw(img)
    txt = name.split("-")[-1].lstrip("0") or name
    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\msyhbd.ttc", 150)
    except Exception:
        font = ImageFont.load_default()
    box = d.textbbox((0, 0), txt, font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    d.text(((S - w) / 2 - box[0], (S - h) / 2 - box[1] - 6), txt, font=font, fill="white")
    img.save(path, sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    return path


def make_lnk(lnk_path, target, args="", workdir="", icon=None, desc=""):
    import win32com.client
    shell = win32com.client.Dispatch("WScript.Shell")
    lnk = shell.CreateShortcut(lnk_path)
    lnk.TargetPath = target
    lnk.Arguments = args
    lnk.WorkingDirectory = workdir or os.path.dirname(target)
    lnk.Description = desc
    if icon and os.path.isfile(icon):
        lnk.IconLocation = icon + ",0"
    lnk.WindowStyle = 7  # 最小化，避免切号时黑窗抢占视线
    lnk.Save()
    return lnk_path


def main():
    os.makedirs(STARTMENU, exist_ok=True)
    accounts = discover()
    if not accounts:
        print("✗ 没找到任何快照，先跑 snapshot.py save")
        return 1

    print(f"发现 {len(accounts)} 个账号：{[a[1] for a in accounts]}\n")

    for i, (name, label) in enumerate(accounts, 1):
        bat = write_bat(os.path.join(DESKTOP, f"切到{label}.bat"),
                        BAT_TPL.format(py=PY, tools=HERE, name=name, label=label))
        icon = ensure_icon(name, i - 1)
        lnk = make_lnk(
            os.path.join(STARTMENU, f"Today-切到{label}.lnk"),
            target=bat, workdir=DESKTOP, icon=icon,
            desc=f"Today 切到{label}（{name}）")
        print(f"  ✓ {os.path.basename(bat)}   →  {os.path.basename(lnk)}")

    panel_bat = write_bat(os.path.join(DESKTOP, "Today-面板.bat"),
                          PANEL_BAT.format(pyw=PYW, tools=HERE))
    panel_lnk = make_lnk(
        os.path.join(STARTMENU, "Today-面板.lnk"),
        target=panel_bat, workdir=DESKTOP,
        icon=os.path.join(HERE, "..", "icons", "panel.ico")
        if os.path.isfile(os.path.join(HERE, "..", "icons", "panel.ico")) else None,
        desc="Today 多账号状态面板")
    print(f"  ✓ {os.path.basename(panel_bat)}   →  {os.path.basename(panel_lnk)}")

    print("\n开始菜单目录：" + STARTMENU)
    return 0


if __name__ == "__main__":
    sys.exit(main())
