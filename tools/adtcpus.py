#!/usr/bin/env python3
"""CPU nodes of a lavender ADT for a 4 KiB-granule kernel (TOPAZ_4K: __ARM_AMP__, PLAN S2).

With __ARM_AMP__ the kernel types each cpu node by "cluster-type" ('P' / 'E', read as a number,
osfmk/arm64/machine_routines.c ml_parse_cpu_topology); mkadt.py writes 0 there, which an AMP kernel
cannot place (the 4K kernel stopped before its console, runs k4a / k4b). This marks the Gold cores
(MPIDR 0x100-0x103, cluster 0) 'P' and, with --silver, adds the four Silver cores (MPIDR 0x0-0x3,
cluster 1, own L2) as 'E'. The Gold core stays cpu0, the boot core.

usage: adtcpus.py IN.adt OUT.adt [--silver]
"""
import argparse
import struct

import adt

SILVER_MPIDR = (0x000, 0x001, 0x002, 0x003)
SILVER_HZ = 1843200000          # the Silver top clock (the shim leaves them at 1382 MHz)


def u32(v):
    return struct.pack("<I", v)


def put(node, key, value):
    """set a property in place (keeps the order: "name" first), or add it"""
    for i, (k, flag, _v) in enumerate(node.props):
        if k == key:
            node.props[i] = (k, flag, value)
            return
    node.props.append((key, 0, value))


def max_phandle(node):
    v = node.prop("AAPL,phandle")
    m = struct.unpack("<I", v)[0] if v and len(v) == 4 else 0
    for c in node.children:
        m = max(m, max_phandle(c))
    return m


ap = argparse.ArgumentParser()
ap.add_argument("inp")
ap.add_argument("out")
ap.add_argument("--silver", action="store_true")
a = ap.parse_args()

root, _ = adt.parse(open(a.inp, "rb").read())
cpus = root.child("cpus")
gold = [c for c in cpus.children if c.name.startswith("cpu")]
for c in gold:
    put(c, "cluster-type", u32(ord("P")))
    put(c, "cluster-id", u32(0))
if a.silver:
    ph = max_phandle(root)
    for i, mpidr in enumerate(SILVER_MPIDR):
        n = adt.Node()
        for key, flag, value in gold[0].props:
            n.props.append((key, flag, value))
        idx = len(gold) + i
        ph += 1
        put(n, "name", ("cpu%d" % idx).encode() + b"\0")
        put(n, "AAPL,phandle", u32(ph))
        put(n, "reg", u32(mpidr))
        put(n, "cpu-id", u32(idx))
        put(n, "cluster-id", u32(1))
        put(n, "cluster-type", u32(ord("E")))
        put(n, "die-cluster-id", u32(1))
        put(n, "cluster-core-id", u32(i))
        put(n, "l2-cache-id", u32(1))
        put(n, "state", b"stopped\0")
        put(n, "clock-frequency", u32(SILVER_HZ))
        # "compatible" stays the Gold node's: SweetCPU matches IONameMatch 'qcom,kryo470' (run k8a: without
        # it the Silver nubs never registered and the CPU start-up waited for them)
        cpus.children.append(n)
blob = adt.serialize(root)
open(a.out, "wb").write(blob)
print(f"{a.out}: {len(blob)} bytes, {len(cpus.children)} cpu nodes")
