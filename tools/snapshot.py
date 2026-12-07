"""Today AI 登录态快照工具（DPAPI 加密，明文不落盘）

用法:
    python snapshot.py save    <名字>      # 存快照（要求客户端已退出）
    python snapshot.py restore <名字>      # 换回某个账号（要求客户端已退出）
    python snapshot.py list               # 列出已有快照
    python snapshot.py inspect <名字>      # 只看快照里有哪些文件，不解密内容

安全约定:
    - 只做文件级复制，不解密、不解析凭证内容
    - 快照整体用 Windows DPAPI(CurrentUser) 加密，换机器/换用户解不开
    - 全程内存打包，不产生明文临时文件
    - 输出只含文件名/大小，不含任何凭证值
"""
import ctypes
import io
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from ctypes import wintypes

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

USER_DATA = os.path.join(os.environ.get("APPDATA", ""), "Today")
STORE = os.environ.get("TODAY_SNAPSHOT_DIR") or r"C:\TodayProfiles\snapshots"

# ---------------------------------------------------------------- DPAPI

class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_crypt32.CryptProtectData.argtypes = [
    ctypes.POINTER(DATA_BLOB), wintypes.LPCWSTR, ctypes.POINTER(DATA_BLOB),
    ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
_crypt32.CryptProtectData.restype = wintypes.BOOL

_crypt32.CryptUnprotectData.argtypes = [
    ctypes.POINTER(DATA_BLOB), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(DATA_BLOB),
    ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
_crypt32.CryptUnprotectData.restype = wintypes.BOOL

CRYPTPROTECT_UI_FORBIDDEN = 0x1


def _blob(data):
    buf = ctypes.create_string_buffer(data, len(data))
    return DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


def dpapi_protect(data: bytes, descr: str = "today-account-snapshot") -> bytes:
    din = _blob(data)
    dout = DATA_BLOB()
    ok = _crypt32.CryptProtectData(
        ctypes.byref(din), descr, None, None, None,
        CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(dout))
    if not ok:
        raise OSError(f"CryptProtectData 失败: {ctypes.get_last_error()}")
    try:
        return ctypes.string_at(dout.pbData, dout.cbData)
    finally:
        _kernel32.LocalFree(dout.pbData)


def dpapi_unprotect(data: bytes) -> bytes:
    din = _blob(data)
    dout = DATA_BLOB()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(din), None, None, None, None,
        CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(dout))
    if not ok:
        raise OSError(f"CryptUnprotectData 失败: {ctypes.get_last_error()}")
    try:
        return ctypes.string_at(dout.pbData, dout.cbData)
    finally:
        _kernel32.LocalFree(dout.pbData)

# ---------------------------------------------------------------- 文件清单

SINGLE_FILES = [
    "account-credentials.head",
    "account-credentials.slot-a",
    "account-credentials.slot-b",
    "account-credentials.signed-out",
    "Preferences",
    "Network/Cookies",
]

DIRS = [
    "Local Storage/leveldb",
    "Session Storage",
]

SKIP_IN_DIR = {"LOCK", "LOG", "LOG.old", "CURRENT"}


def collect(user_data=None):
    """返回 [(绝对路径, 存档内相对路径)]

    user_data 默认在调用时取模块级 USER_DATA，不要写成默认参数——
    否则导入那一刻就把路径钉死，测试和换目录都不生效。
    """
    user_data = user_data or USER_DATA
    items = []
    for rel in SINGLE_FILES:
        p = os.path.join(user_data, rel.replace("/", os.sep))
        if os.path.isfile(p):
            items.append((p, rel))
    for d in DIRS:
        base = os.path.join(user_data, d.replace("/", os.sep))
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            if name in SKIP_IN_DIR:
                continue
            p = os.path.join(base, name)
            if os.path.isfile(p):
                items.append((p, f"{d}/{name}"))
    return items


def client_running():
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Today.runtime.exe", "/NH"],
            capture_output=True, text=True, encoding="mbcs", errors="replace")
        return "Today.runtime.exe" in (out.stdout or "")
    except Exception:
        return False


LAUNCHER = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Today", "Today.exe")
STATE = os.path.join(STORE, "state.json")


def kill_client(timeout=12):
    """关闭客户端。先礼貌关窗，超时再强杀。绝不调用 signOut，凭证保持有效。"""
    if not client_running():
        return True
    subprocess.run(["taskkill", "/IM", "Today.exe"], capture_output=True)
    subprocess.run(["taskkill", "/IM", "Today.runtime.exe"], capture_output=True)
    waited = 0
    while client_running() and waited < timeout:
        time.sleep(0.5)
        waited += 0.5
    if client_running():
        subprocess.run(["taskkill", "/IM", "Today.exe", "/F"], capture_output=True)
        subprocess.run(["taskkill", "/IM", "Today.runtime.exe", "/F"], capture_output=True)
        time.sleep(1.5)
    return not client_running()


def launch_client():
    try:
        os.startfile(LAUNCHER)
        return True
    except Exception as e:
        print(f"  （启动客户端失败: {e}）")
        return False


def load_state():
    if os.path.isfile(STATE):
        try:
            return json.load(open(STATE, encoding="utf-8"))
        except Exception:
            pass
    return {"active": None}


def save_state(st):
    os.makedirs(STORE, exist_ok=True)
    json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# ---------------------------------------------------------------- 命令

def cmd_save(name, force=False):
    if client_running() and not force:
        print("✗ 客户端正在运行。Cookies 被独占锁定，请先完全退出 Today 再存快照。")
        return 2

    items = collect()
    if not items:
        print(f"✗ 没收集到任何文件，检查路径: {USER_DATA}")
        return 3

    raw = 0
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for full, rel in items:
            try:
                data = open(full, "rb").read()
            except PermissionError:
                print(f"✗ 文件被占用: {rel}（客户端可能还在运行）")
                return 4
            raw += len(data)
            zf.writestr(rel, data)
    plain = buf.getvalue()
    enc = dpapi_protect(plain)
    del plain

    os.makedirs(STORE, exist_ok=True)
    dest = os.path.join(STORE, f"{name}.snap")
    with open(dest, "wb") as f:
        f.write(enc)

    meta_path = os.path.join(STORE, "meta.json")
    meta = {}
    if os.path.isfile(meta_path):
        try:
            meta = json.load(open(meta_path, encoding="utf-8"))
        except Exception:
            meta = {}
    meta[name] = {
        "name": name,
        "createdAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "files": len(items),
        "rawBytes": raw,
        "snapBytes": len(enc),
    }
    json.dump(meta, open(meta_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    print(f"✓ 已保存快照 {name}")
    print(f"  文件 {len(items)} 个 / 原始 {raw:,} 字节 / 加密后 {len(enc):,} 字节")
    print(f"  位置 {dest}")
    for _, rel in items:
        print(f"    - {rel}")
    return 0


def cmd_restore(name, auto_backup=True):
    if client_running():
        print("✗ 客户端正在运行。换登录态前必须完全退出，否则文件被占用且会写回旧值。")
        return 2

    snap = os.path.join(STORE, f"{name}.snap")
    if not os.path.isfile(snap):
        print(f"✗ 找不到快照: {snap}")
        return 3

    # 恢复前自动备份当前状态
    if auto_backup:
        auto = "_auto-before-restore-" + time.strftime("%Y%m%d-%H%M%S")
        try:
            rc = cmd_save(auto)
            if rc == 0:
                print(f"（已自动备份当前登录态为 {auto}）")
        except Exception as e:
            print(f"（自动备份失败，继续恢复: {e}）")

    # 第一步：解密 + 解压，全部先读进内存。
    # 快照损坏会在这一步暴露，此时还没碰过本地任何文件，所以"没写一半"。
    try:
        enc = open(snap, "rb").read()
        plain = dpapi_unprotect(enc)
    except Exception as e:  # noqa: BLE001
        print(f"✗ 快照解密失败：{name}.snap（{type(e).__name__}: {e}）")
        print("  本地登录态未做任何写入，原快照文件也未被修改，当前账号仍是原号"
              "（状态已知，不是未知）。")
        print(f"  原快照：{snap}（只读，未被改动）")
        print("  回退指引：")
        print("    1) 先改用别的号切，不影响使用")
        print(f"    2) 要救这个号：重新登录 {name} 后重跑 python snapshot.py save {name}")
        print(f"    3) 确认这份快照没救了再删掉它，然后重登再 save 一份")
        log_switch(f"restore {name} -> 失败：解密失败（{type(e).__name__}），"
                   f"本地未写入，快照={snap}")
        return 5

    try:
        with zipfile.ZipFile(io.BytesIO(plain)) as zf:
            staged = [(info.filename, zf.read(info)) for info in zf.infolist()]
        if not staged:
            raise ValueError("快照里没有任何文件")
    except Exception as e:  # noqa: BLE001
        print(f"✗ 快照解压失败：{name}.snap（{type(e).__name__}: {e}）")
        print("  本地登录态未做任何写入，原快照文件也未被修改，当前账号仍是原号"
              "（状态已知，不是未知）。")
        print(f"  原快照：{snap}（只读，未被改动）")
        print("  回退指引：")
        print("    1) 先改用别的号切，不影响使用")
        print(f"    2) 该快照已损坏：重新登录 {name} 后重跑 python snapshot.py save {name}")
        print(f"    3) 确认要重来就删掉它，然后重登再 save 一份")
        log_switch(f"restore {name} -> 失败：解压失败（{type(e).__name__}），"
                   f"本地未写入，快照={snap}")
        return 5
    finally:
        plain = None

    # 第二步：逐个写盘。写盘阶段出错会留下"新旧混合"状态，必须明确告警 + 给回退路径。
    written = 0
    restored_names = set()
    try:
        for fname, data in staged:
            target = os.path.join(USER_DATA, fname.replace("/", os.sep))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as f:
                f.write(data)
            restored_names.add(fname)
            written += 1
    except Exception as e:  # noqa: BLE001
        print(f"✗ 恢复中断：{type(e).__name__}: {e}")
        print(f"  已写入 {written} / {len(staged)} 个文件，本地登录态现在是新旧混合的。")
        print("  ⚠ 当前账号状态未知：先别开客户端去登录，按下面回退。")
        print("  回退指引：")
        print(f"    1) 原快照仍在 {snap}（只读，未被改动）")
        print(f"    2) 排除占用/权限问题后，重跑一次：python snapshot.py restore {name}")
        print("    3) 若仍失败：删掉这个 .snap，重新登录该号再 save 一份")
        log_switch(f"restore {name} -> 失败：写盘中断（{written}/{len(staged)}，"
                   f"{type(e).__name__}），本地状态未知")
        return 6
    finally:
        staged = None

    # 登出墓碑必须清掉：客户端见到它就直接判定"用户已主动登出"，不会自动恢复登录态
    tombstone = os.path.join(USER_DATA, "account-credentials.signed-out")
    if "account-credentials.signed-out" not in restored_names and os.path.exists(tombstone):
        os.remove(tombstone)
        print("  已清除 signed-out 登出标记")

    print(f"✓ 已切换到 {name}（覆盖 {written} 个文件）")
    print("  现在启动客户端，应当直接进入该账号，无需验证码。")
    return 0


def log_switch(msg):
    """切号流水日志，便于事后排查（不含任何凭证内容）。"""
    try:
        d = os.path.join(os.path.dirname(STORE), "logs")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "switch.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "  " + msg + "\n")
    except Exception:
        pass


# 用量明细英文名 → 中文（和面板显示保持一致）
_TITLE_CN = {
    "Complex tasks": "任务", "高复杂度任务": "任务",
    "Scheduled Tasks": "定时", "Scheduled tasks": "定时",
    "Daily Brief": "简报", "Memory Updates": "记忆",
    "Cloud Computer": "云电脑",
}


def record_quota(name):
    """切走前把当前号的额度记到 accounts.json 一份。

    为什么放在这里：用桌面快捷方式切号时不经过面板，如果只在面板里读，
    非当前号就永远是"额度未知"。这里只调官方只读接口，不改服务端任何数据。
    """
    if not name:
        return
    try:
        import quota as quota_reader  # 延迟导入：quota 反过来依赖本模块
        r = quota_reader.read_quota(None, use_live=True)
    except Exception:
        return
    if not r.get("ok"):
        return

    detail = []
    for it in r.get("items") or []:
        title = it.get("title") or ""
        detail.append([_TITLE_CN.get(title, title), it.get("usedPercent")])

    path = os.path.join(STORE, "accounts.json")
    try:
        data = json.load(open(path, encoding="utf-8")) if os.path.isfile(path) else {}
    except Exception:
        data = {}
    reset_raw = r.get("resetAt") or ""
    # 和面板保持一致：2026-12-14T06:42:11.234Z -> 2026-12-14 06:42 UTC
    reset_txt = reset_raw.replace("T", " ")[:16] + " UTC" if reset_raw else ""
    data[name] = {
        "quota": r.get("remainingPercent"),
        "plan": r.get("plan"),
        "resetAt": reset_txt,
        "locked": data.get(name, {}).get("locked", []),
        "detail": detail,
        "quotaFetchedAt": time.time(),
    }
    try:
        os.makedirs(STORE, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print(f"  额度已记录：剩余 {r.get('remainingPercent')}%")
    except Exception:
        pass


def cmd_switch(name):
    """一键切号：关进程 -> 存当前最新 -> 换目标 -> 启动。全流程不调用 signOut。"""
    snap = os.path.join(STORE, f"{name}.snap")
    if not os.path.isfile(snap):
        print(f"✗ 找不到快照: {snap}")
        print("  先运行 list 看看有哪些可用快照。")
        log_switch(f"switch {name} -> 失败：无快照")
        return 3

    st = load_state()
    cur = st.get("active")
    if cur == name:
        # 已经在这个号上：不要"什么都不做"，否则双击后窗口一闪就没了，很像闪退。
        if client_running():
            print(f"当前已经在 {name}，客户端也在运行，无需切换。")
            log_switch(f"switch {name} -> 跳过（已在该号且客户端在跑）")
        else:
            print(f"当前已经在 {name}，客户端没启动，正在启动 ...")
            log_switch(f"switch {name} -> 跳过切换，仅启动客户端")
            launch_client()
        return 0

    log_switch(f"switch {name} (from {cur}) 开始")
    print(f"切换到 {name} ...")
    # 先记额度（此时凭证还有效），再关客户端
    record_quota(cur)
    if client_running():
        print("  关闭客户端（只关进程，不退出登录）...")
        if not kill_client():
            print("✗ 客户端关不掉，请手动退出后重试。")
            log_switch(f"switch {name} -> 失败：客户端杀不掉")
            return 4
        time.sleep(1)

    # 关键：把当前登录态存回它自己的名字，避免 refresh token 轮换导致旧快照作废
    # 这一步失败必须中止：否则新 token 没落盘，下次切回原号就是一张废票。
    if cur:
        print(f"  保存 {cur} 的最新登录态 ...")
        try:
            save_rc = cmd_save(cur)
            why = f"rc={save_rc}"
        except Exception as e:  # noqa: BLE001
            # 目录只读、磁盘满这类会直接抛异常，同样按"回存失败"处理
            save_rc = -1
            why = f"{type(e).__name__}: {e}"
        if save_rc != 0:
            print(f"✗ 保存 {cur} 失败（{why}），已中止切换。")
            print(f"  当前仍是 {cur}：没有恢复 {name}、没有改 active、原快照未被覆盖。")
            print("  常见原因：文件被占用 / 快照目录不可写 / 磁盘满。")
            print("  处理完（关掉占用程序或检查权限）后重新切一次即可。")
            # 退出码统一为 5（"回存失败"），why 里保留真实原因，避免日志与退出码对不上
            log_switch(f"switch {name} -> 失败：回存当前号 {cur} 失败（{why}），"
                       f"已中止，退出码 5")
            if not client_running():
                print(f"  正在把 {cur} 的客户端重新拉起来 ...")
                try:
                    launch_client()
                except Exception as e:  # noqa: BLE001
                    print(f"  自动启动失败，请手动打开 Today：{e}")
            return 5
    else:
        # 本地可能处于"登录页"状态（凭证已清空），此时没有任何东西可回存，跳过即可
        if collect():
            keep = "_unknown-" + time.strftime("%Y%m%d-%H%M%S")
            print(f"  当前活跃账号未知，另存为 {keep}（不污染正式快照）")
            try:
                keep_rc = cmd_save(keep)
                keep_why = f"rc={keep_rc}"
            except Exception as e:  # noqa: BLE001
                keep_rc = -1
                keep_why = f"{type(e).__name__}: {e}"
            if keep_rc != 0:
                # 同一条风险链：这份没名字的本地状态存不下来，切过去就再也回不来了
                print(f"✗ 当前活跃账号未知，且临时回存失败（{keep_why}），已中止切换。")
                print(f"  没有恢复 {name}、没有改 active。未知账号的本地登录态仍完整保留在原处。")
                print("  处理：先手动确认客户端能正常打开，再切一次；或先 save 一份快照。")
                log_switch(f"switch {name} -> 失败：未知账号临时回存失败（{keep_why}），"
                           f"已中止，退出码 5")
                if not client_running():
                    try:
                        launch_client()
                    except Exception as e:  # noqa: BLE001
                        print(f"  自动启动失败，请手动打开 Today：{e}")
                return 5
        else:
            print("  本地无登录态（登录页状态），跳过回存。")

    # 个别情况下进程刚被杀、句柄尚未释放，重试一次
    for _try in range(2):
        if not client_running():
            break
        print("  等待客户端完全退出 ...")
        kill_client()
        time.sleep(1.5)

    rc = cmd_restore(name, auto_backup=False)
    if rc != 0:
        log_switch(f"switch {name} -> 失败：恢复登录态 rc={rc}")
        return rc

    st["active"] = name
    save_state(st)
    print("  启动客户端 ...")
    launch_client()
    print(f"✓ 已切换到 {name}")
    log_switch(f"switch {name} -> 成功")
    return 0


def cmd_reset():
    """清空本地登录态，用于采集新账号。不调用 signOut，服务器端凭证不受影响。"""
    if client_running():
        print("✗ 请先关闭客户端。")
        return 2
    removed = []
    for rel in SINGLE_FILES:
        if rel == "Preferences":
            continue
        p = os.path.join(USER_DATA, rel.replace("/", os.sep))
        if os.path.isfile(p):
            os.remove(p)
            removed.append(rel)
    for d in DIRS:
        base = os.path.join(USER_DATA, d.replace("/", os.sep))
        if os.path.isdir(base):
            for n in os.listdir(base):
                if n in SKIP_IN_DIR:
                    continue
                p = os.path.join(base, n)
                if os.path.isfile(p):
                    os.remove(p)
                    removed.append(f"{d}/{n}")
    for r in removed:
        print(f"  已清除 {r}")
    st = load_state()
    st["active"] = None
    save_state(st)
    print(f"✓ 本地登录态已清空（{len(removed)} 个文件）。启动客户端会要求重新登录。")
    return 0


def cmd_list():
    meta_path = os.path.join(STORE, "meta.json")
    meta = {}
    if os.path.isfile(meta_path):
        try:
            meta = json.load(open(meta_path, encoding="utf-8"))
        except Exception:
            meta = {}
    snaps = [f[:-5] for f in os.listdir(STORE) if f.endswith(".snap")] if os.path.isdir(STORE) else []
    if not snaps:
        print("(还没有任何快照)")
        return 0
    for s in sorted(snaps):
        st = os.stat(os.path.join(STORE, f"{s}.snap"))
        m = meta.get(s, {})
        print(f"{s:<34} {st.st_size:>10,} 字节  {m.get('createdAt', time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime)))}")
    return 0


def cmd_inspect(name):
    snap = os.path.join(STORE, f"{name}.snap")
    if not os.path.isfile(snap):
        print(f"✗ 找不到快照: {snap}")
        return 3
    plain = dpapi_unprotect(open(snap, "rb").read())
    with zipfile.ZipFile(io.BytesIO(plain)) as zf:
        print(f"快照 {name} 内容（只列名字，不解密任何凭证）:")
        for info in zf.infolist():
            print(f"  {info.file_size:>9,}  {info.filename}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    cmd = sys.argv[1]
    if cmd == "list":
        sys.exit(cmd_list())
    if cmd == "state":
        _st = load_state()
        _cur = _st.get("active") or "(未知)"
        print(f"当前账号: {_cur}")
        print(f"客户端运行: {'是' if client_running() else '否'}")
        sys.exit(0)
    if cmd == "reset":
        sys.exit(cmd_reset())
    if cmd in ("save", "restore", "switch", "inspect"):
        if len(sys.argv) < 3:
            print(f"用法: python snapshot.py {cmd} <名字>")
            sys.exit(1)
        if cmd == "save":
            sys.exit(cmd_save(sys.argv[2], force="-f" in sys.argv))
        if cmd == "restore":
            sys.exit(cmd_restore(sys.argv[2]))
        if cmd == "switch":
            sys.exit(cmd_switch(sys.argv[2]))
        sys.exit(cmd_inspect(sys.argv[2]))
    print(__doc__)
    sys.exit(1)
