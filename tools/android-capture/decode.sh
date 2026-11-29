#!/bin/bash
# PC side (WSL): decode libwrap .rd captures from the a512 (gpu_id 512) with Mesa cffdump.
#   bash decode.sh <capture-dir-or-.rd> [...]
# For every X.rd writes next to it:
#   X.txt       full cffdump decode (register names, packets, "cmd:" markers)
#   X.ubwc.txt  UBWC digest: markers, writes/values of flag-related registers,
#               CP_LOAD_STATE4 texture descriptors (A5XX_TEX_CONST, FLAG bit = dword 3)
#   X.query.txt per-draw values of the UBWC registers (--query-delta)
set -euo pipefail
CFF=${CFF:-/root/lv-work/capture/mesa-build/src/freedreno/decode/cffdump}
REGS='RB_MRT_FLAG_BUFFER|RB_RENDER_CNTL|RB_BLIT_FLAG_DST|RB_RESOLVE_CNTL_[123]|RB_BLIT_CNTL|RB_BLIT_DST|RB_MRT\[[0-7]\]\.(BUF_INFO|BASE|PITCH)|RB_DEPTH_FLAG_BUFFER|RB_2D_(SRC|DST)_FLAGS|RB_2D_(SRC|DST)_INFO|TPL1_MODE_CNTL|RB_MODE_CNTL|UCHE_MODE_CNTL|RB_DBG_ECO_CNTL|RB_CLEAR_CNTL'
QUERY=(RB_RENDER_CNTL 'RB_MRT[0].BUF_INFO' 'RB_MRT[0].BASE_LO' 'RB_MRT_FLAG_BUFFER[0].ADDR_LO'
       'RB_MRT_FLAG_BUFFER[0].PITCH' 'RB_MRT_FLAG_BUFFER[0].ARRAY_PITCH' RB_DEPTH_FLAG_BUFFER_BASE_LO
       RB_BLIT_FLAG_DST_LO RB_BLIT_FLAG_DST_PITCH RB_RESOLVE_CNTL_3 RB_BLIT_CNTL)

files=()
for a in "$@"; do
  if [ -d "$a" ]; then while IFS= read -r f; do files+=("$f"); done < <(find "$a" -name '*.rd' | sort)
  else files+=("$a"); fi
done
[ ${#files[@]} -gt 0 ] || { echo "usage: $0 <dir|file.rd>..."; exit 1; }

for rd in "${files[@]}"; do
  b=${rd%.rd}
  echo "== $rd ($(stat -c %s "$rd") bytes)"
  "$CFF" --no-pager --no-color "$rd" > "$b.txt" 2> "$b.err" || echo "   cffdump exit $? (see $b.err)"
  q=(); for r in "${QUERY[@]}"; do q+=(-q "$r"); done
  "$CFF" --no-pager --no-color --query-delta "${q[@]}" "$rd" > "$b.query.txt" 2>/dev/null || true
  {
    echo "### gpu id / markers"
    grep -E '^(gpu_id|test:|cmd:)' "$b.txt" | head -200 || true
    echo; echo "### UBWC register writes/values (count, line)"
    grep -E "^[[:space:]]*(!?\+?[[:space:]]*[0-9a-f]{8}[[:space:]]+)?($REGS)" "$b.txt" | sed 's/^[[:space:]]*//' | sort | uniq -c | sort -rn | head -200 || true
    echo; echo "### texture descriptors (CP_LOAD_STATE4 SB4_*_TEX + ST4_CONSTANTS, 12 dwords/unit; dword3 FLAG, dwords 6-11 unknown)"
    awk '
      /STATE_BLOCK = SB4_[A-Z]+_TEX/ { hdr=$0; getline; if ($0 ~ /ST4_CONSTANTS/) { n=0;
          if (match(hdr, /NUM_UNIT = [0-9]+/)) n=substr(hdr, RSTART+11, RLENGTH-11)+0;
          print hdr; print $0; for (i = 0; i < 1 + 12*n; i++) { if (getline > 0) print } print "--" } }
    ' "$b.txt" | head -400
  } > "$b.ubwc.txt"
  echo "   -> $b.txt  $b.ubwc.txt  $b.query.txt"
  grep -c 'FLAG_MRTS = 0x[1-9a-f]' "$b.txt" | sed 's/^/   RB_RENDER_CNTL with FLAG_MRTS!=0: /' || true
  grep -c '| FLAG }' "$b.txt" | sed 's/^/   TEX_CONST dwords with FLAG bit: /' || true
done
