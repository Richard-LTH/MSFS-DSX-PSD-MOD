# MSFS-DSX

**[English](#english) | [中文](#chinese)**

DualSense adaptive triggers and light bar for Microsoft Flight Simulator 2024, through DSX.
用 DSX 让 PS5 手柄的自适应扳机和灯条跟着 Microsoft Flight Simulator 2024 的飞行状态变化。

<a id="english"></a>

# English

A small Windows tray app that reads live flight data from Microsoft Flight Simulator 2024 through SimConnect and drives the DualSense adaptive triggers, light bar and player LEDs through [DSX](https://store.steampowered.com/app/1812620/DSX/) (local UDP). Works with DSX by Paliverse; not made or endorsed by Paliverse.

**Tested with Microsoft Flight Simulator 2024.** The 2020 version uses the same SimConnect interface and may work, but it has not been tested.

It only reads simulator data. It does not modify the simulator or inject anything.

## What you feel

L2 is the brake, R2 is the throttle (you can swap them in the config).

| Situation | Triggers | Light bar |
|---|---|---|
| Parked / taxi | L2 brake resistance grows with ground speed; R2 has a fine surface rumble | dark blue / orange |
| Takeoff roll | Runway vibration on R2 grows with airspeed | green |
| Climb, cruise, descent | Light damping, comfortable to hold | light blue / blue / purple |
| Approach | R2 gets resistance after the first third, for fine throttle control | white |
| Touchdown | Both triggers kick; harder landings kick harder | white |
| Landing roll | L2 resistance follows ground speed; pulses under heavy braking | orange-red |
| Stall | Stick-shaker vibration on both triggers | flashing red |
| Overspeed | R2 goes stiff: pull the power back | flashing magenta |
| High G | Both triggers stiffen | yellow |
| Gear moving | Light buzz on L2 | flashing amber |

All vibration is trigger vibration, so you feel it while a trigger is pressed. The player LEDs show the flap setting. Heavy effects ease off automatically after a few seconds so your fingers do not tire.

## Install

1. Download `MSFS-DSX.exe` from [Releases](https://github.com/Richard-LTH/MSFS-DSX-PSD-MOD/releases) and put it in its own folder. Python is not needed.
2. In DSX, open **Settings > Networking** and turn on **Mod system** and **Incoming UDP** (port 6969).
3. In the simulator, bind L2 to brakes and R2 to throttle.
4. Run `MSFS-DSX.exe`. A gamepad icon appears in the tray. Start order does not matter; it connects by itself.

The exe is not code-signed, so Windows SmartScreen may warn on first run.

**Tray menu** (right-click the icon): status, pause/resume (double-click does the same), release triggers now, controller speaker sounds, language, open config file, reload config, open log, quit.

**Language**: right-click the icon > **Language** > Auto / 中文 / English. It applies at once and is saved in `config.toml`. Auto shows Chinese on a Chinese Windows and English on any other.

Icon dot: green = active, yellow = waiting for the simulator, red = DSX not responding, grey = paused.

Hotkeys: `Ctrl+Alt+F9` pause/resume, `Ctrl+Alt+F10` release the triggers and pause, `Ctrl+Alt+F12` quit. You can change them in the config. On pause, quit or lost simulator data, the controller goes back to your own DSX profile.

- The log is at `%LOCALAPPDATA%\MSFS-DSX\msfs-dsx.log`.
- To start it with Windows, press `Win+R`, type `shell:startup` and put a shortcut to the exe there.

## Controller speaker sounds (experimental, off by default)

A few mechanical sounds can play from the DualSense speaker: gear motor and lock, touchdown, flap lever, parking brake. Game audio stays on your PC speakers or headset. Tick **Controller speaker sounds** in the tray menu to turn them on; a clunk from the controller confirms it.

- The controller must be connected **by USB**. Over Bluetooth, Windows does not list it as an audio device, and only the triggers and lights work.
- The built-in sounds are synthesized and basic. To use your own, set `file` to a wav path under `[sound.cues]`.
- Stall, overspeed and near-stall sounds exist too but are at volume 0, because the simulator already plays its own.

## Tuning

Edit `config.toml` next to the exe (tray menu > **Open config file**), then choose **Reload config**. List only what you want to change:

```toml
[triggers]
intensity = 0.7              # overall strength, 0.0 to 1.0

[effects.taxi]               # [low, high] ranges follow a flight variable
brake = { mode = "resistance", start = 2, force = [3, 6], scale_by = "gs", scale_range = [1, 35] }
```

Every option is in [default_config.toml](dsx_flight/default_config.toml), with comments in both languages. A misspelled or out-of-range setting is reported with its name.

## Known limits

- Vibration is trigger vibration only. The controller's body rumble motors are not used.
- Stall and limit speeds come from the aircraft. If a third-party aircraft reports wrong values, set `auto_vspeeds = false` and enter `stall_ias_kt` and `vne_kt` under `[thresholds]`.
- If your DSX version uses different numbers for trigger modes, change them under `[dsx.mode_ids]`.

## Run from source

Needs Windows and Python 3.11 or later. The command-line tools print Chinese only; the tray app has both languages.

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python selftest.py              # offline self-test, no simulator or controller needed
python -m dsx_flight probe      # send test effects to the controller through DSX
python -m dsx_flight tray       # the tray app, same as the exe
```

## Build from source

```powershell
powershell -ExecutionPolicy Bypass -File build_exe.ps1
```

This runs the self-test first, then builds `dist\MSFS-DSX.exe`.

---

<a id="chinese"></a>

# 中文说明

[English](#english)

把 Microsoft Flight Simulator 2020 / 2024 的实时飞行状态（SimConnect）映射成 PS5 DualSense 的
L2/R2 自适应扳机阻力、扳机振动、灯条颜色和玩家指示灯，通过 DSX（DualSenseX）的本地 UDP 接口发送。

- **已在 MSFS 2024 实机测试**；MSFS 2020 使用同样的 SimConnect 接口，理论上可用，但尚未测试。
- 提供托盘版单文件 exe，双击即用；也可以从源码用命令行运行。
- 核心逻辑只用 Python 标准库；运行时依赖 `SimConnect`（读 MSFS）、`pystray` + `Pillow`（托盘图标）。
- 自带 Mock 遥测回放 + Mock DSX 服务器 + 110 个单元/端到端测试，**不用开游戏、不用插手柄**就能完整自测。

## 目录结构

```
msfs-dsx-triggers/
├─ dsx_flight/
│  ├─ telemetry.py         # 采集/抽象层：FlightState、SimConnect 实时源（自动重连）、回放源、JSONL 录制
│  ├─ engine.py            # 映射引擎：阶段状态机（滞回/去抖）→ 告警叠加 → 扳机/灯效 → 舒适度保护
│  ├─ protocol.py          # DSX 协议：枚举、TriggerEffect、数据包构建
│  ├─ dsx_client.py        # UDP 客户端：去重、保活重发、读回包、Windows UDP 重置怪癖处理
│  ├─ app.py               # 主循环：热键、遥测中断自动回正、退出回正
│  ├─ hotkeys.py           # 全局热键（Win32 RegisterHotKey，全屏游戏里也能用）
│  ├─ config.py            # 配置合并 + 严格校验（键名拼错直接报错）
│  ├─ default_config.toml  # ★ 全部阈值与扳机手感参数（带注释）
│  ├─ scenarios.py         # 模拟飞行场景（关键帧插值）
│  ├─ mock_dsx.py          # Mock DSX 服务器 + 独立协议校验器
│  ├─ selftest.py          # 自测编排
│  ├─ tray.py              # 托盘版（exe 入口）：状态图标、右键菜单、单实例、文件日志
│  ├─ tray_menu.py         # 托盘菜单自绘（悬停蓝底白字，比系统默认醒目）
│  ├─ i18n.py              # 中英文界面文字
│  ├─ sound.py             # 手柄扬声器音效：触发逻辑、合成音、混音、音频输出
│  └─ __main__.py          # 命令行
├─ tests/                  # unittest：协议/配置/引擎/遥测/客户端/热键/主循环/端到端回环
├─ config.example.toml     # 复制为 config.toml 后修改
├─ requirements.txt
├─ requirements-build.txt  # 打包用（PyInstaller）
├─ build_exe.ps1           # 一键自测 + 打包 exe
├─ launcher.py             # exe 入口
├─ dist/MSFS-DSX.exe       # 打包好的托盘版
└─ selftest.py             # 一键自测
```

## 最简单的用法：托盘版 exe（推荐）

`dist\MSFS-DSX.exe` 是打包好的单文件程序，**不需要安装 Python**。

1. 把 `MSFS-DSX.exe` 放到一个单独的文件夹里（例如 `D:\Games\MSFS-DSX\`），双击运行。
2. 右下角托盘出现手柄图标（找不到就点任务栏的 `^` 展开隐藏图标）。第一次运行会在 exe 旁边生成 `config.toml`。
3. 打开 DSX 并启用 UDP（端口默认 6969），再开 MSFS。先开哪个都行，程序会自动等待、自动连接。

**图标右下角圆点的颜色**：🟢 联动中 · 🟡 等待 MSFS / 遥测中断 · 🔴 DSX 没响应（DSX 没开或 UDP 端口不对） · ⚪ 已暂停。鼠标悬停可以看到当前阶段和告警。

**右键菜单**：暂停/恢复联动（双击图标也可以）· 紧急回正 · 手柄扬声器音效（开关）· 语言 (Language) · 打开配置文件 · 重新加载配置（改完手感不用重启）· 打开日志 · 退出。全局热键照常可用。

- **切换语言**：右键托盘 → **语言 (Language)** → 自动 / 中文 / English，立即生效并写入 `config.toml` 的 `[ui] language`。默认“自动”：Windows 是中文就显示中文，否则显示英文。
- 日志在 `%LOCALAPPDATA%\MSFS-DSX\msfs-dsx.log`。
- 同一时间只能运行一个，重复双击会提示“已经在运行”。
- 第一次运行时 Windows SmartScreen 可能提示“未知发布者”，点“更多信息 → 仍要运行”。这是没有代码签名的 exe 的正常现象；个别杀毒软件也可能误报 PyInstaller 打包的程序。
- 想开机自启：按 `Win+R` 输入 `shell:startup`，把 exe 的快捷方式放进去。

**自己重新打包**（改了代码之后）：在项目目录运行下面这条命令，它会先跑完自测，通过了才打包，产物在 `dist\`。

```powershell
powershell -ExecutionPolicy Bypass -File build_exe.ps1
```

## 从源码运行

需要 Python 3.11 及以上（Windows 11）。

```powershell
cd msfs-dsx-triggers
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy config.example.toml config.toml
```

> 如果 `pip install` 报 “system cannot find the path specified”，是 Windows 路径太长，把项目放到短一点的路径（如 `C:\dev\msfs-dsx-triggers`）。

**DSX 设置**：打开 DSX v3 → 设置 → 启用 UDP（Mod 支持），记下端口（默认 6969），填进 `config.toml` 的 `[dsx] port`。

**MSFS 按键绑定**：手柄的 L2 绑**刹车**（左右刹车或整体刹车轴），R2 绑**油门**轴（要和 `[triggers]` 里的角色一致，也可以对调）。

## 使用

所有命令都在项目根目录下运行：

```powershell
python selftest.py                                   # 离线自测（不需要游戏和手柄）
python -m dsx_flight probe                           # 不开游戏，直接给手柄发测试手感，检查 DSX 链路
python -m dsx_flight run                             # 实机：连接 MSFS（没开游戏会自动等待重连）
python -m dsx_flight run --record flight.jsonl       # 实机并录制遥测，之后可离线回放
python -m dsx_flight run --source mock --speed 5     # 用模拟飞行驱动真手柄（5 倍速）
python -m dsx_flight run --source mock --scenario flight.jsonl  # 回放录制的数据
python -m dsx_flight neutral                         # 急停：另开一个终端立即回正
python -m dsx_flight mock-server --port 6970         # 假 DSX，打印收到的每个指令
python -m dsx_flight scenarios                       # 列出内置模拟场景
python -m dsx_flight tray                            # 托盘版（和 exe 一样）
```

**热键**（可在配置里改）：`Ctrl+Alt+F9` 暂停/恢复（暂停即回正）· `Ctrl+Alt+F10` 紧急回正并暂停 · `Ctrl+Alt+F12` 回正并退出。
以下情况都会自动回正并交还 DSX 用户配置：程序退出、按 Ctrl+C、程序崩溃、关掉控制台窗口、遥测中断超过 2 秒。

## 联动逻辑（默认值）

L2 = 刹车，R2 = 油门。阻力 0~8，`start` 是扳机行程上开始起作用的位置（0~9）。

| 阶段 | 判定 | L2（刹车） | R2（油门） | 灯条 |
|---|---|---|---|---|
| 停机 parked | 接地，地速 < 1 kt | 阻力 5（从 2 开始） | 阻力 1 | 深蓝 |
| 滑行 taxi | 接地，1~35 kt | 阻力 3→5，随地速增加 | 颗粒振动，随地速增强 | 橙 |
| 起飞滑跑 | 接地，> 35 kt，本次还没飞过 | 阻力 2 | 跑道振动 2→4，随 IAS | 绿 |
| 爬升 / 巡航 / 下降 | 空中，看垂直速度 ±300 fpm | 阻力 1（轻阻尼） | 阻力 2 / 1 / 1 | 天蓝 / 蓝 / 紫 |
| 进近 approach | 离地 < 2000 ft，放了起落架或襟翼 ≥ 25% | 阻力 1 | 从 1/3 行程开始阻力 3（方便微调） | 白 |
| 着陆滑跑 | 接地，> 35 kt，刚飞过 | 阻力 3→7，随地速 | 阻力 5（防止误加油） | 橙红 |

告警叠加（优先级从高到低，只覆盖它定义的那个扳机）：

| 告警 | 触发 | 扳机效果 | 灯条 |
|---|---|---|---|
| 失速 stall | STALL WARNING 或 IAS < VS1（离地 > 50 ft） | 两扳机强振动（抖杆器） | 红色闪烁 |
| 超速 overspeed | OVERSPEED WARNING 或 IAS > 速度限制 | R2 阻力 8（顶住，提示收油） | 品红闪烁 |
| 过载 high_g | G > 3.8 或 < −1.5 | 两扳机阻力 6 | 黄 |
| 接地 touchdown | 接地瞬间，持续 0.5 s | 两扳机振动，强度随接地垂直速度 | 白 |
| 防抱死 abs | 地速 > 30 kt 且刹车 > 70% | L2 脉冲振动 | 橙红 |
| 失速预警 | IAS < VS1 × 1.15 | R2 轻抖振 | 红橙 |
| 起落架收放中 | 伸出比例在 2%~98% 之间 | L2 轻微嗡嗡振动 | 琥珀闪烁 |

玩家指示灯显示襟翼档位（收上 = 全灭，全放 = 5 颗）。

**防止扳机累手**：阻力或振动 ≥ 6 连续超过 8 秒（振动是 6 秒），自动降到 3（振动降到 2）；回到轻负载 2 秒后计时清零。另有全局强度系数 `intensity` 和上限 `max_force`。

**防抖**：SIM ON GROUND 有 0.3 s 去抖，弹跳着陆不会让阶段来回跳、接地振动只触发一次；地速阈值有滞回；空中阶段最少停留 2 s。

## 手柄扬声器音效（实验功能，默认关闭）

少数“机械感”的声音从 DualSense 自带的扬声器发出，游戏主音仍然走电脑的音箱或耳机，各走各的。内置音效是程序合成的，手柄小喇叭放出来效果一般，所以**默认关闭**。

**开关**：右键托盘，勾选“手柄扬声器音效”就能开启，手柄会响一声“咔-咚”确认；再点一次就关闭。选择会自动保存到 `config.toml`（写入 `[sound] enabled = true/false`），下次启动保持不变。切换时联动会重启一下，扳机会短暂回正。

想要好听，建议用 `file` 把每个音效换成真实录音（见下文）。

- **需要 USB 连接**：只有插线时，Windows 才会把手柄识别成音频设备（“Speakers (DualSense Wireless Controller)”）。蓝牙连接时没有这个设备，音效会自动跳过，扳机和灯效照常工作。
- **不会抢游戏声音**：程序只往手柄这个设备单独输出，不改 Windows 的默认播放设备。
- 开启后，右键菜单会多出“测试手柄扬声器”，点一下手柄会响一声“咔-咚”。

开启后默认会响的音效：

| 音效 | 什么时候响 |
|---|---|
| 起落架电机 | 起落架收放过程中（循环，到位后停止） |
| 起落架锁定 | 起落架完全收上或放下时“咔-咚” |
| 接地 | 主轮接地“咚”一声，音量随接地垂直速度变化 |
| 襟翼 | 每次扳动襟翼手柄“咔哒” |
| 停留刹车 | 拉起或松开停留刹车时，发出棘轮声 |

失速喇叭、超速警告器和接近失速提示也做好了，但**默认关闭**，因为 MSFS 自己会通过电脑音箱播放这些警告。想让警告也从手柄里响，就在 `config.toml` 里调大音量：

```toml
[sound.cues]
stall = { volume = 0.8, file = "" }
overspeed = { volume = 0.7, file = "" }
```

每个音效的 `file` 可以填一个 wav 文件的路径，换成你自己的声音（任意采样率和声道都能用），留空就用内置的合成音。所有内置音效都是程序实时合成的，不含任何采样素材。不想用了，在托盘里取消勾选就行。

## 调参

所有参数都在 `dsx_flight/default_config.toml`（有注释）。在 `config.toml` 里只写要改的键即可。任一参数可以写成区间，再用 `scale_by`（可选 gs / ias / agl / brake / g / touchdown_vs）按飞行变量线性插值：

```toml
[effects.taxi]
brake = { mode = "resistance", start = 2, force = [3, 6], scale_by = "gs", scale_range = [1, 35] }
```

写错键名、类型或超出范围，程序启动时就会报错并指出是哪一项。

## 自测覆盖了什么

`python selftest.py` 会依次：

1. 跑全部 110 个 unittest，包括：协议包构建；独立校验器（先验证它自己能抓到错误）；配置合并与报错；阶段状态机（滞回、去抖、弹跳着陆、空中启动）；每种告警及优先级；按变量插值；强度系数与上限；防疲劳降级与清零；灯效闪烁和亮度；SimConnect 适配层（用假 SimConnect 模块测单位换算、重连、模拟器退出、读取异常）；回放与录制；UDP 去重和保活；端口没人监听时不崩溃；Windows 热键消息循环；暂停/急停/退出/遥测中断的回正时序。
2. 端到端回环：480 秒完整飞行（停机→滑行点刹→起飞→收轮→爬升→巡航→俯冲超速→拉起高 G→失速→下降→进近→接地→重刹 ABS→滑行→停机），在虚拟时间里跑完，所有指令都通过真实 UDP 发给 Mock DSX，并用和发送端**分开写的**协议规格逐包校验，然后打印阶段时间线。

## 已知限制 / 需要实机确认的点

- **枚举数值**：TriggerMode（Resistance=13、AutomaticGun=17…）和 InstructionType（ResetToUserSettings=7…）取自 DSX 官方 C# 示例。如果你的 DSX 版本不同，在 `[dsx.mode_ids]` / `[dsx.instruction_ids]` 里改数值即可，不用改代码。
- **震动**：本工具的“震动”都是**扳机振动**（AutomaticGun 模式），按下扳机才能感觉到；没有使用手柄机身的震动马达（新版 DSX 的 UDP 接口已支持 Rumble，本工具暂未接入）。
- **命令行**：托盘界面、通知、日志和配置报错有中英文；命令行工具（`probe`、`selftest` 等）的输出目前只有中文。
- **手柄扬声器**：只在 USB 连接时可用。Windows 里有时会残留多个 DualSense 音频端点（例如“2- DualSense”和“3- DualSense”），程序会同时输出到所有匹配的端点，保证在用的那个一定会响。想只用某一个，就把 `[sound] device` 写成更完整的设备名。
- **机型数据**：VS1 和速度限制取自 `DESIGN SPEED VS1` / `AIRSPEED BARBER POLE`，不合理的值会被丢弃并改用配置里的 `stall_ias_kt` / `vne_kt`。第三方机型可能提供不准确的数据，这时把 `auto_vspeeds` 设为 `false`。

---

## 真实游戏手动试玩清单

准备：DSX 已运行并启用 UDP，手柄已连接（USB 最稳），MSFS 里 L2 绑刹车、R2 绑油门。建议机型：C172（固定起落架），再用一架可收放起落架的飞机（如 TBM 930）补测第 6 项。

| # | 怎么做 | 预期手感 / 灯效 | ✓ |
|---|---|---|---|
| 0 | 不开游戏，运行 `python -m dsx_flight probe` | 5 步依次能感觉到：无阻力 → L2 轻 / R2 重 → L2 后段阻力 → 两扳机振动 → R2 细颗粒振动；灯条变色；最后回正。**这一步不通，后面都不用测** | ☐ |
| 1 | 开 MSFS，停机坪冷舱或热舱，双击 `MSFS-DSX.exe` | 托盘圆点变绿、悬停显示“联动中：停机”；灯条深蓝；L2 有明显刹车阻力，R2 很轻 | ☐ |
| 2 | 松停机刹车，滑行到 10~25 kt，踩几下刹车 | 灯条变橙；推油门时 R2 有细颗粒振动且随速度增强；L2 阻力随地速变重 | ☐ |
| 3 | 起飞滑跑 | 灯条变绿；R2 跑道振动随速度增强；离地后振动消失、变成轻阻尼，灯条变天蓝 | ☐ |
| 4 | 巡航平飞 1 分钟 | 两扳机都很轻，长时间握着不累；灯条蓝 | ☐ |
| 5 | 关油门慢慢拉杆直到失速 | 先感到 R2 轻微抖振（红橙），失速喇叭响时两扳机强振动 + 红灯闪烁；改出后马上恢复 | ☐ |
| 6 | （可收放起落架飞机）收放起落架；放襟翼 | 收放过程中 L2 轻微嗡嗡、琥珀灯闪；玩家指示灯随襟翼档位增加 | ☐ |
| 7 | 俯冲超过红线，保持 10 秒以上 | R2 突然变很硬 + 品红闪烁；约 8 秒后自动变轻（防疲劳）；减速后恢复 | ☐ |
| 8 | 进近着陆，接地后重刹 | 进近时灯条白、R2 后段有阻力；接地瞬间两扳机“咚”一下（重着陆更强）；高速重刹时 L2 有 ABS 脉冲；滑行、停机时灯条依次变回橙、深蓝 | ☐ |
| 9 | 飞行中按 Ctrl+Alt+F9，再按一次；再用托盘右键菜单做一次 | 第一次：扳机立刻恢复 DSX 原本的设置、圆点变灰；第二次：联动恢复 | ☐ |
| 10 | 按 Ctrl+Alt+F10；然后直接退出 MSFS；最后右键托盘“退出” | 每一种情况扳机都回到 DSX 原本设置，没有扳机卡在重阻力 | ☐ |
| 11 | （可选）USB 连接手柄，右键托盘勾选“手柄扬声器音效”；之后放襟翼、拉停留刹车、着陆 | 测试时手柄响“咔-咚”；扳动襟翼有“咔哒”，拉停留刹车有棘轮声，接地有“咚”，起落架收放有电机声，最后“咔-咚”锁定；电脑音箱里的游戏声音不受影响 | ☐ |

如果某一项手感太重或太轻，记下是哪一项、哪个扳机，在 `config.toml` 里改对应的 `[effects.*]` 或调低 `intensity`。
排查时可以加 `--record test.jsonl` 录下那次飞行，之后用 `--source mock --scenario test.jsonl` 离线复现。
