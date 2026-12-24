#!/usr/bin/env python3
# kill_port.py
# 用法：

# 预览，不杀


#   python3 src/main/hotmaxx/工具/kill_port.py.py 8000
# 直接结束
#   python3 src/main/hotmaxx/工具/kill_port.py.py 8000 --kill
# 直接强制结束
#   python3 src/main/hotmaxx/工具/kill_port.py.py 8000 --force
import argparse
import os
import re
import signal
import subprocess
import sys


def find_pids(port: int):
    """使用 macOS 自带 lsof 查询监听指定端口的 PID。"""
    try:
        result = subprocess.run(
            ["lsof", "-ti", f":{port}"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        print("错误：未找到 lsof，请确认 macOS 系统命令完整。")
        sys.exit(1)

    if result.returncode not in (0, 1):
        print(f"查询失败：{result.stderr.strip()}")
        sys.exit(1)

    pids = []
    for value in result.stdout.split():
        if not re.fullmatch(r"\d+", value):
            continue
        pid = int(value)
        if pid == os.getpid():
            continue
        pids.append(pid)

    return sorted(set(pids))


def get_process_info(pid: int):
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "pid=,user=,comm="],
            capture_output=True,
            text=True,
            check=False,
        )
        line = result.stdout.strip()
        return line or f"PID {pid}（进程可能已退出）"
    except Exception as exc:
        return f"PID {pid}（信息读取失败：{exc}）"


def kill_pid(pid: int, force: bool):
    try:
        if force:
            os.kill(pid, signal.SIGKILL)
            print(f"已强制结束 PID {pid}（SIGKILL）")
        else:
            os.kill(pid, signal.SIGTERM)
            print(f"已请求 PID {pid} 正常退出（SIGTERM）")
    except ProcessLookupError:
        print(f"PID {pid} 已不存在，跳过")
    except PermissionError:
        print(f"权限不足，无法结束 PID {pid}，可尝试：sudo python3 kill_port.py {pid}")
    except OSError as exc:
        print(f"结束 PID {pid} 失败：{exc}")


def main():
    parser = argparse.ArgumentParser(description="查看并结束占用 macOS 端口的进程")
    parser.add_argument("port", type=int, help="端口号，例如 8080")
    parser.add_argument("--kill", action="store_true", help="发送 SIGTERM 请求进程退出")
    parser.add_argument("--force", action="store_true", help="直接发送 SIGKILL，可能导致未保存数据丢失")
    args = parser.parse_args()

    if not 1 <= args.port <= 65535:
        print("错误：端口号必须在 1～65535 之间")
        sys.exit(1)

    pids = find_pids(args.port)

    if not pids:
        print(f"端口 {args.port} 当前没有被占用")
        return

    print(f"端口 {args.port} 被以下进程占用：")
    for pid in pids:
        print(f"  {get_process_info(pid)}")

    if not args.kill and not args.force:
        print("\n当前只是预览。确认无误后执行：")
        print(f"  python3 {__file__} {args.port} --kill")
        print(f"  python3 {__file__} {args.port} --force")
        return

    for pid in pids:
        kill_pid(pid, args.force)

    if args.kill:
        import time
        time.sleep(0.5)
        remaining = find_pids(args.port)
        if remaining:
            print("以下进程仍未退出，确认后可强制结束：")
            for pid in remaining:
                print(f"  {get_process_info(pid)}")
            print(f"  python3 {__file__} {args.port} --force")


if __name__ == "__main__":
    main()
