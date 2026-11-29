#!/bin/bash
# PC-only self-test (WSL): patched libwrap (FAKE mode, host glibc) + kgsl-sim
# -> .rd -> Mesa cffdump (a5xx, gpu_id 512). Needs build.sh to have run.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
W=/root/lv-work/capture
T=$W/selftest; rm -rf "$T"; mkdir -p "$T"
L="$HERE/../libwrap"
# FAKE build of the *patched* wrap-syscall.c (upstream wrap-syscall-fake.c = these 2 lines)
printf '#define FAKE 1\n#include "wrap-syscall.c"\n' > "$T/wrap-syscall-fake.c"
printf 'int __android_log_print(int p, const char *t, const char *f, ...) { return 0; }\n' > "$T/logstub.c"
gcc -shared -fPIC -O1 -g -D_GNU_SOURCE -U_FORTIFY_SOURCE -I"$L/include" -I"$L" -w \
    -o "$T/libwrapfake-host.so" "$L/wrap-util.c" "$T/wrap-syscall-fake.c" "$T/logstub.c" -ldl -lpthread
gcc -O0 -U_FORTIFY_SOURCE -I"$L/include" -o "$T/kgsl-sim" "$HERE/kgsl-sim.c"
cd "$T"
TESTNAME=$T/sim TESTNUM=1 WRAP_GPU_ID=512 WRAP_GMEM_SIZE=0x100000 \
WRAP_LOG=$T/wrap.log WRAP_BUF_LEN_CUTOFF=0x100000 \
  LD_PRELOAD=$T/libwrapfake-host.so ./kgsl-sim
ls -la "$T"
CFF=$W/mesa-build/src/freedreno/decode/cffdump
$CFF --no-pager --no-color "$T/sim-0001.rd" > "$T/sim.txt"
grep -E 'gpu_id|RB_RENDER_CNTL|RB_MRT\[0\]\.BUF_INFO|RB_MRT_FLAG_BUFFER\[0\]|RB_RESOLVE_CNTL_3|RB_BLIT_FLAG_DST|RB_MODE_CNTL|TEX_CONST|STATE_BLOCK' "$T/sim.txt" | sort -u
echo "buffer sections in rd (2 MiB RT must be absent):"
grep -c 'not a wrapped alloc' "$T/wrap.log" | sed 's/^/  import-path log lines: /'
python3 - "$T/sim-0001.rd" <<'EOF'
import struct, sys
d = open(sys.argv[1], 'rb').read(); o = 0; sizes = []
while o + 16 <= len(d):
    _, _, t, sz = struct.unpack_from('<IIII', d, o); o += 16
    if t == 12: sizes.append(sz)
    o += sz
print('  RD_BUFFER_CONTENTS sizes:', [hex(s) for s in sizes])
sys.exit(1 if any(s > 0x100000 for s in sizes) else 0)
EOF
# gate: no gate file -> no cmdstream (type 6) / buffer (type 12) sections
TESTNAME=$T/gated TESTNUM=1 WRAP_GPU_ID=512 WRAP_GMEM_SIZE=0x100000 WRAP_QUIET=1 WRAP_GATE_FILE=$T/no-such-file LD_PRELOAD=$T/libwrapfake-host.so ./kgsl-sim > /dev/null
python3 - "$T/gated-0001.rd" <<'EOF'
import struct, sys
d = open(sys.argv[1], 'rb').read(); o = 0; types = []
while o + 16 <= len(d):
    _, _, t, sz = struct.unpack_from('<IIII', d, o); o += 16 + sz; types.append(t)
print('  gated rd section types:', sorted(set(types)))
sys.exit(1 if (6 in types or 12 in types) else 0)
EOF
echo SELFTEST_OK
