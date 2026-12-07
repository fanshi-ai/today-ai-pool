# -*- coding: utf-8 -*-
"""校验开始菜单快捷方式：目标是否存在、图标是否指向、窗口样式。"""
import glob
import os

import win32com.client

BASE = os.path.join(os.environ["APPDATA"], r"Microsoft\Windows\Start Menu\Programs")


def main():
    shell = win32com.client.Dispatch("WScript.Shell")
    files = sorted(glob.glob(os.path.join(BASE, "Today-*.lnk")))
    if not files:
        print("✗ 开始菜单里没有 Today-*.lnk")
        return 1
    ok = True
    for p in files:
        lnk = shell.CreateShortcut(p)
        exists = os.path.exists(lnk.TargetPath)
        ok = ok and exists
        print(os.path.basename(p))
        print("   target:", lnk.TargetPath)
        print("   args  :", lnk.Arguments)
        print("   icon  :", lnk.IconLocation)
        print("   style :", lnk.WindowStyle)
        print("   存在  :", "是" if exists else "否 ← 有问题")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
