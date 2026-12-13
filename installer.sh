#!/bin/bash

# =============================================================================
# ACE Pro for Klipper - installer
# =============================================================================
# One installer for three kinds of printer software:
#   Klipper      mainline Klipper (Voron, RatRig, ...)
#   Kalico       the Klipper fork
#   Simple AF    Pellcorp's Simple AF (Creality K1 family, Kalico based)
#
# ./installer.sh                 install (asks a few plain questions first)
# ./installer.sh --update        update the driver and macros, keep your settings
# ./installer.sh --update --auto  same, but asks nothing and does not restart (used by Software Updates)
# ./installer.sh --check         report problems, change nothing
# ./installer.sh --repair        restore links and includes (for example after a Simple AF update)
# ./installer.sh --undo [DIR]    put back the files saved before the last install
# ./installer.sh --uninstall     remove everything the installer added (saved first, so --undo brings it back)
# ./installer.sh --doctor        find problems, explain them, and offer a fix for each (asks before changing anything)
# ./installer.sh --support-bundle  collect logs and config (secrets removed) to share
# ./installer.sh --dry-run       go through the questions, show what would change, change nothing
# ./installer.sh --lang zh-CN|en  select language (new installations default to zh-CN)
# ./installer.sh --help
#
# Compatible with: Raspberry Pi OS, Debian, Ubuntu. Needs bash and python3.
# =============================================================================

set -u

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
DIM='\033[2m'
NC='\033[0m' # No Color

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
VERSION="$(tr -d '[:space:]' < "$SCRIPT_DIR/VERSION" 2>/dev/null || true)"
VERSION="${VERSION:-dev}"

# Resolve installation user/home for defaults (works when run via sudo).
INSTALL_USER="${SUDO_USER:-$(id -un)}"
INSTALL_HOME="$(getent passwd "$INSTALL_USER" 2>/dev/null | cut -d: -f6 || true)"
[ -n "$INSTALL_HOME" ] || INSTALL_HOME="$HOME"
INSTALL_HOME="${ACE_INSTALL_HOME:-$INSTALL_HOME}"      # tests point this at a fake home

TESTING="${ACE_INSTALLER_TEST:-0}"                     # 1 = never restart services, never run pip
MODE="install"
REQUEST_LANG=""
export ACE_LANG=zh-CN

# Only display strings pass through bi. Never translate shell flags, values,
# paths, exit codes or the records that --undo consumes.
bi() {
    if [ "$ACE_LANG" = zh-CN ] && [ -n "${2:-}" ]; then
        printf '%s' "$2"
    else
        printf '%s' "$1"
    fi
}

select_language() {
    local dir="${CONFIG_DIR:-$INSTALL_HOME/printer_data/config}" saved=""
    if [ -n "$REQUEST_LANG" ]; then
        ACE_LANG="$REQUEST_LANG"
    elif [ -f "$dir/acepro-install.conf" ] || [ -f "$dir/acepro.cfg" ] || [ "$MODE" = update ]; then
        saved="$(kv_get "$dir/acepro-install.conf" LANGUAGE 2>/dev/null || true)"
        if [ -z "$saved" ] && [ -f "$dir/acepro_setting.cfg" ]; then
            saved="$(cfg_get "$dir/acepro_setting.cfg" ace language)"
        fi
        case "$saved" in zh-CN) ACE_LANG=zh-CN ;; *) ACE_LANG=en ;; esac
    else
        ACE_LANG=zh-CN
    fi
}

DRY=0
AUTO=0                                                 # 1 = no questions: take every default (--update --auto)
UNDO_ARG=""
KLIPPER_DIR="${ACE_KLIPPER_DIR:-}"
CONFIG_DIR="${ACE_CONFIG_DIR:-}"
BACKUP_ROOT="$INSTALL_HOME/acepro-backup"
MOONRAKER_URL="http://127.0.0.1:7125"
CFG_TOOL="$SCRIPT_DIR/tools/ace_cfg_tool.py"
VALIDATOR="$SCRIPT_DIR/tools/validate_config.py"

# Answers (filled by the questions, or read from acepro-install.conf on update)
PROFILE=""
ACE_COUNT=1
AUTO_DISABLED_TEMPS=none
NOZZLE_PIN=""
HAVE_RDM=0;     RDM_PIN=""
HAVE_ENCODER=0; ENCODER_PIN=""
HAVE_SERVO=0;   SERVO_PIN=""
HAVE_CUTTER=1
HAVE_POOP=1
WANT_FLUIDD=0
WANT_KS=0
WANT_SPOOLMAN=0
WANT_CUTCAL=0
UPDATING=0            # 1 = an ACE install was found and we keep its values
STAGE=""
BACKUP_DIR=""
MOONRAKER_RESTART_NEEDED=0
OLD_VERSION=""
FLUIDD_DIR=""
HOOKS_INCLUDE="auto"      # auto = installer adds the include line, manual = you add it in Fluidd, present = already included
HOOKS_FILE="my_saf_hooks.cfg"
HOOKS_SUMMARY=""          # what the installer changes in my_saf_hooks.cfg (shown in the plan)
HOOKS_ELSEWHERE=""        # hook macros that are defined in another file (not touched)
declare -a PROFILE_CHAIN=()
declare -a WARNINGS=()

# ============================================================================
# Output helpers
# ============================================================================

print_header() { echo -e "\n${BLUE}── $1 ──────────────────────────────────────────${NC}"; }
print_info()    { echo -e "${BLUE}ℹ ${1}${NC}"; }
print_success() { echo -e "${GREEN}✓ ${1}${NC}"; }
print_warning() { echo -e "${YELLOW}⚠ ${1}${NC}"; }
print_error()   { echo -e "${RED}✗ ${1}${NC}"; }
why()           { echo -e "$(bi "  ${DIM}Why: $1${NC}" "  ${DIM}原因：$1${NC}")"; }
warn_later()    { WARNINGS+=("$1"); }

# Stop with a plain message and the exact fix. Nothing is half installed because
# nothing is changed before the summary is confirmed.
die_with_fix() {
    local msg="$1" fix="$2"
    print_error "$(bi "Can't continue: $msg" "无法继续：$msg")"
    [ -n "$fix" ] && echo -e "$(bi "  Fix: $fix" "  解决方法：$fix")"
    echo "$(bi "  Nothing was changed." "  未作任何更改。")"
    exit 1
}

cleanup() { [ -n "${STAGE:-}" ] && [ -d "$STAGE" ] && rm -rf "$STAGE"; [ -n "${OVERLAY:-}" ] && [ -d "${OVERLAY:-}" ] && rm -rf "$OVERLAY"; return 0; }
trap cleanup EXIT

# ============================================================================
# Questions
# ============================================================================

# ask_yn "Question" Y|N ["why"]  -> returns 0 for yes. An empty answer (or no input at all) gives the default.
ask_yn() {
    local q="$1" def="${2:-N}" w="${3:-}" hint ans
    if [ "$AUTO" = 1 ]; then
        [ "$def" = "Y" ] && { echo "$(bi "  (auto) $q: yes" "  （自动）$q 是")"; return 0; }
        echo "$(bi "  (auto) $q: no" "  （自动）$q 否")"; return 1
    fi
    [ -n "$w" ] && why "$w"
    if [ "$def" = "Y" ]; then hint="[Y/n]"; else hint="[y/N]"; fi
    while true; do
        read -r -p "$(echo -e "${BLUE}${q}${NC} ${hint}: ")" ans || ans=""
        ans="${ans:-$def}"
        case "$ans" in
            [yY]*) return 0 ;;
            [nN]*) return 1 ;;
            *) echo "$(bi "  Please answer y or n" "  请输入 y 或 n")" ;;
        esac
    done
}

# ask_text "Question" "default" -> answer on stdout
ask_text() {
    local q="$1" def="${2:-}" ans
    if [ "$AUTO" = 1 ]; then echo "$def"; return 0; fi
    if [ -n "$def" ]; then
        read -r -p "$(echo -e "${BLUE}${q}${NC} [${def}]: ")" ans || ans=""
    else
        read -r -p "$(echo -e "${BLUE}${q}${NC}: ")" ans || ans=""
    fi
    echo "${ans:-$def}"
}

valid_pin() { [[ "$1" =~ ^[!^~]*([A-Za-z0-9_]+:)?[!^~]*[A-Za-z0-9_/]+$ ]]; }

# ask_pin "Question" "default"   -> the pin is left in $PIN. Asks again until it looks like a pin.
PIN=""
ask_pin() {
    local q="$1" def="${2:-}" ans tries=0
    while true; do
        ans="$(ask_text "$q" "$def")"
        if [ -n "$ans" ] && valid_pin "$ans"; then PIN="$ans"; return 0; fi
        tries=$((tries + 1))
        if [ "$tries" -ge 5 ]; then
            die_with_fix "$(bi "no valid pin was given for: $q" "未提供有效引脚：$q")" "$(bi "Look up the pin in your printer.cfg (it looks like PA4 or nozzle_mcu:PA8) and run ./installer.sh again." "请在 printer.cfg 中查找引脚（如 PA4 或 nozzle_mcu:PA8），再运行 ./installer.sh。")"
        fi
        echo "$(bi "  That does not look like a pin. Examples: PA4, nozzle_mcu:PA8, ^PC15, gpiochip0/gpio26" "  引脚格式不正确。示例：PA4、nozzle_mcu:PA8、^PC15、gpiochip0/gpio26")" >&2
    done
}

# ============================================================================
# Small helpers
# ============================================================================

cfg_tool() { python3 -I "$CFG_TOOL" "$@"; }

# Python that has Klipper's packages (jinja2). Falls back to system python3.
klippy_python() {
    local p="$INSTALL_HOME/klippy-env/bin/python"
    if [ -x "$p" ]; then echo "$p"; else command -v python3; fi
}

cfg_get() { cfg_tool get "$1" "$2" "$3" 2>/dev/null | head -1; }     # file section key

is_symlink() { [ -L "$1" ]; }

timestamp() { date +"%Y%m%d_%H%M%S"; }

kv_get() { # file key
    [ -f "$1" ] || return 1
    sed -n "s/^$2=\"\{0,1\}\(.*[^\"]\)\"\{0,1\}$/\1/p" "$1" | head -1
}

# Record a file in the backup before it is changed, so --undo can restore it.
backup_path() {
    local p="$1"
    [ -n "$BACKUP_DIR" ] || return 0
    # only the first (original) state of a file is saved; later edits in the same run must not overwrite it
    grep -qxF -e "MOD $p" -e "NEW $p" "$BACKUP_DIR/manifest.txt" 2>/dev/null && return 0
    if [ -e "$p" ] || is_symlink "$p"; then
        mkdir -p "$BACKUP_DIR/files$(dirname "$p")"
        cp -a "$p" "$BACKUP_DIR/files$p" 2>/dev/null
        echo "MOD $p" >> "$BACKUP_DIR/manifest.txt"
    else
        echo "NEW $p" >> "$BACKUP_DIR/manifest.txt"
    fi
}

# ============================================================================
# Profile (Klipper / Kalico / Simple AF)
# ============================================================================

detect_profile() {
    if [ -d "$INSTALL_HOME/pellcorp" ] || [ -f "$INSTALL_HOME/pellcorp.done" ]; then echo saf; return; fi
    local k="${KLIPPER_DIR:-$INSTALL_HOME/klipper}"
    if [ -f "$k/klippy/extras/danger_options.py" ]; then echo kalico; return; fi
    echo klipper
}

load_profile() { # profile -> sets PROFILE_NAME, SAF_HOOKS, PROFILE_CHAIN
    local p="$1" conf inherit
    PROFILE_CHAIN=()
    while [ -n "$p" ]; do
        conf="$SCRIPT_DIR/profiles/$p/profile.conf"
        [ -f "$conf" ] || die_with_fix "$(bi "profile '$p' not found in this download" "下载的文件缺少配置方案 '$p'")" "$(bi "Run: cd $SCRIPT_DIR && git pull" "请运行 cd $SCRIPT_DIR && git pull")"
        PROFILE_CHAIN+=("$p")
        if [ "${#PROFILE_CHAIN[@]}" -eq 1 ]; then
            PROFILE_NAME="$(kv_get "$conf" NAME)"
            SAF_HOOKS="$(kv_get "$conf" SAF_HOOKS)"
        fi
        inherit="$(kv_get "$conf" INHERIT)"
        p="$inherit"
    done
}

profile_file() { # name -> full path of the first profile in the chain that has it
    local p
    for p in "${PROFILE_CHAIN[@]}"; do
        [ -f "$SCRIPT_DIR/profiles/$p/$1" ] && { echo "$SCRIPT_DIR/profiles/$p/$1"; return 0; }
    done
    return 1
}

choose_profile() {
    local det choice def
    det="$(detect_profile)"
    case "$det" in klipper) def=1 ;; kalico) def=2 ;; saf) def=3 ;; esac
    print_header "$(bi "1 of 7 · Your printer software" "第 1/7 步 · 打印机软件")"
    echo "$(bi "Which software is your printer running?" "打印机运行哪种软件？")"
    echo "  1) Klipper"
    echo "  2) Kalico"
    echo "  3) Simple AF (Creality, Pellcorp)"
    why "$(bi "this decides which files are installed and which macros we leave alone." "根据软件选择安装文件及需要保留的宏。")"
    case "$det" in
        saf) print_info "$(bi "I found Simple AF in ~/pellcorp, so 3 is suggested." "已在 ~/pellcorp 找到 Simple AF，建议选择 3。")" ;;
        kalico) print_info "$(bi "I found Kalico files in your Klipper folder, so 2 is suggested." "Klipper 目录中有 Kalico 文件，建议选择 2。")" ;;
    esac
    if [ "$AUTO" = 1 ]; then PROFILE="$det"; return 0; fi
    while true; do
        read -r -p "$(echo -e "${BLUE}$(bi "Choose" "请选择")${NC} [$def]: ")" choice || choice=""
        choice="${choice:-$def}"
        case "$choice" in
            1) PROFILE=klipper; break ;;
            2) PROFILE=kalico; break ;;
            3) PROFILE=saf; break ;;
            *) echo "$(bi "  Please type 1, 2 or 3" "  请输入 1、2 或 3")" ;;
        esac
    done
}

# ============================================================================
# Pre-flight checks: print active, sudo / service, ACE USB, folder layouts
# ============================================================================

K1_ROOT="${ACE_K1_ROOT:-/usr/data}"          # Creality K1 native layout (tests point this elsewhere)
KLIPPER_SERVICE="klipper"
SERVICE_MODE="systemd"                       # systemd | none (K1 native has no systemd)
LAYOUT="standard"

# Refuse to change anything while Klipper is printing or paused. No override flag, on purpose.
print_state() { # -> printing|paused|standby|complete|... (empty if Klipper/Moonraker cannot be reached)
    [ -n "${ACE_PRINT_STATE:-}" ] && { echo "$ACE_PRINT_STATE"; return 0; }
    [ "$TESTING" = 1 ] && { echo ""; return 0; }
    curl -s -m 3 "$MOONRAKER_URL/printer/objects/query?print_stats" 2>/dev/null | \
        python3 -I -c 'import sys,json; print(json.load(sys.stdin)["result"]["status"]["print_stats"]["state"])' 2>/dev/null || echo ""
}

guard_not_printing() {
    local st; st="$(print_state)"
    case "$st" in
        printing|paused)
            die_with_fix "$(bi "a print is ${st} right now, so I will not change your printer" "当前打印状态为 ${st}，不会更改打印机。")"                 "$(bi "wait until the print is finished or cancelled, then run this again. (--check, --support-bundle and --dry-run still work.)" "请等待打印结束或取消后再试。仍可使用 --check、--support-bundle 和 --dry-run。")" ;;
    esac
}

check_sudo_service() {
    [ "$SERVICE_MODE" = none ] && return 0
    if [ "$(id -u)" != 0 ] && ! command -v sudo >/dev/null 2>&1; then
        warn_later "$(bi "sudo is not installed and you are not root, so I cannot restart Klipper. Restart it yourself after the install." "未安装 sudo，且当前用户不是 root。安装后请自行重启 Klipper。")"
    fi
    command -v systemctl >/dev/null 2>&1 || return 0
    [ "$LAYOUT" = multi ] && return 0
    local u
    u="$(systemctl list-unit-files 'klipper*.service' --no-legend 2>/dev/null | awk '{print $1}' | sed 's/\.service$//')"
    [ -n "$u" ] || return 0
    if echo "$u" | grep -qx klipper; then KLIPPER_SERVICE=klipper; return 0; fi
    if [ "$(echo "$u" | wc -l)" = 1 ]; then
        KLIPPER_SERVICE="$u"
        print_info "$(bi "Klipper service name: $KLIPPER_SERVICE" "Klipper 服务名称：$KLIPPER_SERVICE")"
    else
        KLIPPER_SERVICE="$(ask_text "$(bi 'Which Klipper service should I restart?' '要重启哪个 Klipper 服务？') ($(echo "$u" | tr '\n' ' '))" "$(echo "$u" | head -1)")"
    fi
}

svc_restart() { # name
    if [ "$SERVICE_MODE" = none ]; then
        print_warning "$(bi "This system has no systemd. Restart $1 the way your firmware does (K1: /etc/init.d/S55klipper_service restart)." "系统没有 systemd。请按固件要求重启 $1（K1 可用 /etc/init.d/S55klipper_service restart）。")"
        return 1
    fi
    if [ "$(id -u)" = 0 ]; then systemctl restart "$1"; else sudo systemctl restart "$1"; fi
}

check_ace_usb() {
    [ "$TESTING" = 1 ] && [ -z "${ACE_USB_LIST:-}" ] && return 0
    local seen
    seen="$( { ls /dev/serial/by-id 2>/dev/null; lsusb 2>/dev/null; echo "${ACE_USB_LIST:-}"; } | grep -iE 'anycubic|ace|28e9' | head -1 || true)"
    if [ -n "$seen" ]; then
        print_success "$(bi "ACE USB device found" "已找到 ACE USB 设备")"
    else
        print_warning "$(bi "I do not see an ACE Pro on USB. Continuing anyway." "未找到 ACE Pro USB 设备，继续安装。")"
        why "$(bi "it may be unplugged or powered off. The install works without it; the driver connects once the unit is on." "设备可能未接线或未通电。安装可以继续，等设备通电后驱动会尝试连接。")"
        warn_later "$(bi "No ACE USB device was seen during the install. Check the USB cable and the ACE power, then run ./installer.sh --check." "安装时没有发现 ACE USB 设备。检查 USB 线缆和 ACE 电源，再运行 ./installer.sh --check。")"
    fi
}

# Folder layouts. Fills KLIPPER_DIR / CONFIG_DIR when they are still empty.
detect_layout() {
    [ -n "$KLIPPER_DIR" ] && [ -n "$CONFIG_DIR" ] && return 0
    local std="$INSTALL_HOME/printer_data/config" multi=() d
    if [ -z "$CONFIG_DIR" ]; then
        if [ -d "$std" ]; then
            :
        else
            for d in "$INSTALL_HOME"/printer_*_data/config; do [ -d "$d" ] && multi+=("$d"); done
            if [ "${#multi[@]}" -gt 0 ]; then
                LAYOUT=multi
                print_info "$(bi "More than one Klipper instance found:" "发现多个 Klipper 实例：")"
                local i=1; for d in "${multi[@]}"; do echo "  $i) $d"; i=$((i+1)); done
                local pick; pick="$(ask_text "$(bi "Which one is the printer with the ACE?" "哪个实例连接了 ACE？")" "1")"
                case "$pick" in ''|*[!0-9]*) pick=1 ;; esac
                [ "$pick" -ge 1 ] && [ "$pick" -le "${#multi[@]}" ] || pick=1
                CONFIG_DIR="${multi[$((pick-1))]}"
                local inst; inst="$(basename "$(dirname "$CONFIG_DIR")")"   # printer_2_data
                inst="${inst#printer_}"; inst="${inst%_data}"
                KLIPPER_SERVICE="klipper-$inst"
            elif [ -d "$K1_ROOT/printer_data/config" ]; then
                LAYOUT=k1native
                CONFIG_DIR="$K1_ROOT/printer_data/config"
            fi
        fi
    fi
    if [ -z "$KLIPPER_DIR" ] && [ "$LAYOUT" = k1native ] && [ -d "$K1_ROOT/klipper/klippy" ]; then
        KLIPPER_DIR="$K1_ROOT/klipper"
    fi
    if [ "$LAYOUT" = k1native ]; then
        SERVICE_MODE=none
        print_warning "$(bi "Creality K1 native layout ($K1_ROOT). This is experimental: no systemd and no sudo here." "检测到 Creality K1 原生目录结构（$K1_ROOT）。此功能仍在试验阶段，该环境没有 systemd 和 sudo。")"
    fi
}

# ============================================================================
# Folders
# ============================================================================

find_dirs() {
    detect_layout
    select_language
    if [ -z "$KLIPPER_DIR" ]; then
        KLIPPER_DIR="$INSTALL_HOME/klipper"
        if [ ! -d "$KLIPPER_DIR/klippy" ]; then
            print_warning "$(bi "I did not find Klipper at $KLIPPER_DIR" "在 $KLIPPER_DIR 未找到 Klipper")"
            why "$(bi "the driver is linked into Klipper's klippy/extras folder." "驱动需要链接到 Klipper 的 klippy/extras 目录。")"
            KLIPPER_DIR="$(ask_text "$(bi "Where is Klipper installed?" "Klipper 安装在哪里？")" "$KLIPPER_DIR")"
        fi
    fi
    [ -d "$KLIPPER_DIR/klippy/extras" ] || die_with_fix "$(bi "Klipper was not found at $KLIPPER_DIR" "在 $KLIPPER_DIR 未找到 Klipper")" \
        "$(bi "find it with   ls ~ | grep -i klipper   then run   ./installer.sh --klipper-dir /path/to/klipper" "先用 ls ~ | grep -i klipper 查找，再运行 ./installer.sh --klipper-dir /path/to/klipper")"
    if [ -z "$CONFIG_DIR" ]; then
        CONFIG_DIR="$INSTALL_HOME/printer_data/config"
        if [ ! -d "$CONFIG_DIR" ]; then
            print_warning "$(bi "I did not find the config folder at $CONFIG_DIR" "在 $CONFIG_DIR 未找到配置目录")"
            CONFIG_DIR="$(ask_text "$(bi "Where is your printer.cfg folder?" "printer.cfg 在哪个目录？")" "$CONFIG_DIR")"
        fi
    fi
    [ -d "$CONFIG_DIR" ] || die_with_fix "$(bi "the config folder was not found at $CONFIG_DIR" "在 $CONFIG_DIR 未找到配置目录")" \
        "$(bi "run   ./installer.sh --config-dir /path/to/config   (the folder that holds printer.cfg)" "请运行 ./installer.sh --config-dir /path/to/config，指定包含 printer.cfg 的目录。")"
    print_success "$(bi "Klipper: $KLIPPER_DIR    Config: $CONFIG_DIR" "Klipper：$KLIPPER_DIR    配置目录：$CONFIG_DIR")"
}

# ============================================================================
# Saved answers
# ============================================================================

CONF_FILE() { echo "$CONFIG_DIR/acepro-install.conf"; }

# On --update the questions are not asked again, so read what is really installed.
# (Without this the saved answers would say "no servo" for every update.)
read_installed_hardware() {
    local m="$CONFIG_DIR/acepro_macros.cfg" v
    if [ -f "$CONFIG_DIR/acepro_servo.cfg" ] || grep -qE '^\[servo servo_wipe\]' "$m" 2>/dev/null; then HAVE_SERVO=1; else HAVE_SERVO=0; fi
    v="$(cfg_get "$m" "gcode_macro _ACE_VARS" variable_servo_enable | tr 'A-Z' 'a-z')"
    [ "$v" = "false" ] && HAVE_SERVO=0
    v="$(cfg_get "$m" "gcode_macro _ACE_VARS" variable_cutter_enable | tr 'A-Z' 'a-z')"
    if [ "$v" = "false" ]; then HAVE_CUTTER=0; else HAVE_CUTTER=1; fi
    v="$(cfg_get "$m" "gcode_macro _ACE_VARS" variable_poop_enable | tr 'A-Z' 'a-z')"
    if [ "$v" = "false" ]; then HAVE_POOP=0; else HAVE_POOP=1; fi
}

save_answers() {
    local f; f="$(CONF_FILE)"
    {
        echo "$(bi "# Written by installer.sh. ./installer.sh --update reuses these. Safe to delete." "# 由 installer.sh 写入，./installer.sh --update 会复用这些设置。可安全删除。")"
        echo "VERSION=\"$VERSION\""
        echo "LANGUAGE=\"$ACE_LANG\""
        echo "PROFILE=\"$PROFILE\""
        echo "ACE_COUNT=\"$ACE_COUNT\""
        echo "AUTO_DISABLED_TEMPS=\"$AUTO_DISABLED_TEMPS\""
        echo "HAVE_SERVO=\"$HAVE_SERVO\""
        echo "HAVE_CUTTER=\"$HAVE_CUTTER\""
        echo "HAVE_POOP=\"$HAVE_POOP\""
        echo "KLIPPER_DIR=\"$KLIPPER_DIR\""
    } > "$f"
}

# Pi 5 + PCIe USB HAT: newer 6.12.x kernels fail to start the HAT's USB controller
# (xhci "can't setup: -12", raspberrypi/linux #7715). Warn and offer the kernel pin.
check_pi5_usb_hat() {
    [ "$TESTING" = 1 ] && return 0
    grep -qa "Raspberry Pi 5" /proc/device-tree/model 2>/dev/null || return 0
    local log
    log="$( { dmesg 2>/dev/null; journalctl -k --no-pager 2>/dev/null; } | grep -iE "xhci.*(can't setup|probe.*failed)" | head -2 )"
    [ -n "$log" ] || return 0

    print_header "$(bi "Pi 5 USB HAT problem detected" "检测到 Pi 5 USB 扩展板问题")"
    print_warning "$(bi "The kernel log shows the USB HAT controller failing to start:" "内核日志显示 USB 扩展板控制器启动失败：")"
    echo "$log" | sed 's/^/    /'
    print_info "$(bi "Without it Klipper cannot see the ACE units or the MCUs behind the HAT." "Klipper 将无法识别扩展板后的 ACE 设备和 MCU。")"
    print_info "$(bi "Known upstream issue: raspberrypi/linux #7715 (newer 6.12.x kernels). See README section 14." "这是上游已知问题 raspberrypi/linux #7715（较新的 6.12.x 内核）。详见 README 第 14 节。")"
    if [ -f "$SCRIPT_DIR/tools/pin-pi5-kernel.sh" ] && ask_yn "$(bi "Pin the last working kernel (6.12.96) now? Needs sudo and a reboot." "现在固定到已知可用的内核版本 6.12.96 吗？需要 sudo 并重启。")" N; then
        if sudo bash "$SCRIPT_DIR/tools/pin-pi5-kernel.sh"; then
            print_success "$(bi "Kernel pinned. Reboot when the installation is finished, then check: dmesg | grep -i xhci" "已固定内核。安装完成后请重启，并用 dmesg | grep -i xhci 检查。")"
        else
            print_warning "$(bi "Pinning failed. Run it by hand later: sudo bash tools/pin-pi5-kernel.sh --check" "固定内核失败。稍后请手动运行 sudo bash tools/pin-pi5-kernel.sh --check")"
        fi
    fi
}

# ============================================================================
# Questions 2 to 5 (fresh install)
# ============================================================================

# Simple AF hooks file (my_saf_hooks.cfg). If you have one, it is UPDATED: your lines stay, the ACE lines
# are added at the top of each hook macro. If you have none, a new one is written.
hooks_included_by() { # -> file that already includes my_saf_hooks.cfg (empty if none)
    grep -lE '^[[:space:]]*\[include[[:space:]]+(\./)?my_saf_hooks\.cfg\]' "$CONFIG_DIR"/*.cfg 2>/dev/null | head -1
}

hooks_defined_elsewhere() { # -> "name,name" of hook macros that another file already defines
    local name f out=""
    for name in $(cfg_tool hooknames "$(profile_file my_saf_hooks.cfg)"); do
        for f in "$CONFIG_DIR"/*.cfg; do
            [ -f "$f" ] || continue
            case "$(basename "$f")" in "$HOOKS_FILE"|printer-*.cfg|*.backup*) continue ;; esac
            if grep -qE "^\[gcode_macro[[:space:]]+$name\]" "$f"; then out="$out,$name"; break; fi
        done
    done
    echo "${out#,}"
}

ask_hooks_include() {
    [ "$PROFILE" = "saf" ] || return 0
    local by; by="$(hooks_included_by)"
    print_header "$(bi "5b · Simple AF hooks ($HOOKS_FILE)" "第 5b 步 · Simple AF 钩子（$HOOKS_FILE）")"
    echo "$(bi "Simple AF can run your own steps at set moments (homing, start, end, pause, resume, cancel)." "Simple AF 能在归位、开印、结束、暂停、恢复和取消时执行自定义操作。")"
    if [ -f "$CONFIG_DIR/$HOOKS_FILE" ]; then
        echo "$(bi "You already have $HOOKS_FILE. The installer will UPDATE it: your own lines stay as they are," "将更新已有的 $HOOKS_FILE，保留原来的自定义内容，")"
        echo "$(bi "and the ACE lines are added at the top of each hook (the encoder lines only if you have that sensor)." "并在每个钩子开头加入 ACE 指令（仅在使用编码器时加入其指令）。")"
    else
        echo "$(bi "The installer will write $HOOKS_FILE with the ACE steps for those moments." "安装器将在 $HOOKS_FILE 中写入各阶段的 ACE 指令。")"
    fi
    if [ -n "$by" ]; then
        HOOKS_INCLUDE=present
        print_info "$(basename "$by") $(bi "already includes $HOOKS_FILE, nothing to add to printer.cfg." "已包含 $HOOKS_FILE，无需修改 printer.cfg。")"
        return 0
    fi
    why "$(bi "the file only takes effect when printer.cfg includes it." "该文件需要由 printer.cfg 引用才能生效。")"
    if ask_yn "$(bi "Let the installer add [include $HOOKS_FILE] to printer.cfg?" "允许安装器将 [include $HOOKS_FILE] 添加至 printer.cfg 吗？")" Y "$(bi "choose no to add the line yourself in Fluidd (the installer will tell you where)." "选择否可稍后在 Fluidd 手动添加，安装器会说明添加位置。")"; then
        HOOKS_INCLUDE=auto
    else
        HOOKS_INCLUDE=manual
    fi
}

ask_hardware() {
    local cur_nozzle=""
    print_header "$(bi "2 of 7 · Your ACE Pro" "第 2/7 步 · ACE Pro")"
    why "$(bi "1 unit gives tools T0-T3, 2 units give T0-T7." "1 台设备对应 T0–T3，2 台对应 T0–T7。")"
    ACE_COUNT="$(ask_text "$(bi "How many ACE Pro units are connected? (1, 2 or 3)" "接入了几台 ACE Pro？（1、2 或 3）")" "1")"
    case "$ACE_COUNT" in 1|2|3) ;; *) ACE_COUNT=1 ;; esac
    echo
    echo "$(bi "The ACE driver needs a filament sensor at the toolhead (before the extruder gears)." "ACE 驱动需要工具头耗材传感器（位于挤出机齿轮前方）。")"
    why "$(bi "without it the driver cannot tell when a load worked." "没有该传感器，驱动无法判断进料是否成功。")"
    ask_pin "$(bi "Pin of the toolhead filament sensor (for example PA4 or nozzle_mcu:PA8)" "工具头耗材传感器引脚（例如 PA4 或 nozzle_mcu:PA8）")" "$cur_nozzle"; NOZZLE_PIN="$PIN"
    if ask_yn "$(bi "Do you have an RDM sensor (after the filament splitter)?" "有 RDM 传感器吗？（位于耗材分流器之后）")" N "$(bi "optional; the installer leaves it out if you say no." "可选。选择否时，安装器将略过该传感器。")"; then
        HAVE_RDM=1; ask_pin "$(bi "RDM sensor pin" "RDM 传感器引脚")" ""; RDM_PIN="$PIN"
    fi
    if ask_yn "$(bi "Do you have the ACE encoder sensor (filament motion sensor on the extruder)?" "有 ACE 编码器吗？（挤出机上的耗材运动传感器）")" N "$(bi "optional; it detects a blocked extruder." "可选。用于检测挤出机堵塞。")"; then
        HAVE_ENCODER=1; ask_pin "$(bi "Encoder sensor pin" "编码器引脚")" ""; ENCODER_PIN="$PIN"
    fi

    print_header "$(bi "3 of 7 · Servo poop basket" "第 3/7 步 · 舵机废料篮")"
    if ask_yn "$(bi "Do you have the servo poop basket?" "有舵机废料篮吗？")" N "$(bi "with no, the servo is switched off and its section is left out of your config." "选择否时，将禁用舵机并从配置中省略舵机节。")"; then
        HAVE_SERVO=1; ask_pin "$(bi "Servo signal pin (for example PB14)" "舵机信号引脚（例如 PB14）")" ""; SERVO_PIN="$PIN"
    fi

    print_header "$(bi "4 of 7 · Cutter and poop bucket" "第 4/7 步 · 切刀和废料桶")"
    if ask_yn "$(bi "Do you have a filament cutter?" "有耗材切刀吗？")" Y "$(bi "no switches CUT_TIP off." "选择否时，禁用 CUT_TIP。")"; then HAVE_CUTTER=1; else HAVE_CUTTER=0; fi
    if ask_yn "$(bi "Do you have a poop bucket?" "有废料桶吗？")" Y "$(bi "no switches FLUSH_POOP off. Without a bucket the purged filament lands where the nozzle is." "选择否时，禁用 FLUSH_POOP。没有废料桶时，冲刷出的耗材会落在喷嘴当前位置。")"; then HAVE_POOP=1; else HAVE_POOP=0; fi
    echo "$(bi "The cutter, bucket, wipe and park positions start as placeholders. Moves to them stay" "切刀、废料桶、擦嘴和停放位置最初都是占位值。")"
    echo "$(bi "blocked until you measure them (the list is printed at the end)." "在实际测量前，前往上述位置的移动会被禁止。安装结束时会列出待测项目。")"

    print_header "$(bi "5 of 7 · Extras (all optional)" "第 5/7 步 · 附加功能（均可选）")"
    FLUIDD_DIR="$INSTALL_HOME/fluidd"
    if [ -d "$FLUIDD_DIR" ]; then
        ask_yn "$(bi "Install the Fluidd ACE panel (spool picker and status card)?" "安装 Fluidd ACE 面板吗？（料卷选择器和状态卡片）")" Y "$(bi "replaces ~/fluidd with a build that has the ACE card; your Fluidd settings are kept and the old files are backed up." "将用包含 ACE 卡片的构建包替换 ~/fluidd，保留 Fluidd 设置并备份旧文件。")" && WANT_FLUIDD=1
    else
        print_info "$(bi "Fluidd not found in $FLUIDD_DIR, so the Fluidd panel is skipped." "在 $FLUIDD_DIR 中没有找到 Fluidd，跳过面板安装。")"
    fi
    if [ -d "$INSTALL_HOME/KlipperScreen/panels" ]; then
        ask_yn "$(bi "Add the ACE menu to KlipperScreen?" "向 KlipperScreen 添加 ACE 菜单吗？")" Y "$(bi "links the ACE panel and adds menu entries." "将链接 ACE 面板并添加菜单项。")" && WANT_KS=1
    fi
    ask_yn "$(bi "Add the Spoolman helpers?" "添加 Spoolman 辅助宏吗？")" N "$(bi "only if you use Spoolman." "仅适用于使用 Spoolman 的用户。")" && WANT_SPOOLMAN=1
    ask_yn "$(bi "Add the cutter calibration macros (CUT_CAL_START ...)?" "添加切刀校准宏吗？（CUT_CAL_START 等）")" N "$(bi "helps you find where the cutter closes." "帮助确定切刀闭合位置。")" && WANT_CUTCAL=1
    ask_hooks_include
}

# ============================================================================
# Build the new files in a staging folder
# ============================================================================

OLD() { echo "$CONFIG_DIR/$1"; }

stage_files() {
    local f
    STAGE="$(mktemp -d)"
    for f in acepro.cfg acepro_setting.cfg acepro_macros.cfg acepro_printer_macros.cfg; do
        cp "$SCRIPT_DIR/config/$f" "$STAGE/$f"
    done

    if [ -n "$IMPORT_FROM" ] && [ "$UPDATING" = 0 ]; then
        cfg_tool carry "$IMPORT_FROM" "$STAGE/acepro_macros.cfg" >/dev/null || true
    fi

    # Simple AF hooks: update your my_saf_hooks.cfg (or write a new one). The encoder lines stay only
    # if you have the ACE encoder sensor.
    HOOKS_SUMMARY=""; HOOKS_ELSEWHERE=""
    if [ "$SAF_HOOKS" = "yes" ]; then
        local enc=$HAVE_ENCODER srv=$HAVE_SERVO cur="-"
        if [ "$UPDATING" = 1 ]; then
            enc=0; grep -qE '^\[filament_motion_sensor ace_encoder\]' "$(OLD acepro.cfg)" 2>/dev/null && enc=1
            srv=0; { [ -f "$(OLD acepro_servo.cfg)" ] || grep -qE '^\[servo servo_wipe\]' "$(OLD acepro_macros.cfg)" 2>/dev/null; } && srv=1
        fi
        [ -f "$CONFIG_DIR/$HOOKS_FILE" ] && cur="$CONFIG_DIR/$HOOKS_FILE"
        HOOKS_ELSEWHERE="$(hooks_defined_elsewhere)"
        HOOKS_SUMMARY="$(cfg_tool hooks "$(profile_file my_saf_hooks.cfg)" "$cur" "$STAGE/$HOOKS_FILE" "$enc" "$HOOKS_ELSEWHERE" "$srv")"
    fi

    [ "$WANT_SPOOLMAN" = 1 ] && cp "$SCRIPT_DIR/config/spoolman_logic.cfg" "$STAGE/spoolman_logic.cfg"
    [ "$WANT_CUTCAL" = 1 ] && cp "$SCRIPT_DIR/config/cut_calibrate.cfg" "$STAGE/cut_calibrate.cfg"

    if [ "$UPDATING" = 1 ]; then
        stage_update_values
        # Keep custom optional files intact, translating known display strings only.
        for f in spoolman_logic.cfg cut_calibrate.cfg; do
            if [ -f "$CONFIG_DIR/$f" ] && [ ! -L "$CONFIG_DIR/$f" ]; then
                cp "$CONFIG_DIR/$f" "$STAGE/$f" || return 1
            fi
        done
    else
        stage_fresh_values
    fi
    stage_ace_temps || return 1
    # The settings file was localized before its temperature blocks were signed.
    local -a other_configs=()
    for f in "$STAGE"/*.cfg; do
        [ "$f" = "$STAGE/acepro_setting.cfg" ] || other_configs+=("$f")
    done
    python3 -I "$SCRIPT_DIR/tools/localize_config.py" --lang "$ACE_LANG" --in-place "${other_configs[@]}" || return 1
}

# The source template is also used for manual installs, so sensors 2 and 3
# start commented out. Only change staged copies, after carrying user settings.
stage_ace_temps() {
    local old=- managed=legacy
    if [ "$UPDATING" = 1 ] && [ -f "$CONFIG_DIR/acepro_setting.cfg" ]; then
        old="$CONFIG_DIR/acepro_setting.cfg"
        managed="$(kv_get "$(CONF_FILE)" AUTO_DISABLED_TEMPS || true)"
        managed="${managed:-legacy}"
    fi
    AUTO_DISABLED_TEMPS="$(cfg_tool temps "$STAGE/acepro_setting.cfg" "$ACE_COUNT" "$old" "$managed" "$ACE_LANG")"
}

write_servo_cfg() { # path pin
    cat > "$1" <<EOF
# Written by installer.sh. The servo that opens the poop basket.
# Wrong pin? Change it here. No servo? Delete this file and set variable_servo_enable: False
# in acepro_macros.cfg (_ACE_VARS).
[servo servo_wipe] # EZMAX ES3004 SERVO
pin: $2
maximum_servo_angle: 145              # Maximum angle (degrees)
minimum_pulse_width: 0.0007           # Pulse width for 0 degrees
maximum_pulse_width: 0.0023           # Pulse width for 145 degrees
initial_angle: 0                      # Set to 0 degrees at startup
EOF
}

stage_fresh_values() {
    cfg_tool set "$STAGE/acepro_setting.cfg" ace ace_count "$ACE_COUNT" || true
    cfg_tool set "$STAGE/acepro.cfg" "filament_switch_sensor filament_runout_nozzle" switch_pin "$NOZZLE_PIN"
    if [ "$HAVE_RDM" = 1 ]; then
        cfg_tool set "$STAGE/acepro.cfg" "filament_switch_sensor filament_runout_rdm" switch_pin "$RDM_PIN"
    else
        cfg_tool comment "$STAGE/acepro.cfg" "filament_switch_sensor filament_runout_rdm" "$(bi "Left out by installer.sh: no RDM sensor." "安装器已略过此配置，未使用 RDM 传感器。")"
        sed -i 's/^filament_runout_sensor_name_rdm:/#filament_runout_sensor_name_rdm:/' "$STAGE/acepro_setting.cfg"
    fi
    if [ "$HAVE_ENCODER" = 1 ]; then
        cfg_tool set "$STAGE/acepro.cfg" "filament_motion_sensor ace_encoder" switch_pin "$ENCODER_PIN"
    else
        cfg_tool comment "$STAGE/acepro.cfg" "filament_motion_sensor ace_encoder" "$(bi "Left out by installer.sh: no encoder sensor." "安装器已略过此配置，未使用编码器。")"
    fi
    if [ "$HAVE_SERVO" = 1 ]; then
        write_servo_cfg "$STAGE/acepro_servo.cfg" "$SERVO_PIN"
    else
        cfg_tool set "$STAGE/acepro_macros.cfg" "gcode_macro _ACE_VARS" variable_servo_enable False
    fi
    [ "$HAVE_CUTTER" = 1 ] || cfg_tool set "$STAGE/acepro_macros.cfg" "gcode_macro _ACE_VARS" variable_cutter_enable False
    [ "$HAVE_POOP" = 1 ]   || cfg_tool set "$STAGE/acepro_macros.cfg" "gcode_macro _ACE_VARS" variable_poop_enable False
    cfg_tool set "$STAGE/acepro_macros.cfg" "gcode_macro _ACE_VARS" variable_positions_confirmed False
}

# An ACE install is already there: keep its values, take the new code.
stage_update_values() {
    local f n total=0 oldpm
    for f in acepro.cfg acepro_setting.cfg acepro_macros.cfg; do
        if [ -f "$(OLD $f)" ]; then
            n="$(cfg_tool carry "$(OLD $f)" "$STAGE/$f" 2>/dev/null || echo 0)"
            total=$((total + ${n:-0}))
        fi
    done
    # Optional sensors that were left out before stay left out
    if [ -f "$(OLD acepro.cfg)" ]; then
        grep -qE '^\[filament_switch_sensor filament_runout_rdm\]' "$(OLD acepro.cfg)" || {
            cfg_tool comment "$STAGE/acepro.cfg" "filament_switch_sensor filament_runout_rdm" "$(bi "Left out (as in your earlier install)." "沿用早期安装，略过此配置。")" || true
            sed -i 's/^filament_runout_sensor_name_rdm:/#filament_runout_sensor_name_rdm:/' "$STAGE/acepro_setting.cfg"; }
        grep -qE '^\[filament_motion_sensor ace_encoder\]' "$(OLD acepro.cfg)" || \
            cfg_tool comment "$STAGE/acepro.cfg" "filament_motion_sensor ace_encoder" "$(bi "Left out (as in your earlier install)." "沿用早期安装，略过此配置。")" || true
    fi
    if [ -f "$(OLD acepro_setting.cfg)" ] && ! grep -qE '^filament_runout_sensor_name_rdm:' "$(OLD acepro_setting.cfg)"; then
        sed -i 's/^filament_runout_sensor_name_rdm:/#filament_runout_sensor_name_rdm:/' "$STAGE/acepro_setting.cfg"
    fi
    # Servo: keep acepro_servo.cfg, or move the [servo] block out of an older acepro_macros.cfg
    if [ -f "$(OLD acepro_servo.cfg)" ]; then
        cp "$(OLD acepro_servo.cfg)" "$STAGE/acepro_servo.cfg"
    elif [ -f "$(OLD acepro_macros.cfg)" ] && block="$(cfg_tool servo "$(OLD acepro_macros.cfg)" 2>/dev/null)" && [ -n "$block" ]; then
        { echo "$(bi "# Moved here by installer.sh from acepro_macros.cfg (your pin and angles are unchanged)." "# 由 installer.sh 从 acepro_macros.cfg 迁入，原引脚和角度保持不变。")"; echo "$block"; } > "$STAGE/acepro_servo.cfg"
        print_info "$(bi "Moved your [servo servo_wipe] section into acepro_servo.cfg" "已将 [servo servo_wipe] 迁入 acepro_servo.cfg")"
    fi
    [ -f "$(OLD acepro_printer_macros.cfg)" ] && cfg_tool carry "$(OLD acepro_printer_macros.cfg)" "$STAGE/acepro_printer_macros.cfg" >/dev/null 2>&1
    print_info "$(bi "Kept $total of your settings from the current files." "已保留现有文件中的 $total 项设置。")"
}

# ============================================================================
# The plan, and a check of the result before anything is written
# ============================================================================

declare -a PLAN_LINES=()
plan_stage() {
    local f t state
    PLAN_LINES=()
    for f in "$STAGE"/*; do
        f="$(basename "$f")"; t="$CONFIG_DIR/$f"
        if [ ! -e "$t" ] && ! is_symlink "$t"; then state="$(bi "NEW     " "新增    ")"
        elif cmp -s "$STAGE/$f" "$t"; then state="$(bi "same    " "相同    ")"
        else state="$(bi "UPDATE  " "更新    ")"; fi
        PLAN_LINES+=("$state$t")
    done
}

include_present() { grep -qE '^\s*\[include\s+acepro\.cfg\]' "$CONFIG_DIR/printer.cfg" 2>/dev/null; }

show_plan() {
    local l
    plan_stage
    for l in "${PLAN_LINES[@]}"; do echo "  $l"; done
    include_present && echo "$(bi "  ok      printer.cfg already has [include acepro.cfg]" "  已有    printer.cfg 已包含 [include acepro.cfg]")" || echo "$(bi "  EDIT    printer.cfg (+1 include line at the top)" "  编辑    printer.cfg（在开头添加一行引用）")"
    echo "$(bi "  LINK    $KLIPPER_DIR/klippy/extras/ace → $SCRIPT_DIR/extras/ace" "  链接    $KLIPPER_DIR/klippy/extras/ace → $SCRIPT_DIR/extras/ace")"
    if [ "$PROFILE" = "saf" ]; then
        echo "$(bi "  SKIP    moonraker.conf (never touched on Simple AF)" "  跳过    moonraker.conf（Simple AF 默认保留）")"
        local hl
        if [ -n "$HOOKS_SUMMARY" ]; then
            while IFS= read -r hl; do [ -n "$hl" ] && echo "            $HOOKS_FILE: $hl"; done <<<"$HOOKS_SUMMARY"
        fi
        case "$HOOKS_INCLUDE" in
            auto)   grep -qF "[include $HOOKS_FILE]" "$CONFIG_DIR/printer.cfg" 2>/dev/null || echo "$(bi "  EDIT    printer.cfg (+ [include $HOOKS_FILE] below the ACE include)" "  编辑    printer.cfg（在 ACE 引用下添加 [include $HOOKS_FILE]）")" ;;
            manual) echo "$(bi "  NOTE    you add [include $HOOKS_FILE] to printer.cfg yourself (Fluidd)" "  提示    请自行在 Fluidd 中向 printer.cfg 添加 [include $HOOKS_FILE]")" ;;
        esac
        [ -n "$HOOKS_ELSEWHERE" ] && echo "$(bi "  NOTE    hooks defined in another file are not touched: $HOOKS_ELSEWHERE" "  提示    以下钩子定义在其他文件中，保持不变：$HOOKS_ELSEWHERE")"
    fi
    [ "$WANT_FLUIDD" = 1 ] && echo "$(bi "  PANEL   Fluidd ACE panel (old Fluidd saved as ${FLUIDD_DIR}_backup_*)" "  面板    Fluidd ACE 面板（旧版备份至 ${FLUIDD_DIR}_backup_*）")"
    [ "$WANT_KS" = 1 ] && echo "$(bi "  PANEL   KlipperScreen ACE menu" "  面板    KlipperScreen ACE 菜单")"
}

# ============================================================================
# Update manager entry (Fluidd / Mainsail "Software Updates") and "what changed"
# ============================================================================

# Fluidd macro category "ACEPRO MACRO" (a display setting in Moonraker's database; nothing in your config changes)
fluidd_macros_url() { # prints the Moonraker URL to use, or nothing when we must not touch it
    if [ -n "${ACE_MOONRAKER_URL:-}" ]; then echo "$ACE_MOONRAKER_URL"; return; fi
    [ "$TESTING" = 1 ] && return 0
    echo "$MOONRAKER_URL"
}

setup_fluidd_category() {
    local url f names=() n out bk
    url="$(fluidd_macros_url)"; [ -n "$url" ] || return 0
    for f in "$CONFIG_DIR"/acepro*.cfg "$CONFIG_DIR/cut_calibrate.cfg" "$CONFIG_DIR/spoolman_logic.cfg"; do
        [ -f "$f" ] || continue
        while IFS= read -r n; do names+=("$n"); done < <(sed -nE 's/^\[gcode_macro[[:space:]]+([^_[:space:]][^]]*)\][[:space:]]*(#.*)?$/\1/p' "$f")
    done
    [ "${#names[@]}" -gt 0 ] || return 0
    bk="$BACKUP_DIR/fluidd-macros.json"
    out="$(python3 -I "$SCRIPT_DIR/tools/fluidd_macros.py" add "$url" "$bk" "${names[@]}" 2>&1)" || {
        print_info "$(bi "Could not reach Moonraker, so the Fluidd macro category was skipped (it is only a colour and a group)." "无法连接 Moonraker，已跳过 Fluidd 宏分类设置（只影响颜色和分组）。")"; return 0; }
    case "$out" in
        SKIP*) print_info "$(bi "Fluidd macro category skipped: ${out#SKIP }" "跳过 Fluidd 宏分类：${out#SKIP }")" ;;
        *) [ -f "$bk" ] && echo "FLUIDDDB $bk $url" >> "$BACKUP_DIR/manifest.txt"
           print_success "$(bi "Fluidd: ACE macros are in their own category, ACEPRO MACRO (${out#OK })" "Fluidd 已将 ACE 宏归入 ACEPRO MACRO（${out#OK }）")" ;;
    esac
}

ensure_update_manager() {
    local mc="$CONFIG_DIR/moonraker.conf" origin
    [ -f "$mc" ] || { print_info "$(bi "No moonraker.conf here, so no entry in Software Updates." "未找到 moonraker.conf，无法添加软件更新项。")"; return 0; }
    if grep -qE '^\[update_manager[[:space:]]+acepro\]' "$mc"; then
        # Older entry without the install script: add it, so pressing Update also runs the installer.
        if [ "$(awk '/^\[/{s=($0 ~ /^\[update_manager[ \t]+acepro\]/)} s&&/^install_script:/{f=1} END{print f+0}' "$mc")" = 0 ] && [ -f "$SCRIPT_DIR/tools/post-update.sh" ]; then
            backup_path "$mc"
            sed -i '/^\[update_manager[[:space:]]\+acepro\]/a install_script: tools/post-update.sh' "$mc"
            MOONRAKER_RESTART_NEEDED=1
            print_success "$(bi "Software Updates entry for acepro now runs tools/post-update.sh after an update" "acepro 软件更新项将在更新后执行 tools/post-update.sh")"
        else
            print_success "$(bi "Software Updates already lists acepro" "软件更新中已有 acepro 项")"
        fi
        return 0
    fi
    [ -d "$SCRIPT_DIR/.git" ] || { print_info "$(bi "This download is not a git clone, so no Software Updates entry." "当前目录不是 Git 克隆，无法添加软件更新项。")"; return 0; }
    if [ "$PROFILE" = "saf" ]; then
        print_info "$(bi "Simple AF may overwrite moonraker.conf when it updates, which would remove this entry." "Simple AF 更新时可能覆盖 moonraker.conf，导致此项丢失。")"
        ask_yn "$(bi "Add acepro to Software Updates in moonraker.conf anyway? (saved first)" "仍要在 moonraker.conf 中添加 acepro 软件更新项吗？（先备份）")" N || return 0
    fi
    origin="$(git -C "$SCRIPT_DIR" remote get-url origin 2>/dev/null || echo https://github.com/ducati1198/acepro-any-klipper.git)"
    backup_path "$mc"
    cat >> "$mc" <<EOF

[update_manager acepro]
type: git_repo
path: $SCRIPT_DIR
origin: $origin
primary_branch: $(git -C "$SCRIPT_DIR" rev-parse --abbrev-ref HEAD 2>/dev/null || echo dev)
managed_services: klipper
# $(bi 'After the download Moonraker runs this: it updates the config files (./installer.sh --update --auto)' '下载完成后，Moonraker 运行此脚本更新配置文件 (./installer.sh --update --auto)')
# $(bi 'and puts the Fluidd ACE panel back if a Fluidd update removed it.' '如果 Fluidd 更新移除了 ACE 面板，脚本会恢复该面板。')
install_script: tools/post-update.sh
EOF
    MOONRAKER_RESTART_NEEDED=1
    print_success "$(bi "Added acepro to Software Updates (moonraker.conf). It shows after Moonraker restarts." "已将 acepro 添加至 moonraker.conf 的软件更新。重启 Moonraker 后生效。")"
}

show_changes() { # old_version
    local old="$1" changes="$SCRIPT_DIR/docs/CHANGELOG.md"
    if [ "$ACE_LANG" = zh-CN ] && [ -f "$SCRIPT_DIR/docs/CHANGELOG.zh-CN.md" ]; then
        changes="$SCRIPT_DIR/docs/CHANGELOG.zh-CN.md"
    fi
    [ -f "$changes" ] || return 0
    if [ -z "$old" ]; then return 0; fi
    if [ "$old" = "$VERSION" ]; then print_info "$(bi "Already on v$VERSION. Nothing new since your last install." "当前已是 v$VERSION，与上次安装版本相同。")"; return 0; fi
    echo; print_info "$(bi "What changed since v$old:" "v$old 以来的变化：")"
    python3 -I - "$changes" "$old" "$VERSION" "$ACE_LANG" <<'PYEOF'
import re, sys
path, old, new = sys.argv[1:4]
def key(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)
text = open(path, encoding="utf-8", errors="replace").read()
parts = re.split(r"^## ", text, flags=re.M)[1:]
shown = 0
for part in parts:
    head, _, body = part.partition("\n")
    ver = head.split()[0]
    if key(old) < key(ver) <= key(new):
        print("  v" + head.strip())
        for line in body.strip().split("\n"):
            if line.startswith("- "):
                line = re.sub(r"\*\*(.+?)\*\*", r"\1", line)
                print("    " + line[:200])
        shown += 1
if not shown:
    print("  （此版本范围没有更新记录）" if sys.argv[4] == "zh-CN" else "  (no entries in docs/CHANGELOG.md for this range)")
PYEOF
}

# A file that uses "virtual_pin:" before [virtual_pins] is loaded stops Klipper with
# "Unknown pin chip name 'virtual_pin'". Warn, and fix it only if you say yes.
check_virtual_pin_order() {
    local py out; py="$(klippy_python)"
    out="$("$py" "$VALIDATOR" "$CONFIG_DIR/printer.cfg" --profile "$PROFILE" --codes 2>&1 | grep 'ACE_VIRTUAL_PIN' || true)"
    [ -n "$out" ] || return 0
    print_warning "$(bi "A config file uses a virtual pin before [virtual_pins] is loaded:" "有配置在加载 [virtual_pins] 之前使用了虚拟引脚：")"
    echo "$out" | sed 's/^ERROR: */    /'
    why "$(bi "Klipper reads files top to bottom, so [virtual_pins] has to come first or it stops with: Unknown pin chip name 'virtual_pin'." "Klipper 从上往下读取文件，必须先加载 [virtual_pins]，否则会报错 Unknown pin chip name 'virtual_pin'。")"
    if [ "$DRY" = 1 ]; then return 1; fi
    if ask_yn "$(bi "Add [virtual_pins] at the top of printer.cfg? (printer.cfg is saved first)" "在 printer.cfg 开头加入 [virtual_pins] 吗？（先备份 printer.cfg）")" Y; then
        backup_path "$CONFIG_DIR/printer.cfg"
        { echo "[virtual_pins]"; echo; cat "$CONFIG_DIR/printer.cfg"; } > "$CONFIG_DIR/printer.cfg.new" && cat "$CONFIG_DIR/printer.cfg.new" > "$CONFIG_DIR/printer.cfg" && rm -f "$CONFIG_DIR/printer.cfg.new"
        print_success "$(bi "Added [virtual_pins] at the top of printer.cfg" "已在 printer.cfg 开头添加 [virtual_pins]")"
        return 0
    fi
    warn_later "$(bi "A file uses a virtual pin before [virtual_pins] loads. Add [virtual_pins] near the top of printer.cfg." "有文件在加载 [virtual_pins] 前使用了虚拟引脚。请在 printer.cfg 开头附近添加 [virtual_pins]。")"
    return 1
}

# Run the validator on a copy of the config with the new files in it. Only problems the
# new files would ADD count; problems that are already in your config are shown but do not stop you.
check_overlay() {
    local py base_out new_out line new=0
    py="$(klippy_python)"
    OVERLAY="$(mktemp -d)"
    cp -a "$CONFIG_DIR/." "$OVERLAY/" 2>/dev/null
    local f
    for f in "$STAGE"/*; do rm -f "$OVERLAY/$(basename "$f")"; cp "$f" "$OVERLAY/"; done
    if [ -f "$OVERLAY/printer.cfg" ] && ! grep -qE '^\s*\[include\s+acepro\.cfg\]' "$OVERLAY/printer.cfg"; then
        { echo "[include acepro.cfg]"; echo; cat "$OVERLAY/printer.cfg"; } > "$OVERLAY/printer.cfg.new" && mv "$OVERLAY/printer.cfg.new" "$OVERLAY/printer.cfg"
    elif [ ! -f "$OVERLAY/printer.cfg" ]; then
        echo "[include acepro.cfg]" > "$OVERLAY/printer.cfg"
    fi
    base_out="$("$py" "$VALIDATOR" "$CONFIG_DIR/printer.cfg" --profile "$PROFILE" --codes 2>&1 | grep '^ERROR' || true)"
    new_out="$("$py" "$VALIDATOR" "$OVERLAY/printer.cfg" --profile "$PROFILE" 2>&1 | sed "s#$OVERLAY#$CONFIG_DIR#g" | grep '^ERROR' || true)"
    while IFS= read -r line; do
        [ -z "$line" ] && continue
        if ! grep -qxF "$line" <<<"$base_out"; then
            new=$((new + 1)); print_error "${line#ERROR:   }"
        fi
    done <<<"$new_out"
    "$py" "$VALIDATOR" "$OVERLAY/printer.cfg" --profile "$PROFILE" 2>&1 | sed "s#$OVERLAY#$CONFIG_DIR#g" | grep -E '^(warning|note):' | sed 's/^/    /' || true
    rm -rf "$OVERLAY"; OVERLAY=""
    return $((new > 0))
}

# ============================================================================
# Writing things
# ============================================================================

ensure_include_in_printer_cfg() {
    local pc="$CONFIG_DIR/printer.cfg" tmp
    if [ ! -f "$pc" ]; then
        backup_path "$pc"; echo "[include acepro.cfg]" > "$pc"; print_success "$(bi "Created printer.cfg with the include line" "已创建包含引用行的 printer.cfg")"; return
    fi
    if include_present; then print_success "$(bi "printer.cfg already includes acepro.cfg" "printer.cfg 已引用 acepro.cfg")"; return; fi
    backup_path "$pc"
    tmp="$(mktemp)"
    { echo "[include acepro.cfg]"; echo; cat "$pc"; } > "$tmp" && cat "$tmp" > "$pc" && rm -f "$tmp"
    print_success "$(bi "Added [include acepro.cfg] at the top of printer.cfg" "已在 printer.cfg 开头添加 [include acepro.cfg]")"
}

# Lines for printer.cfg must go ABOVE Klipper's SAVE_CONFIG block ("#*# <--- SAVE_CONFIG --->").
# Anything written below it breaks the saved values (for example Kalico then loses heater_bed "control").
add_before_save_config() { # file text
    local f="$1" text="$2" tmp
    tmp="$(mktemp)"
    awk -v text="$text" '
        /^#\*# <-+ SAVE_CONFIG -+>/ && !d { print text; print ""; d=1 }
        { print }
        END { if (!d) print text }' "$f" > "$tmp" && cat "$tmp" > "$f"
    rm -f "$tmp"
}

ensure_include_line() { # line
    local pc="$CONFIG_DIR/printer.cfg" tmp
    grep -qF "$1" "$pc" && return 0
    backup_path "$pc"
    tmp="$(mktemp)"
    awk -v line="$1" '{print} /^[[:space:]]*\[include[[:space:]]+acepro\.cfg\]/ && !d {print line; d=1} END{if(!d) print "MISSING-ACE-INCLUDE"}' "$pc" > "$tmp" && cat "$tmp" > "$pc" && rm -f "$tmp"
    if grep -qx "MISSING-ACE-INCLUDE" "$pc"; then sed -i '/^MISSING-ACE-INCLUDE$/d' "$pc"; add_before_save_config "$pc" "$1"; fi
    print_success "$(bi "Added $1 to printer.cfg" "已将 $1 添加至 printer.cfg")"
}

ensure_force_move() {
    local pc="$CONFIG_DIR/printer.cfg" f
    [ -f "$pc" ] || return 0
    # [force_move] may already be in any of your files (Simple AF's homing.cfg has it): look in all of them
    for f in "$CONFIG_DIR"/*.cfg; do
        [ -f "$f" ] || continue
        if grep -qE '^[[:space:]]*\[force_move\]' "$f"; then
            awk '/^[[:space:]]*\[force_move\]/{p=1;next} /^[[:space:]]*\[/{p=0} p&&/^[[:space:]]*enable_force_move[[:space:]]*:[[:space:]]*[Tt]rue/{f=1} END{exit f?0:1}' "$f" || \
                warn_later "$(basename "$f") $(bi 'has [force_move] but enable_force_move is not True. CUT_TIP needs it.' '包含 [force_move]，但 enable_force_move 未设为 True，CUT_TIP 需要此设置。')"
            return 0
        fi
    done
    backup_path "$pc"
    add_before_save_config "$pc" "$(printf '[force_move]\nenable_force_move: True')"
    print_success "$(bi "Added [force_move] enable_force_move: True to printer.cfg (CUT_TIP needs it)" "已在 printer.cfg 添加 [force_move] enable_force_move: True（CUT_TIP 需要此设置）")"
}

apply_stage() {
    local f t
    for f in "$STAGE"/*; do
        f="$(basename "$f")"; t="$CONFIG_DIR/$f"
        if [ -e "$t" ] && cmp -s "$STAGE/$f" "$t"; then continue; fi
        backup_path "$t"
        is_symlink "$t" && rm -f "$t"
        cp "$STAGE/$f" "$t"
        print_success "$(bi "Wrote $t" "已写入 $t")"
    done
}

link_item() { # source target label
    local src="$1" dst="$2" label="$3" old
    [ -e "$src" ] || { print_warning "$(bi "$label: $src is missing, skipped" "$label 缺少 $src，已跳过")"; return 1; }
    if is_symlink "$dst" && [ "$(readlink "$dst")" = "$src" ]; then print_success "$(bi "$label already linked" "$label 已链接")"; return 0; fi
    if [ -e "$dst" ] && ! is_symlink "$dst"; then
        if [ "$label" = "virtual_pins" ] && grep -q "virtual_pin" "$dst" 2>/dev/null; then
            print_success "$(bi "Klipper already has its own virtual_pins.py, keeping it" "Klipper 已有 virtual_pins.py，保留现有文件")"; return 0
        fi
        warn_later "$(bi "$dst already exists and is not a link, so I left it alone ($label)." "$dst 已存在且不是链接，已保留（$label）。")"; return 1
    fi
    if is_symlink "$dst"; then old="$(readlink "$dst")"; echo "LINK $dst $old" >> "$BACKUP_DIR/manifest.txt"; rm -f "$dst"
    else echo "LINK $dst -" >> "$BACKUP_DIR/manifest.txt"; fi
    mkdir -p "$(dirname "$dst")"
    ln -s "$src" "$dst" && print_success "$(bi "Linked $label" "已链接 $label")"
}

link_driver() {
    local x="$KLIPPER_DIR/klippy/extras"
    link_item "$SCRIPT_DIR/extras/ace" "$x/ace" "$(bi 'ACE driver' 'ACE 驱动')"
    link_item "$SCRIPT_DIR/extras/virtual_pins.py" "$x/virtual_pins.py" "virtual_pins"
    [ -f "$SCRIPT_DIR/extras/temperature_ace.py" ] && link_item "$SCRIPT_DIR/extras/temperature_ace.py" "$x/temperature_ace.py" "$(bi 'ACE temperature sensor' 'ACE 温度传感器')"
}

stale_backup_links() { ls -d "$KLIPPER_DIR"/klippy/extras/ace_backup_* 2>/dev/null || true; }

remove_old_ace_dashboard() {
    local moonraker_conf="$CONFIG_DIR/moonraker.conf" f
    for f in "$INSTALL_HOME/moonraker/moonraker/components/ace_status.py" \
             "$INSTALL_HOME"/mainsail/{ace.html,ace-dashboard.js,ace-dashboard.css,ace-dashboard-config.js,favicon.svg} \
             "$INSTALL_HOME"/fluidd/{ace.html,ace-dashboard.js,ace-dashboard.css,ace-dashboard-config.js,favicon.svg}; do
        if [ -L "$f" ] && readlink "$f" | grep -q "acepro-mmu-dashboard"; then
            rm -f "$f" && print_success "$(bi "Removed old dashboard link: $f" "已移除旧的仪表盘链接：$f")"
        fi
    done
    # Simple AF owns moonraker.conf: never edit it there.
    [ "$PROFILE" = "saf" ] && return 0
    if [ -f "$moonraker_conf" ] && grep -qi '^[[:space:]]*\[ace_status\][[:space:]]*$' "$moonraker_conf"; then
        if awk '/^[[:space:]]*\[ace_status\]/{f=1;next} f&&/^[[:space:]]*\[/{exit} f&&/^[^#[:space:]]/{found=1} END{exit found?0:1}' "$moonraker_conf"; then
            warn_later "$(bi "$moonraker_conf: [ace_status] has settings, left as is. Remove it yourself, the component is gone." "$moonraker_conf 中的 [ace_status] 含有设置，已保留。该组件已移除，请自行删除此节。")"
        else
            backup_path "$moonraker_conf"
            sed -i -e '/^[[:space:]]*\[ace_status\][[:space:]]*$/d' -e '/^# ACE status extension$/d' "$moonraker_conf"
            print_success "$(bi "Removed the empty [ace_status] section from moonraker.conf" "已从 moonraker.conf 移除空的 [ace_status] 节")"
            MOONRAKER_RESTART_NEEDED=1
        fi
    fi
}

install_python_packages() {
    [ "$TESTING" = 1 ] && return 0
    local py; py="$(klippy_python)"
    if "$py" -c "import serial, jinja2" 2>/dev/null; then
        print_success "$(bi "pyserial and jinja2 are available" "pyserial 和 jinja2 可用")"
    else
        print_warning "$(bi "pyserial or jinja2 is missing in $py" "$py 缺少 pyserial 或 jinja2")"
        if ask_yn "$(bi "Install them now (pip install pyserial jinja2)?" "现在安装吗？（pip install pyserial jinja2）")" Y; then
            "$py" -m pip install "pyserial>=3.4" "jinja2>=3.0.0" && print_success "$(bi "Packages installed" "软件包已安装")" \
                || warn_later "$(bi "pip failed. Run: $py -m pip install pyserial jinja2" "pip 安装失败。请运行 $py -m pip install pyserial jinja2")"
        fi
    fi
    "$py" -m compileall -q "$SCRIPT_DIR/extras" >/dev/null 2>&1 \
        && print_success "$(bi "Driver files compile (syntax OK)" "驱动文件编译通过（语法正确）")" \
        || warn_later "$(bi "The driver did not compile with $py. It needs Python 3.9 or newer." "$py 无法编译驱动，需要 Python 3.9 或更高版本。")"
}

# ---- Fluidd panel -----------------------------------------------------------
# The panel build that is in ~/fluidd is noted in ~/fluidd/.acepro-panel (the zip's checksum).
# A Fluidd update from Software Updates wipes the folder, so the note is gone and the panel is put back.
panel_is_current() { # fluidd_dir
    local zip="$SCRIPT_DIR/fluidd/fluidd-v1.37.7-acepro.zip" sha
    [ -f "$zip.sha256" ] || return 1
    sha="$(cut -d' ' -f1 "$zip.sha256")"
    [ "$(cat "$1/.acepro-panel" 2>/dev/null)" = "$sha" ] && grep -rlq "Choose ACE spools" "$1/assets" 2>/dev/null
}

install_fluidd_panel() {
    local fluidd_dir="$1" zip="$SCRIPT_DIR/fluidd/fluidd-v1.37.7-acepro.zip" backup
    [ -f "$zip" ] || { warn_later "$(bi "Fluidd build not found: $zip" "未找到 Fluidd 构建包：$zip")"; return 1; }
    if [ -f "$zip.sha256" ] && ! (cd "$SCRIPT_DIR/fluidd" && sha256sum -c "$(basename "$zip.sha256")" >/dev/null 2>&1); then
        warn_later "$(bi "Checksum of the Fluidd build does not match. The panel was not installed." "Fluidd 构建包校验和不匹配。没有安装面板。")"; return 1
    fi
    [ -d "$fluidd_dir" ] || { warn_later "$(bi "Fluidd folder not found: $fluidd_dir" "未找到 Fluidd 目录：$fluidd_dir")"; return 1; }
    backup="${fluidd_dir}_backup_$(timestamp)"
    cp -a "$fluidd_dir" "$backup" && echo "FLUIDD $fluidd_dir $backup" >> "$BACKUP_DIR/manifest.txt"
    print_success "$(bi "Backed up Fluidd → $backup" "已备份 Fluidd 至 $backup")"
    rm -rf "$fluidd_dir/assets"
    if command -v unzip >/dev/null 2>&1; then unzip -qo "$zip" -x config.json -d "$fluidd_dir"
    else python3 -I - "$zip" "$fluidd_dir" <<'PYZIP'
import sys, zipfile
z = zipfile.ZipFile(sys.argv[1])
for n in z.namelist():
    if n != "config.json":
        z.extract(n, sys.argv[2])
PYZIP
    fi
    [ -f "$fluidd_dir/config.json" ] || python3 -I -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extract('config.json', sys.argv[2])" "$zip" "$fluidd_dir"
    chmod -R a+rX "$fluidd_dir" 2>/dev/null || true
    if grep -rlq "Choose ACE spools" "$fluidd_dir/assets" 2>/dev/null; then
        [ -f "$zip.sha256" ] && cut -d' ' -f1 "$zip.sha256" > "$fluidd_dir/.acepro-panel"
        print_success "$(bi "Fluidd ACE panel installed (hard-refresh the browser to load it)" "已安装 Fluidd ACE 面板，请强制刷新浏览器载入。")"
    else
        print_error "$(bi "The ACE panel was not found after unpacking. Restoring Fluidd." "解压后未找到 ACE 面板，正在恢复 Fluidd。")"
        rm -rf "$fluidd_dir" && cp -a "$backup" "$fluidd_dir"; return 1
    fi
    if [ "$PROFILE" != "saf" ] && grep -qE '^\[update_manager[[:space:]]+fluidd\]' "$CONFIG_DIR/moonraker.conf" 2>/dev/null; then
        warn_later "$(bi "moonraker.conf has [update_manager fluidd]: updating Fluidd there replaces this build. Run ./installer.sh --repair after a Fluidd update." "moonraker.conf 包含 [update_manager fluidd]。从该处更新 Fluidd 会替换此构建，请在更新后运行 ./installer.sh --repair。")"
    fi
}

# ---- KlipperScreen ------------------------------------------------------------
ensure_menu_entry() { # conf header block label
    local conf="$1" header="$2" block="$3" tmp user_section
    user_section="$(sed '/^#~# --- Do not edit/,$d' "$conf" 2>/dev/null || cat "$conf" 2>/dev/null || true)"
    echo "$user_section" | grep -qF "$header" && return 0
    tmp="$(mktemp)"
    if grep -q '^#~# --- Do not edit' "$conf" 2>/dev/null; then
        awk -v block="$block" '/^#~# --- Do not edit/ && !done {print block; print ""; done=1} {print}' "$conf" > "$tmp" && cat "$tmp" > "$conf"
    else
        printf '\n%s\n' "$block" >> "$conf"
    fi
    rm -f "$tmp"
}

setup_klipperscreen() {
    local panels="$INSTALL_HOME/KlipperScreen/panels" conf="$CONFIG_DIR/KlipperScreen.conf"
    [ -d "$panels" ] || return 0
    link_item "$SCRIPT_DIR/KlipperScreen/acepro.py" "$panels/acepro.py" "$(bi 'KlipperScreen ACE panel' 'KlipperScreen ACE 面板')"
    backup_path "$conf"
    [ -f "$conf" ] || printf '[main]\nfont_size = small\n' > "$conf"
    ensure_menu_entry "$conf" "[menu __main acepro]" $'[menu __main acepro]\nname: ACE Pro\nicon: settings\npanel: acepro' main
    ensure_menu_entry "$conf" "[menu __print acepro]" $'[menu __print acepro]\nname: ACE Pro\nicon: settings\npanel: acepro' print
    print_success "$(bi "KlipperScreen: ACE Pro menu entries present" "KlipperScreen 中已有 ACE Pro 菜单项")"
}

# ============================================================================
# Restart and self-test
# ============================================================================

klippy_state() {
    curl -s -m 3 "$MOONRAKER_URL/server/info" 2>/dev/null | python3 -I -c 'import sys,json; print(json.load(sys.stdin)["result"]["klippy_state"])' 2>/dev/null || echo ""
}

restart_and_selftest() {
    local pass=0 fail=0 state="" objs n i
    if [ "$TESTING" = 1 ]; then print_info "$(bi "Test mode: no restart" "测试模式下不重启")"; return 0; fi
    if [ "$AUTO" = 1 ]; then
        print_info "$(bi "No restart in --auto mode. Moonraker restarts Klipper after a Software Updates update; otherwise run: sudo systemctl restart $KLIPPER_SERVICE" "--auto 模式下不重启。软件更新后 Moonraker 会重启 Klipper，否则请运行 sudo systemctl restart $KLIPPER_SERVICE")"
        [ "$MOONRAKER_RESTART_NEEDED" = 1 ] && print_info "$(bi "Restart Moonraker once so it reads the new moonraker.conf entry." "请重启一次 Moonraker 以读取新的 moonraker.conf 设置。")"
        return 0
    fi
    if [ "$MOONRAKER_RESTART_NEEDED" = 1 ]; then ask_yn "$(bi "Restart Moonraker now?" "现在重启 Moonraker 吗？")" Y && svc_restart moonraker; fi
    if ask_yn "$(bi "Restart Klipper now so the changes take effect?" "现在重启 Klipper 使更改生效吗？")" Y; then
        svc_restart "$KLIPPER_SERVICE" || print_warning "$(bi "Could not restart Klipper. Run: sudo systemctl restart $KLIPPER_SERVICE" "无法重启 Klipper。请运行 sudo systemctl restart $KLIPPER_SERVICE")"
    else
        print_warning "$(bi "Klipper not restarted. Run: sudo systemctl restart klipper" "未重启 Klipper。请运行 sudo systemctl restart klipper")"; return 0
    fi
    command -v curl >/dev/null 2>&1 || { print_info "$(bi "curl is missing, so the self-test is skipped." "缺少 curl，跳过自检。")"; return 0; }
    print_info "$(bi "Waiting for Klipper to start ..." "等待 Klipper 启动……")"
    for i in $(seq 1 30); do
        sleep 2; state="$(klippy_state)"
        case "$state" in ready|error|shutdown) break ;; esac
    done
    echo; echo "$(bi "Self-test" "自检")"
    if [ "$state" = "ready" ]; then print_success "$(bi "Klipper is ready" "Klipper 已就绪")"; pass=$((pass+1)); else print_error "$(bi "Klipper state: ${state:-unknown}. Read the error in Fluidd or ~/printer_data/logs/klippy.log" "Klipper 状态：${state:-unknown}。请查看 Fluidd 或 ~/printer_data/logs/klippy.log 中的错误。")"; fail=$((fail+1)); fi
    if [ "$state" = "ready" ]; then
        objs="$(curl -s -m 3 "$MOONRAKER_URL/printer/objects/list" | python3 -I -c 'import sys,json; o=json.load(sys.stdin)["result"]["objects"]; print(sum(1 for x in o if x=="ace" or x.startswith("ace_instance")))' 2>/dev/null || echo 0)"
        if [ "${objs:-0}" -gt 0 ] 2>/dev/null; then print_success "$(bi "ACE driver loaded ($objs ACE objects)" "已加载 ACE 驱动（$objs 个 ACE 对象）")"; pass=$((pass+1)); else print_error "$(bi "The ACE driver is not loaded. Check that printer.cfg has [include acepro.cfg]." "ACE 驱动未加载。请确认 printer.cfg 包含 [include acepro.cfg]。")"; fail=$((fail+1)); fi
        n="$(curl -s -m 3 "$MOONRAKER_URL/printer/objects/list" | python3 -I -c 'import sys,json; o=json.load(sys.stdin)["result"]["objects"]; print(sum(1 for x in o if x.startswith("ace_instance")))' 2>/dev/null || echo 0)"
        if [ "${n:-0}" -ge "$ACE_COUNT" ] 2>/dev/null || [ "${n:-0}" = 0 ]; then print_success "$(bi "ACE units found: expected $ACE_COUNT" "已检测 ACE 设备，预期 $ACE_COUNT 台")"; pass=$((pass+1)); else print_warning "$(bi "Found $n ACE unit objects, expected $ACE_COUNT. Is every unit plugged in and powered?" "发现 $n 个 ACE 实例，预期 $ACE_COUNT 个。是否均已连接并通电？")"; fail=$((fail+1)); fi
    fi
    echo; echo "$(bi "Self-test: $pass passed, $fail failed" "自检结果：通过 $pass 项，失败 $fail 项")"
    if [ "$state" != "ready" ] && [ "$state" != "" ] && [ -n "$BACKUP_DIR" ]; then
        if ask_yn "$(bi "Klipper did not start. Put your old files back now?" "Klipper 未启动。现在恢复原文件吗？")" Y "$(bi "your files are saved in $BACKUP_DIR." "文件保存在 $BACKUP_DIR。")"; then do_undo "$BACKUP_DIR"; fi
    fi
}

# ============================================================================
# Final instructions
# ============================================================================

final_steps() {
    local n=1
    print_header "$(bi "Done" "完成")"
    local w; for w in "${WARNINGS[@]:-}"; do [ -n "$w" ] && print_warning "$w"; done
    cat <<EOF

$(bi "What to do next" "后续操作")
EOF
    if [ "$PROFILE" = "saf" ] && [ "$HOOKS_INCLUDE" = "manual" ] && [ -z "$(hooks_included_by)" ]; then
        cat <<EOT
$(bi " $n. Add this line to printer.cfg (Fluidd: Configuration, printer.cfg), right below [include acepro.cfg]:" " $n. 请在 Fluidd 配置页打开 printer.cfg，在 [include acepro.cfg] 下方添加以下行：")
      [include $HOOKS_FILE]
$(bi "    Until you do, the Simple AF hooks (encoder, servo, pause, resume, cancel) do not run." "    在此之前，Simple AF 的编码器、舵机、暂停、恢复和取消钩子不会运行。")
EOT
        n=$((n+1))
    fi
    if [ "$PROFILE" = "saf" ] && [ -n "$HOOKS_ELSEWHERE" ]; then
        local hn
        echo "$(bi " $n. These hooks are defined in another file, so the installer did not touch them. Add the ACE lines there yourself:" " $n. 以下钩子在其他文件中定义，安装器已保留原样。请自行在相应位置添加 ACE 指令：")"
        for hn in ${HOOKS_ELSEWHERE//,/ }; do
            echo "      $hn  ->  $(cfg_tool hookcmds "$(profile_file my_saf_hooks.cfg)" "$hn")"
        done
        n=$((n+1))
    fi
    if [ "$UPDATING" = 0 ]; then
        cat <<EOF
$(bi " $n. Measure the positions in $CONFIG_DIR/acepro_macros.cfg (_ACE_VARS):" " $n. 测量 $CONFIG_DIR/acepro_macros.cfg 的 _ACE_VARS 中所需的位置：")
$(bi "      cutter block X/Y and engage/full X/Y, poop bucket X/Y, wipe start X/Y, heat position," "      切刀支架 X/Y、接触和完全切断 X/Y、废料桶 X/Y、擦嘴起点 X/Y、加热位置、")
$(bi "      servo minimum Z. Then set  variable_positions_confirmed: True  (README section 4.3)." "      舵机最低 Z。确认后设置 variable_positions_confirmed: True（README 第 4.3 节）。")
EOF
        n=$((n+1))
    fi
    cat <<EOF
$(bi " $n. OrcaSlicer, Machine start G-code (README section 5.1):" " $n. OrcaSlicer 的设备启动 G-code（README 第 5.1 节）：")
      M140 S0
      M104 S0
      MY_START_PRINT TOOL={initial_tool} BED_TEMP=[bed_temperature_initial_layer_single] EXTRUDER_TEMP=[nozzle_temperature_initial_layer]
      SET_PRINT_STATS_INFO TOTAL_LAYER=[total_layer_count]
EOF
    n=$((n+1))
    [ "$PROFILE" = "saf" ] && { echo "$(bi "      (keep the other parameters Simple AF's own start G-code passes to START_PRINT)" "      （保留 Simple AF 自带启动 G-code 传给 START_PRINT 的其他参数）")"; }
    cat <<EOF
$(bi " $n. First test in the console:  ACE_GET_STATUS   then   T0" " $n. 在控制台先运行 ACE_GET_STATUS，再运行 T0 测试")
$(bi " $((n+1)). OrcaSlicer plugin for choosing spools (runs on your computer): README section 5.3." " $((n+1)). 在计算机上使用 OrcaSlicer 选料插件，见 README 第 5.3 节。")

$(bi "Undo this install:    ./installer.sh --undo" "撤销本次安装：    ./installer.sh --undo")
$(bi "Check any time:       ./installer.sh --check" "随时检查：        ./installer.sh --check")
$(bi "After an update of Simple AF or Fluidd:   ./installer.sh --repair" "更新 Simple AF 或 Fluidd 后：   ./installer.sh --repair")
$(bi "Problems?             ./installer.sh --support-bundle" "遇到问题：        ./installer.sh --support-bundle")
EOF
}

# ============================================================================
# Modes: install / update
# ============================================================================

update_notice() {
    command -v git >/dev/null 2>&1 && [ -d "$SCRIPT_DIR/.git" ] || return 0
    [ "$TESTING" = 1 ] && return 0
    timeout 6 git -C "$SCRIPT_DIR" fetch -q 2>/dev/null || return 0
    local behind
    behind="$(git -C "$SCRIPT_DIR" rev-list --count 'HEAD..@{u}' 2>/dev/null || echo 0)"
    if [ "${behind:-0}" -gt 0 ] 2>/dev/null; then
        print_info "$(bi "A newer version of this installer is on GitHub ($behind new commits)." "GitHub 上有新版安装器（新增 $behind 次提交）。")"
        echo "$(bi "  Update it first:  cd $SCRIPT_DIR && git pull && ./installer.sh --update" "  请先更新：cd $SCRIPT_DIR && git pull && ./installer.sh --update")"
    fi
}

do_install() {
    local existing=0
    echo -e "${BLUE}╔══════════════════════════════════════════════════════════╗${NC}"
    echo -e "${BLUE}║   ACE Pro for Klipper  ·  $(bi installer 安装器)  v${VERSION}$(printf '%*s' $((19 - ${#VERSION})) '')║${NC}"
    echo -e "${BLUE}╚══════════════════════════════════════════════════════════╝${NC}"
    echo "$(bi "Nothing is changed until you confirm the summary. Press ENTER to accept the [default]." "确认摘要后才会更改配置。按回车接受[默认值]。")"
    [ "$DRY" = 1 ] && print_info "$(bi "DRY RUN: I will show what would change and change nothing." "试运行：仅预览更改，不写入文件。")"
    update_notice

    [ "$DRY" = 1 ] || guard_not_printing
    find_dirs
    check_sudo_service
    [ "$DRY" = 1 ] || check_ace_usb
    [ "$DRY" = 1 ] || check_pi5_usb_hat
    [ -f "$CONFIG_DIR/acepro.cfg" ] && existing=1

    if [ "$MODE" = "update" ] || [ "$existing" = 1 ]; then
        local saved; saved="$(kv_get "$(CONF_FILE)" PROFILE || true)"
        if [ "$existing" = 1 ]; then
            if [ "$MODE" = "update" ] || ask_yn "$(bi "An ACE Pro install was found. Update it and keep your settings?" "检测到已安装的 ACE Pro。更新并保留原设置吗？")" Y "$(bi "no starts a fresh install; your current files are saved first." "选择否将重新安装，并先备份现有文件。")"; then
                UPDATING=1
            fi
        else
            die_with_fix "$(bi "there is no ACE install to update in $CONFIG_DIR" "$CONFIG_DIR 中没有可更新的 ACE 安装。")" "$(bi "run   ./installer.sh   to install first." "请先运行 ./installer.sh 安装。")"
        fi
        if [ "$UPDATING" = 1 ]; then
            OLD_VERSION="$(kv_get "$(CONF_FILE)" VERSION || true)"
            PROFILE="${saved:-}"
            if [ -z "$PROFILE" ]; then
                print_info "$(bi "I do not know which software this install was made for." "无法确定当前安装所用的软件。")"
                choose_profile
            else
                print_info "$(bi "Profile from your last install: $PROFILE" "上次安装的方案：$PROFILE")"
            fi
            ACE_COUNT="$(cfg_get "$CONFIG_DIR/acepro_setting.cfg" ace ace_count)"; ACE_COUNT="${ACE_COUNT:-1}"
            read_installed_hardware
        fi
    fi

    if [ "$UPDATING" = 0 ]; then
        ACE_LANG="${REQUEST_LANG:-zh-CN}"
        choose_profile
        load_profile "$PROFILE"
        print_success "$(bi "Profile: $PROFILE_NAME" "配置方案：$PROFILE_NAME")"
        ask_hardware
        offer_import_old_values
    else
        load_profile "$PROFILE"
        print_success "$(bi "Profile: $PROFILE_NAME" "配置方案：$PROFILE_NAME")"
        local fl="$INSTALL_HOME/fluidd"
        if [ "$AUTO" = 1 ]; then
            # Put the panel back when a Fluidd update removed it, and refresh it when this repo has a newer build.
            if [ -d "$fl" ] && ! panel_is_current "$fl"; then WANT_FLUIDD=1; FLUIDD_DIR="$fl"; print_info "$(bi "The Fluidd ACE panel is missing or old: it will be put back." "Fluidd ACE 面板缺失或版本过旧，将重新安装。")"; fi
        elif [ -d "$fl" ] && ask_yn "$(bi "Also refresh the Fluidd ACE panel?" "同时更新 Fluidd ACE 面板吗？")" N "$(bi "only needed if the panel changed." "仅在面板有更新时需要。")"; then WANT_FLUIDD=1; FLUIDD_DIR="$fl"; fi
        [ -d "$INSTALL_HOME/KlipperScreen/panels" ] && WANT_KS=1
        if [ "$PROFILE" = "saf" ]; then
            if [ -n "$(hooks_included_by)" ]; then HOOKS_INCLUDE=present
            elif [ -f "$CONFIG_DIR/$HOOKS_FILE" ]; then
                HOOKS_INCLUDE=manual
                warn_later "$(bi "$HOOKS_FILE exists but no file includes it, so the Simple AF hooks do not run. Add [include $HOOKS_FILE] to printer.cfg." "$HOOKS_FILE 未被引用，Simple AF 钩子不会运行。请在 printer.cfg 添加 [include $HOOKS_FILE]。")"
            else
                ask_hooks_include
            fi
        fi
    fi
    [ "$PROFILE" = "kalico" ] || [ "$PROFILE" = "saf" ] || true

    print_header "$(bi "6 of 7 · What will change" "第 6/7 步 · 预览更改")"
    stage_files || die_with_fix "$(bi 'Could not prepare language resources' '无法生成语言配置')" "$(bi 'Check the template files.' '请检查模板文件。')"
    echo "$(bi "Backup of everything that changes:  $BACKUP_ROOT/<date>   (undo: ./installer.sh --undo)" "更改前备份至 $BACKUP_ROOT/<日期>（撤销用 ./installer.sh --undo）")"
    echo
    show_plan
    echo
    if ! check_overlay; then
        die_with_fix "$(bi "the new files would add the problems shown above" "新文件会引入上述问题")" "$(bi "tell me about them with   ./installer.sh --support-bundle" "请通过 ./installer.sh --support-bundle 收集诊断信息。")"
    fi
    if [ "$DRY" = 1 ]; then
        echo; print_success "$(bi "Dry run finished. Nothing was changed." "试运行完成。未作任何更改。")"
        return 0
    fi
    ask_yn "$(bi "Continue?" "继续吗？")" Y || { print_info "$(bi "Cancelled. Nothing was changed." "已取消。未作任何更改。")"; return 0; }

    print_header "$(bi "7 of 7 · Installing" "第 7/7 步 · 正在安装")"
    BACKUP_DIR="$BACKUP_ROOT/$(timestamp)"
    mkdir -p "$BACKUP_DIR" && : > "$BACKUP_DIR/manifest.txt"
    echo "$VERSION" > "$BACKUP_DIR/installer-version.txt"
    print_success "$(bi "Backup folder: $BACKUP_DIR" "备份目录：$BACKUP_DIR")"

    link_driver
    remove_old_ace_dashboard
    install_python_packages
    apply_stage
    ensure_include_in_printer_cfg
    [ "$HAVE_CUTTER" = 1 ] && ensure_force_move
    [ "$WANT_CUTCAL" = 1 ] && ensure_include_line "[include cut_calibrate.cfg]"
    [ "$SAF_HOOKS" = "yes" ] && [ "$HOOKS_INCLUDE" = "auto" ] && [ -f "$CONFIG_DIR/$HOOKS_FILE" ] && ensure_include_line "[include $HOOKS_FILE]"
    [ "$WANT_SPOOLMAN" = 1 ] && print_info "$(bi "spoolman_logic.cfg was copied. To use it, uncomment #[include spoolman_logic.cfg] in acepro.cfg." "已复制 spoolman_logic.cfg。要启用，请取消 acepro.cfg 中 #[include spoolman_logic.cfg] 的注释。")"
    [ "$WANT_FLUIDD" = 1 ] && install_fluidd_panel "$FLUIDD_DIR"
    [ "$WANT_KS" = 1 ] && setup_klipperscreen
    [ -f "$(CONF_FILE)" ] && backup_path "$(CONF_FILE)" || echo "NEW $(CONF_FILE)" >> "$BACKUP_DIR/manifest.txt"
    save_answers
    ensure_update_manager
    setup_fluidd_category
    check_virtual_pin_order || true

    local stale; stale="$(stale_backup_links)"
    [ -n "$stale" ] && warn_later "$(bi "Old backup links sit in Klipper's extras folder (ace_backup_*). They are harmless; ./installer.sh --repair removes them." "Klipper extras 目录中有旧的备份链接（ace_backup_*），不影响使用。可运行 ./installer.sh --repair 移除。")"

    restart_and_selftest
    [ "$UPDATING" = 1 ] && show_changes "$OLD_VERSION"
    final_steps
}

# ============================================================================
# Import values from an earlier install (fresh install only)
# ============================================================================

IMPORT_FROM=""

find_old_macros() { # prints candidate acepro_macros.cfg files, newest first
    {
        [ -f "$CONFIG_DIR/acepro_macros.cfg" ] && echo "$CONFIG_DIR/acepro_macros.cfg"
        ls "$CONFIG_DIR"/acepro_macros.cfg.* "$CONFIG_DIR"/acepro_macros.cfg~ 2>/dev/null
        ls "$BACKUP_ROOT"/*/files"$CONFIG_DIR"/acepro_macros.cfg 2>/dev/null
        ls "$INSTALL_HOME"/acepro-removed-*/acepro_macros.cfg 2>/dev/null
    } | while IFS= read -r f; do
        [ -f "$f" ] && echo "$(stat -c %Y "$f" 2>/dev/null || echo 0) $f"
    done | sort -rn | awk '!seen[$2]++ {print $2}'
}

offer_import_old_values() {
    local fresh="$SCRIPT_DIR/config/acepro_macros.cfg" cands=() f n d i=1 pick
    while IFS= read -r f; do
        [ -n "$f" ] || continue
        d="$(cfg_tool diffvals "$f" "$fresh" 2>/dev/null || true)"
        [ -n "$d" ] || continue
        cands+=("$f")
    done < <(find_old_macros)
    [ "${#cands[@]}" -gt 0 ] || return 0
    print_header "$(bi "Values from an earlier ACE install" "早期 ACE 安装中的设置")"
    echo "$(bi "I found settings from an earlier install that differ from the defaults:" "找到与默认值不同的旧设置：")"
    for f in "${cands[@]}"; do
        n="$(cfg_tool diffvals "$f" "$fresh" | wc -l)"
        echo "  $i) $f   ($n $(bi 'value(s)' '项'), $(date -d "@$(stat -c %Y "$f")" '+%Y-%m-%d %H:%M' 2>/dev/null))"
        cfg_tool diffvals "$f" "$fresh" | head -6 | sed 's/^/        /'
        [ "$n" -gt 6 ] && echo "$(bi "        ... and $((n-6)) more" "        ……另有 $((n-6)) 项")"
        i=$((i+1))
    done
    echo "$(bi "  0) none, use the defaults" "  0) 不导入，使用默认设置")"
    why "$(bi "your measured positions and cutter settings can be copied into the new files so you do not measure again." "可将已测位置和切刀设置复制到新文件中，避免重复测量。")"
    pick="$(ask_text "$(bi "Which one should I copy your values from?" "从哪一项导入设置？")" "1")"
    case "$pick" in ''|*[!0-9]*) pick=0 ;; esac
    if [ "$pick" -ge 1 ] && [ "$pick" -le "${#cands[@]}" ]; then
        IMPORT_FROM="${cands[$((pick-1))]}"
        print_success "$(bi "I will copy the values from $IMPORT_FROM" "将从 $IMPORT_FROM 导入设置")"
    else
        print_info "$(bi "Using the defaults." "使用默认设置。")"
    fi
}

# ============================================================================
# Uninstall
# ============================================================================

UNINSTALL_FILES=(acepro.cfg acepro_setting.cfg acepro_macros.cfg acepro_printer_macros.cfg acepro_servo.cfg spoolman_logic.cfg cut_calibrate.cfg acepro-install.conf)

remove_include_lines() { # file
    local pc="$1" tmp
    [ -f "$pc" ] || return 0
    grep -qE '^[[:space:]]*\[include[[:space:]]+(\./)?(acepro\.cfg|cut_calibrate\.cfg)\]' "$pc" || return 0
    backup_path "$pc"
    tmp="$(mktemp)"
    grep -vE '^[[:space:]]*\[include[[:space:]]+(\./)?(acepro\.cfg|cut_calibrate\.cfg)\][[:space:]]*(#.*)?$' "$pc" > "$tmp" && cat "$tmp" > "$pc"
    rm -f "$tmp"
    print_success "$(bi "Removed the ACE include line(s) from printer.cfg" "已从 printer.cfg 移除 ACE 引用")"
}

remove_link() { # path label
    local l="$1"
    is_symlink "$l" || return 0
    echo "LINK $l $(readlink "$l")" >> "$BACKUP_DIR/manifest.txt"
    rm -f "$l" && print_success "$(bi "Removed link: $2" "已移除链接：$2")"
}

do_uninstall() {
    local f x saved plan=() ks ksconf tpl hooks_plan="" hooks_gone=0 tmp out
    guard_not_printing
    find_dirs
    saved="$(kv_get "$(CONF_FILE)" PROFILE || true)"
    PROFILE="${saved:-$(detect_profile)}"
    load_profile "$PROFILE"
    x="$KLIPPER_DIR/klippy/extras"
    ks="$INSTALL_HOME/KlipperScreen/panels/acepro.py"; ksconf="$CONFIG_DIR/KlipperScreen.conf"
    print_header "$(bi "Uninstall ACE Pro" "卸载 ACE Pro")"
    echo "$(bi "This removes what the installer added:" "将移除安装器添加的以下内容：")"
    for f in "${UNINSTALL_FILES[@]}"; do [ -e "$CONFIG_DIR/$f" ] && echo "$(bi "  FILE   $CONFIG_DIR/$f" "  文件   $CONFIG_DIR/$f")"; done
    for f in ace temperature_ace.py virtual_pins.py; do is_symlink "$x/$f" && echo "$(bi "  LINK   $x/$f" "  链接   $x/$f")"; done
    is_symlink "$ks" && echo "$(bi "  LINK   $ks" "  链接   $ks")"
    grep -q 'menu __main acepro\]\|menu __print acepro\]' "$ksconf" 2>/dev/null && echo "$(bi "  EDIT   KlipperScreen.conf (the ACE Pro menu entries)" "  编辑   KlipperScreen.conf（ACE Pro 菜单项）")"
    include_present && echo "$(bi "  EDIT   printer.cfg (the [include acepro.cfg] line)" "  编辑   printer.cfg（[include acepro.cfg]）")"
    [ -n "$(fluidd_macros_url)" ] && echo "$(bi "  EDIT   Fluidd macro settings (the ACEPRO MACRO category goes; its macros go back to Uncategorized)" "  编辑   Fluidd 宏设置（删除 ACEPRO MACRO 分类，宏回到未分类）")"
    grep -qE '^\[update_manager[[:space:]]+acepro\]' "$CONFIG_DIR/moonraker.conf" 2>/dev/null && echo "$(bi "  EDIT   moonraker.conf (the [update_manager acepro] entry)" "  编辑   moonraker.conf（[update_manager acepro]）")"
    if [ "$SAF_HOOKS" = "yes" ] && [ -f "$CONFIG_DIR/$HOOKS_FILE" ]; then
        tpl="$(profile_file my_saf_hooks.cfg)"
        tmp="$(mktemp)"
        hooks_plan="$(cfg_tool unhooks "$tpl" "$CONFIG_DIR/$HOOKS_FILE" "$tmp" 2>/dev/null || true)"
        if [ "$hooks_plan" = "EMPTY" ]; then
            hooks_gone=1; echo "$(bi "  FILE   $CONFIG_DIR/$HOOKS_FILE (only had the ACE lines)" "  文件   $CONFIG_DIR/$HOOKS_FILE（仅包含 ACE 指令）")"
            echo "$(bi "  EDIT   the [include $HOOKS_FILE] line" "  编辑   [include $HOOKS_FILE] 引用行")"
        elif [ -n "$hooks_plan" ]; then
            echo "$(bi "  EDIT   $HOOKS_FILE: the ACE lines come out, yours stay" "  编辑   $HOOKS_FILE：仅移除 ACE 指令，保留自定义内容")"
            echo "$hooks_plan" | head -8 | sed 's/^/           /'
        fi
        rm -f "$tmp"
    fi
    echo
    print_info "$(bi "Left alone: your own lines, [force_move] and [virtual_pins] in your files, the Fluidd ACE panel, Python packages." "保留自定义内容、文件中的 [force_move] 和 [virtual_pins]、Fluidd ACE 面板以及 Python 软件包。")"
    why "$(bi "everything is saved first. ./installer.sh --undo puts it all back." "更改前将先备份，可通过 ./installer.sh --undo 还原。")"
    [ "$DRY" = 1 ] && { print_info "$(bi "Dry run: nothing removed." "试运行，未移除任何内容。")"; return 0; }
    ask_yn "$(bi "Remove the ACE Pro install?" "卸载 ACE Pro 吗？")" N || { print_info "$(bi "Cancelled. Nothing changed." "已取消。未作任何更改。")"; return 0; }

    BACKUP_DIR="$BACKUP_ROOT/$(timestamp)-uninstall"
    mkdir -p "$BACKUP_DIR" && : > "$BACKUP_DIR/manifest.txt"
    # hooks first (needs the include line decision)
    if [ "$SAF_HOOKS" = "yes" ] && [ -f "$CONFIG_DIR/$HOOKS_FILE" ] && [ -n "$hooks_plan" ]; then
        backup_path "$CONFIG_DIR/$HOOKS_FILE"
        if [ "$hooks_gone" = 1 ]; then
            rm -f "$CONFIG_DIR/$HOOKS_FILE"
            local inc; inc="$(hooks_included_by)"
            if [ -n "$inc" ]; then
                backup_path "$inc"
                sed -i -E "/^[[:space:]]*\[include[[:space:]]+(\.\/)?${HOOKS_FILE//./\.}\]/d" "$inc"
            fi
            print_success "$(bi "Removed $HOOKS_FILE and its include line" "已删除 $HOOKS_FILE 及其引用行")"
        else
            tmp="$(mktemp)"; cfg_tool unhooks "$tpl" "$CONFIG_DIR/$HOOKS_FILE" "$tmp" >/dev/null && cat "$tmp" > "$CONFIG_DIR/$HOOKS_FILE"; rm -f "$tmp"
            print_success "$(bi "Took the ACE lines out of $HOOKS_FILE" "已移除 $HOOKS_FILE 中的 ACE 指令")"
        fi
    fi
    remove_include_lines "$CONFIG_DIR/printer.cfg"
    local murl; murl="$(fluidd_macros_url)"
    if [ -n "$murl" ] && out="$(python3 -I "$SCRIPT_DIR/tools/fluidd_macros.py" remove "$murl" "$BACKUP_DIR/fluidd-macros.json" 2>&1)"; then
        [ -f "$BACKUP_DIR/fluidd-macros.json" ] && echo "FLUIDDDB $BACKUP_DIR/fluidd-macros.json $murl" >> "$BACKUP_DIR/manifest.txt"
        case "$out" in OK*) print_success "$(bi "Removed the ACEPRO MACRO category from Fluidd" "已从 Fluidd 移除 ACEPRO MACRO 分类")" ;; esac
    fi
    if grep -qE '^\[update_manager[[:space:]]+acepro\]' "$CONFIG_DIR/moonraker.conf" 2>/dev/null; then
        backup_path "$CONFIG_DIR/moonraker.conf"
        cfg_tool rmsection "$CONFIG_DIR/moonraker.conf" "update_manager acepro" && print_success "$(bi "Removed acepro from Software Updates" "已从软件更新移除 acepro")"
    fi
    for f in "${UNINSTALL_FILES[@]}"; do
        if [ -e "$CONFIG_DIR/$f" ]; then backup_path "$CONFIG_DIR/$f"; rm -f "$CONFIG_DIR/$f"; print_success "$(bi "Removed $f" "已移除 $f")"; fi
    done
    for f in ace temperature_ace.py virtual_pins.py; do remove_link "$x/$f" "$f"; done
    remove_link "$ks" "KlipperScreen ACE panel"
    if grep -q 'menu __main acepro\]\|menu __print acepro\]' "$ksconf" 2>/dev/null; then
        backup_path "$ksconf"
        cfg_tool rmsection "$ksconf" "menu __main acepro" || true
        cfg_tool rmsection "$ksconf" "menu __print acepro" || true
        print_success "$(bi "Removed the ACE Pro entries from KlipperScreen.conf" "已从 KlipperScreen.conf 删除 ACE Pro 条目")"
    fi
    echo
    print_success "$(bi "ACE Pro is uninstalled. Saved in: $BACKUP_DIR" "ACE Pro 已卸载。备份位置：$BACKUP_DIR")"
    print_info "$(bi "Restart Klipper: sudo systemctl restart $KLIPPER_SERVICE" "重启 Klipper：sudo systemctl restart $KLIPPER_SERVICE")"
    print_info "$(bi "To bring it all back: ./installer.sh --undo" "还原全部内容：./installer.sh --undo")"
}

# ============================================================================
# Doctor: find problems, explain them, offer a fix (asks before every change)
# ============================================================================

doctor_fix_below_save() { # moves lines found below the SAVE_CONFIG marker to just above it
    local pc="$CONFIG_DIR/printer.cfg" tmp
    backup_path "$pc"
    tmp="$(mktemp)"
    awk '
        /^#\*# <-+ SAVE_CONFIG -+>/ && !m { m=1; marker=$0; next }
        m && /^#\*#/ { blk[++nb]=$0; next }
        m && /^[[:space:]]*$/ { blk[++nb]=$0; next }
        m { extra[++ne]=$0; next }
        { pre[++np]=$0 }
        END {
            for (i=1;i<=np;i++) print pre[i]
            if (!m) exit
            for (i=1;i<=ne;i++) print extra[i]
            print marker
            for (i=1;i<=nb;i++) print blk[i]
        }' "$pc" > "$tmp" && cat "$tmp" > "$pc"
    rm -f "$tmp"
}

do_doctor() {
    local saved vout n=0 fixed=0 py f x stale others started=0 line
    find_dirs
    saved="$(kv_get "$(CONF_FILE)" PROFILE || true)"
    PROFILE="${saved:-$(detect_profile)}"
    load_profile "$PROFILE"
    py="$(klippy_python)"
    BACKUP_DIR="$BACKUP_ROOT/$(timestamp)-doctor"
    echo -e "$(bi "${BLUE}ACE Pro doctor${NC}   profile: $PROFILE_NAME   installer v$VERSION" "${BLUE}ACE Pro 诊断${NC}   方案：$PROFILE_NAME   安装器 v$VERSION")"
    echo "$(bi "I look for problems, explain each one, and offer a fix. Nothing changes unless you say yes." "将依次查找、说明问题并提供修复方案。确认后才会修改。")"
    [ "$DRY" = 1 ] && print_info "$(bi "Dry run: I will only report." "试运行，仅报告问题。")"
    doctor_begin() { [ "$started" = 1 ] || { mkdir -p "$BACKUP_DIR" && : > "$BACKUP_DIR/manifest.txt"; started=1; }; }

    # 1. includes and files
    if [ -f "$CONFIG_DIR/acepro.cfg" ] && ! include_present; then
        n=$((n+1)); print_error "$(bi "printer.cfg does not include acepro.cfg" "printer.cfg 未引用 acepro.cfg")"
        why "$(bi "without the include line Klipper never loads the ACE files, so the ACE macros do not exist." "缺少此引用时，Klipper 无法加载 ACE 文件，ACE 宏不可用。")"
        if [ "$DRY" != 1 ] && ask_yn "$(bi "Add [include acepro.cfg] at the top of printer.cfg? (saved first)" "在 printer.cfg 开头添加 [include acepro.cfg] 吗？（先备份）")" Y; then
            doctor_begin; ensure_include_in_printer_cfg; fixed=$((fixed+1))
        fi
    fi
    if [ "$PROFILE" = "saf" ] && [ -f "$CONFIG_DIR/$HOOKS_FILE" ] && [ -z "$(hooks_included_by)" ]; then
        n=$((n+1)); print_warning "$(bi "$HOOKS_FILE exists but no file includes it" "$HOOKS_FILE 已存在但没有被任何文件引用")"
        why "$(bi "Simple AF only runs the hooks in files that printer.cfg includes." "Simple AF 仅运行由 printer.cfg 引用的文件中的钩子。")"
        if [ "$DRY" != 1 ] && ask_yn "$(bi "Add [include $HOOKS_FILE] to printer.cfg? (saved first)" "将 [include $HOOKS_FILE] 添加到 printer.cfg 吗？（先备份）")" Y; then
            doctor_begin; ensure_include_line "[include $HOOKS_FILE]"; fixed=$((fixed+1))
        fi
    fi

    # 2. driver links
    x="$KLIPPER_DIR/klippy/extras"; local badlink=0
    for f in ace temperature_ace.py virtual_pins.py; do [ -e "$x/$f" ] || badlink=1; done
    stale="$(stale_backup_links)"
    if [ "$badlink" = 1 ] || [ -n "$stale" ]; then
        n=$((n+1)); print_warning "$(bi "The driver links in Klipper's extras folder are missing, broken or have old leftovers" "Klipper extras 目录中的驱动链接丢失、损坏或有残留。")"
        why "$(bi "Klipper finds the ACE driver through links in klippy/extras. A Klipper update can remove them." "Klipper 通过 klippy/extras 中的链接查找 ACE 驱动，更新 Klipper 时这些链接可能被移除。")"
        if [ "$DRY" != 1 ] && ask_yn "$(bi "Fix the links now? (same as --repair)" "立即修复链接吗？（等同于 --repair）")" Y; then
            doctor_begin; BACKUP_DIR="$BACKUP_DIR"; link_driver
            for f in $stale; do echo "LINK $f $(readlink "$f")" >> "$BACKUP_DIR/manifest.txt"; rm -f "$f"; done
            fixed=$((fixed+1))
        fi
    fi

    # 3. text below SAVE_CONFIG
    vout="$("$py" "$VALIDATOR" "$CONFIG_DIR/printer.cfg" --profile "$PROFILE" --codes 2>&1 || true)"
    if grep -q 'ACE_SAVE_CONFIG' <<<"$vout"; then
        n=$((n+1)); print_error "$(bi "There are lines BELOW Klipper's SAVE_CONFIG block in printer.cfg" "printer.cfg 的 SAVE_CONFIG 区块下方有其他内容")"
        grep 'ACE_SAVE_CONFIG' <<<"$vout" | sed 's/^ERROR: */    /'
        why "$(bi "Klipper ignores the saved values (heater PID, offsets) when other text sits below the block; Kalico then stops with \"pid_profile control has to be specified\"." "区块下方有其他内容时 Klipper 会忽略已保存的值（加热器 PID、偏移量等），Kalico 会报错 pid_profile control has to be specified。")"
        if [ "$DRY" != 1 ] && ask_yn "$(bi "Move those lines to just above the SAVE_CONFIG line? (saved first)" "将这些行移至 SAVE_CONFIG 正上方吗？（先备份）")" Y; then
            doctor_begin; doctor_fix_below_save; print_success "$(bi "Moved them above the SAVE_CONFIG block" "已移至 SAVE_CONFIG 区块上方")"; fixed=$((fixed+1))
        fi
    fi

    # 4. virtual pins
    if grep -q 'ACE_VIRTUAL_PIN' <<<"$vout"; then
        n=$((n+1))
        [ "$DRY" = 1 ] || doctor_begin
        check_virtual_pin_order && [ "$DRY" != 1 ] && fixed=$((fixed+1))
    fi

    # 5. macros defined in several files
    local dup; dup="$(grep '^note: .*ACE_DUPLICATE_MACRO' <<<"$vout" | sed 's/^note: *//' | grep -i 'ace\|pause\|resume\|load_filament\|unload_filament\|_SAF_' || true)"
    if [ -n "$dup" ]; then
        n=$((n+1)); print_warning "$(bi "Some macros are defined in more than one file:" "以下宏在多个文件中定义：")"
        echo "$dup" | sed 's/^/    /'
        why "$(bi "Klipper merges them and the file loaded LAST wins. That is normal for PAUSE/RESUME on Simple AF (client.cfg wins). For anything else, check that the winning copy is the one you want." "Klipper 会合并配置，以最后加载的文件为准。Simple AF 的 PAUSE/RESUME 属正常情况（以 client.cfg 为准），请检查其他宏的最终定义。")"
        print_info "$(bi "I do not change these on my own: tell me which one should win and I will help." "不会自动更改这些宏。请确认应保留哪个版本。")"
    fi

    # 6. everything else the config check says
    others="$(grep -E '^ERROR:' <<<"$vout" | grep -vc 'ACE_SAVE_CONFIG\|ACE_VIRTUAL_PIN' || true)"
    if [ "${others:-0}" -gt 0 ]; then
        grep -E '^ERROR:' <<<"$vout" | grep -v 'ACE_SAVE_CONFIG\|ACE_VIRTUAL_PIN' | sed 's/^ERROR: */  /'
        n=$((n+others)); print_info "$(bi "These errors come from the config check; they need a manual fix (Fluidd config editor)." "以下错误来自配置检查，需要在 Fluidd 配置编辑器中手动修复。")"
    fi
    grep -E '^warning:' <<<"$vout" | sed "s/^warning: */  $(bi 'note: ' '提示：')/" || true

    echo
    if [ "$n" = 0 ]; then print_success "$(bi "No problems found." "未发现问题。")"; else
        print_info "$(bi "$n problem(s) found, $fixed fixed." "发现 $n 个问题，已修复 $fixed 个。")"
        [ "$started" = 1 ] && print_info "$(bi "Changes were saved first in $BACKUP_DIR (./installer.sh --undo restores them)." "更改前已备份至 $BACKUP_DIR（用 ./installer.sh --undo 还原）。")"
        [ "$fixed" -gt 0 ] && print_info "$(bi "Restart Klipper: sudo systemctl restart $KLIPPER_SERVICE" "重启 Klipper：sudo systemctl restart $KLIPPER_SERVICE")"
    fi
}

# ============================================================================
# Modes: check / repair / undo / support bundle
# ============================================================================

do_check() {
    local bad=0 py f x state
    find_dirs
    local saved; saved="$(kv_get "$(CONF_FILE)" PROFILE || true)"
    PROFILE="${saved:-$(detect_profile)}"
    load_profile "$PROFILE"
    echo -e "$(bi "${BLUE}ACE Pro check${NC}   profile: $PROFILE_NAME${saved:+ (from your last install)}   installer v$VERSION" "${BLUE}ACE Pro 检查${NC}   方案：$PROFILE_NAME${saved:+（上次安装）}   安装器 v$VERSION")"
    local inst; inst="$(kv_get "$(CONF_FILE)" VERSION || true)"
    [ -n "$inst" ] && [ "$inst" != "$VERSION" ] && print_warning "$(bi "Installed with v$inst, this download is v$VERSION. Run ./installer.sh --update." "已安装 v$inst，当前下载版本 v$VERSION。请运行 ./installer.sh --update。")"
    for f in acepro.cfg acepro_setting.cfg acepro_macros.cfg acepro_printer_macros.cfg; do
        [ -f "$CONFIG_DIR/$f" ] && print_success "$(bi "$f present" "已找到 $f")" || { print_error "$(bi "$f is missing" "缺少 $f")"; bad=1; }
    done
    include_present && print_success "$(bi "printer.cfg includes acepro.cfg" "printer.cfg 已引用 acepro.cfg")" || { print_error "$(bi "printer.cfg does not include acepro.cfg" "printer.cfg 未引用 acepro.cfg")"; bad=1; }
    if [ "$PROFILE" = "saf" ] && [ -f "$CONFIG_DIR/$HOOKS_FILE" ]; then
        [ -n "$(hooks_included_by)" ] && print_success "$(bi "$HOOKS_FILE is included" "已引用 $HOOKS_FILE")" || print_warning "$(bi "$HOOKS_FILE exists but no file includes it: the Simple AF hooks do not run. Add [include $HOOKS_FILE] to printer.cfg." "$HOOKS_FILE 未被引用，Simple AF 钩子不会运行。请在 printer.cfg 添加 [include $HOOKS_FILE]。")"
    fi
    x="$KLIPPER_DIR/klippy/extras"
    for f in ace temperature_ace.py virtual_pins.py; do
        if [ -e "$x/$f" ]; then print_success "$(bi "$f in Klipper's extras folder" "Klipper extras 目录中已存在 $f")"
        elif is_symlink "$x/$f"; then print_error "$(bi "$x/$f is a broken link" "$x/$f 链接失效")"; bad=1
        else print_error "$(bi "$x/$f is missing" "缺少 $x/$f")"; bad=1; fi
    done
    [ -n "$(stale_backup_links)" ] && print_warning "$(bi "Old ace_backup_* links in the extras folder (harmless; --repair removes them)." "extras 目录中存在旧的 ace_backup_* 链接（无害，可用 --repair 清理）。")"
    py="$(klippy_python)"
    echo; echo "$(bi "Config check:" "配置检查：")"
    "$py" "$VALIDATOR" "$CONFIG_DIR/printer.cfg" --profile "$PROFILE" | sed 's/^/  /'
    [ "${PIPESTATUS[0]}" -eq 0 ] || bad=1
    if command -v curl >/dev/null 2>&1; then
        state="$(klippy_state)"; echo; [ -n "$state" ] && print_info "$(bi "Klipper state: $state" "Klipper 状态：$state")" || print_info "$(bi "Moonraker is not answering on $MOONRAKER_URL" "Moonraker 无响应：$MOONRAKER_URL")"
    fi
    echo; [ "$bad" = 0 ] && print_success "$(bi "No problems found." "未发现问题。")" || print_error "$(bi "Problems found (see above)." "发现问题，详见上方。")"
    return $bad
}

do_repair() {
    guard_not_printing
    find_dirs
    local saved; saved="$(kv_get "$(CONF_FILE)" PROFILE || true)"
    PROFILE="${saved:-$(detect_profile)}"
    load_profile "$PROFILE"
    print_info "$(bi "Repair for profile: $PROFILE_NAME" "待修复的配置方案：$PROFILE_NAME")"
    BACKUP_DIR="$BACKUP_ROOT/$(timestamp)-repair"
    mkdir -p "$BACKUP_DIR" && : > "$BACKUP_DIR/manifest.txt"
    link_driver
    local s
    for s in $(stale_backup_links); do
        if is_symlink "$s" && ask_yn "$(bi 'Remove the old backup link from Klipper extras?' '从 Klipper extras 移除旧备份链接吗？') $(basename "$s")" Y; then
            echo "LINK $s $(readlink "$s")" >> "$BACKUP_DIR/manifest.txt"; rm -f "$s"; print_success "$(bi Removed 已移除) $(basename "$s")"
        fi
    done
    include_present || ensure_include_in_printer_cfg
    # restore files that went missing (never overwrite files that are there)
    STAGE="$(mktemp -d)"
    local f
    for f in acepro.cfg acepro_setting.cfg acepro_macros.cfg acepro_printer_macros.cfg; do
        if [ ! -f "$CONFIG_DIR/$f" ]; then
            cp "$SCRIPT_DIR/config/$f" "$STAGE/$f" || return 1
            python3 -I "$SCRIPT_DIR/tools/localize_config.py" --lang "$ACE_LANG" --in-place "$STAGE/$f" || return 1
            cp "$STAGE/$f" "$CONFIG_DIR/$f" || return 1
            echo "NEW $CONFIG_DIR/$f" >> "$BACKUP_DIR/manifest.txt"
            print_warning "$(bi "$f was missing; restored the default (check your settings)" "$f 缺失，已恢复为默认文件，请检查设置。")"; fi
    done
    echo
    do_check
}

do_undo() {
    local dir="${1:-}" line kind a b
    [ "$DRY" = 1 ] || guard_not_printing
    [ -n "$dir" ] || dir="$(ls -d "$BACKUP_ROOT"/*/ 2>/dev/null | sed 's#/$##' | sort | tail -1)"
    dir="${dir%/}"
    [ -n "$dir" ] && [ -f "$dir/manifest.txt" ] || die_with_fix "$(bi "there is no backup to restore in $BACKUP_ROOT" "$BACKUP_ROOT 中没有可恢复的备份")" "$(bi "backups are made by ./installer.sh before it changes anything" "运行 installer.sh 时会在更改之前创建备份。")"
    echo "$(bi "Restoring from: $dir" "正在从 $dir 恢复")"
    sed 's/^/  /' "$dir/manifest.txt"
    [ "$DRY" = 1 ] && { print_info "$(bi "Dry run: nothing restored." "试运行，未恢复任何内容。")"; return 0; }
    ask_yn "$(bi "Put these files back?" "要恢复这些文件吗？")" Y || { print_info "$(bi "Cancelled." "已取消。")"; return 0; }
    # undo in reverse order
    while IFS= read -r line; do
        kind="${line%% *}"; a="${line#* }"
        case "$kind" in
            MOD)  mkdir -p "$(dirname "$a")"; rm -rf "$a"; cp -a "$dir/files$a" "$a" && print_success "$(bi "Restored $a" "已恢复 $a")" ;;
            NEW)  rm -rf "$a" && print_success "$(bi "Removed $a (it was new)" "已移除新增文件 $a")" ;;
            LINK) b="${a#* }"; a="${a%% *}"; rm -f "$a"; [ "$b" != "-" ] && ln -s "$b" "$a"; print_success "$(bi "Link $a put back" "已恢复链接 $a")" ;;
            FLUIDDDB) b="${a#* }"; a="${a%% *}"; python3 -I "$SCRIPT_DIR/tools/fluidd_macros.py" restore "$b" "$a" >/dev/null 2>&1 && print_success "$(bi "Fluidd macro settings put back" "已恢复 Fluidd 宏设置")" || print_warning "$(bi "Could not put the Fluidd macro settings back (Moonraker not reachable)" "无法恢复 Fluidd 宏设置（无法连接 Moonraker）")" ;;
            FLUIDD) b="${a#* }"; a="${a%% *}"; if [ -d "$b" ]; then rm -rf "$a" && cp -a "$b" "$a" && print_success "$(bi "Fluidd restored from $b" "已从 $b 恢复 Fluidd")"; fi ;;
        esac
    done < <(tac "$dir/manifest.txt")
    print_success "$(bi "Done. Restart Klipper: sudo systemctl restart klipper" "完成。请重启 Klipper：sudo systemctl restart klipper")"
}

do_support_bundle() {
    find_dirs
    local out="$INSTALL_HOME/acepro-support-$(timestamp)" py
    mkdir -p "$out"
    py="$(klippy_python)"
    {
        echo "installer: v$VERSION"; echo "date: $(date)"; echo "kernel: $(uname -a)"
        echo "python: $($py --version 2>&1)"
        echo "profile (saved): $(kv_get "$(CONF_FILE)" PROFILE || true)  (detected: $(detect_profile))"
        echo "repo: $(git -C "$SCRIPT_DIR" log -1 --oneline 2>/dev/null)"
        echo; echo "--- klippy/extras ace links"; ls -la "$KLIPPER_DIR/klippy/extras" 2>/dev/null | grep -E 'ace|virtual_pins'
        echo; echo "--- USB"; lsusb 2>/dev/null; ls -la /dev/serial/by-id 2>/dev/null
        echo; echo "--- config check"; "$py" "$VALIDATOR" "$CONFIG_DIR/printer.cfg" --profile "$(kv_get "$(CONF_FILE)" PROFILE || detect_profile)" 2>&1
    } > "$out/info.txt"
    local f
    for f in "$CONFIG_DIR"/acepro*.cfg "$CONFIG_DIR"/acepro-install.conf "$CONFIG_DIR/printer.cfg" "$CONFIG_DIR/saved_variables.cfg"; do
        [ -f "$f" ] && sed -E 's/((password|passwd|token|api[_-]?key|secret|private[_-]?key)[A-Za-z_]*[[:space:]]*[:=]).*/\1 REMOVED/I' "$f" > "$out/$(basename "$f")"
    done
    local log="$INSTALL_HOME/printer_data/logs/klippy.log"
    [ -f "$log" ] && tail -n 3000 "$log" > "$out/klippy.log.tail"
    tar -czf "$out.tar.gz" -C "$(dirname "$out")" "$(basename "$out")" && rm -rf "$out"
    print_success "$(bi "Support bundle: $out.tar.gz" "诊断包：$out.tar.gz")"
    echo "$(bi "  It holds your ACE and printer config (passwords and tokens removed), the end of klippy.log and the check results." "  包含 ACE 和打印机配置（已移除密码和令牌）、klippy.log 末尾内容以及检查结果。")"
    echo "$(bi "  Look it over before you share it." "  请先检查内容，再决定是否分享。")"
}

# ============================================================================
# Entry point
# ============================================================================

usage() {
    if [ "$ACE_LANG" = zh-CN ]; then
        cat <<'HELP'
./installer.sh                    交互安装
./installer.sh --lang zh-CN|en    选择语言，新装默认简体中文
./installer.sh --update           更新并保留已有设置与语言
./installer.sh --update --auto    自动更新，不提问，不重启服务
./installer.sh --check            检查配置
./installer.sh --repair           修复链接与引用
./installer.sh --undo [DIR]       从指定或最近的备份恢复
./installer.sh --uninstall        备份后卸载
./installer.sh --doctor           逐项诊断，修复前询问
./installer.sh --support-bundle   收集诊断资料，分享前请检查隐私
./installer.sh --dry-run          预览安装
./installer.sh --help             查看帮助
HELP
        return
    fi
    sed -n '/^# \.\/installer\.sh/p' "$0" | sed 's/^# //'; }

parse_args() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --lang)
                case "${2:-}" in
                    zh-CN|en) REQUEST_LANG="$2"; ACE_LANG="$2"; shift ;;
                    *) echo '请选择语言 / Choose a language: --lang zh-CN|en' >&2; exit 64 ;;
                esac ;;
            --update) MODE=update ;;
            --auto) AUTO=1 ;;
            --check) MODE=check ;;
            --repair|--relink) MODE=repair ;;
            --undo) MODE=undo; if [ "${2:-}" ] && [ "${2:0:2}" != "--" ]; then UNDO_ARG="$2"; shift; fi ;;
            --uninstall) MODE=uninstall ;;
            --doctor) MODE=doctor ;;
            --support-bundle) MODE=bundle ;;
            --dry-run) DRY=1 ;;
            --klipper-dir) KLIPPER_DIR="${2:-}"; shift ;;
            --config-dir) CONFIG_DIR="${2:-}"; shift ;;
            --version) echo "$VERSION"; exit 0 ;;
            -h|--help) SHOW_USAGE=1 ;;
            *) echo "$(bi "Unknown option: $1" "未知选项：$1")"; usage; exit 64 ;;
        esac
        shift
    done
}

main() {
    local SHOW_USAGE=0
    parse_args "$@"
    select_language
    if [ "$SHOW_USAGE" = 1 ]; then usage; exit 0; fi
    if [ "$AUTO" = 1 ] && [ "$MODE" != update ]; then
        echo "$(bi "--auto only works together with --update (it asks nothing, so it only updates an existing install)." "--auto 只能与 --update 一起使用（仅自动更新现有安装，不提问）。")"; exit 64
    fi
    command -v python3 >/dev/null 2>&1 || die_with_fix "$(bi "python3 is not installed" "未安装 python3")" "sudo apt-get install -y python3"
    case "$MODE" in
        install|update) do_install ;;
        check) do_check ;;
        repair) do_repair ;;
        undo) do_undo "$UNDO_ARG" ;;
        uninstall) do_uninstall ;;
        doctor) do_doctor ;;
        bundle) do_support_bundle ;;
    esac
}

if [ "${BASH_SOURCE[0]}" == "${0}" ]; then
    main "$@"
fi
