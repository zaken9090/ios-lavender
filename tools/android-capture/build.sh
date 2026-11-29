#!/bin/bash
# Build the Android capture kit (run in WSL):
#   bash build.sh [ndk|mesa|all]      (default: all)
# Work dir: /root/lv-work/capture (NDK, upstream sources, Mesa build).
# Outputs:  ./bin/libwrap.so  ./bin/ubwctest  ./bin/peek (static)   (arm64-v8a, API 29)
#           /root/lv-work/capture/mesa-build/src/freedreno/decode/{cffdump,crashdec,rddecompiler,...}
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
W=/root/lv-work/capture
NDKVER=r27c
NDK=$W/android-ndk-$NDKVER
MESA_TAG=mesa-25.0.7
FD_COMMIT=aa1e03a4f0881b9c3d02f23f080352419eccc9c9   # github.com/freedreno/freedreno (libwrap)
what=${1:-all}
mkdir -p "$W" "$HERE/bin"

if [ "$what" = ndk ] || [ "$what" = all ]; then
  if [ ! -x "$NDK/ndk-build" ]; then
    curl -sSL -o "$W/ndk.zip" https://dl.google.com/android/repository/android-ndk-$NDKVER-linux.zip
    (cd "$W" && unzip -q -o ndk.zip && rm ndk.zip)
  fi
  if [ ! -d "$W/freedreno" ]; then
    git clone -q https://github.com/freedreno/freedreno.git "$W/freedreno"
  fi
  git -C "$W/freedreno" checkout -q $FD_COMMIT
  CC=$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android29-clang
  STRIP=$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-strip

  # libwrap: pristine upstream copy -> patched -> built
  B=$W/libwrap-src; rm -rf "$B"; mkdir -p "$B/include"
  cp "$W"/freedreno/wrap/{wrap-syscall.c,wrap-util.c,wrap.h,list.h} "$B/"
  cp "$W"/freedreno/includes/{msm_kgsl.h,kgsl_drm.h,drm.h,android_pmem.h,z180.h} "$W/freedreno/util/redump.h" "$B/include/"
  python3 "$HERE/libwrap/patch-libwrap.py" "$B"
  # keep the reviewed copy in the repo in sync with what was built
  cp "$B"/*.c "$B"/*.h "$HERE/libwrap/"; cp "$B"/include/*.h "$HERE/libwrap/include/"
  $CC -shared -fPIC -O1 -g -DBIONIC -DBIONIC_IOCTL_NO_SIGNEDNESS_OVERLOAD \
      -U_FORTIFY_SOURCE -D_FORTIFY_SOURCE=0 -I"$B/include" -I"$B" \
      -Wall -Wno-unused-variable -Wno-unused-function -Wno-format \
      -Wno-initializer-overrides -Wno-pointer-to-int-cast -Wno-int-to-pointer-cast \
      -Wno-unused-but-set-variable -Wno-incompatible-library-redeclaration \
      -o "$HERE/bin/libwrap.so" "$B/wrap-util.c" "$B/wrap-syscall.c" -llog -ldl
  $STRIP --strip-debug "$HERE/bin/libwrap.so"

  # GLES test
  $CC -O2 -g -Wall -Wextra -Wno-unused-parameter -fPIE -pie \
      -o "$HERE/bin/ubwctest" "$HERE/gles-test/ubwctest.c" -lEGL -lGLESv3 -llog -ldl -lm
  $STRIP --strip-debug "$HERE/bin/ubwctest"

  # read-only /dev/mem register reader for system-capture.sh (static: no libs needed)
  $CC -static -O2 -Wall -Wextra -o "$HERE/bin/peek" "$HERE/peek/peek.c"
  $STRIP "$HERE/bin/peek"
  ls -la "$HERE/bin"
fi

if [ "$what" = mesa ] || [ "$what" = all ]; then
  # host deps (Ubuntu): meson ninja-build python3-mako python3-yaml python3-packaging
  #   pkg-config libdrm-dev liblua5.3-dev libarchive-dev zlib1g-dev libexpat1-dev libxml2-dev libelf-dev
  M=$W/$MESA_TAG
  if [ ! -d "$M" ]; then
    git clone -q --depth 1 -b $MESA_TAG https://gitlab.freedesktop.org/mesa/mesa.git "$M"
  fi
  # glibc >= 2.43 declares C23 once_flag/call_once in <stdlib.h>; same guard as Mesa main
  if ! grep -q __once_flag_defined "$M/src/c11/threads.h"; then
    python3 - "$M" <<'EOF'
import sys
m = sys.argv[1]
p = m + '/src/c11/threads.h'; s = open(p).read()
s = s.replace('typedef pthread_once_t  once_flag;\n#  define ONCE_FLAG_INIT PTHREAD_ONCE_INIT\n',
              '#ifndef __once_flag_defined\ntypedef pthread_once_t  once_flag;\n#  define ONCE_FLAG_INIT PTHREAD_ONCE_INIT\n#endif\n', 1)
open(p, 'w').write(s)
p = m + '/src/c11/impl/threads_posix.c'; s = open(p).read()
i = s.index('void\ncall_once(once_flag *flag'); j = s.index('}\n', i) + 2
s = s[:i] + '#ifndef __once_flag_defined\n' + s[i:j] + '#endif\n' + s[j:]
open(p, 'w').write(s)
EOF
  fi
  if [ ! -f "$W/mesa-build/build.ninja" ]; then
    meson setup "$W/mesa-build" "$M" -Dbuildtype=debugoptimized \
      -Dgallium-drivers= -Dvulkan-drivers= -Dplatforms= -Dglx=disabled -Degl=disabled \
      -Dgles1=disabled -Dgles2=disabled -Dopengl=false -Dllvm=disabled -Dshared-glapi=disabled \
      -Dgbm=disabled -Dtools=freedreno -Dfreedreno-kmds=kgsl,msm
  fi
  ninja -C "$W/mesa-build" src/freedreno/decode/cffdump src/freedreno/decode/crashdec \
        src/freedreno/decode/rddecompiler src/freedreno/decode/pgmdump2
  ls -la "$W/mesa-build/src/freedreno/decode/" | grep -E 'cffdump|crashdec|rddecompiler|pgmdump'
fi
