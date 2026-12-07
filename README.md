# today-ai-pool

**作者：繁世（老繁）**

拆解 Today AI 桌面端，做**自己多账号的手动管理**：三个号各存一份登录态快照，切号不用重新收验证码；面板上直接看每个号还剩多少额度。

> 名字留着 `pool` 是历史原因。**本项目不做自动轮换池**——原因见文末「为什么不自动轮换」。

---

## 现在能做什么（v0.1）

- **切号不用验证码**：每个号存一份登录态快照（DPAPI 加密），切号 = 换回去 + 重启客户端
- **额度自动读**：调官方只读接口 `GET /v1/pricing/status`，显示套餐、剩余百分比、重置时间、各项用量明细
- **状态面板**：三个号一行，谁是当前号、谁可切换、额度多少一目了然

实测：号 1 ↔ 号 2 双向切换，全程零验证码；额度读数与客户端「设置 → 用量」页一致（82% 对 82%）。

## 截图

状态面板（三个号一行，谁在用、剩多少一目了然）：

![Today 多账号状态面板](docs/panel.png)

客户端模型页（免费与 Pro 模型、倍数对照）：

![Today 客户端模型页](docs/models.png)

---

## 目录

```
tools/snapshot.py         快照：save / restore / switch / reset / list
tools/quota.py            额度：解凭证取 token → 调只读接口
tools/panel.py            面板（tkinter）：状态 + 一键切号 + 额度自动刷新
tools/make-launchers.py   生成桌面 bat + 开始菜单快捷方式（账号数按快照自动发现）
tools/fl-settings.py      写 Flow Launcher 配置（深色主题 / 开机自启 / Alt+Space）
tools/verify-launchers.py 校验快捷方式指向是否正确
```

## 快速开始

```bash
# 1. 存当前账号的快照（先把客户端完全退出，托盘也要退）
python tools/snapshot.py save acc-01

# 2. 换号（只杀进程，绝不点客户端里的「退出登录」）
python tools/snapshot.py switch acc-02

# 3. 看当前账号额度
python tools/quota.py

# 4. 开面板
python tools/panel.py
```

首次采集每个号时：清空本地登录态（`snapshot.py reset`，只删本地文件、不通知服务器）→ 打开客户端登那个号 → **托盘退出**（不是退出登录）→ `save`。

---

## 启动入口（Flow Launcher）

切号入口挂到 Flow Launcher：`Alt + Space` 呼出，输入 `切到号1` 回车即可。

```bash
# 一次生成所有入口（账号数按 snapshots/*.snap 自动发现，加号后重跑一次即可）
python tools/make-launchers.py

# 配置 Flow Launcher：深色主题 + 随系统启动 + Alt+Space
python tools/fl-settings.py

# 校验快捷方式指向
python tools/verify-launchers.py
```

生成物：

- 桌面 `切到号N.bat`（可双击，也可给任何启动器调用）
- 开始菜单 `Today-切到号N.lnk`、`Today-面板.lnk` —— Flow Launcher 的 Program 插件靠开始菜单建索引

**加第 4 个号**：`snapshot.py save acc-04` → 重跑 `make-launchers.py` → 面板和入口自动多一条，不用改代码。

Flow Launcher 需先启动一次（首次运行向导可 Skip），索引才会建立；改了开始菜单后重启它或刷新索引。

Dawn Launcher 保留作备用入口。

---

## 两个关键发现

**① 「退出登录」会把快照变成废票。**
A/B 实测：采集前点过「退出登录」的，恢复后弹登录页；只是退进程的，恢复后直接进号。因为退出登录会通知服务端作废凭证。所以切号只杀进程。

**② 凭证文件是 Chromium `v10`，不是纯 DPAPI。**

```
b"v10" + nonce(12) + AES-256-GCM(ciphertext + tag)
密钥 = DPAPI( Local State 的 os_crypt.encrypted_key[5:] )
```

解出来是 `{accessToken, refreshCredential, user{...}}`。注意快照里的 accessToken 会被客户端刷新作废，**只有当前登录账号的 token 是活的**——所以额度只在切到某个号时读它。

---

## 白帽红线

- 只读自己账号的数据，不修改服务端任何状态，不绕过付费校验。
- 仓库里没有任何人的 token / cookie / 手机号；凭证只在本机内存解密，不落盘、不上传、不写日志。
- 只调度自己已有的实名账号，不批量注册。

## 为什么不自动轮换

原计划仿 dsh-xdpool 做自动池子，实测后放弃：

1. **对普通使用没意义**。额度 0% 的号，`POST /api/cloud/v1/messages` 照样 202 成功，普通聊天和 Flash 类模型不消耗套餐额度；被锁的只有任务类入口（`chat.task.input` / `today.briefEditor` / `recording.start`）。
2. **池子唯一的价值区就是平台在卖的东西**——任务、深度研究、云电脑。多号自动轮换白拿这部分，等于绕过付费校验，不是"技术难不难"的问题。
3. **代价不对等**。反关联要长期持有多号凭证 + 独立 IP，接口里已经有 `abuse_locked` 状态，真被判定，被封的是自己的号。

所以改成手动管理：想用哪个号，点一下切过去。省下的是**验证码**（一辈子 3 次），不是套餐。

---

## 已知限制

- 非当前账号的额度读不到（token 被刷新作废），显示最后一次读到的值
- 凭证过期（几周到几个月）或改密码/被踢后，要重新登一次补快照
- 桌面客户端**无法多开**：launcher 有内核级实例互斥，官方多 profile 参数 `--local-profile-id` 在 Windows 上被强制要求 `--development`（会把环境切到开发服），且 launcher 会丢弃原始命令行参数

## 进展

- [x] 接口清单 `TodayAI-接口清单-20261207.md`
- [x] 轮换池设计草稿 `TodayAI-轮换池设计草稿-20261207.md`（保留作记录，结论是不做）
- [x] v0.1 快照切号 + 额度读取 + 面板

## 参考

- dsh-xdpool：WorkBuddy 多账号池，只借鉴模式
- Flow Launcher：MIT 开源启动器（当前主入口，`Alt + Space`）
- DawnLauncher：MIT 开源启动器（备用入口）
