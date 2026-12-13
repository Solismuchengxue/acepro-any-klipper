#!/bin/bash
# =============================================================================
# Pin a working kernel on a Raspberry Pi 5 with a PCIe USB HAT
# =============================================================================
# Problem: on a Pi 5 with a PCIe to USB HAT (Waveshare, VIA VL805 chip) the newer
# 6.12.x kernels fail to start the HAT's USB controller:
#     xhci_hcd ...: can't setup: -12
# No USB device behind the HAT shows up, so Klipper cannot find the ACE units, the
# toolhead MCU or the expander board ("'NoneType' object has no attribute 'send'").
# Upstream: https://github.com/raspberrypi/linux/issues/7715 (still open when this
# was written). Reported broken: 6.12.109.  Reported working: 6.12.75 and 6.12.96.
#
# What this script does:
#   1. installs the older kernel package if it is not on the system yet
#   2. copies its kernel and initramfs next to config.txt
#   3. points config.txt (Pi 5 only) at them, then syncs (an unflushed write to the
#      FAT boot partition is lost on reboot)
#   4. holds the kernel meta packages so "apt upgrade" does not move you forward
#
# Usage (run on the Pi, as root):
#   sudo bash tools/pin-pi5-kernel.sh --check            # only look, change nothing
#   sudo bash tools/pin-pi5-kernel.sh                    # pin 6.12.96 (default)
#   sudo bash tools/pin-pi5-kernel.sh --kernel 6.12.75   # pin another version
#   sudo bash tools/pin-pi5-kernel.sh --unpin            # go back to the newest kernel
#
# Undo by hand: delete the block between "acepro-kernel-pin" in
# /boot/firmware/config.txt, then reboot.
# =============================================================================

set -u

# Paths can be overridden, which is also how the script is tested.
BOOT_DIR="${BOOT_DIR:-/boot}"                 # holds vmlinuz-<release> and initrd.img-<release>
FW_DIR="${FW_DIR:-/boot/firmware}"            # holds config.txt
[ -f "$FW_DIR/config.txt" ] || { [ -f /boot/config.txt ] && FW_DIR=/boot; }
MOD_DIR="${MOD_DIR:-/lib/modules}"
CONFIG="$FW_DIR/config.txt"
MARK_BEGIN="# >>> acepro-kernel-pin (managed by tools/pin-pi5-kernel.sh, remove with --unpin)"
MARK_END="# <<< acepro-kernel-pin"
PIN_KERNEL_FILE="kernel_pinned.img"
PIN_INITRD_FILE="initrd_pinned.img"
SUFFIX="+rpt-rpi-2712"
META_PKGS="linux-image-rpi-2712 linux-image-rpi-v8 linux-headers-rpi-2712 linux-headers-rpi-v8"

KERNEL_WANTED="6.12.96"
MODE="pin"
FORCE=0

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
ok()   { echo -e "${GREEN}OK${NC}   $*"; }
warn() { echo -e "${YELLOW}WARN${NC} $*"; }
die()  { echo -e "${RED}ERROR${NC} $*" >&2; exit 1; }

ACE_LANG="${ACE_LANG:-zh-CN}"
bi() {
    if [ "$ACE_LANG" = zh-CN ] && [ -n "${2:-}" ]; then printf '%s' "$2"
    else printf '%s' "$1"; fi
}
show_help() {
    if [ "$ACE_LANG" = en ]; then
        sed -n '2,28p' "$0"
        echo "   --lang zh-CN|en    Select display language"
        return
    fi
    cat <<'HELP'
为使用 PCIe USB HAT 的 Raspberry Pi 5 固定可用内核。
若内核日志中出现 xhci_hcd ...: can't setup: -12 且 ACE 或 MCU 消失，请先检查。
上游问题 https://github.com/raspberrypi/linux/issues/7715
编写原脚本时报告 6.12.109 存在问题，6.12.75 与 6.12.96 可用。

  sudo bash tools/pin-pi5-kernel.sh --check           仅检查，不修改
  sudo bash tools/pin-pi5-kernel.sh                   固定 6.12.96
  sudo bash tools/pin-pi5-kernel.sh --kernel 6.12.75  指定其他版本
  sudo bash tools/pin-pi5-kernel.sh --unpin           恢复最新内核
  --lang zh-CN|en                                    选择显示语言

固定操作需要 root 权限，会按需安装内核、复制内核与 initramfs、
修改并备份 config.txt、同步文件系统并锁定内核元软件包。
手动撤销时删除 /boot/firmware/config.txt 中 acepro-kernel-pin 标记间的配置并重启。
HELP
}

while [ $# -gt 0 ]; do
    case "$1" in
        --check)  MODE="check" ;;
        --unpin)  MODE="unpin" ;;
        --kernel) shift; KERNEL_WANTED="${1:-}"; [ -n "$KERNEL_WANTED" ] || die "$(bi "--kernel needs a version, e.g. 6.12.96" "--kernel 需要版本号，例如 6.12.96")" ;;
        --force)  FORCE=1 ;;
        --lang)
            case "${2:-}" in
                en|zh-CN) ACE_LANG="$2"; shift ;;
                *) die "--lang zh-CN | en" ;;
            esac ;;
        -h|--help) show_help; exit 0 ;;
        *) die "$(bi "Unknown option: $1 (try --help)" "未知选项 $1，请参阅 --help")" ;;
    esac
    shift
done

is_pi5() { grep -qa "Raspberry Pi 5" /proc/device-tree/model 2>/dev/null; }

need_root() {
    [ "$(id -u)" -eq 0 ] || [ "${ACEPRO_TEST:-0}" = "1" ] || die "$(bi "Run this as root: sudo bash $0 $*" "请使用 root 权限运行 sudo bash $0 $*")"
}

kernel_log() {
    { dmesg 2>/dev/null; journalctl -k --no-pager 2>/dev/null; } | grep -i "xhci" || true
}

installed_releases() {
    ls "$MOD_DIR" 2>/dev/null | grep -E "rpi-2712$" | sort -V
}

pin_active() { grep -qF "$MARK_BEGIN" "$CONFIG" 2>/dev/null; }

strip_block() {
    # Remove an existing pin block from config.txt (if any), writing to a temp file.
    awk -v b="$MARK_BEGIN" -v e="$MARK_END" '
        $0==b {skip=1; next}
        skip && $0==e {skip=0; next}
        !skip {print}' "$CONFIG" > "$CONFIG.new" || die "$(bi "could not rewrite $CONFIG" "无法重新写入 $CONFIG")"
}

write_config() {
    [ -s "$CONFIG.new" ] || die "$(bi "refusing to write an empty config.txt" "拒绝写入空的 config.txt")"
    cp -a "$CONFIG" "$CONFIG.bak_acepro_$(date +%Y%m%d_%H%M%S)"
    cat "$CONFIG.new" > "$CONFIG"
    rm -f "$CONFIG.new"
    sync
}

hold_meta() {
    [ "${NO_APT:-0}" = "1" ] && return 0
    for p in $META_PKGS; do
        if dpkg -s "$p" >/dev/null 2>&1; then apt-mark "$1" "$p" >/dev/null 2>&1 && ok "apt-mark $1 $p"; fi
    done
}

# --------------------------------------------------------------------------- check
do_check() {
    echo "$(bi "Running kernel : $(uname -r)" "当前内核：$(uname -r)")"
    if is_pi5; then ok "$(bi "Raspberry Pi 5 detected" "已检测到 Raspberry Pi 5")"; else warn "$(bi "This does not look like a Pi 5 (this script is for Pi 5 only)" "当前设备似乎并非 Pi 5（本脚本仅适用于 Pi 5）")"; fi
    echo "$(bi "Installed Pi 5 kernels:" "已安装的 Pi 5 内核：")"; installed_releases | sed 's/^/   /'
    local lines; lines="$(kernel_log)"
    if echo "$lines" | grep -qiE "can't setup|probe.*failed|-12"; then
        warn "$(bi "xhci errors in the kernel log: the USB HAT controller failed to start" "内核日志中出现 xhci 错误，USB HAT 控制器启动失败")"
        echo "$lines" | grep -iE "can't setup|probe.*failed|-12" | head -3 | sed 's/^/   /'
    elif [ -n "$lines" ]; then ok "$(bi "xhci present, no setup errors in the kernel log" "已发现 xhci，内核日志中没有初始化错误")"
    else warn "$(bi "no xhci lines in the kernel log (no USB 3 controller found at all?)" "内核日志中没有 xhci 记录（可能未检测到 USB 3 控制器）")"; fi
    if pin_active; then ok "$(bi "kernel pin is active in $CONFIG" "已在 $CONFIG 中启用内核固定")"; else echo "$(bi "No kernel pin in $CONFIG" "未在 $CONFIG 中固定内核")"; fi
    echo "$(bi "Held packages:" "已锁定的软件包：")"; apt-mark showhold 2>/dev/null | grep -E "linux-(image|headers)" | sed 's/^/   /'
    return 0
}

# --------------------------------------------------------------------------- unpin
do_unpin() {
    need_root --unpin
    [ -f "$CONFIG" ] || die "$(bi "$CONFIG not found" "找不到 $CONFIG")"
    if pin_active; then
        strip_block; write_config; ok "$(bi "pin block removed from $CONFIG" "已从 $CONFIG 移除内核固定配置段")"
    else
        echo "$(bi "No pin block in $CONFIG" "$CONFIG 中没有内核固定配置段")"
    fi
    rm -f "$FW_DIR/$PIN_KERNEL_FILE" "$FW_DIR/$PIN_INITRD_FILE"; sync
    hold_meta unhold
    echo "$(bi "Reboot to use the newest kernel again:  sudo reboot" "重启后恢复使用最新内核：  sudo reboot")"
}

# --------------------------------------------------------------------------- pin
find_release() {
    # newest installed Pi 5 kernel whose release starts with the wanted version
    installed_releases | grep -E "^${KERNEL_WANTED//./\\.}[.+-]" | tail -1
}

do_pin() {
    need_root
    [ -f "$CONFIG" ] || die "$(bi "$CONFIG not found (is this Raspberry Pi OS?)" "找不到 $CONFIG（当前系统是 Raspberry Pi OS 吗？）")"
    if ! is_pi5 && [ "$FORCE" -ne 1 ] && [ "${ACEPRO_TEST:-0}" != "1" ]; then
        die "$(bi "This is not a Pi 5. Nothing to do (use --force to override)." "当前设备并非 Pi 5，未执行操作（使用 --force 可忽略机型检查）。")"
    fi

    local rel; rel="$(find_release)"
    if [ -z "$rel" ]; then
        local pkg="linux-image-${KERNEL_WANTED}${SUFFIX}"
        echo "$(bi "Kernel $KERNEL_WANTED is not installed. Installing $pkg ..." "未安装内核 $KERNEL_WANTED。正在安装 $pkg ...")"
        if [ "${NO_APT:-0}" = "1" ]; then die "$(bi "NO_APT=1 and the kernel is not installed" "已设置 NO_APT=1 且尚未安装所需内核")"; fi
        apt-get update -qq || warn "$(bi "apt-get update failed, trying with the cached package list" "apt-get update 失败，将尝试使用缓存的软件包列表")"
        if ! apt-get install -y "$pkg"; then
            echo
            echo "$(bi "That package is not available from the apt sources. Kernels apt offers:" "apt 软件源没有该软件包。apt 可提供的内核如下：")"
            apt-cache search --names-only '^linux-image-6\.12\..*rpi-2712$' | sort -V | sed 's/ - .*//; s/^/   /'
            die "$(bi "Pick one of those with:  sudo bash $0 --kernel <version>   (for example 6.12.75)" "请从中选择一个版本，例如 6.12.75，使用 sudo bash $0 --kernel <版本号>")"
        fi
        rel="$(find_release)"
        [ -n "$rel" ] || die "$(bi "Installed $pkg but no matching directory appeared in $MOD_DIR" "已安装 $pkg，但在 $MOD_DIR 中未找到对应目录")"
    fi
    ok "$(bi "using kernel $rel" "正在使用内核 $rel")"

    local img="$BOOT_DIR/vmlinuz-$rel" ird="$BOOT_DIR/initrd.img-$rel"
    [ -f "$img" ] || die "$(bi "$img not found: the kernel package did not install its image" "找不到 $img，内核软件包未安装镜像")"

    cp "$img" "$FW_DIR/$PIN_KERNEL_FILE" || die "$(bi "could not copy the kernel to $FW_DIR" "无法将内核复制到 $FW_DIR")"
    cmp -s "$img" "$FW_DIR/$PIN_KERNEL_FILE" || die "$(bi "kernel copy does not match, boot partition full?" "内核副本不匹配，请检查启动分区是否已满")"
    local use_initrd=0
    if [ -f "$ird" ]; then
        cp "$ird" "$FW_DIR/$PIN_INITRD_FILE" || die "$(bi "could not copy the initramfs to $FW_DIR" "无法将 initramfs 复制到 $FW_DIR")"
        cmp -s "$ird" "$FW_DIR/$PIN_INITRD_FILE" || die "$(bi "initramfs copy does not match, boot partition full?" "initramfs 副本不匹配，请检查启动分区是否已满")"
        use_initrd=1
    else
        warn "$(bi "no initramfs for $rel; booting without one (fine on Raspberry Pi OS images)" "$rel 没有 initramfs，将不使用它启动（适用于 Raspberry Pi OS 镜像）")"
    fi
    sync

    strip_block
    {
        echo ""
        echo "$MARK_BEGIN"
        echo "[pi5]"
        echo "kernel=$PIN_KERNEL_FILE"
        if [ "$use_initrd" -eq 1 ]; then
            echo "auto_initramfs=0"
            echo "initramfs $PIN_INITRD_FILE followkernel"
        fi
        echo "[all]"
        echo "$MARK_END"
    } >> "$CONFIG.new"
    write_config
    ok "$(bi "config.txt now boots $rel on the Pi 5 (backup saved next to it)" "已设置 config.txt 以在 Pi 5 上启动 $rel（备份位于同一目录）")"

    hold_meta hold
    echo
    echo "$(bi "Done. Reboot, then check:" "已完成。重启后检查：")"
    echo "   sudo reboot"
    echo "$(bi "   uname -r                      # should show $rel" "   uname -r                      # 应显示 $rel")"
    echo "$(bi "   dmesg | grep -i xhci          # no 'can't setup: -12'" "   dmesg | grep -i xhci          # 不应出现 'can't setup: -12'")"
    echo "$(bi "   lsusb                         # the ACE units / MCUs are listed again" "   lsusb                         # 应重新列出 ACE 设备和 MCU")"
}

case "$MODE" in
    check) do_check ;;
    unpin) do_unpin ;;
    pin)   do_pin ;;
esac
