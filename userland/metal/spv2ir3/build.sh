#!/bin/sh
# lavender METAL-PLAN stage 3: build spv2ir3 (offline SPIR-V -> ir3 a512) against a Mesa 25.0.x tree.
# usage: MESA_SRC=/path/mesa-25.0.7 MESA_BUILD=/path/build sh build.sh   (the build tree must have built
# libvtn, libnir, libfreedreno_ir3 etc., e.g. our freedreno gallium build)
set -e
M=${MESA_SRC:?}; B=${MESA_BUILD:?}; D=$(cd "$(dirname "$0")" && pwd)
INC=""
for d in src/freedreno/ir3 src/freedreno src/freedreno/common include src src/compiler/nir src/compiler src/util/format \
         src/compiler/spirv src/freedreno/registers src/freedreno/registers/adreno src/compiler/isaspec src/freedreno/isa; do
  INC="$INC -I$B/$d -I$M/$d"
done
gcc -std=c11 -D_GNU_SOURCE -DHAVE_PTHREAD -DHAVE_SECURE_GETENV -DHAVE_STRTOK_R -DHAVE_POSIX_MEMALIGN -DHAVE_ENDIAN_H \
    -DHAVE_STRUCT_TIMESPEC -DMESA_DEBUG=1 -DHAVE___BUILTIN_CLZ -DHAVE___BUILTIN_FFS -DHAVE___BUILTIN_POPCOUNT \
    -DHAVE___BUILTIN_EXPECT -DHAVE_FUNC_ATTRIBUTE_PACKED -DUSE_GCC_ATOMIC_BUILTINS -g -O1 $INC -c "$D/spv2ir3.c" -o "$D/spv2ir3.o"
L() { find "$B/src" -name "$1" | head -1; }
LIBS=""
for l in libvtn.a libfreedreno_ir3.a libir3decode.a libir3encode.a libfreedreno_common.a libnir.a libcompiler.a \
         libisaspec.a libmesa_util.a libmesa_util_c11.a libmesa_util_sse41.a libblake3.a; do LIBS="$LIBS $(L $l)"; done
g++ -o "$D/spv2ir3" "$D/spv2ir3.o" -Wl,--start-group $LIBS -Wl,--end-group -lz -lzstd -lpthread -ldl -lm -lexpat
rm -f "$D/spv2ir3.o"
