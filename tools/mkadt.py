#!/usr/bin/env python3
"""Build the Apple Device Tree the patched XNU boots with on lavender.

The kernel runs an iPhone X (D22AP) user space, so the identity is the iPhone's; every hardware
value is the Redmi Note 7's (docs/HARDWARE.md). Node and property names such as `sweet-fbcon`,
`sweet-io`, `qcom,kryo470` are the ones the base patch series (MakrSas/ios-topaz) matches on.

usage: mkadt.py OUT.adt [--dump] [--product D22AP.adt] [--baseband D22AP.adt] [--haptics D22AP.adt]
  --product   copy /product from a real iPhone X device tree (Apple file, not in this repository);
              needed by user space later, not by the kernel
"""
import argparse
import hashlib
import os
import struct

import adt

# RAM handed to the kernel: the upper bank, above every reserved region (all are below 0xa0400000).
# ABL reports 0x100000000 + ~0x7e4c0000; rounded down to a 32 MB block.
# 2026-11-29 (runs ra2, ra3): from the end of the modem pool on through the upper bank: 2.44 GB, was
# 1.97 GB from 0x100000000. Since xnu 1189 (run pm1) the GPU pool reaches from 0xa1000000 up to this base
# (640 MB here; its peak in use was ~360 MB) and the modem pool sits in stock low RAM (0x96000000):
# 2.81 GB. Since xnu 1197 the GPU maps iOS's own pages through its SMMU by default and the pool holds only
# the window server's screens (peak ~81 MB): pool 128 MB (64 MB chunks; the base is a 32 MB block), 3.31 GB
# for iOS. Kernels before 1197, or gpu_identity=1, need the 0xca000000 layout (*-2.81g.adt).
# 2026-12-13 (runs cf1213e/f): the camera's surfaces (preview 1504x1128 x ~20, stills, metadata) and the raw buffers
# took the 128 MB pool to 125 MB; surfaces that no longer fit came from iOS's RAM, where the GPU does not read
# them (black preview). Pool 256 MB (base 0xb2000000), 3.19 GB for iOS.
# 2026-12-19 (xnu 1518): pool 288 MB + 16 MB for the 12 megapixel frame (base 0xb4000000), 3.16 GB for iOS.
PHYS_BASE, MEM_SIZE = 0xB4000000, 0x17E000000 - 0xB4000000
SOC_BASE = 0x01000000           # /arm-io children are relative to this; must not be 0
GICD, GICD_SIZE = 0x17A00000, 0x10000
GICR, GICR_SIZE = 0x17B00000, 0x100000
VTIMER_INTID = 19
TIMEBASE = 19200000
FB, FB_W, FB_H, FB_STRIDE = 0x9D400000, 1080, 2340, 1080 * 4
FB_SIZE = (FB_STRIDE * FB_H + 0x3FFF) & ~0x3FFF
EMMC, EMMC_CQ = 0x0C0C4000, 0x0C0C5000          # sdhc_1: hc_mem, cmdq_mem
GOLD_MPIDR = (0x100, 0x101, 0x102, 0x103)       # the only cores with a 16K granule
GOLD_HZ = 2208000000
# The Silver (A53) cluster: E cores (cluster-type 'E'). In by default since 2026-11-30 (TOPAZ_MIXED kernel, cpus=8:
# Silver on the 4 KiB kernel mirror, docs/MIXED-GRANULE.md 13-14); --gold-only for the plain 16K kernel (cpus=4).
SILVER_MPIDR = (0x000, 0x001, 0x002, 0x003)
SILVER_HZ = 1747200000                          # xnu 1202 sets them to 1747.2 MHz
ECID = 0x4C4156454E000001                        # synthetic ("LAVEN" + 1), not the phone's


def u32(*v):
    return struct.pack("<%dI" % len(v), *v)


def u64(*v):
    return struct.pack("<%dQ" % len(v), *v)


def cstr(*strings):
    return b"".join(s.encode() + b"\0" for s in strings)


def build(product_path=None, seed=None, baseband_path=None, wlan_path=None, bt_path=None, gold_only=False, mix_b=False,
          haptics_path=None):
    counter = iter(range(1, 1000))

    def node(name, props=(), children=()):
        return adt.Node(name, [("AAPL,phandle", u32(next(counter)))] + list(props), children)

    chosen = node("chosen", [
        ("dram-base", u64(PHYS_BASE)),
        ("dram-size", u64(MEM_SIZE)),
        ("random-seed", seed if seed is not None else os.urandom(64)),
        ("debug-enabled", u32(1)),
        ("firmware-version", cstr("lavender-shim")),
        ("system-firmware-version", cstr("lavender-shim")),
        ("boot-manifest-hash", hashlib.sha384(b"lavender boot manifest").digest()),
        ("crypto-hash-method", cstr("sha2-384")),
        ("display-scale", u32(3)),
        ("unique-chip-id", u64(ECID)),
        ("chip-id", u32(0x8015)),                       # A11, what the iPhone X user space expects
        ("certificate-production-status", u32(0)),
        ("effective-production-status-ap", u32(0)),
        ("certificate-security-mode", u32(1)),
        ("effective-security-mode-sep", u32(1)),
    ], [
        node("memory-map"),
        node("asmb", [("lp-sip0", u64(0x6F)), ("lp-sip1", u32(1))]),    # relaxed SIP, unsealed root
    ])

    # cluster-type: 'P' Gold, 'E' Silver (an AMP kernel places each core by it); the Silver nodes keep the
    # Gold nodes' compatible: SweetCPU matches 'qcom,kryo470'. Gold stays cpu0, the core the shim boots on.
    # (mpidr, cluster-id, cluster-type, clock, l2-cache-id)
    cores = [(m, 0, ord("P"), GOLD_HZ, 0) for m in GOLD_MPIDR]
    if mix_b:
        # mixed-granule phase B (TOPAZ_MIXED kernel, xnu 1208, docs/MIXED-GRANULE.md 7): the last Gold core is a
        # cluster of its own, 'E', so that cpu3 can run in 4 KiB mode on the kernel mirror (lv_mix=2
        # lv_mix_4k_cpus=0x8). Physically still a Gold core: same L2, same clock.
        cores[3] = (GOLD_MPIDR[3], 1, ord("E"), GOLD_HZ, 0)
    if not gold_only:
        cores += [(m, 1, ord("E"), SILVER_HZ, 1) for m in SILVER_MPIDR]
    cpus = node("cpus", [("#address-cells", u32(1)), ("#size-cells", u32(0))], [
        node(f"cpu{i}", [
            ("device_type", cstr("cpu")),
            ("compatible", cstr("qcom,kryo260", "qcom,kryo470", "ARM,v8")),
            ("reg", u32(mpidr)),
            ("cpu-id", u32(i)),
            ("cluster-id", u32(cl)),
            ("cluster-type", u32(ctype)),
            ("die-cluster-id", u32(cl)),
            ("cluster-core-id", u32(i % 4)),
            ("l2-cache-id", u32(l2)),
            ("l3-cache-id", u32(0)),
            ("state", cstr("running" if i == 0 else "stopped")),
            ("timebase-frequency", u32(TIMEBASE)),
            ("clock-frequency", u32(hz)),
            ("bus-frequency", u32(100000000)),
            ("memory-frequency", u32(1804800000)),
            ("peripheral-frequency", u32(TIMEBASE)),
            ("fixed-frequency", u32(TIMEBASE)),
        ]) for i, (mpidr, cl, ctype, hz, l2) in enumerate(cores)])

    arm_io = node("arm-io", [
        ("device_type", cstr("sweet-io")),
        ("compatible", cstr("sweet-io", "arm-io")),
        ("#address-cells", u32(2)),
        ("#size-cells", u32(2)),
        ("ranges", u64(0, SOC_BASE, 0x100000000 - SOC_BASE)),
    ], [
        node("gic", [
            ("compatible", cstr("arm,gic-v3")),
            ("interrupt-controller", b""),
            ("virtual-timer-intid", u32(VTIMER_INTID)),
            ("reg", u64(GICD - SOC_BASE, GICD_SIZE, GICR - SOC_BASE, GICR_SIZE)),
        ]),
        node("wdt", [("no-pmu", u32(1))]),
        node("disp0", [
            ("device_type", cstr("display-subsystem")),
            ("compatible", cstr("sweet,display")),
            ("canvas-width", u32(1125)),            # the iPhone X canvas user space draws
            ("canvas-height", u32(2436)),
        ]),
    ])

    fbcon = node("sweet-fbcon", [
        ("reg", u64(FB, FB_SIZE)),
        ("width", u32(FB_W)),
        ("height", u32(FB_H)),
        ("stride", u32(FB_STRIDE)),
    ])
    # Root storage (xnu patch 1002): the eMMC host, absolute addresses: hc_mem (SDHCI), cmdq_mem.
    # The node name is the base series' (its driver was for UFS).
    storage = node("sweet-ufs", [
        ("compatible", cstr("qcom,sdhci-msm-v5")),
        ("reg", u64(EMMC, 0x1000, EMMC_CQ, 0x1000)),
    ])
    defaults = node("defaults", [("no-effaceable-storage", u32(1))])
    buttons = node("buttons", [
        ("button-names", cstr("volup", "voldown", "hold")),
        ("home-button-type", u32(2)),
        ("opposed-power-vol-buttons", u32(1)),
    ])

    extra = []
    if product_path:
        real, _ = adt.parse(open(product_path, "rb").read())
        src = real.child("product")
        props = [(k, cstr("sRGB") if k == "artwork-display-gamut" else v)
                 for k, flag, v in src.props if not flag and k not in ("name", "AAPL,phandle")]
        extra.append(node("product", props))
    if wlan_path:
        # arm-io/wlan as on the iPhone X: launchd starts wifid only when the device tree has a node
        # named "wlan" (or "marconi-wifi"). Its wlan.* / bcom.* tunables are kept; not copied: the
        # iPhone's MAC address, its GPIO/PMU functions, interrupts, phandles, syscfg pointers.
        real, _ = adt.parse(open(wlan_path, "rb").read())
        src = None
        for c in real.child("arm-io").children:
            for g in c.children:
                if g.name == "wlan" and g.prop("compatible") and b"uart" in g.prop("compatible"):
                    src = g
        drop = ("name", "AAPL,phandle", "local-mac-address", "interrupts", "interrupt-parent", "audio-protection-driver",
                "wifi-antenna-sku-info", "wifi-calibration-msf")
        props = [(k, v) for k, flag, v in src.props if not flag and k not in drop and not k.startswith("function-")]
        arm_io.children.append(node("wlan", props))
    if bt_path:
        # arm-io/uart1/bluetooth as on the iPhone X: bluetoothd reads local-mac-address (the kernel
        # puts the address from the modem's NV 447 there; a zero placeholder until then),
        # transport-encoding/-speed, vendor/product id, coex. Not copied: the iPhone's address, its
        # GPIO/PMU functions, phandles, syscfg calibration pointers.
        real, _ = adt.parse(open(bt_path, "rb").read())
        src = real.child("arm-io").child("uart1").child("bluetooth")
        drop = ("name", "AAPL,phandle", "local-mac-address")
        props = [(k, v) for k, flag, v in src.props if not flag and k not in drop and not k.startswith("function-")]
        props.append(("local-mac-address", bytes(6)))
        arm_io.children.append(node("uart1", [("compatible", cstr("uart-1,lavender")), ("device_type", cstr("uart"))],
                                    [node("bluetooth", props)]))
    if haptics_path:
        # haptics as on the iPhone X (xnu 1223 "Actuator"): /product/haptics (closed-loop, 3rd-party haptics) and
        # arm-io/haptics-support-interface. mediaserverd's system-sound server said "Device will not vibe as vibrator
        # is not initialized" without them. Not copied: syscfg calibration placeholders (TCal, PSCl), phandles.
        real, _ = adt.parse(open(haptics_path, "rb").read())
        drop = ("name", "AAPL,phandle")
        hp = real.child("product").child("haptics")
        hs = real.child("arm-io").child("haptics-support-interface")
        hprops = [(k, v) for k, flag, v in hp.props if not flag and k not in drop]
        sprops = [(k, v) for k, flag, v in hs.props if not flag and k not in drop]
        arm_io.children.append(node("haptics-support-interface", sprops))
        for e in extra:
            if e.name == "product":
                e.children.append(node("haptics", hprops))
                break
        else:
            extra.append(node("product", [], [node("haptics", hprops)]))
    if baseband_path:
        # /baseband as on the Qualcomm iPhone X: launchd then loads the cellular CommCenter job and
        # libTelephonyBaseband finds its "config" timings. No function-* (they point at Apple GPIO/PMU
        # nodes), no interrupts; device-imei stays the zero placeholder iBoot would fill.
        real, _ = adt.parse(open(baseband_path, "rb").read())
        src = real.child("baseband")
        keep = ("device_type", "compatible", "config", "class", "imeisv", "device-imei", "region-sku")
        extra.append(node("baseband", [(k, v) for k, flag, v in src.props if k in keep]))

    return node("device-tree", [
        ("compatible", cstr("D22AP", "iPhone10,3", "xiaomi,lavender", "xiaomi,sweet", "qcom,sdm660", "AppleARM")),
        ("model", cstr("iPhone10,3")),
        ("target-type", cstr("D22")),
        ("target-sub-type", cstr("D22AP")),
        ("manufacturer", cstr("Apple Inc.")),
        ("#address-cells", u32(2)),
        ("#size-cells", u32(2)),
    ], [chosen, defaults, cpus, arm_io, fbcon, storage, buttons] + extra)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--dump", action="store_true")
    ap.add_argument("--product")
    ap.add_argument("--baseband", help="real iPhone X device tree to copy /baseband from")
    ap.add_argument("--wlan", help="real iPhone X device tree to copy arm-io/.../wlan from")
    ap.add_argument("--bt", help="real iPhone X device tree to copy arm-io/uart1/bluetooth from")
    ap.add_argument("--haptics", help="real iPhone X device tree to copy /product/haptics and arm-io/haptics-support-interface from")
    ap.add_argument("--gold-only", action="store_true", help="only the four Gold cores (plain 16K kernel, cpus=4)")
    ap.add_argument("--all8", action="store_true", help="the four Silver cores too (the default since 2026-11-30: TOPAZ_MIXED kernel, cpus=8)")
    ap.add_argument("--mix-b", action="store_true",
                    help="mixed-granule phase B: Gold cpu3 (MPIDR 0x103) as its own 'E' cluster (TOPAZ_MIXED kernel, cpus=4)")
    a = ap.parse_args()
    if a.mix_b and a.all8:
        ap.error("--mix-b is the four Gold cores only")
    blob = adt.serialize(build(a.product, baseband_path=a.baseband, wlan_path=a.wlan, bt_path=a.bt, gold_only=a.gold_only or a.mix_b,
                               mix_b=a.mix_b, haptics_path=a.haptics))
    open(a.out, "wb").write(blob)
    if a.dump:
        adt.dump(adt.parse(blob)[0])
    print(f"{a.out}: {len(blob)} bytes")
