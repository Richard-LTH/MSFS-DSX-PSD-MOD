"""PyInstaller 打包入口（托盘版）。源码运行：python -m dsx_flight tray"""
import sys

from dsx_flight.tray import main

if __name__ == "__main__":
    sys.exit(main())
