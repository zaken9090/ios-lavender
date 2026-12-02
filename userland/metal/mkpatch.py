#!/usr/bin/env python3
"""lavender METAL-PLAN stage 3: the Mesa patch that builds lvmtl.c (+ lvmtl.h, lvlower.c) into libOSMesa.8.dylib.

usage: mkpatch.py > work/mesa/osmesa-zlvmetal.patch   (named to apply after the base's osmesa patches)
"""
import os

here = os.path.dirname(os.path.abspath(__file__))
out = []
for name in ("lvmtl.h", "lvmtl.c", "lvlower.c"):
    lines = open(os.path.join(here, name), newline="").read().replace("\r\n", "\n").split("\n")
    if lines[-1] == "":
        lines.pop()
    out.append("--- /dev/null")
    out.append(f"+++ b/src/gallium/targets/osmesa/{name}")
    out.append(f"@@ -0,0 +1,{len(lines)} @@")
    out += ["+" + l for l in lines]
out += """--- a/src/gallium/targets/osmesa/meson.build
+++ b/src/gallium/targets/osmesa/meson.build
@@ -25,11 +25,11 @@
 libosmesa = shared_library(
   osmesa_lib_name,
-  'osmesa_target.c',
+  'osmesa_target.c', 'lvmtl.c',
   gnu_symbol_visibility : 'hidden',
   link_args : [ld_args_gc_sections, osmesa_link_args],
   vs_module_defs : osmesa_def,
   include_directories : [
     inc_include, inc_src, inc_gallium, inc_gallium_aux, inc_gallium_winsys,
-    inc_gallium_drivers,
+    inc_gallium_drivers, inc_nir, inc_compiler,
   ],
   link_depends : osmesa_link_deps,
""".rstrip("\n").split("\n")
print("\n".join(out))
