#!/usr/bin/env python3
"""树莓派主机预检的纯判定测试。"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

DEPLOYMENT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = DEPLOYMENT_ROOT / "healthcheck/check_pi_host.py"
SPEC = importlib.util.spec_from_file_location("check_pi_host", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)

BENCH_SPEC = importlib.util.spec_from_file_location("check_pi_bench", SCRIPT.with_name("check_pi_bench.py"))
assert BENCH_SPEC and BENCH_SPEC.loader
BENCH = importlib.util.module_from_spec(BENCH_SPEC)
BENCH_SPEC.loader.exec_module(BENCH)

GIB = MODULE.GIB
PiFacts = MODULE.PiFacts
evaluate = MODULE.evaluate


def baseline(**overrides):
    values = {
        "arch": "aarch64",
        "model": "Raspberry Pi 5 Model B Rev 1.1",
        "os_id": "debian",
        "version_id": "13",
        "codename": "trixie",
        "memory_kib": 8 * 1024 ** 2,
        "root_bytes": 59 * GIB,
        "docker_available": True,
        "compose_available": True,
        "devices": frozenset({"/dev/i2c-1", "/dev/ttyAMA0"}),
        "registered_devices": frozenset({"/dev/i2c-1", "/dev/ttyAMA0"}),
        "serial_console_args": (),
        "present_groups": frozenset(MODULE.REQUIRED_GROUPS),
        "chrony_state": "active",
        "chronyc_tracking": (
            "Reference ID    : 0A1B2C3D (time.example.net)\n"
            "Stratum         : 3\n"
            "System time     : 0.000012 seconds fast of NTP time\n"
        ),
    }
    values.update(overrides)
    return PiFacts(**values)


class TestBench(unittest.TestCase):
    def test_32gb_inventory_does_not_clear_base(self):
        output = StringIO()
        with patch.object(BENCH, "collect_facts", return_value=baseline(root_bytes=29 * GIB)), \
                patch.object(BENCH, "serial_candidates", return_value=["ttyUSB0"]), \
                patch.object(BENCH.os, "access", return_value=True), \
                patch.object(BENCH, "camera_check", return_value=("PASS", "camera")), redirect_stdout(output):
            self.assertEqual(BENCH.main(["--json"]), 0)
        report = json.loads(output.getvalue())
        self.assertFalse(report["base_ok"])
        self.assertEqual(report["counts"], {"PASS": 3, "FAIL": 0, "SKIP": 0})
        self.assertIn("54 GiB", report["base_failures"][0])
        self.assertNotIn("Reference ID", output.getvalue())

    def test_debug_uart_and_video_nodes_are_not_candidates(self):
        with tempfile.TemporaryDirectory() as directory:
            dev = Path(directory)
            for name in ("ttyAMA10", "serial0", "video0", "ttyUSB0", "ttyACM1", "ttyAMA0", "ttyUSB0.bak"):
                (dev / name).touch()
            self.assertEqual(BENCH.serial_candidates(dev), [])
            with patch.object(Path, "is_char_device", return_value=True):
                self.assertEqual(BENCH.serial_candidates(dev), ["ttyACM1", "ttyAMA0", "ttyUSB0"])

    def test_missing_serial_fails_even_with_camera_skipped(self):
        with patch.object(BENCH.shutil, "which", return_value=None):
            result = BENCH.inventory(baseline(), [])
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["counts"], {"PASS": 1, "FAIL": 1, "SKIP": 1})

    def test_camera_tool_absent_is_skip(self):
        with patch.object(BENCH.shutil, "which", return_value=None), \
                patch.object(BENCH.os, "access", return_value=True):
            self.assertEqual(BENCH.inventory(baseline(), ["ttyAMA0"])["exit_code"], 2)

    def test_console_and_permissions_fail(self):
        self.assertEqual(BENCH.serial_check(["ttyAMA0"], ("console=serial0,115200",))[0], "FAIL")
        with patch.object(BENCH.os, "access", return_value=False):
            self.assertEqual(BENCH.serial_check(["ttyACM0"], ())[0], "FAIL")

    @patch.object(BENCH.shutil, "which", return_value="rpicam-hello")
    def test_camera_only_lists_and_omits_paths(self, _which):
        line = "0 : sensor [4608x2592 10-bit RGGB] (/private/device)\n"
        with patch.object(BENCH.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, line)) as run:
            status, detail = BENCH.camera_check()
        self.assertEqual(run.call_args[0][0], ["rpicam-hello", "--list-cameras"])
        self.assertEqual(status, "PASS")
        self.assertIn("4608x2592", detail)
        self.assertNotIn("private", detail)

    @patch.object(BENCH.shutil, "which", return_value="rpicam-hello")
    def test_camera_rejects_empty_list_nonzero_and_timeout(self, _which):
        with patch.object(BENCH.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "No cameras available!")
            self.assertEqual(BENCH.camera_check()[0], "FAIL")
            run.return_value = subprocess.CompletedProcess([], 1, "0 : sensor [3280x2464]")
            self.assertEqual(BENCH.camera_check()[0], "FAIL")
            run.side_effect = subprocess.TimeoutExpired("rpicam-hello", 10)
            self.assertEqual(BENCH.camera_check()[0], "FAIL")


class TestBaseStage(unittest.TestCase):
    def test_confirmed_reference_platform_passes(self):
        self.assertTrue(all(item.ok for item in evaluate(baseline(), "base", "car")))

    def test_current_32gb_card_is_rejected(self):
        results = evaluate(baseline(root_bytes=29 * GIB), "base", "car")
        self.assertFalse(next(item for item in results if item.name == "系统盘").ok)

    def test_wrong_architecture_is_rejected(self):
        results = evaluate(baseline(arch="x86_64"), "base", "car")
        self.assertFalse(next(item for item in results if item.name == "架构").ok)

    def test_debian_12_is_not_the_new_baseline(self):
        facts = baseline(version_id="12", codename="bookworm")
        results = evaluate(facts, "base", "car")
        self.assertFalse(next(item for item in results if item.name == "宿主系统").ok)

    def test_lower_memory_variant_is_rejected(self):
        results = evaluate(baseline(memory_kib=4 * 1024 ** 2), "base", "car")
        self.assertFalse(next(item for item in results if item.name == "内存").ok)


class TestDeployStage(unittest.TestCase):
    def test_base_stage_does_not_require_docker_yet(self):
        facts = baseline(docker_available=False, compose_available=False)
        self.assertTrue(all(item.ok for item in evaluate(facts, "base", "car")))

    def test_deploy_stage_requires_docker_and_compose(self):
        facts = baseline(docker_available=False, compose_available=False)
        results = evaluate(facts, "deploy", "drone")
        self.assertFalse(next(item for item in results if item.name == "Docker Engine").ok)
        self.assertFalse(next(item for item in results if item.name == "Docker Compose").ok)

    def test_car_requires_external_i2c_bus(self):
        results = evaluate(
            baseline(
                devices=frozenset({"/dev/ttyAMA0"}),
                registered_devices=frozenset({"/dev/ttyAMA0"}),
            ),
            "deploy",
            "car",
        )
        check = next(item for item in results if item.name == "车机 I²C")
        self.assertFalse(check.ok)
        self.assertIn("启用 dtparam=i2c_arm=on", check.detail)

    def test_drone_does_not_assume_car_i2c_contract(self):
        results = evaluate(
            baseline(devices=frozenset({"/dev/ttyAMA0"})), "deploy", "drone"
        )
        self.assertNotIn("车机 I²C", {item.name for item in results})
        self.assertTrue(all(item.ok for item in results))

    def test_debug_uart_does_not_satisfy_40_pin_header_contract(self):
        facts = baseline(
            devices=frozenset({"/dev/i2c-1", "/dev/ttyAMA10"}),
            registered_devices=frozenset({"/dev/i2c-1"}),
        )
        results = evaluate(facts, "deploy", "car")
        self.assertFalse(next(item for item in results if item.name == "40 针排针 UART").ok)

    def test_registered_but_hidden_devices_report_mount_boundary(self):
        facts = baseline(devices=frozenset())
        results = evaluate(facts, "deploy", "car")
        for name in ("车机 I²C", "40 针排针 UART"):
            check = next(item for item in results if item.name == name)
            self.assertFalse(check.ok)
            self.assertIn("内核已注册", check.detail)
            self.assertIn("mount namespace", check.detail)

    def test_serial_console_is_rejected_at_deploy_stage(self):
        facts = baseline(serial_console_args=("console=serial0,115200",))
        results = evaluate(facts, "deploy", "car")
        check = next(item for item in results if item.name == "串口登录控制台")
        self.assertFalse(check.ok)
        self.assertIn("console=serial0,115200", check.detail)

    def test_base_stage_does_not_require_serial_console_removal(self):
        facts = baseline(serial_console_args=("console=ttyAMA10,115200",))
        self.assertTrue(all(item.ok for item in evaluate(facts, "base", "car")))


class TestSerialConsoleParsing(unittest.TestCase):
    def test_only_serial_console_arguments_are_returned(self):
        cmdline = (
            "console=tty1 root=/dev/mmcblk0p2 console=serial0,115200 "
            "console=ttyAMA0,9600 console=ttyS1"
        )
        self.assertEqual(
            MODULE.find_serial_console_args(cmdline),
            ("console=serial0,115200", "console=ttyAMA0,9600", "console=ttyS1"),
        )


class TestJsonOutput(unittest.TestCase):
    def test_device_sets_become_sorted_lists(self):
        facts = baseline(
            devices=frozenset({"/dev/ttyAMA0", "/dev/i2c-1"}),
            registered_devices=frozenset({"/dev/ttyAMA0", "/dev/i2c-1"}),
        )
        values = MODULE.facts_for_json(facts)
        expected = ["/dev/i2c-1", "/dev/ttyAMA0"]
        self.assertEqual(values["devices"], expected)
        self.assertEqual(values["registered_devices"], expected)


class TestHostUserContract(unittest.TestCase):
    def test_installer_resolves_numeric_uid_instead_of_username(self):
        text = (DEPLOYMENT_ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertIn("HOST_UID=1000", text)
        self.assertIn('getent passwd "${HOST_UID}"', text)
        self.assertIn('-o "${HOST_UID}"', text)
        self.assertNotIn("-o airground", text)

    def test_edge_and_health_units_use_numeric_uid(self):
        units = (
            "air-ground-car-edge.service",
            "air-ground-drone-edge.service",
            "air-ground-healthcheck.service",
        )
        for filename in units:
            with self.subTest(unit=filename):
                text = (DEPLOYMENT_ROOT / "systemd" / filename).read_text(
                    encoding="utf-8"
                )
                self.assertIn("User=1000", text)
                self.assertNotIn("User=airground", text)


class TestInstalledStageContract(unittest.TestCase):
    """installed 阶段查的是 install.sh 的产物，不是安装前的接口。"""

    def test_deploy_stage_does_not_check_installer_outputs(self):
        names = {item.name for item in evaluate(baseline(), "deploy", "car")}
        self.assertNotIn("部署用户组", names)
        self.assertNotIn("chrony 服务", names)
        self.assertNotIn("chrony 时间源", names)

    def test_installed_stage_passes_on_healthy_host(self):
        self.assertTrue(
            all(item.ok for item in evaluate(baseline(), "installed", "drone"))
        )

    def test_missing_group_is_rejected_before_installer_aborts(self):
        facts = baseline(
            present_groups=frozenset({"docker", "dialout", "plugdev", "video"})
        )
        results = evaluate(facts, "installed", "drone")
        check = next(item for item in results if item.name == "部署用户组")
        self.assertFalse(check.ok)
        self.assertIn("i2c", check.detail)

    def test_inactive_chrony_is_rejected(self):
        results = evaluate(baseline(chrony_state="inactive"), "installed", "drone")
        check = next(item for item in results if item.name == "chrony 服务")
        self.assertFalse(check.ok)
        self.assertIn("inactive", check.detail)

    def test_unsynchronised_chrony_is_rejected_despite_reference_id_line(self):
        # chronyd 未同步时也会打 Reference ID 行（全零），只有 Stratum 能区分。
        facts = baseline(
            chronyc_tracking=(
                "Reference ID    : 00000000 (.)\n"
                "Stratum         : 0\n"
            )
        )
        results = evaluate(facts, "installed", "drone")
        check = next(item for item in results if item.name == "chrony 时间源")
        self.assertFalse(check.ok)
        self.assertIn("Stratum=0", check.detail)

    def test_missing_stratum_line_is_rejected(self):
        facts = baseline(chronyc_tracking="Reference ID    : 0A1B2C3D (time.example.net)\n")
        results = evaluate(facts, "installed", "drone")
        check = next(item for item in results if item.name == "chrony 时间源")
        self.assertFalse(check.ok)
        self.assertIn("Stratum", check.detail)

    def test_daemon_error_is_not_mistaken_for_chronyc_output(self):
        facts = baseline(chronyc_tracking="506 Cannot talk to daemon")
        results = evaluate(facts, "installed", "drone")
        check = next(item for item in results if item.name == "chrony 时间源")
        self.assertFalse(check.ok)
        self.assertIn("Cannot talk to daemon", check.detail)

    def test_empty_chronyc_output_is_rejected(self):
        results = evaluate(baseline(chronyc_tracking=""), "installed", "drone")
        check = next(item for item in results if item.name == "chrony 时间源")
        self.assertFalse(check.ok)
        self.assertIn("无输出", check.detail)

    def test_base_stage_does_not_require_docker_group_yet(self):
        facts = baseline(present_groups=frozenset({"dialout", "i2c"}))
        self.assertTrue(all(item.ok for item in evaluate(facts, "base", "car")))


class TestGroupParsing(unittest.TestCase):
    def test_group_names_are_read_from_etc_group_format(self):
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", suffix=".group", delete=False
        ) as handle:
            handle.write("# 注释\ndocker:x:999:\n\ni2c:x:998:airground\n")
            path = Path(handle.name)
        try:
            self.assertEqual(
                MODULE.read_present_groups(path), frozenset({"docker", "i2c"})
            )
        finally:
            path.unlink()

    def test_missing_group_file_is_empty_instead_of_raising(self):
        self.assertEqual(
            MODULE.read_present_groups(Path("/nonexistent/etc/group")), frozenset()
        )


if __name__ == "__main__":
    unittest.main()
