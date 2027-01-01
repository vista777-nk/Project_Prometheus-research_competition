# Pi 5 首次接收与台架首检

2027-01-02，负责人报告 Pi 5（8 GB 内存、32 GB 卡）已联网可远程访问，
STM32F407VET6 和一只摄像头已接入。系统发行版、MCU 固件、USB 数据通路、
相机型号及图像质量均待核对。设备显示名称不能用来判定发行版。

本轮只用普通账户、Git 和 Python 3。在现有系统上执行，不需要 ROS、Docker、
pyserial 或 sudo。不改启动配置、不烧录、不启动服务、不发送串口数据、不采图。

## 1. 在 Pi 上接收

在家目录新建独立的稀疏检出，避开厂商资料和历史大文件。已有同名目录时先看
`git status --short --branch` 与 `git remote get-url origin`，确认来源后另选空目录，
不要覆盖现场改动。首次下载需要 GitHub 访问权限。

```bash
cd ~ &&
git clone --depth 1 --filter=blob:none --sparse -b feat/pi5-bench-preflight \
  https://github.com/vista777-nk/Project_Prometheus-research_competition.git prometheus-bench &&
cd prometheus-bench &&
git sparse-checkout set src docs scripts project-prometheus-tasks &&
git status --short --branch && git log -1 --oneline
```

此检出只供首检。已在目标分支且工作区干净时可用 `git pull --ff-only` 更新。
要跑全仓门禁，请用完整检出。

## 2. 先验证本地协议，再盘点设备

在仓库根运行。第一条只对协议样本做离线自测，不打开任何端口。失败时先处理代码或检出问题。

```bash
bash src/deployment/test/test-serial-loopback.sh --self-test &&
python3 -B src/deployment/healthcheck/check_pi_bench.py
echo "exit=$?"
```

首检退出码只对应主机、串口候选、相机枚举这三项。全部通过返回 0，有失败返回 1，
只有跳过而没有失败返回 2。脚本另列正式 `base` 结果。32 GB 卡的根分区低于 54 GiB
时，**正式 base 仍应失败**。系统与 Debian 13 Trixie 不匹配也会单列。
即使枚举均通过，也不要在此阶段运行 `install.sh` 或启动边缘服务。

| 结果 | 现场如何判断 |
|---|---|
| 主机 | 核对 Pi 5、aarch64、可见内存至少 7 GiB。用 `df -h /` 看剩余空间。 |
| 只有 `ttyAMA0` | 仅发现板载 UART。不能据此确认 USB 已传数据或已识别 STM32。`ttyAMA10` 是调试口，排除在外。 |
| 出现 `ttyACM*` 或 `ttyUSB*` | 只代表有串口候选。用 `lsusb -t` 和 `id -nG` 在本地核对驱动及用户组。不要自动选第一个端口。 |
| 没有候选、缺少权限或检测到串口控制台 | 停在枚举。由负责人核实接口、当前固件与占用情况。不要用 sudo 绕过权限。 |
| 相机枚举 PASS | 仅记录序号和分辨率。要看传感器型号，在本机运行 `rpicam-hello --list-cameras`，旧工具名为 `libcamera-hello`。 |
| 相机 SKIP / FAIL | 缺少上述两个工具时跳过。命令超时、非零退出、空列表或格式无法识别时失败。保留原始输出供本机排查。`/dev/video*` 数量不能证明相机在线。 |

相机枚举格式参考 [Raspberry Pi 相机工具文档](https://www.raspberrypi.com/documentation/accessories/camera-software.html#list-cameras)。
仓库[麦轮板配置](../../src/firmware/stm32_mecanum/src/board_config.h)使用 USART1、
115200 8N1。板上 USB 有供电不能证明已桥接该串口。未核实固件、接口和安全条件前，
不要去掉 `--self-test`。正式回路测试还要求匹配的 PONG 和四路超声波帧。

## 3. 留存本次结果

需要机器可读记录时，单独运行下列命令。每次分配新目录，失败结果也保留在仓库外。

```bash
out=$(mktemp -d "$HOME/pi5-bench.XXXXXXXX") || exit 1
date -u +%FT%TZ > "$out/time.txt"
git rev-parse HEAD > "$out/commit.txt"
python3 -B src/deployment/healthcheck/check_pi_bench.py --json > "$out/report.json"
rc=$?
printf 'exit=%s\n' "$rc" > "$out/exit.txt"
cat "$out/report.json" "$out/exit.txt"
echo "$out"
```

回传前核对摘要，附操作者、实际接口和未验证项。不要提交原始日志、序列号、
网络地址或照片。后续由负责人按[现场交接 §4–7](./AI_HANDOFF.md)安排实机验证。
单相机枚举不关闭双 CSI 验收，也不改变车机与无人机的角色配置。
