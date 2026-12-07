# -*- coding: utf-8 -*-
"""生成 Today 多账号的启动入口（脚本 bat + 桌面/开始菜单快捷方式）。

设计：
  * 账号列表按 C:\\TodayProfiles\\snapshots\\*.snap 自动发现，加号只需再跑一次本脚本。
  * bat 放在 launchers\\ 下（不放桌面，避免桌面一堆齿轮图标）。
  * 桌面和开始菜单各生成一份带图标的 .lnk，供双击 / Flow Launcher 索引。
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
BATDIR = os.path.join(os.path.dirname(HERE), "launchers")

BAT_TPL = """@echo off
setlocal
title Today / {label}
"{py}" "{tools}\\snapshot.py" switch {name}
if errorlevel 1 goto fail
echo.
echo 完成，窗口会自动关闭。
timeout /t 2 >nul
exit /b 0

:fail
echo.
echo [X] 切换失败，上面的原因是定位线索，可截图发 issue。
echo     日志：C:\\TodayProfiles\\logs\\switch.log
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


def bat_name_for(name, index):
    """bat 用纯 ASCII 文件名（switch-01.bat）。

    中文文件名会让快捷方式里存成 8.3 短名（如 10BBA~1.BAT），
    一旦 bat 重建、短名换号，桌面图标就会指向不存在的文件。
    """
    tail = name.split("-")[-1]
    safe = "".join(ch for ch in tail if ch.isascii() and (ch.isalnum() or ch in "-_"))
    return f"switch-{safe or index:0>2}.bat"


def main():
    os.makedirs(STARTMENU, exist_ok=True)
    os.makedirs(BATDIR, exist_ok=True)
    accounts = discover()
    if not accounts:
        print("✗ 没找到任何快照，先跑 snapshot.py save")
        return 1

    print(f"发现 {len(accounts)} 个账号：{[a[1] for a in accounts]}\n")

    for i, (name, label) in enumerate(accounts, 1):
        bat = write_bat(os.path.join(BATDIR, bat_name_for(name, i)),
                        BAT_TPL.format(py=PY, tools=HERE, name=name, label=label))
        icon = ensure_icon(name, i - 1)
        desc = f"Today 切到{label}（{name}）"
        make_lnk(os.path.join(STARTMENU, f"Today-切到{label}.lnk"),
                 target=bat, workdir=BATDIR, icon=icon, desc=desc)
        make_lnk(os.path.join(DESKTOP, f"Today-切到{label}.lnk"),
                 target=bat, workdir=BATDIR, icon=icon, desc=desc)
        print(f"  ✓ {os.path.basename(bat)} → 桌面 + 开始菜单 Today-切到{label}.lnk")

    panel_bat = write_bat(os.path.join(BATDIR, "panel.bat"),
                          PANEL_BAT.format(pyw=PYW, tools=HERE))
    panel_ico = os.path.join(ICONS, "panel.ico")
    panel_ico = panel_ico if os.path.isfile(panel_ico) else None
    for d in (STARTMENU, DESKTOP):
        make_lnk(os.path.join(d, "Today-面板.lnk"),
                 target=panel_bat, workdir=BATDIR, icon=panel_ico,
                 desc="Today 多账号状态面板")
    print(f"  ✓ {os.path.basename(panel_bat)} → 桌面 + 开始菜单 Today-面板.lnk")

    # 只清本工具自己生成过的旧中文名 bat（已被 ASCII 版取代），
    # 不碰目录里其他 .bat —— 用户可能在这里放自己的脚本。
    legacy = {"Today-面板.bat"}
    legacy |= {f"切到{a[1]}.bat" for a in accounts}
    for f in os.listdir(BATDIR):
        if f not in legacy:
            continue
        try:
            os.remove(os.path.join(BATDIR, f))
            print(f"  - 清理旧脚本 {f}")
        except Exception:
            pass

    print("\n开始菜单：" + STARTMENU)
    print("脚本目录：" + BATDIR)
    return 0


if __name__ == "__main__":
    sys.exit(main())
