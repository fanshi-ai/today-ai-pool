# today-ai-pool

![CI](https://github.com/fanshi-ai/today-ai-pool/actions/workflows/ci.yml/badge.svg)

**作者：繁世（老繁）** ｜ 协议：**MIT**（见 [LICENSE](LICENSE)）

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

## 安装与依赖

```bash
git clone https://github.com/fanshi-ai/today-ai-pool.git
cd today-ai-pool
python -m pip install -r requirements.txt
```

`requirements.txt` 分两层：

| 层 | 包 | 什么时候需要 |
|---|---|---|
| 运行必需 | `requests`、`cryptography` | 切号、读额度、面板 |
| 入口生成 | `pywin32`、`Pillow` | 只有跑 `make-launchers.py` / `verify-launchers.py` 才要（建 .lnk、画图标） |

**环境要求**：Windows 10/11 + Python 3.9+。快照用 Windows DPAPI（CurrentUser）加密，**换机器、换用户都解不开**，所以是纯 Windows 项目。

**卸载**：删掉仓库目录，再删 `snapshots/`（默认 `C:\TodayProfiles\snapshots`）和 `logs/` 即可。全程没有注册表项、没有后台服务、没有开机自启（除非你自己装了 Flow Launcher）。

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

- `launchers/switch-0N.bat`（纯 ASCII 文件名，避免快捷方式里被存成 `10BBA~1.BAT` 这种 8.3 短名——bat 一重建短名就可能变，快捷方式就指向空文件）
- 桌面 + 开始菜单各一份 `Today-切到号N.lnk`、`Today-面板.lnk`（带图标；Flow Launcher 的 Program 插件靠开始菜单建索引）

面板是单实例的：重复双击只会把已有窗口唤到前台，不会叠出一堆窗口。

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

## 安全与边界

**这个项目对你的电脑和账号做了什么、不做什么：**

- **只读本地**：只读桌面客户端自己写在本机的文件（`%APPDATA%\Today`），不改客户端程序、不注入进程、不挂钩子。
- **只读官方接口**：全程只调一个接口 `GET /v1/pricing/status`（读自己账号的用量）。`TodayAI-接口清单-20261207.md` 是抓包整理的**参考文档**，不是本项目的行为——项目没有调用其中任何写接口。
- **不改服务端**：不调用 signOut、不改套餐、不提交任何写请求；切号只在本机换文件。
- **不绕付费**：不做自动轮换池、不做多账号合并额度。想用哪个号就手动切哪个（原因见文末）。
- **凭证不出库**：仓库里没有任何 token / cookie / 手机号；快照 `.snap` 只有本机 DPAPI 能解开；凭证解密只在内存里做，不落盘、不上传、不写日志。
- **依赖 Windows**：DPAPI（CurrentUser）+ Chromium `v10` 解密，纯 Windows 方案。

以上任一条被改动，都会先在 issue 里说清楚，不会偷偷加。

### 额度读不出来时，怎么判断是哪一类

面板会把失败原因直接写在底部状态栏，按措辞分四类：

| 提示 | 含义 | 怎么办 |
|---|---|---|
| 网络超时 / 网络不通 | 请求没出去（代理、VPN、DNS） | 检查代理；`curl https://api.today.ai` 试一下 |
| 401 / 403 | 凭证失效或被限制 | 重新登录该号 → 托盘退出 → `snapshot.py save` 覆盖 |
| 429 | 请求太频繁 | 等一会儿再点刷新 |
| 5xx / 解析失败 | 服务端异常或返回被网关改写了 | 稍后重试；一直失败就看是不是代理插了证书 |

失败时**旧数据不会被清掉**，状态栏会带一句「上次成功 X 分钟前」；点「刷新」不受 60 秒冷却限制，可以立刻重试。

## 为什么不自动轮换

原计划仿 dsh-xdpool 做自动池子，实测后放弃：

1. **对普通使用没意义**。额度 0% 的号，`POST /api/cloud/v1/messages` 照样 202 成功，普通聊天和 Flash 类模型不消耗套餐额度；被锁的只有任务类入口（`chat.task.input` / `today.briefEditor` / `recording.start`）。
2. **池子唯一的价值区就是平台在卖的东西**——任务、深度研究、云电脑。多号自动轮换白拿这部分，等于绕过付费校验，不是"技术难不难"的问题。
3. **代价不对等**。反关联要长期持有多号凭证 + 独立 IP，接口里已经有 `abuse_locked` 状态，真被判定，被封的是自己的号。

所以改成手动管理：想用哪个号，点一下切过去。省下的是**验证码**（一辈子 3 次），不是套餐。

---

## 已知限制

- 非当前账号读不到**实时**额度（旧 token 已被客户端刷新作废）。缓解办法：每次切走前自动把这个号的额度记一份，所以面板上显示的是「它被切走那一刻」的数值，不会一直是「未知」
- 凭证过期（几周到几个月）或改密码/被踢后，要重新登一次补快照
- 桌面客户端**无法多开**：launcher 有内核级实例互斥，官方多 profile 参数 `--local-profile-id` 在 Windows 上被强制要求 `--development`（会把环境切到开发服），且 launcher 会丢弃原始命令行参数
- 只支持 Windows：快照用 DPAPI（CurrentUser）加密，换机器、换用户都解不开

## 进展

- [x] 接口清单 `TodayAI-接口清单-20261207.md`
- [x] 轮换池设计草稿 `TodayAI-轮换池设计草稿-20261207.md`（保留作记录，结论是不做）
- [x] v0.1 快照切号 + 额度读取 + 面板

## 参考

- dsh-xdpool：WorkBuddy 多账号池，只借鉴模式
- Flow Launcher：MIT 开源启动器（当前主入口，`Alt + Space`）
- DawnLauncher：MIT 开源启动器（备用入口）

> 上面两个启动器是**别人**的 MIT 项目；本项目自己的协议见下一节，别搞混。

---

## FAQ

**Q：切号时报「保存 当前号 失败，已中止」，怎么办？**
说明当前号的登录态没能写进快照，此时切过去会让原号变成废票，所以脚本会停手：不恢复目标号、不改 active、原快照不覆盖，并把原号的客户端重新拉起来。
按提示排除原因（客户端没退干净 / 快照目录只读 / 磁盘满）后重新切一次即可。日志在 `logs/switch.log`。

**Q：恢复一半失败了，面板说「状态未知」？**
本地登录态可能是新旧混合的。快照文件本身是只读的、没被破坏，所以：先别开客户端去登录，直接重跑一次 `python tools/snapshot.py restore <名字>`；还失败就删掉那个 `.snap`，重新登录该号再 `save` 一份。
（脚本默认不做自动回滚——v0.1 刻意保持简单，宁可报清楚也不偷偷改你的文件。）

**Q：面板上某个号一直显示「额度未知」？**
只有**当前登录号**的 token 是活的。其它号显示的是「它被切走那一刻」记下来的值；从没用面板或切号经过它的号，就是未知。手动点一次「手动填额度」，或切过去让面板读一次。

**Q：能不能做成自动轮换池？**
不做，原因见上文「为什么不自动轮换」。这不是技术难度问题。

**Q：能不能多开？**
客户端 launcher 有内核级实例互斥，绕不过；官方 `--local-profile-id` 在 Windows 上强制要求 `--development`（会切到开发服）。所以本项目走「一次只开一个号 + 秒切」。

---

## 测试

```bash
python -m unittest discover -s tests -v
```

覆盖的都是**出过事或差点出事**的路径，不追求覆盖率数字：

- `tests/test_snapshot.py`：快照损坏 → 中止且一个文件都不写；写盘中途失败 → 返回 6 并保住原快照；回存当前号失败 → 切号中止、`active` 不变、目标号不恢复
- `tests/test_quota.py`：401 / 429 / 5xx / 超时 / 非 JSON 各自归到哪一类，且**任何情况下都不向外抛异常**
- `tests/test_panel.py`：额度读取抛错后 `fetching` 必须复位、旧数据保留、点刷新能绕过冷却重试

CI（`.github/workflows/ci.yml`）：Windows 单平台，跑 `ruff`（只查语法错和未定义名）+ `compileall` + 单元测试。

---

## 协议

本项目使用 **MIT** 协议，全文见 [LICENSE](LICENSE)。

```
Copyright (c) 2026 繁世（老繁）
```

即：可以自由使用、修改、分发、商用，保留版权声明即可；不提供任何担保。
