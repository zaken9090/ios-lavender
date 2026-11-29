#!/system/bin/sh
# system-capture.sh - ONE-TIME, READ-ONLY system capture on rooted stock MIUI
# (Redmi Note 7 "lavender", SDM660, Android 10, msm-4.4, Magisk root). See docs/ANDROID-CAPTURE.md 0-8.
#
#   adb push bin/peek bin/libwrap.so bin/ubwctest capture.sh system-capture.sh /data/local/tmp/capkit/
#   adb shell -t su -c sh /data/local/tmp/capkit/system-capture.sh          # sections 0..9, ~20-30 min
#   adb pull /data/local/tmp/sys/report.tar.gz                              # everything except the images
#   adb pull /data/local/tmp/sys/part-img  part-img                         # partition images: SECRETS
#   adb pull /data/local/tmp/cap.tar.gz                                     # section 8 (capture.sh)
#
#   Only some sections:   adb shell -t su -c "SECTIONS='1 2' sh /data/local/tmp/capkit/system-capture.sh"
#   Pack again (after a reset in a late section):  ... system-capture.sh --pack
#
# Hard rules this script keeps (do not relax them when editing):
#  - READ ONLY. The only dd writes go to files under $IMG (/data/local/tmp/sys/part-img), checked by
#    safe_dd(); no block device or partition is ever written. userdata is never dumped.
#  - modemst1/2, fsg, fsc, persist are only READ, and only by section 0 (dd into image files).
#  - No sysfs/debugfs write that changes hardware state. The only writes are debug "windows" needed to
#    READ (spmi debugfs address/count, mdss *_off, cpr3 corner/index, fg sram address/count; all
#    restored where they have a value) and KGSL force_rail_on/force_clk_on/force_bus_on/force_no_nap
#    for the few seconds of GPU register reads (a powered-down GPU hangs the SoC on access); the old
#    values are restored on exit of the section and again by the main loop.
#  - Raw registers only through bin/peek (O_RDONLY /dev/mem, PROT_READ, single 32-bit ldr).
#  - Each section runs as its own process with a time limit, in its own folder; errors are logged and
#    the run goes on.
#
# Knobs (env): SECTIONS ("0 1 2 3 4 5 6 7 8 9"), PART_RESERVE_MB (1024), PART_SKIP (names, ""),
#   GPU_LOAD_S (40), PEEK_ANY (1: 0 = no /dev/mem reads at all), PEEK_GPU (1), PEEK_SMMU (1), GPIO_DEBUGFS (1), CPU_LOAD_S (15), IDLE_ON_S (15),
#   IDLE_OFF_S (30), SPMI_SCAN (1), AUDIO_REGS (0: 1 = pause to start playback, then codec registers),
#   CAMERA (1), CAM_LAUNCH (1), CAM_WAIT (300), CAM_FRONT (1), CAP_SF (0: 1 = capture.sh --sf), LOGCAT (1)

SELF=$(readlink -f "$0" 2>/dev/null || echo "$0")
KIT=$(cd "$(dirname "$SELF")" && pwd)
SYS=${SYS:-/data/local/tmp/sys}
R=$SYS/report
IMG=$SYS/part-img
LOG=$R/run.log
DBG=${SYSCAP_DBG:-/sys/kernel/debug}          # SYSCAP_*: only for the PC dry run (fake trees)
K=${SYSCAP_KGSL:-/sys/class/kgsl/kgsl-3d0}
PEEK=$KIT/peek
UBWC=$KIT/ubwctest
DT=${SYSCAP_DT:-/proc/device-tree}

SECTIONS=${SECTIONS:-"0 1 2 3 4 5 6 7 8 9"}
PART_RESERVE_MB=${PART_RESERVE_MB:-1024}
PART_SKIP=${PART_SKIP:-}
GPU_LOAD_S=${GPU_LOAD_S:-40}
PEEK_ANY=${PEEK_ANY:-1}
PEEK_GPU=${PEEK_GPU:-1}
PEEK_SMMU=${PEEK_SMMU:-1}
GPIO_DEBUGFS=${GPIO_DEBUGFS:-1}
CPU_LOAD_S=${CPU_LOAD_S:-15}
IDLE_ON_S=${IDLE_ON_S:-15}
IDLE_OFF_S=${IDLE_OFF_S:-30}
SPMI_SCAN=${SPMI_SCAN:-1}
AUDIO_REGS=${AUDIO_REGS:-0}
CAMERA=${CAMERA:-1}
CAM_LAUNCH=${CAM_LAUNCH:-1}
CAM_WAIT=${CAM_WAIT:-300}
CAM_FRONT=${CAM_FRONT:-1}
CAP_SF=${CAP_SF:-0}
LOGCAT=${LOGCAT:-1}
DEVMEM_OK=${DEVMEM_OK:-0}
SEC=${SEC:-main}

# ============================================================== helpers

log() { echo "[sys $(date +%H:%M:%S)] [$SEC] $*" | tee -a "$LOG" >&2; }

# tmo SECONDS OUT CMD...   external command with a time limit, stdout+stderr -> OUT
tmo() {
	_t=$1; _o=$2; shift 2
	timeout "$_t" "$@" > "$_o" 2>&1; _rc=$?
	[ $_rc = 0 ] || echo "# rc=$_rc: $*" >> "$_o"
	return $_rc
}
run() { tmo 20 "$@"; }
# tmosh SECONDS OUT 'shell command line'   the same through sh -c (pipes)
tmosh() {
	_t=$1; _o=$2
	timeout "$_t" sh -c "$3" > "$_o" 2>&1; _rc=$?
	[ $_rc = 0 ] || echo "# rc=$_rc: $3" >> "$_o"
	return $_rc
}
# files that must never be read by the generic dumpers (blocking, side effects, handled elsewhere)
skip_file() {
	case "$1" in
	*/trace_pipe*|*/snapshot/dump|*/clk_measure|*/kmsg|*_pipe|*/reg|*/off|*_reg|*_off|*/data|\
	*/data_raw|*/sram/*|*/trigger|*/remove|*/rescan|*/unbind|*/bind|*/new_id|*/wakeup_count|\
	*/page_owner|*/kpage*|*/power/autosuspend*|*/firmware_class/*|*/dump|*/codec_reg|*/registers|\
	*/acd_*)
		return 0;;
	esac
	return 1
}
# catf OUT FILE...   append files with a header
catf() {
	_o=$1; shift
	for _f in "$@"; do
		[ -e "$_f" ] && [ ! -d "$_f" ] || continue
		echo "### $_f" >> "$_o"
		timeout 5 cat "$_f" 2>&1 | head -c 1048576 >> "$_o"
		echo >> "$_o"
	done
}
# cat_tree OUT DIR [maxdepth=2] [all|ro]   every regular file below DIR (ro: only files without owner-write)
cat_tree() {
	_o=$1; _d=$2; _md=${3:-2}; _m=${4:-all}
	if [ ! -d "$_d" ]; then echo "### (missing) $_d" >> "$_o"; return 1; fi
	find "$_d"/ -maxdepth "$_md" -type f 2>/dev/null | sort | while read -r _f; do
		skip_file "$_f" && continue
		if [ "$_m" = ro ]; then
			case $(stat -c %a "$_f" 2>/dev/null) in [2367]??) continue;; esac
		fi
		echo "### $_f"
		timeout 3 cat "$_f" 2>&1 | head -c 262144
		echo
	done >> "$_o"
}
# copy every existing file matching the patterns into DEST, keeping the path (flattened with __)
copy_into() {
	_dst=$1; shift; mkdir -p "$_dst"
	for _f in "$@"; do
		[ -f "$_f" ] || continue
		cp "$_f" "$_dst/$(echo "$_f" | sed 's|^/||; s|/|__|g')" 2>/dev/null
	done
}

# --- device tree
dt_hex() { od -A n -v -t x1 "$1" 2>/dev/null | tr -s ' \n' ' ' | sed 's/^ //; s/ $//'; }
dt_str() { tr '\000' '|' < "$1" 2>/dev/null | tr -cd '[:print:]'; }
# big-endian u32 cells, one 0xXXXXXXXX per line
dt_cells() {
	od -A n -v -t x1 "$1" 2>/dev/null |
	awk '{ for (i = 1; i <= NF; i++) { b = b $i; if (++n == 4) { print "0x" b; b = ""; n = 0 } } }'
}
# dt_dump OUT NODE [maxdepth=1]   every property: path [size]: hex |text|
dt_dump() {
	[ -d "$2" ] || return 1
	find "$2" -maxdepth "${3:-1}" -type f 2>/dev/null | sort | while read -r _p; do
		echo "$_p [$(stat -c %s "$_p" 2>/dev/null)]: $(dt_hex "$_p" | head -c 65536)  |$(dt_str "$_p" | head -c 8192)|"
	done >> "$1"
}
# dt_reg NODE   "0xADDR 0xSIZE" per reg entry (parent's #address-cells / #size-cells, default 1/1)
dt_reg() {
	[ -f "$1/reg" ] || return 1
	_par=$(dirname "$1")
	_ac=$(dt_cells "$_par/#address-cells" | head -1); _sc=$(dt_cells "$_par/#size-cells" | head -1)
	dt_cells "$1/reg" | awk -v ac="${_ac:-0x00000001}" -v sc="${_sc:-0x00000001}" '
		function h2d(s,  i, v) { s = tolower(s); sub(/^0x/, "", s); v = 0
			for (i = 1; i <= length(s); i++) v = v * 16 + index("0123456789abcdef", substr(s, i, 1)) - 1
			return v }
		BEGIN { a = h2d(ac); z = h2d(sc); if (a < 1) a = 1 }
		{ c[n++] = substr($1, 3) }
		END { for (i = 0; i + a + z <= n; i += a + z) {
			ad = ""; for (j = 0; j < a; j++) ad = ad c[i + j]
			sz = ""; for (j = 0; j < z; j++) sz = sz c[i + a + j]
			sub(/^0+/, "", ad); sub(/^0+/, "", sz)
			printf "0x%s 0x%s\n", (ad == "" ? "0" : ad), (sz == "" ? "0" : sz) } }'
}
h2d() { echo "$1" | awk 'function h(s, i, v) { s = tolower(s); sub(/^0x/, "", s); v = 0
	for (i = 1; i <= length(s); i++) v = v * 16 + index("0123456789abcdef", substr(s, i, 1)) - 1
	return v } { printf "%d\n", h($1) }'; }

# --- background jobs of a section (killed by the main loop after each section)
bg_add() { echo "$1" >> "$R/.bgpids"; }
bg_kill_all() {
	[ -s "$R/.bgpids" ] || return 0
	for _p in $(cat "$R/.bgpids"); do kill "$_p" 2>/dev/null; done
	sleep 1
	for _p in $(cat "$R/.bgpids"); do kill -9 "$_p" 2>/dev/null; done
	: > "$R/.bgpids"
}

# --- SPMI (PMIC) reads through the kernel's spmi debugfs: address/count are a debug window, data reads
SPMI=$(ls -d $DBG/spmi/spmi-* 2>/dev/null | head -1)
spmi_rd() { # ADDR (sid<<16|addr) COUNT -> raw text
	[ -n "$SPMI" ] || return 1
	echo "$1" > "$SPMI/address" 2>/dev/null || return 1
	echo "$2" > "$SPMI/count" 2>/dev/null || return 1
	timeout 5 cat "$SPMI/data" 2>/dev/null
}
spmi_bytes() { # ADDR COUNT -> "b0 b1 ..." (all 2-digit hex tokens after the line's address token)
	spmi_rd "$1" "$2" | awk '{ for (i = 2; i <= NF; i++) if ($i ~ /^[0-9A-Fa-f][0-9A-Fa-f]$/) printf "%s ", $i } END { print "" }'
}
# rail set points (FTS426/HFS: 0x40/0x41 = mV, low byte first): PM660 sid 1, PM660L sid 3
RAILS="pm660_s1:0x11440 pm660_s2:0x11740 pm660_s3:0x11a40 pm660l_s3_cx:0x31a40 pm660l_s4_cx2:0x31d40 pm660l_s5_mx:0x32040"
rails_hdr() { for _r in $RAILS; do printf ',%s' "${_r%%:*}"; done; }
rails_now() {
	for _r in $RAILS; do printf ',%s' "$(spmi_bytes "${_r#*:}" 2 | tr -d ' \n')"; done
}

# --- clocks: enable count of matching clocks from clk_summary (0 = none on / not found)
clk_on() { # REGEX -> prints the max enable count of clocks whose name matches
	timeout 10 cat $DBG/clk/clk_summary 2>/dev/null |
	awk -v re="$1" '$1 ~ re && $2 ~ /^[0-9]+$/ { if ($2 > m) m = $2 } END { print m + 0 }'
}

# --- peek (raw registers). peek_list LISTFILE OUT
peek_list() {
	if [ "$DEVMEM_OK" != 1 ]; then echo "# skipped: /dev/mem not usable (see meta/devmem-test.txt)" >> "$2"; return 1; fi
	sync
	log "peek $(basename "$1") -> $(basename "$2")"
	timeout 60 "$PEEK" -f "$1" >> "$2" 2>&1; _rc=$?
	[ $_rc = 0 ] || log "peek $(basename "$1") rc=$_rc (see $(basename "$2"))"
	sync
	return $_rc
}

# --- GPU helpers
GPU_FORCE_SAVE=$R/.gpuforce
gpu_force_on() {
	for _f in force_rail_on force_clk_on force_bus_on; do
		[ -e "$K/$_f" ] || { log "kgsl $_f missing: no forced GPU power, GPU registers skipped"; return 1; }
	done
	: > "$GPU_FORCE_SAVE"
	for _f in force_rail_on force_clk_on force_bus_on force_no_nap; do
		[ -e "$K/$_f" ] || continue
		echo "$_f $(cat "$K/$_f" 2>/dev/null | tr -cd '0-9')" >> "$GPU_FORCE_SAVE"
		echo 1 > "$K/$_f" 2>/dev/null || { log "write $K/$_f failed"; return 1; }
	done
	log "kgsl force flags on (saved: $(tr '\n' ' ' < "$GPU_FORCE_SAVE"))"
	return 0
}
gpu_force_restore() {
	[ -s "$GPU_FORCE_SAVE" ] || return 0
	while read -r _f _v; do echo "${_v:-0}" > "$K/$_f" 2>/dev/null; done < "$GPU_FORCE_SAVE"
	log "kgsl force flags restored ($(tr '\n' ' ' < "$GPU_FORCE_SAVE"))"
	rm -f "$GPU_FORCE_SAVE"
}
LOADPID=
gpu_load_start() { # ubwctest args...
	[ -x "$UBWC" ] || { log "no $UBWC: no GPU load"; return 1; }
	"$UBWC" "$@" > "$S/ubwctest-load-$$-$(date +%s).out" 2>&1 &
	LOADPID=$!; bg_add $LOADPID
	sleep 3
	kill -0 $LOADPID 2>/dev/null || { log "GPU load died at start"; LOADPID=; return 1; }
	log "GPU load running (pid $LOADPID): ubwctest $*"
}
gpu_load_stop() {
	[ -n "$LOADPID" ] || return 0
	kill $LOADPID 2>/dev/null; sleep 1; kill -9 $LOADPID 2>/dev/null; LOADPID=
}
gpu_awake() { # GPU core clock and its config-bus clock enabled?
	_g=$(clk_on 'gfx3d'); _a=$(clk_on 'gcc_gpu_cfg_ahb_clk')
	log "clk enable counts: gfx3d $_g, gcc_gpu_cfg_ahb $_a"
	[ "$_g" -gt 0 ] && [ "$_a" -gt 0 ]
}
gpu_temp_zone() {
	for _z in /sys/class/thermal/thermal_zone*; do
		case "$(cat "$_z/type" 2>/dev/null)" in *gpu*|tsens_tz_sensor8) echo "$_z/temp"; return;; esac
	done
}

# --- wait for the user: Enter on a tty, or a flag file from the PC
pause_for_user() { # MESSAGE FLAGFILE MAXSECONDS
	rm -f "$2"
	printf '\a\n==================== ACTION NEEDED ====================\n%s\n' "$1" >&2
	printf 'Then press Enter here, or from the PC:  adb shell touch %s\n(waiting up to %ss)\n' "$2" "$3" >&2
	_end=$(( $(date +%s) + $3 ))
	while [ "$(date +%s)" -lt $_end ]; do
		[ -e "$2" ] && return 0
		if [ -t 0 ]; then
			_t0=$(date +%s)
			read -r -t 1 _ans 2>/dev/null && return 0
			[ "$(date +%s)" = "$_t0" ] && sleep 1
		else
			sleep 1
		fi
	done
	return 1
}
screen_awake() { dumpsys power 2>/dev/null | grep -q 'mWakefulness=Awake'; }

# ============================================================== section 0: partition insurance

# safe_dd IN OUT BS [dd args]: refuses anything but block device -> regular file under $IMG
safe_dd() {
	_in=$1; _out=$2; _bs=$3; shift 3
	case "$_out" in "$IMG"/*) ;; *) log "REFUSED dd of=$_out (outside $IMG)"; return 1;; esac
	case "$_out" in *..*) log "REFUSED dd of=$_out (..)"; return 1;; esac
	[ -b "$_out" ] && { log "REFUSED dd of=$_out (block device)"; return 1; }
	[ -b "$_in" ] || { log "REFUSED dd if=$_in (not a block device)"; return 1; }
	dd if="$_in" of="$_out" bs="$_bs" "$@" 2>> "$S/dd.log"
}
free_kib() { df -k "$SYS" 2>/dev/null | awk 'NR > 1 && $4 ~ /^[0-9]+$/ { print $4; exit }'; }

sec_0() {
	BN=${BYNAME:-/dev/block/bootdevice/by-name}
	[ -d $BN ] || BN=/dev/block/by-name
	[ -d $BN ] || { log "no by-name directory"; return 1; }
	mkdir -p "$IMG"; chmod 700 "$IMG"
	cat > "$IMG/README-SECRETS.txt" <<'EOF'
!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
!!  THESE PARTITION IMAGES CONTAIN DEVICE SECRETS: IMEI, serial numbers, Wi-Fi/BT MACs, RF and  !!
!!  sensor calibration, DRM/attestation keys (modemst1/2, fsg, fsc, persist, devinfo, ...).     !!
!!  Keep them in /data/local/tmp/sys and on the PC ONLY. Never commit, upload, attach or share. !!
!!  Never flash modemst1/2, fsg, fsc or persist from them. Restoring means: the user decides.   !!
!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
EOF
	cp "$IMG/README-SECRETS.txt" "$S/"
	ls -la $BN/ > "$S/by-name.txt" 2>&1
	cat /proc/partitions > "$S/proc-partitions.txt" 2>&1
	for _l in $BN/*; do
		_n=${_l##*/}; _d=$(readlink -f "$_l"); _b=${_d##*/}
		_s=$(cat "/sys/class/block/$_b/size" 2>/dev/null)
		[ -n "$_s" ] || { echo "$_n: no size for $_d" >> "$S/skipped.txt"; continue; }
		echo "$((_s / 2)) $_n $_d"
	done | sort -n > "$S/plan.txt"
	_res=$((PART_RESERVE_MB * 1024))
	_tot=$(awk '$2 != "userdata" { t += $1 } END { print t + 0 }' "$S/plan.txt")
	log "partitions: $(wc -l < "$S/plan.txt"), to dump ~$((_tot / 1024)) MiB; free $(( $(free_kib) / 1024 )) MiB; reserve $PART_RESERVE_MB MiB"
	while read -r _kib _n _d; do
		if [ "$_n" = userdata ]; then echo "$_n: skipped (userdata, by rule)" >> "$S/skipped.txt"; continue; fi
		_sk=0; for _x in $PART_SKIP; do [ "$_x" = "$_n" ] && _sk=1; done
		if [ $_sk = 1 ]; then echo "$_n: skipped (PART_SKIP)" >> "$S/skipped.txt"; continue; fi
		_out=$IMG/$_n.img
		if [ -f "$_out" ] && awk -v a="$(stat -c %s "$_out")" -v k="$_kib" 'BEGIN { exit !(a == k * 1024) }'; then
			echo "$_n: already dumped (same size)" >> "$S/done.txt"; continue
		fi
		_fr=$(free_kib)
		if [ -z "$_fr" ] || [ $((_fr - _kib)) -lt $_res ]; then
			log "SKIP $_n (${_kib} KiB): not enough free space (${_fr} KiB free, reserve ${_res} KiB)"
			echo "$_n: skipped, $_kib KiB does not fit (free $_fr KiB)" >> "$S/skipped.txt"
			continue
		fi
		[ "$_kib" -gt 102400 ] && log "dump $_n ($((_kib / 1024)) MiB)"
		if safe_dd "$_d" "$_out" 4194304; then
			chmod 600 "$_out"
			echo "$_n $_d $_kib KiB" >> "$S/done.txt"
		else
			log "dd $_n failed (see dd.log)"; echo "$_n: dd failed" >> "$S/skipped.txt"; rm -f "$_out"
		fi
	done < "$S/plan.txt"
	# GPT (primary 34 sectors, backup 33 sectors) of the eMMC user area
	_disk=$(readlink -f $BN/xbl 2>/dev/null | sed 's/p[0-9]*$//')
	[ -b "$_disk" ] || _disk=/dev/block/mmcblk0
	_ds=$(cat "/sys/class/block/${_disk##*/}/size" 2>/dev/null)
	if [ -b "$_disk" ] && [ -n "$_ds" ]; then
		safe_dd "$_disk" "$IMG/gpt-primary.bin" 512 count=34
		safe_dd "$_disk" "$IMG/gpt-backup.bin" 512 skip=$((_ds - 33)) count=33
	fi
	log "checksums"
	(cd "$IMG" && ls ./*.img ./*.bin 2>/dev/null | xargs sha256sum > SHA256SUMS.txt 2>> "$S/dd.log")
	cp "$IMG/SHA256SUMS.txt" "$S/" 2>/dev/null
	chmod 600 "$IMG"/* 2>/dev/null
	ls -la "$IMG" > "$S/images.txt"
	[ -s "$S/skipped.txt" ] && log "skipped: $(cut -d: -f1 "$S/skipped.txt" | tr '\n' ' ')"
	log "images in $IMG: $(du -sk "$IMG" | cut -f1) KiB  -- SECRETS, PC only (README-SECRETS.txt)"
}

# ============================================================== section 1: GPU

write_gpu_list() { # register list for peek; byte addresses; GPU block regs as Adreno dword numbers
	cat > "$1" <<'EOF'
# GCC GPU branches (always on): 0x71004 gpu_cfg_ahb, 0x71010 gpu_bimc_gfx, 0x71028; GPLL0 to GPU 0x5200c
a 0x00171000 12 gcc_gpu_cbcr_0x71000
a 0x00152000 4  gcc_gpu_gpll0_0x52000
# TCSR: gfx mem-acc (bit 0: 1 up to 370 MHz, 0 from 465 MHz)
a 0x01fcf000 2  tcsr_gfx_mem_acc_0x1fcf004
# GPUCC (CX): PLL0 +0x00, PLL1 +0x40; CX GDSC 0x1004, gfx3d RCG 0x1070/0x1074, GX GDSC 0x1094, gfx3d branch 0x1098
a 0x05065000 32 gpucc_pll0_pll1
a 0x05066000 64 gpucc_0x1000_gdsc_rcg_branch
# GFX LDO / BHS head switch (PWRSWITCH_CTRL, status)
A 0x0506e000 0x34 gfx_ldo_bhs
# Adreno 512 core, AHB-readable ranges (Linux drm/msm a5xx_registers[])
base 0x05000000
r 0x0000 0x0002 RBBM
r 0x0004 0x0020 RBBM
r 0x0022 0x0026 RBBM
r 0x0029 0x002B RBBM
r 0x002E 0x0035 RBBM
r 0x0038 0x0042 RBBM_INT
r 0x0044 0x0044 RBBM
r 0x0047 0x0095 RBBM_CLOCK_HWCG
r 0x0097 0x00BB RBBM_CLOCK_HWCG
r 0x03A0 0x0464 RBBM_PERF
r 0x0469 0x046F RBBM
r 0x04D2 0x04D3 RBBM_ALWAYSON
r 0x04E0 0x0533 RBBM_STATUS
r 0x0540 0x0555 RBBM
r 0x0800 0x081A CP
r 0x081F 0x0841 CP_ROQ_MEQ
r 0x0860 0x0860 CP
r 0x0880 0x08A0 CP_PROTECT
r 0x0B00 0x0B12 CP
r 0x0B15 0x0B28 CP_STATUS_IB
r 0x0B78 0x0B7F CP
r 0x0BB0 0x0BBD CP
r 0x0BC0 0x0BC6 VSC
r 0x0BD0 0x0C53 VSC
r 0x0C60 0x0C61 VSC
r 0x0C80 0x0C82 GRAS
r 0x0C84 0x0C85 GRAS
r 0x0C90 0x0C98 GRAS
r 0x0CA0 0x0CA0 GRAS
r 0x0CB0 0x0CB2 GRAS
r 0x2180 0x2185 GRAS
r 0x2580 0x2585 GRAS
r 0x0CC1 0x0CC1 RB
r 0x0CC4 0x0CC7 RB_DBG_ECO_MODE_CCU
r 0x0CCC 0x0CCC RB
r 0x0CD0 0x0CD8 RB
r 0x0CE0 0x0CE5 RB
r 0x0CE8 0x0CE8 RB
r 0x0CEC 0x0CF1 RB
r 0x0CFB 0x0D0E RB_PC_DBG_ECO
r 0x2100 0x211E RB
r 0x2140 0x2145 RB
r 0x2500 0x251E RB
r 0x2540 0x2545 RB
r 0x0D10 0x0D17 PC
r 0x0D20 0x0D23 PC
r 0x0D30 0x0D30 PC
r 0x20C0 0x20C0 PC
r 0x24C0 0x24C0 PC
r 0x0E40 0x0E43 VFD
r 0x0E4A 0x0E4A VFD
r 0x0E50 0x0E57 VFD
r 0x0E60 0x0E7C VPC
r 0x0E80 0x0E8E UCHE
r 0x0E90 0x0E96 UCHE_CACHE_WAYS
r 0x0EA0 0x0EA8 UCHE
r 0x0EB0 0x0EB2 UCHE
r 0xE140 0xE147 CTX
r 0xE150 0xE187 CTX
r 0xE1A0 0xE1A9 CTX
r 0xE1B0 0xE1B6 CTX
r 0xE1C0 0xE1C7 CTX
r 0xE1D0 0xE1D1 CTX
r 0xE200 0xE201 CTX
r 0xE210 0xE21C CTX
r 0xE240 0xE268 CTX
r 0xE000 0xE006 CTX
r 0xE010 0xE09A CTX
r 0xE0A0 0xE0A4 CTX
r 0xE0AA 0xE0EB CTX
r 0xE100 0xE105 CTX
r 0xE380 0xE38F CTX
r 0xE3B0 0xE3B0 CTX
r 0xE400 0xE405 CTX
r 0xE408 0xE4E9 CTX
r 0xE4F0 0xE4F0 CTX
r 0xE280 0xE280 CTX
r 0xE282 0xE2A3 CTX
r 0xE2A5 0xE2C2 CTX
r 0xE940 0xE947 CTX1
r 0xE950 0xE987 CTX1
r 0xE9A0 0xE9A9 CTX1
r 0xE9B0 0xE9B6 CTX1
r 0xE9C0 0xE9C7 CTX1
r 0xE9D0 0xE9D1 CTX1
r 0xEA00 0xEA01 CTX1
r 0xEA10 0xEA1C CTX1
r 0xEA40 0xEA68 CTX1
r 0xE800 0xE806 CTX1
r 0xE810 0xE89A CTX1
r 0xE8A0 0xE8A4 CTX1
r 0xE8AA 0xE8EB CTX1
r 0xE900 0xE905 CTX1
r 0xEB80 0xEB8F CTX1
r 0xEBB0 0xEBB0 CTX1
r 0xEC00 0xEC05 CTX1
r 0xEC08 0xECE9 CTX1
r 0xECF0 0xECF0 CTX1
r 0xEA80 0xEA80 CTX1
r 0xEA82 0xEAA3 CTX1
r 0xEAA5 0xEAC2 CTX1
# kernel-programmed mode registers (single words, outside the upstream list; last on purpose)
r 0x0E8F 0x0E8F UCHE_DBG_ECO_CNTL_2
r 0x0E04 0x0E06 HLSQ_DBG_ECO_ADDR_MODE_MODE
r 0x0EC0 0x0EC2 SP_DBG_ECO_ADDR_MODE_MODE
r 0x0F01 0x0F02 TPL1_ADDR_MODE_TPL1_MODE_CNTL
r 0x3000 0x3007 VBIF_VERSION_CLKON
r 0x3028 0x302F VBIF_ABIT_SORT_GATE_OFF_LIM
r 0x3049 0x3049 VBIF_ROUND_ROBIN_QOS_ARB
r 0x3080 0x3081 VBIF_XIN_HALT_CTRL0_1
EOF
}

gpu_sampler() { # OUT SECONDS
	_tz=$(gpu_temp_zone)
	_bw=$(ls -d /sys/class/devfreq/*gpubw* 2>/dev/null | head -1)
	echo "time,gpuclk,busy_pct,devfreq_cur,gpubw_cur,gpu_temp$(rails_hdr)" > "$1"
	_end=$(( $(date +%s) + $2 ))
	while [ "$(date +%s)" -lt $_end ]; do
		echo "$(date +%H:%M:%S),$(cat $K/gpuclk 2>/dev/null),$(cat $K/gpu_busy_percentage 2>/dev/null | tr -d ' %'),$(cat $K/devfreq/cur_freq 2>/dev/null),$(cat "$_bw/cur_freq" 2>/dev/null),$(cat "$_tz" 2>/dev/null)$(rails_now)" >> "$1"
		sleep 1
	done
}

gpu_regs_under_load() { # LISTFILE OUT [GFXDBG_OUT] : force the GPU on, check the clocks, read, restore
	gpu_force_on || { gpu_force_restore; return 1; }
	sleep 1
	if gpu_awake; then
		peek_list "$1" "$2"
		# msm_gfx_ldo/debug_info reads the LDO/BHS block (GPU CX space) without its own clock vote
		if [ -n "$3" ]; then
			for _d in $(find $DBG/ -maxdepth 1 -iname '*gfx*' 2>/dev/null); do cat_tree "$3" "$_d" 2 ro; done
		fi
	else
		log "GPU clocks not seen enabled in clk_summary: GPU registers NOT read"
		echo "# skipped: gfx3d / gcc_gpu_cfg_ahb not enabled" >> "$2"
	fi
	gpu_force_restore
}

sec_1() {
	trap 'gpu_force_restore; gpu_load_stop' EXIT
	trap 'gpu_force_restore; gpu_load_stop; exit 143' INT TERM
	cat_tree "$S/kgsl-sysfs.txt" $K 1
	cat_tree "$S/kgsl-sysfs.txt" $K/devfreq 1
	ls -laR /sys/class/kgsl/ > "$S/kgsl-sysfs-ls.txt" 2>&1
	for _d in /sys/class/devfreq/*; do cat_tree "$S/devfreq-all.txt" "$_d" 1; done
	for _n in $(find $DT/ -maxdepth 3 -type d \( -name 'qcom,kgsl-3d0*' -o -name 'qcom,gpubw*' -o -name '*kgsl-smmu*' \
	            -o -name '*gfx*' \) 2>/dev/null | grep -v 'kgsl-3d0[^/]*/'); do
		dt_dump "$S/devicetree-gpu.txt" "$_n" 3
	done
	cat_tree "$S/debugfs-kgsl.txt" $DBG/kgsl 3 ro
	cat_tree "$S/msm-bus-client-data.txt" $DBG/msm-bus-dbg/client-data 1
	catf "$S/clk_summary-idle.txt" $DBG/clk/clk_summary
	catf "$S/regulator_summary-idle.txt" $DBG/regulator/regulator_summary
	dmesg 2>/dev/null | grep -i -E 'kgsl|adreno|a5xx|gpu|gfx|smmu' > "$S/dmesg-gpu.txt"

	write_gpu_list "$S/gpu-regs.list"
	_tot=$((GPU_LOAD_S + GPU_LOAD_S / 2 + 40))
	gpu_sampler "$S/gpu-sampler.csv" $_tot &
	bg_add $!
	log "sampler running ${_tot}s (gpuclk, busy, bus, temp, PMIC rails 1/s); idle 8s"
	sleep 8
	if gpu_load_start -w 1080 -h 2340 -d 1 -n 1000000 -q 12 -r 0; then
		sleep $((GPU_LOAD_S / 2))
		catf "$S/clk_summary-load.txt" $DBG/clk/clk_summary
		catf "$S/regulator_summary-load.txt" $DBG/regulator/regulator_summary
		cat_tree "$S/msm-bus-client-data-load.txt" $DBG/msm-bus-dbg/client-data 1
		cat_tree "$S/kgsl-sysfs-load.txt" $K 1
		if [ "$PEEK_GPU" = 1 ]; then
			gpu_regs_under_load "$S/gpu-regs.list" "$S/gpu-regs-load-1.txt" "$S/debugfs-gfx-load.txt"
			sleep 2
			gpu_regs_under_load "$S/gpu-regs.list" "$S/gpu-regs-load-2.txt"
		fi
		sleep $((GPU_LOAD_S / 2))
		gpu_load_stop
		log "quarter-size load (-d 4) $((GPU_LOAD_S / 2))s"
		gpu_load_start -w 1080 -h 2340 -d 4 -n 1000000 -q 6 -r 0 && sleep $((GPU_LOAD_S / 2))
		gpu_load_stop
	fi
	log "idle tail 10s"
	sleep 10
	trap - EXIT INT TERM
}

# ============================================================== section 2: display

sec_2() {
	input keyevent KEYCODE_WAKEUP 2>/dev/null; sleep 2
	if screen_awake; then _aw=1; else _aw=0; log "screen not awake: display registers will not be read"; fi
	cat_tree "$S/fb0-sysfs.txt" /sys/class/graphics/fb0 1
	run "$S/dumpsys-SurfaceFlinger.txt" dumpsys SurfaceFlinger
	run "$S/dumpsys-display.txt" dumpsys display
	tmosh 20 "$S/wm.txt" 'wm size; wm density'
	cat /proc/cmdline > "$S/cmdline.txt" 2>&1
	_panel=$(sed -n 's/.*mdss_mdp.panel=[^ ]*dsi:[0-9]*:\([^: ]*\).*/\1/p' /proc/cmdline)
	log "panel from cmdline: ${_panel:-?}"
	_mdp=$(ls -d $DT/soc/qcom,mdss_mdp@* 2>/dev/null | head -1)
	dt_dump "$S/devicetree-mdss.txt" "$_mdp" 1
	for _n in $(find $DT/soc/ -maxdepth 2 -type d \( -name 'qcom,mdss_dsi*' -o -name 'qcom,mdss_dsi_pll*' \
	            -o -name 'qcom,mdss-dsi*' -o -name 'qcom,mdss_rotator*' \) 2>/dev/null); do
		dt_dump "$S/devicetree-dsi.txt" "$_n" 1
	done
	find $DT/ -maxdepth 4 -type d -name 'qcom,mdss_dsi_*' 2>/dev/null | sort > "$S/devicetree-panel-nodes.txt"
	if [ -n "$_panel" ]; then
		for _n in $(find $DT/ -maxdepth 4 -type d -name "$_panel" 2>/dev/null); do
			dt_dump "$S/devicetree-panel-$_panel.txt" "$_n" 3    # timings, on/off commands (init sequence)
		done
	fi
	dmesg 2>/dev/null | grep -i -E 'mdss|dsi|panel|mdp|fb0|nt36672|tianma|lcd|backlight|te_|vsync' > "$S/dmesg-display.txt"
	ls -la $DBG/mdp/ > "$S/debugfs-mdp-ls.txt" 2>&1
	cat_tree "$S/debugfs-mdp.txt" $DBG/mdp 1 ro

	[ $_aw = 1 ] || return 0
	_regs=$(dt_cells "$_mdp/qcom,regs-dump-mdp" 2>/dev/null | tr '\n' ' ')
	if [ -e $DBG/mdp/off ] && [ -e $DBG/mdp/reg ]; then
		# kernel's MDSS register windows: the kernel turns the MDP clocks on itself for each read
		log "MDSS registers through debugfs mdp/*_off + *_reg"
		for _b in mdp vbif dsi0_ctrl dsi0_phy; do
			if [ $_b = mdp ]; then _off=$DBG/mdp/off; _reg=$DBG/mdp/reg; else _off=$DBG/mdp/${_b}_off; _reg=$DBG/mdp/${_b}_reg; fi
			[ -e "$_off" ] && [ -e "$_reg" ] || { echo "# no $_b window" >> "$S/mdss-regs.txt"; continue; }
			_old=$(cat "$_off" 2>/dev/null)
			if [ $_b = mdp ] && [ -n "$_regs" ]; then
				echo "$_regs" | awk 'function h(s, i, v) { s = tolower(s); sub(/^0x/, "", s); v = 0
					for (i = 1; i <= length(s); i++) v = v * 16 + index("0123456789abcdef", substr(s, i, 1)) - 1
					return v }
					{ for (i = 1; i + 1 <= NF; i += 2) printf "%x %x\n", h($i), h($(i + 1)) - h($i) + 4 }' > "$S/.mdp-ranges"
			else
				echo "0 100000" > "$S/.mdp-ranges"     # whole block; the kernel clamps to the block size
			fi
			while read -r _o _c; do
				echo "### $_b off 0x$_o cnt 0x$_c" >> "$S/mdss-regs.txt"
				echo "$_o $_c" > "$_off" 2>> "$S/mdss-regs.txt" || continue
				timeout 10 cat "$_reg" >> "$S/mdss-regs.txt" 2>&1
			done < "$S/.mdp-ranges"
			# restore the debug window (format read: "0x<off> <cnt>")
			set -- $_old
			[ -n "$1" ] && echo "$(echo "$1" | sed 's/^0x//; s/^0*//; s/^$/0/') ${2:-100}" > "$_off" 2>/dev/null
		done
		ls $DBG/mdp/ | grep -E '_off$' > "$S/mdss-debug-windows.txt"
	elif [ "$DEVMEM_OK" = 1 ]; then
		log "no mdp debugfs windows: MDSS registers through peek (screen awake)"
		_dsi=$(find $DT/soc/ -maxdepth 2 -type d -name 'qcom,mdss_dsi_ctrl0*' 2>/dev/null | head -1)
		_pll=$(find $DT/soc/ -maxdepth 2 -type d -name 'qcom,mdss_dsi_pll@*' 2>/dev/null | head -1)
		{
			_mb=$(dt_reg "$_mdp" | head -1 | cut -d' ' -f1)
			if [ -n "$_mb" ] && [ -n "$_regs" ]; then
				echo "$_mb $_regs" | awk 'function h(s, i, v) { s = tolower(s); sub(/^0x/, "", s); v = 0
					for (i = 1; i <= length(s); i++) v = v * 16 + index("0123456789abcdef", substr(s, i, 1)) - 1
					return v }
					{ b = h($1); for (i = 2; i + 1 <= NF; i += 2) printf "a 0x%x %d mdp+0x%x\n", b + h($i), (h($(i + 1)) - h($i)) / 4 + 1, h($i) }'
			fi
			dt_reg "$_mdp" | sed -n '2p' | awk '{ print "A", $1, $2, "mdss_vbif" }'
			dt_reg "$_dsi" | sed -n '1,2p' | awk '{ print "A", $1, $2, "dsi0_" NR }'
			dt_reg "$_pll" | sed -n '1p' | awk '{ print "A", $1, $2, "dsi0_pll" }'
		} > "$S/mdss.list"
		peek_list "$S/mdss.list" "$S/mdss-regs-peek.txt"
	fi
}

# ============================================================== section 3: CPU

cpu_rails_sample() { # OUT SECONDS PHASE
	_end=$(( $(date +%s) + $2 ))
	while [ "$(date +%s)" -lt $_end ]; do
		echo "$(date +%H:%M:%S),$3,$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq 2>/dev/null),$(cat /sys/devices/system/cpu/cpu4/cpufreq/scaling_cur_freq 2>/dev/null),$(cat /sys/devices/system/cpu/cpu4/cpufreq/cpuinfo_cur_freq 2>/dev/null)$(rails_now)" >> "$1"
		sleep 1
	done
}

sec_3() {
	cat_tree "$S/cpu-sysfs.txt" /sys/devices/system/cpu 1
	for _c in 0 1 2 3 4 5 6 7; do cat_tree "$S/cpu-sysfs.txt" /sys/devices/system/cpu/cpu$_c 1; done
	cat_tree "$S/cpu-sysfs.txt" /sys/devices/system/cpu/cpu0/core_ctl 1
	cat_tree "$S/cpu-sysfs.txt" /sys/devices/system/cpu/cpu4/core_ctl 1
	cat_tree "$S/cpufreq.txt" /sys/devices/system/cpu/cpufreq 3      # policies, governor tunables, stats
	for _c in 0 4; do cat_tree "$S/cpufreq.txt" /sys/devices/system/cpu/cpu$_c/cpufreq/stats 1; done
	for _c in 0 4; do cat_tree "$S/cpuidle.txt" /sys/devices/system/cpu/cpu$_c/cpuidle 2; done
	for _m in lpm_levels msm_performance cpu_boost msm_thermal msm_thermal_simple core_ctl_helper \
	          cpu_input_boost workqueue; do
		cat_tree "$S/module-params.txt" /sys/module/$_m/parameters 1
	done
	cat /proc/cpuinfo > "$S/cpuinfo.txt" 2>&1
	# OSM / CPR state from the kernel's own debugfs
	cat_tree "$S/debugfs-osm.txt" $DBG/osm 2
	cat_tree "$S/debugfs-cpr3.txt" $DBG/cpr3-regulator 4 ro
	for _v in $(find $DBG/cpr3-regulator/ -maxdepth 4 -type f -name corner_count 2>/dev/null); do
		_vd=$(dirname "$_v"); _idx=$_vd/corner/index
		[ -e "$_idx" ] || continue
		_n=$(cat "$_v" 2>/dev/null | tr -cd '0-9'); _save=$(cat "$_idx" 2>/dev/null | tr -cd '0-9')
		echo "### $_vd (corners ${_n:-?}, index was ${_save:-?})" >> "$S/cpr3-corners.txt"
		echo "corner floor_volt ceiling_volt open_loop_volt last_volt target_quots" >> "$S/cpr3-corners.txt"
		_i=1
		while [ -n "$_n" ] && [ $_i -le "$_n" ]; do
			echo $_i > "$_idx" 2>/dev/null || break
			echo "$_i $(cat "$_vd/corner/floor_volt" "$_vd/corner/ceiling_volt" "$_vd/corner/open_loop_volt" \
			        "$_vd/corner/last_volt" "$_vd/corner/target_quots" 2>/dev/null | tr '\n' ' ')" >> "$S/cpr3-corners.txt"
			_i=$((_i + 1))
		done
		[ -n "$_save" ] && echo "$_save" > "$_idx" 2>/dev/null
	done
	# thermal
	for _z in /sys/class/thermal/thermal_zone*; do
		echo "### $_z: type=$(cat $_z/type 2>/dev/null) temp=$(cat $_z/temp 2>/dev/null) mode=$(cat $_z/mode 2>/dev/null) policy=$(cat $_z/policy 2>/dev/null)"
		for _t in "$_z"/trip_point_*; do [ -e "$_t" ] && echo "  ${_t##*/}=$(cat "$_t" 2>/dev/null)"; done
	done > "$S/thermal-zones.txt"
	for _c in /sys/class/thermal/cooling_device*; do
		echo "$_c type=$(cat $_c/type 2>/dev/null) cur=$(cat $_c/cur_state 2>/dev/null) max=$(cat $_c/max_state 2>/dev/null)"
	done > "$S/thermal-cooling.txt"
	copy_into "$S/thermal-config" /vendor/etc/thermal* /system/etc/thermal* /vendor/etc/*/thermal* \
		/data/vendor/thermal/config/* /data/vendor/thermal/*
	ls -laR /data/vendor/thermal > "$S/thermal-config/data-vendor-thermal-ls.txt" 2>&1
	getprop | grep -i -E 'thermal|perf|sched|boost|cpu' > "$S/getprop-thermal-perf.txt"
	# scheduler
	for _f in /proc/sys/kernel/sched_*; do echo "$_f: $(cat "$_f" 2>/dev/null)"; done > "$S/sched-sysctl.txt"
	for _d in /dev/cpuset /dev/cpuset/*/; do
		[ -d "$_d" ] && echo "$_d cpus=$(cat "$_d"/cpus "$_d"/cpuset.cpus 2>/dev/null | tr '\n' ' ')"
	done > "$S/cpusets.txt"
	cat_tree "$S/stune.txt" /dev/stune 2
	copy_into "$S/perf-config" /vendor/etc/perf/* /vendor/etc/powerhint* /system/etc/perf/*
	tmosh 20 "$S/ps-threads.txt" 'ps -A -T -o PID,TID,PSR,PCY,PRI,NI,CMD,NAME 2>/dev/null || ps -A -T'
	tmo 15 "$S/top.txt" top -b -n 2 -d 2 -m 30
	# raw registers: always-on APCS / KBSS, fuses, TSENS
	if [ "$DEVMEM_OK" = 1 ]; then
		_osm=$(ls -d $DT/soc/qcom,clk-cpu-660@* 2>/dev/null | head -1)
		{
			cat <<'EOF'
a 0x00784130 2  qfprom_speed_bin_0x784130
a 0x007841a0 2  qfprom_gpu_speed_bin_0x7841a0
a 0x00784208 2  qfprom_gfx_cpr_row65
a 0x00784228 4  qfprom_apc_cpr_rows69_70
a 0x179d0000 8  apcs_common_apm_0x179d0010_status_0x18
a 0x179d1100 16 apcs_common_osm_clk_0x112c_0x1130
a 0x179d1360 8  apcs_common_mem_acc_0x1368_0x1370
a 0x17816000 16 perfcl_gold_pll
a 0x17811050 4  perfcl_gold_rcg
a 0x17916000 16 pwrcl_silver_pll
a 0x17911050 4  pwrcl_silver_rcg
a 0x17812000 4  gold_saw_id
a 0x17812900 4  gold_saw_vctl_avs
a 0x17812c00 8  gold_saw_status_0xc18
a 0x17912000 4  silver_saw
a 0x17912900 4  silver_saw_vctl_avs
a 0x17912c00 8  silver_saw_status
a 0x010ad000 64 tsens_srot
a 0x010ae000 256 tsens_tm
EOF
			# HLOS-mapped by clk-cpu-osm / cprh-kbss: last, they are the largest
			if [ -n "$_osm" ]; then dt_reg "$_osm" | head -1 | awk '{ print "A", $1, $2, "osm" }'
			else echo "A 0x179c0000 0x4000 osm"; fi
			echo "a 0x179c8000 256 cprh_apc0"
			echo "a 0x179c4000 256 cprh_apc1"
		} > "$S/cpu.list"
		peek_list "$S/cpu.list" "$S/cpu-regs.txt"
	fi
	# real rail voltages vs. clock: idle, all cores busy, cool down
	echo "time,phase,cpu0_khz,cpu4_khz,cpu4_cpuinfo_khz$(rails_hdr)" > "$S/cpu-rails.csv"
	cpu_rails_sample "$S/cpu-rails.csv" 5 idle
	_pids=
	for _i in 1 2 3 4 5 6 7 8; do sh -c 'while :; do :; done' & _pids="$_pids $!"; bg_add $!; done
	cpu_rails_sample "$S/cpu-rails.csv" "$CPU_LOAD_S" load8
	for _p in $_pids; do kill "$_p" 2>/dev/null; done
	cpu_rails_sample "$S/cpu-rails.csv" 5 cool
	cat_tree "$S/cpufreq-after.txt" /sys/devices/system/cpu/cpufreq 3
}

# ============================================================== section 4: power

sec_4() {
	for _p in /sys/class/power_supply/*; do cat_tree "$S/power_supply.txt" "$_p" 1; done
	run "$S/dumpsys-battery.txt" dumpsys battery
	run "$S/dumpsys-power.txt" dumpsys power
	run "$S/dumpsys-batteryproperties.txt" dumpsys batteryproperties
	for _n in $(find $DT/ -maxdepth 6 -type d \( -iname '*battery*' -o -iname '*batterydata*' -o -name 'qcom,fg*' \
	            -o -name 'qcom,qpnp-smb2*' -o -name 'qcom,qpnp-qnovo*' -o -name 'qcom,*charger*' \) 2>/dev/null); do
		dt_dump "$S/devicetree-battery-charger.txt" "$_n" 2
	done
	# kernel stats
	catf "$S/sleep-stats.txt" /sys/power/system_sleep/stats /sys/power/rpm_stats /sys/kernel/debug/rpm_stats \
		/sys/kernel/debug/rpm_master_stats /sys/power/rpm_master_stats /sys/kernel/debug/rpm_rail_stats \
		/sys/kernel/debug/lpm_stats/stats /sys/kernel/debug/suspend_stats /sys/power/state /sys/power/mem_sleep \
		/sys/kernel/debug/rpm_rbcpr_stats /sys/kernel/debug/system_stats
	catf "$S/wakeup-sources.txt" $DBG/wakeup_sources
	cat_tree "$S/debugfs-fg.txt" $DBG/fg 2 ro
	# fuel gauge SRAM through the driver (battery profile lives there); address/count are a debug window
	_fd=$(find $DBG/ -maxdepth 3 -type d -path '*fg*' -name sram 2>/dev/null | head -1)
	if [ -n "$_fd" ] && [ -e "$_fd/address" ] && [ -e "$_fd/count" ] && [ -e "$_fd/data" ]; then
		_oa=$(cat "$_fd/address" 2>/dev/null); _oc=$(cat "$_fd/count" 2>/dev/null)
		for _c in 1020 512 256; do
			echo 0 > "$_fd/address" 2>/dev/null; echo $_c > "$_fd/count" 2>/dev/null
			timeout 20 cat "$_fd/data" > "$S/fg-sram.txt" 2>&1 && [ -s "$S/fg-sram.txt" ] && break
		done
		[ -n "$_oa" ] && echo "$_oa" > "$_fd/address" 2>/dev/null
		[ -n "$_oc" ] && echo "$_oc" > "$_fd/count" 2>/dev/null
	fi
	# PM660 (sid 0) charger CHGR/OTG/BATIF/USBIN/DCIN/TYPEC/MISC and fuel gauge (not FG_MEM_IF 0x4400)
	if [ -n "$SPMI" ]; then
		for _a in 0x1000 0x1100 0x1200 0x1300 0x1400 0x1500 0x1600 0x4000 0x4100 0x4200 0x4300 0x0800 0x0900 0x6000; do
			echo "### sid0 $_a" >> "$S/pmic-charger-fg.txt"
			spmi_rd $_a 256 >> "$S/pmic-charger-fg.txt"
		done
	else
		log "no spmi debugfs"
	fi
	# battery current: screen on, then screen off (USB is connected: the charger is part of the picture)
	_b=/sys/class/power_supply/battery; _u=/sys/class/power_supply/usb
	echo "time,phase,status,capacity,current_now_uA,voltage_now_uV,temp,usb_present,usb_input_current_settled" > "$S/idle-current.csv"
	_sample() { # SECONDS PHASE
		_e=$(( $(date +%s) + $1 ))
		while [ "$(date +%s)" -lt $_e ]; do
			echo "$(date +%H:%M:%S),$2,$(cat $_b/status 2>/dev/null),$(cat $_b/capacity 2>/dev/null),$(cat $_b/current_now 2>/dev/null),$(cat $_b/voltage_now 2>/dev/null),$(cat $_b/temp 2>/dev/null),$(cat $_u/present 2>/dev/null),$(cat $_u/input_current_settled 2>/dev/null)" >> "$S/idle-current.csv"
			sleep 1
		done
	}
	input keyevent KEYCODE_WAKEUP 2>/dev/null
	_sample "$IDLE_ON_S" screen_on
	if [ "$IDLE_OFF_S" -gt 0 ]; then
		input keyevent KEYCODE_SLEEP 2>/dev/null; sleep 2
		_sample "$IDLE_OFF_S" screen_off
		input keyevent KEYCODE_WAKEUP 2>/dev/null
	fi
	catf "$S/sleep-stats-after.txt" /sys/power/system_sleep/stats /sys/kernel/debug/rpm_stats /sys/kernel/debug/rpm_master_stats
}

# ============================================================== section 5: audio, sensors, IR, vibrator

sec_5() {
	copy_into "$S/audio-etc" $(find /vendor/etc /system/etc /odm/etc /vendor/etc/audio -maxdepth 2 -type f \
		\( -name 'mixer_paths*.xml' -o -name 'audio_platform_info*.xml' -o -name 'audio_policy*.xml' -o -name 'audio_*.conf' \
		-o -name 'sound_trigger*' -o -name 'audio_effects*' -o -name 'audio_io_policy*' -o -name 'audio_tuning*' \) 2>/dev/null)
	ls -laR /vendor/etc/acdbdata > "$S/acdbdata-ls.txt" 2>&1
	cat_tree "$S/proc-asound.txt" /proc/asound 3
	ls -la /dev/snd > "$S/dev-snd.txt" 2>&1
	_tm=$(command -v tinymix 2>/dev/null); [ -z "$_tm" ] && [ -x "$KIT/tinymix" ] && _tm=$KIT/tinymix
	if [ -n "$_tm" ]; then tmo 60 "$S/tinymix.txt" "$_tm"; tmo 60 "$S/tinymix-D0.txt" "$_tm" -D 0
	else log "no tinymix on this build (see proc-asound.txt, mixer_paths copies)"; fi
	ls -laR $DBG/asoc > "$S/debugfs-asoc-ls.txt" 2>&1
	catf "$S/debugfs-asoc.txt" $DBG/asoc/codecs $DBG/asoc/dais $DBG/asoc/platforms
	if [ "$AUDIO_REGS" = 1 ]; then
		if pause_for_user "Start some quiet audio playback (any app, low volume)." "$SYS/AUDIO_READY" 180; then
			sleep 2
			for _f in $(find $DBG/asoc/ -maxdepth 3 -name codec_reg 2>/dev/null); do catf "$S/codec-regs-playing.txt" "$_f"; done
			[ -n "$_tm" ] && tmo 60 "$S/tinymix-playing.txt" "$_tm"
			cat_tree "$S/proc-asound-playing.txt" /proc/asound 4
		else log "no confirmation: codec registers not read"; fi
	fi
	dmesg 2>/dev/null | grep -i -E 'audio|asoc|snd|wcd|codec|q6|apr|adsp|tas|max98|aw88|smartpa' > "$S/dmesg-audio.txt"
	# sensors
	tmo 30 "$S/dumpsys-sensorservice.txt" dumpsys sensorservice
	copy_into "$S/sensors-etc" $(find /vendor/etc/sensors /vendor/etc -maxdepth 2 -type f -iname '*sensor*' 2>/dev/null)
	ls -laR /vendor/etc/sensors > "$S/sensors-etc-ls.txt" 2>&1
	ls -la /sys/class/sensors/ > "$S/sys-class-sensors.txt" 2>&1
	tmosh 30 "$S/lshal-sensors-vib-ir.txt" 'lshal 2>/dev/null | grep -i -E "sensor|vibrator|consumerir|light"'
	# vibrator (qpnp-haptics as led / timed_output) and IR
	cat_tree "$S/vibrator.txt" /sys/class/leds/vibrator 1
	cat_tree "$S/vibrator.txt" /sys/class/timed_output/vibrator 1
	ls -la /dev/lirc* /dev/spidev* /dev/*ir* > "$S/ir-dev.txt" 2>&1
	run "$S/dumpsys-consumer_ir.txt" dumpsys consumer_ir
	for _n in $(find $DT/soc/ -maxdepth 3 -type d \( -iname '*haptic*' -o -iname '*vibrator*' -o -iname '*ir-spi*' \
	            -o -iname '*ir_spi*' -o -iname '*lirc*' -o -iname '*irled*' \) 2>/dev/null); do
		dt_dump "$S/devicetree-vib-ir.txt" "$_n" 1
	done
	dmesg 2>/dev/null | grep -i -E 'haptic|vib|ir-spi|lirc|sensor|ssc|slpi' > "$S/dmesg-sensors-vib-ir.txt"
}

# ============================================================== section 6: camera

cam_snapshot() { # TAG
	catf "$S/clk_summary-$1.txt" $DBG/clk/clk_summary
	catf "$S/regulator_summary-$1.txt" $DBG/regulator/regulator_summary
	for _p in $DBG/pinctrl/*/; do catf "$S/pinmux-pins-$1.txt" "${_p}pinmux-pins"; done
	cat_tree "$S/regulators-sysfs-$1.txt" /sys/class/regulator 2
}
cam_regs() { # OUT : CSIPHY / CSID / VFE / ISPIF registers, only blocks whose clocks are enabled now
	[ "$DEVMEM_OK" = 1 ] || { echo "# skipped: no /dev/mem" >> "$1"; return 1; }
	for _n in $(find $DT/soc/ -maxdepth 1 -type d \( -name 'qcom,csiphy@*' -o -name 'qcom,csid@*' \
	            -o -name 'qcom,vfe0@*' -o -name 'qcom,vfe1@*' -o -name 'qcom,ispif@*' \) 2>/dev/null | sort); do
		_nm=${_n##*/}; _ix=$(h2d "$(dt_cells "$_n/cell-index" | head -1)")
		case $_nm in
		qcom,csiphy@*) _re="camss_csiphy${_ix}_clk|camss_csi${_ix}phytimer_clk";;
		qcom,csid@*)   _re="camss_csi${_ix}_clk";;
		qcom,vfe0@*)   _re="camss_vfe0_clk";;
		qcom,vfe1@*)   _re="camss_vfe1_clk";;
		qcom,ispif@*)  _re="camss_ispif_ahb_clk";;
		esac
		_top=$(clk_on 'camss_top_ahb_clk'); _blk=$(clk_on "$_re")
		if [ "$_top" -gt 0 ] && [ "$_blk" -gt 0 ]; then
			dt_reg "$_n" | head -1 | awk -v n="$_nm" '{ print "A", $1, $2, n }' > "$S/.cam.list"
			peek_list "$S/.cam.list" "$1"
		else
			echo "# $_nm (index $_ix): clocks off (top $_top, '$_re' $_blk) - not read" >> "$1"
		fi
	done
}

sec_6() {
	export PEEK_MAX=0x1000      # at most 16 KiB per camera block
	find /vendor /system /odm -maxdepth 4 \( -path '*camera*' -o -name 'libmmcamera*' -o -name 'libchromatix*' \
	     -o -name 'libcam*' -o -name '*sensor*' -o -name 'com.qti.*' \) -type f 2>/dev/null | sort > "$S/camera-files.txt"
	xargs ls -la < "$S/camera-files.txt" > "$S/camera-files-ls.txt" 2>&1
	getprop | grep -i -E 'camera|cam\.' > "$S/getprop-camera.txt"
	for _n in $(find $DT/soc/ -maxdepth 3 -type d \( -name 'qcom,camera@*' -o -name 'qcom,eeprom@*' -o -name 'qcom,actuator@*' \
	            -o -name 'qcom,camera-flash*' -o -name 'qcom,ois@*' -o -name 'qcom,cci@*' -o -name 'qcom,csiphy@*' \
	            -o -name 'qcom,csid@*' -o -name 'qcom,vfe*' -o -name 'qcom,ispif@*' -o -name 'qcom,cpp@*' -o -name 'qcom,msm-cam*' \
	            -o -name 'qcom,jpeg@*' -o -name 'qcom,fd@*' -o -name '*cam*sensor*' \) 2>/dev/null); do
		dt_dump "$S/devicetree-camera.txt" "$_n" 2      # power sequences, GPIOs, regulators, MCLK
	done
	cam_snapshot idle
	[ "$CAMERA" = 1 ] || { log "CAMERA=0: camera-running part skipped"; return 0; }
	input keyevent KEYCODE_WAKEUP 2>/dev/null
	[ "$CAM_LAUNCH" = 1 ] && am start -a android.media.action.STILL_IMAGE_CAMERA > "$S/am-start.txt" 2>&1
	if pause_for_user "Unlock the phone and open the CAMERA app (REAR camera, live preview). Keep the preview running until this script says DONE." \
	                  "$SYS/CAM_READY" "$CAM_WAIT"; then
		sleep 3
		log "camera running (rear): snapshot"
		cam_snapshot rear
		cam_regs "$S/camera-regs-rear.txt"
		run "$S/dumpsys-media.camera-rear.txt" dumpsys media.camera
		if [ "$CAM_FRONT" = 1 ] && pause_for_user "Now switch to the FRONT camera (keep the preview running)." "$SYS/CAM_READY" 120; then
			sleep 3
			cam_snapshot front
			cam_regs "$S/camera-regs-front.txt"
		fi
		printf '\a\n==================== DONE with the camera: you can close it. ====================\n\n' >&2
	else
		log "no confirmation within ${CAM_WAIT}s: camera-running part skipped"
	fi
	dmesg 2>/dev/null | grep -i -E 'cam|csi|vfe|ispif|cci|cpp|sensor|eeprom|actuator|flash' > "$S/dmesg-camera.txt"
}

# ============================================================== section 7: whole system

sec_7() {
	catf "$S/clk_summary.txt" $DBG/clk/clk_summary
	catf "$S/clk_dump.txt" $DBG/clk/clk_dump
	catf "$S/regulator_summary.txt" $DBG/regulator/regulator_summary $DBG/regulator/supply_map
	cat_tree "$S/regulators-sysfs.txt" /sys/class/regulator 2
	for _p in $DBG/pinctrl/*/; do
		catf "$S/pinctrl.txt" "${_p}pins" "${_p}pinmux-pins" "${_p}pingroups" "${_p}gpio-ranges" "${_p}pinmux-functions"
	done
	catf "$S/pinctrl.txt" $DBG/pinctrl/pinctrl-devices $DBG/pinctrl/pinctrl-maps $DBG/pinctrl/pinctrl-handles
	# (TLMM-wide gpio / pinconf-pins read every pad register: section 9, last)
	if [ -d /sys/firmware/devicetree/base ]; then
		tar -cf "$S/devicetree.tar" -C /sys/firmware/devicetree base 2> "$S/devicetree-tar.err"
	fi
	[ -r /sys/firmware/fdt ] && cat /sys/firmware/fdt > "$S/fdt.dtb" 2>/dev/null
	catf "$S/proc.txt" /proc/iomem /proc/interrupts /proc/softirqs /proc/cmdline /proc/version /proc/meminfo \
		/proc/zoneinfo /proc/vmstat /proc/buddyinfo /proc/pagetypeinfo /proc/vmallocinfo /proc/devices /proc/misc \
		/proc/filesystems /proc/partitions /proc/modules /proc/consoles /proc/timer_list
	cp /proc/iomem "$S/iomem.txt" 2>/dev/null; cp /proc/interrupts "$S/interrupts.txt" 2>/dev/null
	run "$S/lsmod.txt" lsmod
	ls -laR /vendor/lib/modules /system/lib/modules > "$S/modules-ls.txt" 2>&1
	getprop > "$S/getprop.txt" 2>&1
	run "$S/mount.txt" mount
	run "$S/df.txt" df -k
	ls -la /dev /dev/block /dev/block/bootdevice/by-name > "$S/dev-ls.txt" 2>&1
	tmo 30 "$S/service-list.txt" service list
	tmosh 30 "$S/lshal.txt" 'lshal 2>/dev/null || lshal list'
	tmo 30 "$S/pm-features.txt" pm list features
	find $DBG/ -maxdepth 2 2>/dev/null | sort > "$S/debugfs-tree.txt"
	cat_tree "$S/msm-bus-all.txt" $DBG/msm-bus-dbg 2 ro
	cat_tree "$S/socinfo.txt" /sys/devices/soc0 1
	# all PMIC peripherals (spmi debugfs): header of every peripheral id, full 256 bytes of present ones
	if [ "$SPMI_SCAN" = 1 ] && [ -n "$SPMI" ]; then
		_sids=
		for _c in $(find $DT/soc/ -maxdepth 2 -type d -path '*spmi*' -name 'qcom,pm*@*' 2>/dev/null); do
			_sids="$_sids $(h2d "$(dt_cells "$_c/reg" | head -1)")"
		done
		_sids=$(echo $_sids | tr ' ' '\n' | sort -n -u | tr '\n' ' ')
		[ -n "$_sids" ] || _sids="0 1 2 3"
		log "SPMI scan of sids:$_sids"
		echo "sid periph type subtype" > "$S/pmic-index.txt"
		for _sid in $_sids; do
			_p=1
			while [ $_p -le 255 ]; do
				_pp=$(printf '%02x' $_p)
				set -- $(spmi_bytes "$(printf '0x%x%s04' "$_sid" "$_pp")" 2)
				if [ -n "$1" ] && [ "$1$2" != 0000 ]; then
					echo "$_sid 0x${_pp}00 $1 $2" >> "$S/pmic-index.txt"
					if [ "$_sid" = 0 ] && [ "$_pp" = 44 ]; then
						echo "### sid0 0x4400 FG_MEM_IF: header only (data registers auto-increment)" >> "$S/pmic-all.txt"
					else
						echo "### sid$_sid 0x${_pp}00 type $1 subtype $2" >> "$S/pmic-all.txt"
						spmi_rd "$(printf '0x%x%s00' "$_sid" "$_pp")" 256 >> "$S/pmic-all.txt"
					fi
				fi
				_p=$((_p + 1))
			done
		done
		log "PMIC peripherals found: $(($(wc -l < "$S/pmic-index.txt") - 1))"
	fi
	dmesg > "$S/dmesg-end.txt" 2>&1
	if [ "$LOGCAT" = 1 ]; then tmo 60 "$S/logcat.txt" logcat -d -b main,system,crash -v threadtime; fi
}

# ============================================================== section 8: UBWC capture (capture.sh)

sec_8() {
	for _f in capture.sh libwrap.so ubwctest; do
		[ -f "$KIT/$_f" ] || { log "missing $KIT/$_f: section 8 skipped"; return 1; }
	done
	if [ "$CAP_SF" = 1 ]; then _a=--sf; else _a=; fi
	log "capture.sh $_a"
	(umask 022; sh "$KIT/capture.sh" $_a) > "$S/capture.out" 2>&1; _rc=$?
	log "capture.sh rc=$_rc"
	cp /data/local/tmp/cap/capture.log "$S/" 2>/dev/null
	ls -la /data/local/tmp/cap /data/local/tmp/cap.tar* > "$S/files.txt" 2>&1
}

# ============================================================== section 9: late, riskier reads

sec_9() {
	trap 'gpu_force_restore; gpu_load_stop' EXIT
	trap 'gpu_force_restore; gpu_load_stop; exit 143' INT TERM
	if [ "$PEEK_SMMU" = 1 ] && [ "$DEVMEM_OK" = 1 ]; then
		# GPU SMMU: global space is emulated by the hypervisor; only SMR/S2CR 0..2 (3-7 hung the phone, xnu 1012)
		cat > "$S/smmu.list" <<'EOF'
a 0x05040000 1 smmu_sCR0
a 0x05040020 8 smmu_IDR0_7
a 0x05040048 1 smmu_sGFSR
a 0x05040800 3 smmu_SMR0_2
a 0x05040c00 3 smmu_S2CR0_2
a 0x05041000 3 smmu_CBAR0_2
a 0x05041800 3 smmu_CBA2R0_2
a 0x05048000 28 smmu_CB0_SCTLR_ACTLR_TCR2_TTBR0_TTBR1_TCR_CONTEXTIDR_MAIR_FSR_FAR_FSYNR
EOF
		if gpu_load_start -w 1080 -h 2340 -d 1 -n 1000000 -q 12 -r 0; then
			sleep 3
			gpu_regs_under_load "$S/smmu.list" "$S/gpu-smmu-load.txt"
			gpu_load_stop
		fi
	fi
	if [ "$GPIO_DEBUGFS" = 1 ]; then
		# reads every TLMM pad register (protected pads may fault on some msm-4.4 devices: last on purpose)
		sync
		catf "$S/gpio.txt" $DBG/gpio
		for _p in $DBG/pinctrl/*/; do catf "$S/pinconf-pins.txt" "${_p}pinconf-pins" "${_p}pinconf-groups"; done
	fi
	trap - EXIT INT TERM
}

# ============================================================== main

secdir() {
	case $1 in
	0) echo 0-partitions;; 1) echo 1-gpu;; 2) echo 2-display;; 3) echo 3-cpu;; 4) echo 4-power;;
	5) echo 5-audio-sensors;; 6) echo 6-camera;; 7) echo 7-system;; 8) echo 8-ubwc;; 9) echo 9-late;;
	*) echo "";;
	esac
}
seclimit() { # seconds; 0 = no outer limit (interactive, bounded inside)
	case $1 in
	0) echo 3600;; 1) echo $((GPU_LOAD_S * 2 + 300));; 2) echo 300;; 3) echo $((CPU_LOAD_S + 300));;
	4) echo $((IDLE_ON_S + IDLE_OFF_S + 240));; 5) [ "$AUDIO_REGS" = 1 ] && echo 0 || echo 300;;
	6) echo 0;; 7) echo 900;; 8) echo 1500;; 9) echo 300;; *) echo 60;;
	esac
}

meta() {
	M=$R/meta; mkdir -p "$M"
	{
		echo "start: $(date)"; echo "id: $(id)"; echo "selinux: $(getenforce 2>/dev/null)"
		echo "kit: $KIT"; echo "sections: $SECTIONS"; uname -a; cat /proc/version
		echo "knobs: PART_RESERVE_MB=$PART_RESERVE_MB PART_SKIP=$PART_SKIP GPU_LOAD_S=$GPU_LOAD_S PEEK_ANY=$PEEK_ANY PEEK_GPU=$PEEK_GPU PEEK_SMMU=$PEEK_SMMU GPIO_DEBUGFS=$GPIO_DEBUGFS CPU_LOAD_S=$CPU_LOAD_S IDLE_ON_S=$IDLE_ON_S IDLE_OFF_S=$IDLE_OFF_S SPMI_SCAN=$SPMI_SCAN AUDIO_REGS=$AUDIO_REGS CAMERA=$CAMERA CAM_LAUNCH=$CAM_LAUNCH CAM_WAIT=$CAM_WAIT CAM_FRONT=$CAM_FRONT CAP_SF=$CAP_SF LOGCAT=$LOGCAT"
	} > "$M/start.txt" 2>&1
	cat /proc/cmdline > "$M/cmdline.txt" 2>&1
	getprop > "$M/getprop-start.txt" 2>&1
	dmesg > "$M/dmesg-start.txt" 2>&1          # before anything noisy (spmi probing logs errors)
	if [ -r /proc/config.gz ]; then
		zcat /proc/config.gz > "$M/kernel-config.txt" 2>/dev/null || gzip -dc < /proc/config.gz > "$M/kernel-config.txt"
		grep -E 'CONFIG_(DEVMEM|STRICT_DEVMEM|IO_STRICT_DEVMEM|DEBUG_FS|SPMI|QCOM_SPMI|REGULATOR_DEBUG|COMMON_CLK|KGSL|MSM_KGSL|ARM_SMMU|PINCTRL_SDM660|MSM_BUS)' \
			"$M/kernel-config.txt" > "$M/kernel-config-key.txt"
	fi
	for _t in timeout awk od stat df dd sha256sum tar gzip zcat find sort tinymix dumpsys input am lshal blockdev xargs top ps; do
		echo "$_t: $(command -v $_t 2>/dev/null)"
	done > "$M/tools.txt"
	# debugfs (mounting it changes no hardware state)
	if ! grep -q " $DBG debugfs" /proc/mounts 2>/dev/null; then
		mount -t debugfs debugfs $DBG 2>> "$M/start.txt" && log "debugfs mounted"
	fi
	ls -la $DBG/ > "$M/debugfs-top.txt" 2>&1
	SPMI=$(ls -d $DBG/spmi/spmi-* 2>/dev/null | head -1)
	echo "spmi debugfs: ${SPMI:-none}" >> "$M/start.txt"
	# /dev/mem: one known-safe read (QFPROM speed-bin word, HLOS-mapped by clk-cpu-osm)
	DEVMEM_OK=0
	ls -la /dev/mem > "$M/devmem-test.txt" 2>&1
	if [ "$PEEK_ANY" != 1 ]; then
		echo "PEEK_ANY=$PEEK_ANY: raw register reads disabled" >> "$M/devmem-test.txt"
	elif [ -x "$PEEK" ]; then
		timeout 10 "$PEEK" 0x00784130 2 >> "$M/devmem-test.txt" 2>&1 && DEVMEM_OK=1
	else
		echo "no $PEEK" >> "$M/devmem-test.txt"
	fi
	if [ $DEVMEM_OK = 1 ]; then log "/dev/mem usable: raw register reads on"
	else log "/dev/mem NOT usable (CONFIG_DEVMEM/STRICT_DEVMEM or no peek): raw register reads skipped, see meta/devmem-test.txt"; fi
	export DEVMEM_OK
}

pack() {
	SEC=pack
	bg_kill_all; gpu_force_restore
	sync
	chown -R shell:shell "$SYS" 2>/dev/null
	chmod 700 "$IMG" 2>/dev/null; chmod 600 "$IMG"/* 2>/dev/null
	restorecon -R "$SYS" 2>/dev/null
	cd "$SYS" || return 1
	rm -f report.tar.gz report.tar
	log "packing report (partition images are NOT in it)"
	if tar -czf report.tar.gz report 2>/dev/null; then _p=$SYS/report.tar.gz
	else tar -cf report.tar report; _p=$SYS/report.tar; fi
	chown shell:shell "$_p" 2>/dev/null
	chown -R shell:shell /data/local/tmp/cap /data/local/tmp/cap.tar.gz /data/local/tmp/cap.tar 2>/dev/null
	ls -la "$_p" | tee -a "$LOG"
	echo
	echo "================ pull on the PC ================"
	echo "adb pull $_p"
	if [ -d "$IMG" ]; then
		echo "adb pull $IMG part-img      # $(du -sk "$IMG" 2>/dev/null | cut -f1) KiB - DEVICE SECRETS: keep on the PC only, never commit/share"
	fi
	[ -f /data/local/tmp/cap.tar.gz ] && echo "adb pull /data/local/tmp/cap.tar.gz            # section 8 (UBWC, capture.sh)"
	[ -f /data/local/tmp/cap.tar ] && echo "adb pull /data/local/tmp/cap.tar               # section 8 (UBWC, capture.sh)"
	echo "================================================"
}

# ---------------------------------------------------------------- one section (child process)
if [ "$1" = --section ]; then
	SEC=$2; S=$R/$(secdir "$2")
	mkdir -p "$S"
	"sec_$2"
	exit $?
fi

# ---------------------------------------------------------------- main
if [ "$(id -u)" != 0 ] && [ "$SYSCAP_TEST" != 1 ]; then echo "run as root (su)"; exit 1; fi
umask 077
mkdir -p "$SYS" || exit 1
if [ "$1" = --pack ]; then pack; exit 0; fi
mkdir -p "$R"
: > "$R/.bgpids"
chmod 755 "$PEEK" "$UBWC" 2>/dev/null
CHILD=
trap '[ -n "$CHILD" ] && kill $CHILD 2>/dev/null; sleep 2; bg_kill_all; gpu_force_restore; log "interrupted"; exit 130' INT TERM
log "start; output $R; sections: $SECTIONS"
meta
for s in $SECTIONS; do
	d=$(secdir "$s"); [ -n "$d" ] || { log "unknown section $s"; continue; }
	if [ "$s" = 9 ]; then
		sync
		log "section 9 = riskier reads (GPU SMMU, TLMM-wide gpio). Everything else is on disk. If the phone"
		log "resets now: boot Android again, then  su -c sh $SELF --pack  and pull as printed."
	fi
	rm -rf "${R:?}/$d"
	lim=$(seclimit "$s"); t0=$(date +%s)
	log "=== section $s ($d) start, limit ${lim}s"
	if [ "$lim" = 0 ]; then
		sh "$SELF" --section "$s"; rc=$?              # interactive: foreground, own stdin
	else
		timeout -k 15 "$lim" sh "$SELF" --section "$s" < /dev/null &
		CHILD=$!; wait $CHILD; rc=$?; CHILD=
	fi
	bg_kill_all; gpu_force_restore
	sync
	log "=== section $s end rc=$rc ($(( $(date +%s) - t0 ))s)"
done
date > "$R/meta/end.txt"
pack
