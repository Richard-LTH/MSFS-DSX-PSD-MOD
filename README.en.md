# MSFS-DSX: DualSense adaptive triggers for Microsoft Flight Simulator

[中文说明](README.md)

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

**The tray menu and the comments in the config file are in Chinese.** The menu, top to bottom: status, pause/resume, neutral triggers now, controller speaker sounds (experimental, off by default), open config, reload config, open log, quit.

Icon dot: green = active, yellow = waiting for the simulator, red = DSX not responding, grey = paused.

Hotkeys: `Ctrl+Alt+F9` pause/resume, `Ctrl+Alt+F10` neutral and pause, `Ctrl+Alt+F12` quit. On pause, quit or lost simulator data, the controller goes back to your own DSX profile.

## Tuning

Edit `config.toml` next to the exe, then choose reload config (重新加载配置) in the tray menu. Start with `intensity` (0.0 to 1.0) under `[triggers]`. Every option is in [default_config.toml](dsx_flight/default_config.toml).

## Build from source

```powershell
powershell -ExecutionPolicy Bypass -File build_exe.ps1
```

This runs the self-test first, then builds `dist\MSFS-DSX.exe`.
