#!/system/bin/sh
# One-time UBWC capture on rooted stock MIUI (Android 10, SDM660 / Adreno 512, KGSL).
# Run as root ON THE PHONE:
#   adb push bin/libwrap.so bin/ubwctest capture.sh /data/local/tmp/capkit/
#   adb shell su -c sh /data/local/tmp/capkit/capture.sh            # test captures + info
#   adb shell su -c sh /data/local/tmp/capkit/capture.sh --sf       # + surfaceflinger (restarts UI!)
#   adb pull /data/local/tmp/cap.tar.gz
# Env knobs: CUTOFF (bytes, default 4 MiB), SF_SECONDS (default 6), SF_MAX_SUBMITS (default 400),
#            SF_PERMISSIVE (default 1: setenforce 0 only while the wrapped SF runs).
KIT=$(cd "$(dirname "$0")" && pwd)
OUT=/data/local/tmp/cap
CUTOFF=${CUTOFF:-4194304}
SF_SECONDS=${SF_SECONDS:-6}
SF_MAX_SUBMITS=${SF_MAX_SUBMITS:-400}
SF_PERMISSIVE=${SF_PERMISSIVE:-1}
DO_SF=0
[ "$1" = "--sf" ] && DO_SF=1

if [ "$(id -u)" != 0 ]; then echo "run as root (su)"; exit 1; fi
rm -rf "$OUT" /data/local/tmp/cap.tar.gz /data/local/tmp/cap.tar
mkdir -p "$OUT" || exit 1
cp "$KIT/libwrap.so" "$KIT/ubwctest" "$OUT/" || exit 1
chmod 755 "$OUT/ubwctest"; chmod 644 "$OUT/libwrap.so"
chcon u:object_r:system_file:s0 "$OUT/libwrap.so" 2>/dev/null   # harmless if it fails
cd "$OUT" || exit 1
LOG=$OUT/capture.log
log() { echo "[capture] $*" | tee -a "$LOG"; }
log "start $(date) kit=$KIT sf=$DO_SF cutoff=$CUTOFF"
log "selinux: $(getenforce)  uid: $(id)"

# ---------------- system info ----------------
I=$OUT/info; mkdir -p "$I"
uname -a > "$I/uname.txt" 2>&1
cat /proc/version >> "$I/uname.txt" 2>&1
getprop | grep -i -E 'ubwc|gralloc|adreno|egl|gpu|kgsl|hwui|renderengine|surface_flinger|debug\.sf|vendor\.display|composition|opengles|hwc|ro\.board|ro\.hardware|ro\.build\.(fingerprint|version)|ro\.vendor\.build\.(fingerprint|version)|ro\.miui\.ui' > "$I/getprop.txt" 2>&1
# required by the brief: the narrow filter as well
getprop | grep -i -E 'ubwc|gralloc|adreno|egl' > "$I/getprop-ubwc-gralloc-adreno-egl.txt" 2>&1

K=/sys/class/kgsl/kgsl-3d0
{
  echo "### $K (readable regular files)"
  for f in $(find $K/ -maxdepth 2 -type f 2>/dev/null | sort); do
    case "$f" in */snapshot/dump|*/uevent) continue;; esac
    [ -r "$f" ] || continue
    v=$(timeout 2 cat "$f" 2>/dev/null | head -c 2048)
    echo "$f: $v"
  done
  echo; echo "### snapshot dir"; ls -la $K/snapshot/ 2>&1
} > "$I/kgsl-sysfs.txt"
ls -laR /sys/class/kgsl/ > "$I/kgsl-sysfs-ls.txt" 2>&1
ls -la /dev/kgsl* /dev/ion /dev/dma_heap > "$I/dev.txt" 2>&1

# device tree: the kgsl node (highest-bank-bit, ubwc mode, ...) and every *ubwc* property
{
  for n in $(find /proc/device-tree/ -maxdepth 3 -type d \( -name 'qcom,kgsl-3d0*' -o -name 'qcom,mdss_mdp*' -o -name 'qcom,sde_kms*' \) 2>/dev/null); do
    echo "### node $n"
    for p in $(find "$n" -maxdepth 1 -type f | sort); do
      echo "$(basename "$p"): $(od -A n -t x1 "$p" | tr -s ' \n' ' ' | head -c 400)  |$(tr '\000' ' ' < "$p" | tr -cd '[:print:]' | head -c 200)|"
    done
  done
  echo "### all properties named *ubwc* / *bank-bit* / *macrotiling*"
  find /proc/device-tree/ \( -iname '*ubwc*' -o -iname '*bank-bit*' -o -iname '*macrotiling*' \) 2>/dev/null | while read -r p; do
    echo "$p: $(od -A n -t x1 "$p" | tr -s ' \n' ' ')"
  done
} > "$I/devicetree.txt" 2>&1

dmesg 2>/dev/null | grep -i -E 'kgsl|adreno|a5xx|ubwc|gpu' > "$I/dmesg-gpu.txt"
mount | grep -q debugfs || mount -t debugfs debugfs /sys/kernel/debug 2>/dev/null
ls -la /sys/kernel/debug/kgsl/kgsl-3d0/ > "$I/debugfs-kgsl.txt" 2>&1
ls -la /vendor/lib64/egl/ /vendor/lib64/libgsl.so /vendor/lib64/hw/gralloc* /vendor/lib64/hw/*composer* > "$I/blob-libs.txt" 2>&1
dumpsys SurfaceFlinger > "$I/dumpsys-sf-before.txt" 2>&1
log "info collected"

# ---------------- GLES test under libwrap ----------------
run_test() { # name, args...
  name=$1; shift
  log "test $name: ubwctest $*"
  TESTNAME=$OUT/$name TESTNUM=1 WRAP_LOG=$OUT/$name.wraplog WRAP_BUF_LEN_CUTOFF=$CUTOFF \
    LD_PRELOAD=$OUT/libwrap.so ./ubwctest "$@" > "$OUT/$name.stdout" 2>&1
  rc=$?
  sz=$(stat -c %s "$OUT/$name-0001.rd" 2>/dev/null || echo 0)
  subs=$(grep -c 'IOCTL_KGSL_GPU_COMMAND\|IOCTL_KGSL_SUBMIT_COMMANDS\|ISSUEIBCMDS' "$OUT/$name.wraplog" 2>/dev/null)
  log "  rc=$rc rd=$sz bytes, submit ioctls logged=$subs"
  [ "$sz" -lt 4096 ] && log "  WARNING: rd tiny -> libwrap probably not interposing the blob (see $name.wraplog / stdout)"
  tail -3 "$OUT/$name.stdout" | while read -r l; do log "  | $l"; done
}

log "reference run without libwrap"
./ubwctest -n 3 > "$OUT/noWrap.stdout" 2>&1; log "  rc=$? $(grep -m1 GL_VERSION "$OUT/noWrap.stdout")"

run_test ubwc_full     -w 1080 -h 2340 -d 1 -n 10
run_test ubwc_quarter  -w 1080 -h 2340 -d 4 -n 10
run_test ubwc_full_zs  -w 1080 -h 2340 -d 1 -n 4 -z 1
run_test ubwc_small    -w 256  -h 256  -d 1 -n 2      # tiny: fully dumped buffers incl. flag data

# ---------------- optional: surfaceflinger under libwrap ----------------
sf_restore() {
  log "restoring normal surfaceflinger + framework"
  [ -n "$SFPID" ] && kill "$SFPID" 2>/dev/null; sleep 1; [ -n "$SFPID" ] && kill -9 "$SFPID" 2>/dev/null
  stop; sleep 1; start
  [ "$SF_PERMISSIVE" = 1 ] && [ "$ENF" = Enforcing ] && setenforce 1
  log "selinux now: $(getenforce). A reboot is recommended after this run."
}
if [ "$DO_SF" = 1 ]; then
  SFPID=""; ENF=$(getenforce)
  trap sf_restore EXIT INT TERM
  GATE=$OUT/sf.gate; rm -f "$GATE"
  [ "$SF_PERMISSIVE" = 1 ] && setenforce 0
  log "stopping framework (netd surfaceflinger audioserver zygote)"
  stop; sleep 2
  TESTNAME=$OUT/sf TESTNUM=1 WRAP_QUIET=1 WRAP_GATE_FILE=$GATE WRAP_MAX_SUBMITS=$SF_MAX_SUBMITS \
    WRAP_BUF_LEN_CUTOFF=$CUTOFF LD_PRELOAD=$OUT/libwrap.so /system/bin/surfaceflinger > "$OUT/sf.stdout" 2>&1 &
  SFPID=$!
  sleep 3
  if ! kill -0 "$SFPID" 2>/dev/null; then
    log "wrapped surfaceflinger died at start (see sf.stdout)"
  else
    log "wrapped surfaceflinger pid $SFPID; starting framework"
    start netd; start audioserver; start zygote; start zygote_secondary 2>/dev/null
    n=0; while [ "$(getprop sys.boot_completed)" != 1 ] && [ $n -lt 150 ]; do sleep 1; n=$((n+1)); done
    sleep 8
    log "boot_completed=$(getprop sys.boot_completed) after ${n}s; forcing GPU composition (disable HW overlays)"
    service call SurfaceFlinger 1008 i32 1 > "$OUT/sf-1008.txt" 2>&1
    dumpsys SurfaceFlinger > "$I/dumpsys-sf-wrapped.txt" 2>&1
    input keyevent KEYCODE_WAKEUP; sleep 1
    touch "$GATE"; log "gate open for ${SF_SECONDS}s (max $SF_MAX_SUBMITS submits)"
    input swipe 540 1900 540 700 400; sleep 1
    input swipe 540 700 540 1900 400
    sleep "$SF_SECONDS"
    rm -f "$GATE"; log "gate closed; sf rd=$(stat -c %s "$OUT/sf-0001.rd" 2>/dev/null) bytes"
    service call SurfaceFlinger 1008 i32 0 > /dev/null 2>&1
  fi
  sf_restore; trap - EXIT INT TERM
fi

# GPU/graphics log tags only (no app/account data); DEBUG = native crash dumps
logcat -d -v threadtime -s SurfaceFlinger RenderEngine Adreno-GSL Adreno-EGL Adreno-ES20 Adreno-UTILS   libEGL libGLESv2 qdgralloc qdmetadata gralloc WRAP DEBUG ubwctest > "$I/logcat-gpu.txt" 2>&1

# ---------------- package ----------------
cd /data/local/tmp || exit 1
log "packing"
if tar -czf cap.tar.gz cap 2>/dev/null; then P=/data/local/tmp/cap.tar.gz
else tar -cf cap.tar cap; P=/data/local/tmp/cap.tar; fi
ls -la "$P" | tee -a "$LOG"
echo "pull with: adb pull $P"
