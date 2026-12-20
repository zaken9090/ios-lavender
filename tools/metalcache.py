#!/usr/bin/env python3
"""lavender METAL-PLAN stage 3: the shader cache LVMetal reads at run time (built on the host, WSL).

Iridium (darlinghq/indium, needs libLLVM) cannot run on the phone, so each metallib is translated here:
  mtl2spv lib.metallib -> lib.spv + lib.spv.json (per function: bindings, embedded samplers)
  spv2ir3 lib.spv <function> v|f -o f.nir   (userland/metal/spv2ir3: our a5xx lowering, serialized NIR)
and packed into one cache file. The metallibs are Apple's (from the restored root): the cache is local only, it
goes into the payload as LVMetal.cache (mkpayload.py --userland folder), never into the repo.

usage: metalcache.py OUT.cache --mtl2spv PATH --spv2ir3 PATH [--base OLD.cache] lib1.metallib [lib2.metallib[:fn1,fn2,...] ...]
  --base OLD.cache keeps an existing cache's functions and libraries and adds the new libraries' behind them (a
  name the old cache has stays the old one's)
  --drop fn1,fn2 (with --base) leaves functions of the base out, so that the libraries given make them again
  --renir [5,7] (with --base) makes the base's NIR again from its libraries' SPIR-V with the given spv2ir3 (a lowering
  fix: NIR made before it keeps the old code, for example fragment inputs read flat before 2026-12-13 evening)
  lib:fn1,fn2 translates only those functions of a library (big ones such as MPSImage have functions Iridium cannot
  take, and a whole-library translation stops at the first; IRIDIUM_ONLY, a local Iridium patch)
  --variants LIST --variant-lib name=lib.metallib[,...]: functions made for one set of function constants (the network
  kernels of MPSNeuralNetwork choose even their texture arguments by them; IRIDIUM_FC, a local Iridium patch). LIST has
  lines "function@index=value,index=value,..." as LVMetal prints them ("no variant ..."); each becomes a record
  "function#<FNV-1a of the text behind the @>" with its own SPIR-V. A line with the name alone: the function as it is, a
  kernel, also with its own SPIR-V (the table above has room for 16 libraries)
  --own DIR: kernels of our own (userland/metal/kernels, GLSL), NAME.comp taken in place of the variant NAME: for those
  that cannot run well on the A512 as they are. Bindings and buffers are the original's

Format (little endian), read by userland/metal/LVMetalGPU.m:
  header: char[8] "LVMC0003", u32 count, u32 nlibs
  16 x {u32 off; u32 size}   the libraries' SPIR-V (for run-time specialization: Metal function constants)
  count x record (RECORD bytes):
    char name[64]; u32 stage (0 vertex, 1 fragment); u32 nir_off; u32 nir_size;
    u8 nbuf, ntex, nsamp, nemb;
    i8 buf[16]            Metal buffer index of pointer slot i of the stage's UBO (constbuf 1)
    {i16 metal; u8 slot; u8 0} tex[64]   (slot | 0x80: a written texture, bound as an image; metal <= -2000: the
                          index is function constant -(metal + 2000), VideoToolbox's [[texture(expr)]];
                          -(4000 + n): colour attachment n read by the fragment function, [[color(n)]] as an input)
    {i16 metal (-1: embedded); u8 slot; u8 emb} samp[64]
    {u8 s, t, r, mag, min, mip, norm, compare, aniso, border, 0, 0; f32 lodmin, lodmax} emb[32]   (MTL enum values)
  (slots are Iridium's; LVMetal packs them at run time, see lvmtl_shader_spirv2)
    u32 lib                 its library's SPIR-V (index into the table); 0xffffffff: a variant, nir_off and nir_size
                            are its own SPIR-V
  then the NIR blobs (the constants' defaults) and the SPIR-V modules (4-byte aligned).
"""
import argparse
import concurrent.futures
import json
import os
import struct
import subprocess
import sys
import tempfile

ADDR = {"clamp-to-edge": 0, "mirror-clamp-to-edge": 1, "repeat": 2, "mirror-repeat": 3, "clamp-to-zero": 4,
        "clamp-to-border-color": 5}
FILT = {"nearest": 0, "linear": 1}
MIP = {"none": 0, "nearest": 1, "linear": 2}
CMP = {"none": 0, "never": 0, "less": 1, "equal": 2, "less-equal": 3, "greater": 4, "not-equal": 5,
       "greater-equal": 6, "always": 7}
BORDER = {"transparent-black": 0, "opaque-black": 1, "opaque-white": 2}
HEAD = struct.Struct("<8sII")
LIBS = 16
VARIANT = 0xffffffff
FIXED = struct.Struct("<64sIIIBBBB")
NTEX, NSAMP, NEMB = 64, 64, 32
RECORD = FIXED.size + 16 + NTEX * 4 + NSAMP * 4 + NEMB * 20 + 4


def record(name, stage, off, size, info, lib):
    bufs, texs, samps = [], [], []
    for b in info["bindings"]:
        if b["type"] == "buffer":
            bufs.append(b["index"])
        elif b["type"] == "texture":
            # written textures (access::write / read_write) are images: slot | 0x80
            img = 0x80 if b.get("texture-access-type") in ("write", "read-write") else 0
            m = b["index"]
            m = m - (1 << 32) if m >= (1 << 31) else m  # (Iridium writes a function constant's index as -(2000 + n))
            texs.append((m, b["internal-index"] | img))
        elif b["type"] == "sampler":
            e = b.get("embedded-sampler-index", 0)  # (SIZE_MAX for a sampler argument)
            samps.append((b["index"], b["internal-index"], e if 0 <= e < NEMB else 0))
    embs = info.get("embedded-samplers", [])
    if len(bufs) > 16 or len(texs) > NTEX or len(samps) > NSAMP or len(embs) > NEMB:
        raise SystemExit(f"{name}: too many bindings")
    r = FIXED.pack(name.encode()[:63], stage, off, size, len(bufs), len(texs), len(samps), len(embs))
    r += bytes((x & 0xff) for x in bufs).ljust(16, b"\0")
    r += b"".join(struct.pack("<hBB", m, s, 0) for m, s in texs).ljust(NTEX * 4, b"\0")
    r += b"".join(struct.pack("<hBB", m, s, e) for m, s, e in samps).ljust(NSAMP * 4, b"\0")
    for e in embs:
        # ("undefined": a coordinate the sampler is never used with, VideoToolbox's 2D samplers' depth)
        r += struct.pack("<12Bff", ADDR.get(e["width-address-mode"], 0), ADDR.get(e["height-address-mode"], 0),
                         ADDR.get(e["depth-address-mode"], 0), FILT.get(e["magnification-filter"], 0),
                         FILT.get(e["minification-filter"], 0), MIP.get(e["mipmap-filter"], 0),
                         int(e["uses-normalized-coordinates"]), CMP.get(e["compare-function"], 0),
                         int(e["anisotropy-level"]), BORDER.get(e["border-color"], 0), 0, 0,
                         float(e["lod-min"]), float(e["lod-max"]))
    r = r.ljust(RECORD - 4, b"\0") + struct.pack("<I", lib)
    assert len(r) == RECORD
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--mtl2spv", required=True)
    ap.add_argument("--spv2ir3", required=True)
    ap.add_argument("--base")
    ap.add_argument("--renir", nargs="?", const="all", help="all, or library indexes and function names: 5,DenoiseChroma_frag")
    ap.add_argument("--drop", default="", help="functions of the base left out (to be made again from their library)")
    ap.add_argument("--variants", help="file of function@index=value,... lines")
    ap.add_argument("--own", help="directory of kernels of our own (NAME.comp, GLSL) taken in place of the variant NAME")
    ap.add_argument("--glslang", default="glslangValidator")
    ap.add_argument("--variant-lib", action="append", default=[], help="metallib the variants' functions are looked for in")
    ap.add_argument("libs", nargs="*")
    a = ap.parse_args()
    funcs, fails, spvs = [], [], []
    old = []        # (record bytes, NIR blob) of the base cache, as they are
    if a.base:
        d = open(a.base, "rb").read()
        magic, count, nlibs = HEAD.unpack_from(d, 0)
        if magic != b"LVMC0003":
            raise SystemExit(f"{a.base}: not an LVMC0003 cache")
        for i in range(nlibs):
            o, n = struct.unpack_from("<II", d, HEAD.size + 8 * i)
            spvs.append(d[o:o + n])
        for i in range(count):
            r = d[HEAD.size + 8 * LIBS + RECORD * i:][:RECORD]
            name, _, o, n = struct.unpack_from("<64sIII", r, 0)
            if name.split(b"\0")[0].decode() not in a.drop.split(","):
                old.append((r, d[o:o + n]))
    with tempfile.TemporaryDirectory() as tmp:
        if a.renir:
            redone, kept = 0, []
            for i, (r, nir) in enumerate(old):
                name = r[:64].split(b"\0")[0].decode()
                stage, lib = struct.unpack_from("<I", r, 64)[0], struct.unpack_from("<I", r, RECORD - 4)[0]
                if lib == VARIANT:
                    continue
                if a.renir != "all" and str(lib) not in a.renir.split(",") and name not in a.renir.split(","):
                    continue
                spv = os.path.join(tmp, f"b{lib}.spv")
                if not os.path.exists(spv):
                    open(spv, "wb").write(spvs[lib])
                out = os.path.join(tmp, "re.nir")
                if os.path.exists(out):
                    os.remove(out)
                q = subprocess.run([a.spv2ir3, spv, name, "vfk"[stage], "-o", out], capture_output=True, text=True)
                if q.returncode or not os.path.exists(out):
                    kept.append(name)
                    continue
                old[i] = (r, open(out, "rb").read())
                redone += 1
            print(f"renir {a.renir}: {redone} made again, {len(kept)} failed (kept as they were): {kept[:20]}")
        for li, lib in enumerate(a.libs):
            spv = os.path.join(tmp, f"l{li}.spv")
            env = dict(os.environ)
            if ":" in lib:
                lib, only = lib.split(":", 1)
                env["IRIDIUM_ONLY"] = only
            r = subprocess.run([a.mtl2spv, lib, spv], capture_output=True, text=True, env=env)
            if r.returncode:
                fails.append(f"{lib}: mtl2spv: {(r.stderr or r.stdout).strip()[-200:]}")
                continue
            infos = json.load(open(spv + ".json"))["function-infos"]
            if len(spvs) == LIBS:
                raise SystemExit("too many libraries")
            spvs.append(open(spv, "rb").read())
            for key, info in infos.items():
                kind, name = key.split("@", 1)
                if kind not in "vfk":
                    fails.append(f"{name}: kind {kind} (kernels later)")
                    continue
                nir = os.path.join(tmp, f"f{len(funcs)}.nir")
                r = subprocess.run([a.spv2ir3, spv, name, kind, "-o", nir], capture_output=True, text=True)
                if r.returncode or not os.path.exists(nir):
                    fails.append(f"{name}: spv2ir3: {r.stderr.strip().splitlines()[-1:] if r.stderr else r.returncode}")
                    continue
                funcs.append((name, "vfk".index(kind), open(nir, "rb").read(), info, len(spvs) - 1))
        if a.variants:
            have = {r[:64].split(b"\0")[0].decode() for r, _ in old}
            libs = [(p, open(p, "rb").read()) for p in a.variant_lib]
            jobs = []
            for line in dict.fromkeys(open(a.variants).read().split()):
                name, _, text = line.partition("@")
                h = 2166136261
                for c in text.encode():
                    h = (h ^ c) * 16777619 & 0xffffffff
                key = f"{name}#{h:08x}" if text else name
                lib = next((p for p, d in libs if b"NAME" + struct.pack("<H", len(name) + 1) + name.encode() + b"\0" in d), None)
                if len(key) > 63 or lib is None:
                    fails.append(f"{line}: {'name too long' if lib else 'in none of the libraries'}")
                elif key not in have:
                    jobs.append((key, name, text, lib))

            def variant(job):
                key, name, text, lib = job
                spv = os.path.join(tmp, key.replace("#", "_") + ".spv")
                env = dict(os.environ, IRIDIUM_ONLY=name, **({"IRIDIUM_FC": text} if text else {}))
                r = subprocess.run([a.mtl2spv, lib, spv], capture_output=True, text=True, env=env)
                if r.returncode:
                    return f"{name}@{text}: mtl2spv: {(r.stderr or r.stdout).strip()[-200:]}"
                own = os.path.join(a.own or "", key + ".comp")
                if a.own and os.path.exists(own):   # (the bindings stay the original's)
                    r = subprocess.run([a.glslang, "-V", "--target-env", "vulkan1.2", "-e", name, "--source-entrypoint", "main",
                                        own, "-o", spv], capture_output=True, text=True)
                    if r.returncode:
                        return f"{own}: {(r.stderr or r.stdout).strip()[-300:]}"
                    print(f"{key}: our own ({own})")
                r = subprocess.run([a.spv2ir3, spv, name, "k", "-o", spv + ".nir"], capture_output=True, text=True)
                if r.returncode:
                    return f"{name}@{text}: spv2ir3: {(r.stderr or r.stdout).strip()[-200:]}"
                return key, 2, open(spv, "rb").read(), json.load(open(spv + ".json"))["function-infos"]["k@" + name], VARIANT
            with concurrent.futures.ThreadPoolExecutor(6) as pool:
                for job in pool.map(variant, jobs):
                    (fails if isinstance(job, str) else funcs).append(job)
    names = [f[0] for f in funcs]
    dups = {n for n in names if names.count(n) > 1}
    if dups:
        print("duplicate names (first kept):", sorted(dups))
    oldnames = {(r[:64].split(b"\0")[0].decode(), struct.unpack_from("<I", r, 64)[0]) for r, _ in old}
    dropped = [f[0] for f in funcs if (f[0], f[1]) in oldnames]
    if dropped:
        print("already in the base cache (the base's kept):", sorted(dropped))
    funcs = [f for f in funcs if (f[0], f[1]) not in oldnames]
    off = HEAD.size + 8 * LIBS + RECORD * (len(old) + len(funcs))
    recs, blobs = b"", b""
    for r, nir in old:
        # (the size too: --renir makes a blob of another length; a cut one made Mesa write past its index table)
        recs += r[:68] + struct.pack("<II", off + len(blobs), len(nir)) + r[76:]
        blobs += nir + b"\0" * (-len(nir) % 4)
    for name, stage, nir, info, lib in funcs:
        recs += record(name, stage, off + len(blobs), len(nir), info, lib)
        blobs += nir + b"\0" * (-len(nir) % 4)
    table = b""
    for spvdata in spvs:
        table += struct.pack("<II", off + len(blobs), len(spvdata))
        blobs += spvdata + b"\0" * (-len(spvdata) % 4)
    table = table.ljust(8 * LIBS, b"\0")
    open(a.out, "wb").write(HEAD.pack(b"LVMC0003", len(old) + len(funcs), len(spvs)) + table + recs + blobs)
    print(f"{a.out}: {len(old) + len(funcs)} functions ({len(old)} of the base), {os.path.getsize(a.out)} bytes; "
          f"{len(fails)} not translated")
    for f in fails:
        print("  ", f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
