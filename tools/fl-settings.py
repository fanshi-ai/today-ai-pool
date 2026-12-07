# -*- coding: utf-8 -*-
"""把 Flow Launcher 配置成本项目要的样子：深色主题 + 随系统启动 + 中文 + Alt+Space。

注意：必须在 Flow Launcher 未运行时执行，否则退出时会被内存里的旧值覆盖。
"""
import json
import os
import sys

SETTINGS = os.path.join(os.environ["APPDATA"], "FlowLauncher", "Settings", "Settings.json")

WANT = {
    "Theme": "Darker",                      # 深色主题（内置）
    "StartFlowLauncherOnSystemStartup": True,
    "Language": "zh-cn",
    "Hotkey": "Alt + Space",
    "MaxResultsToShow": 8,
}


def main():
    if not os.path.isfile(SETTINGS):
        print("✗ 找不到 Settings.json，先启动一次 Flow Launcher")
        return 1
    with open(SETTINGS, encoding="utf-8-sig") as f:
        data = json.load(f)

    changed = []
    for k, v in WANT.items():
        if data.get(k) != v:
            changed.append(f"{k}: {data.get(k)!r} -> {v!r}")
            data[k] = v

    if not changed:
        print("设置已经是目标状态，无需改动")
        return 0

    # 备份一次
    bak = SETTINGS + ".wb-bak"
    if not os.path.isfile(bak):
        with open(bak, "w", encoding="utf-8-sig") as f:
            json.dump(json.load(open(SETTINGS, encoding="utf-8-sig")), f, ensure_ascii=False, indent=2)

    with open(SETTINGS, "w", encoding="utf-8-sig") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print("已更新：")
    for c in changed:
        print("  " + c)
    return 0


if __name__ == "__main__":
    sys.exit(main())
