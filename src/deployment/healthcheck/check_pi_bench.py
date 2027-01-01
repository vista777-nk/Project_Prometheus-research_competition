#!/usr/bin/env python3
"""Pi 5 首次台架盘点。只枚举，不打开串口、不采集图像、不执行安装。"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from check_pi_host import GIB, MIN_MEMORY_KIB, PiFacts, collect_facts, evaluate


def serial_candidates(dev: Path = Path("/dev")) -> list[str]:
    """只返回已知类型的字符设备名，不读取带序列号的 by-id 链接。"""
    return sorted(
        path.name for path in dev.iterdir()
        if re.fullmatch(r"ttyAMA0|tty(?:ACM|USB)[0-9]+", path.name)
        and path.is_char_device()
    )


def serial_check(names: list[str], consoles: tuple[str, ...]) -> tuple[str, str]:
    if not names:
        return "FAIL", "未见 ttyAMA0、ttyACM* 或 ttyUSB*，请核实实际数据接口"
    nodes = ["/dev/" + name for name in names]
    detail = "、".join(nodes) + "（仅候选，未确认 MCU 身份）"
    if consoles:
        return "FAIL", detail + "，存在串口控制台参数，先排除占用"
    if not any(os.access(node, os.R_OK | os.W_OK) for node in nodes):
        return "FAIL", detail + "，当前用户对所有候选均缺少读写权限"
    return "PASS", detail + "，至少一个候选具备读写权限"


def camera_check() -> tuple[str, str]:
    for tool in ("rpicam-hello", "libcamera-hello"):
        if shutil.which(tool):
            break
    else:
        return "SKIP", "未找到 rpicam-hello 或 libcamera-hello，未检查相机"
    try:
        result = subprocess.run(
            [tool, "--list-cameras"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=10, text=True, errors="replace", check=False,
        )
    except subprocess.TimeoutExpired:
        return "FAIL", f"{tool} 枚举超时（10 秒）"
    except OSError:
        return "FAIL", f"无法执行 {tool}"
    if result.returncode:
        return "FAIL", f"{tool} 枚举失败，退出码 {result.returncode}"
    # 无相机时工具也可能返回 0。只保留序号与分辨率，不回显设备路径和日志。
    cameras = re.findall(r"^[ \t]*(\d+)\s*:\s*[^\n\[]+\[(\d+x\d+)\b", result.stdout, re.M)
    if not cameras:
        return "FAIL", f"{tool} 未列出可识别的相机，请在本机核对 --list-cameras 输出"
    return "PASS", tool + " " + "、".join(f"#{i} {size}" for i, size in cameras) + "（未采图）"


def inventory(facts: PiFacts, names: list[str]) -> dict:
    base = evaluate(facts, "base", "car")
    host_ok = (
        facts.arch == "aarch64" and "Raspberry Pi 5" in facts.model
        and facts.memory_kib >= MIN_MEMORY_KIB
    )
    checks = {
        "主机": ("PASS" if host_ok else "FAIL",
               f"{facts.model or '未知主板'} / {facts.arch} / {facts.memory_kib / 1024 ** 2:.1f} GiB"),
        "串口候选": serial_check(names, facts.serial_console_args),
        "相机枚举": camera_check(),
    }
    counts = {key: sum(status == key for status, _ in checks.values()) for key in ("PASS", "FAIL", "SKIP")}
    return {
        "bench": {key: {"status": status, "detail": detail} for key, (status, detail) in checks.items()},
        "counts": counts,
        "root_gib": round(facts.root_bytes / GIB, 1),
        "base_ok": all(item.ok for item in base),
        "base_failures": [item.detail for item in base if not item.ok],
        "exit_code": 1 if counts["FAIL"] else 2 if counts["SKIP"] else 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="输出台架盘点摘要")
    args = parser.parse_args(argv)
    try:
        report = inventory(collect_facts(), serial_candidates())
    except (OSError, ValueError) as exc:
        error = f"无法读取主机信息，请在 Pi 的 Linux 宿主机执行（{type(exc).__name__}）"
        print(json.dumps({"error": error, "exit_code": 1}, ensure_ascii=False) if args.json else f"[FAIL] {error}")
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        for label, item in report["bench"].items():
            print(f"[{item['status']}] {label}　{item['detail']}")
        print("台架枚举合计　" + " / ".join(f"{s} {n}" for s, n in report["counts"].items()))
        print(f"根分区 {report['root_gib']} GiB，正式 base {'PASS' if report['base_ok'] else 'FAIL'}")
        for detail in report["base_failures"]:
            print(f"  {detail}")
        print("退出码只反映台架枚举。未验证 STM32 通信、相机成像或部署条件，请勿据此启动服务。")
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
