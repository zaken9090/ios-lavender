#!/usr/bin/env python3
"""Direct USB file service client and unencrypted .ipa/.app uploader (xnu patch 1624).

Talks to TCP port 7000 inside the kernel USB multiplexer (lv_usb_mux=1) through tools/lvmux.py,
bypassing lockdownd. Supports ping, mkdir, put, get, rm, stat, and install for unencrypted
developer .app bundles or .ipa archives.

usage:
  lvfs.py ping
  lvfs.py mkdir /var/tmp/test
  lvfs.py put local.bin /var/tmp/remote.bin [--mode 0644]
  lvfs.py get /var/tmp/remote.bin local.bin
  lvfs.py stat /var/tmp/remote.bin
  lvfs.py rm /var/tmp/remote.bin
  lvfs.py install path/to/App.ipa [--dest /Applications]
"""
import argparse
import os
import pathlib
import plistlib
import struct
import sys
import time
import zipfile

import lvmux
import usblog

FS_PORT = 7000
OP_PING = 1
OP_MKDIR = 2
OP_PUT = 3
OP_GET = 4
OP_UNLINK = 5
OP_STAT = 6


class FSClient:
    def __init__(self, mux):
        self.conn = mux.connect(FS_PORT)

    def close(self):
        self.conn.close()

    def _req(self, op, path="", mode=0, extra_bytes=b"", timeout=15):
        pb = path.encode("utf-8") if path else b""
        hdr = struct.pack(">BBHH", op, 0, mode, len(pb)) + b"\x00\x00"
        self.conn.send(hdr + extra_bytes + pb)
        resp = self.conn.recv_exact(5, timeout=timeout)
        status, val = struct.unpack(">BI", resp)
        return status, val

    def ping(self):
        status, val = self._req(OP_PING)
        if status != 0 or val != 0x4C564653:
            raise RuntimeError(f"ping failed: status={status} val={val:#x}")
        return True

    def mkdir(self, path, mode=0o755):
        status, _ = self._req(OP_MKDIR, path=path, mode=mode)
        if status != 0:
            raise OSError(status, f"mkdir {path} failed (errno {status})")

    def unlink(self, path):
        status, _ = self._req(OP_UNLINK, path=path)
        if status != 0:
            raise OSError(status, f"unlink {path} failed (errno {status})")

    def stat(self, path):
        status, val = self._req(OP_STAT, path=path)
        if status != 0:
            return None
        return val

    def put_bytes(self, remote_path, data, mode=0o644, timeout=60):
        pb = remote_path.encode("utf-8")
        # Header expected by sweet_mux.c: op(1) rsv(1) mode(2) plen(2) extra(2) fsize(4) = 12 bytes
        hdr = struct.pack(">BBHHHI", OP_PUT, 0, mode, len(pb), 0, len(data))
        self.conn.send(hdr + pb)
        if data:
            self.conn.send(data)
        resp = self.conn.recv_exact(5, timeout=timeout)
        status, val = struct.unpack(">BI", resp)
        if status != 0:
            raise OSError(status, f"put {remote_path} failed (errno {status}, wrote {val})")
        return val

    def put_file(self, local_path, remote_path, mode=None):
        p = pathlib.Path(local_path)
        data = p.read_bytes()
        if mode is None:
            mode = 0o755 if os.access(p, os.X_OK) else 0o644
        return self.put_bytes(remote_path, data, mode=mode)

    def get_bytes(self, remote_path, timeout=60):
        status, size = self._req(OP_GET, path=remote_path, timeout=timeout)
        if status != 0:
            raise OSError(status, f"get {remote_path} failed (errno {status})")
        if size == 0:
            return b""
        return self.conn.recv_exact(size, timeout=timeout)


def check_struct():
    assert struct.calcsize(">BBHHH") == 8
    assert struct.calcsize(">BBHHHI") == 12


def install_bundle(fs, src_path, dest_root="/Applications"):
    src = pathlib.Path(src_path)
    total_files = 0
    total_bytes = 0
    created_dirs = set()

    def ensure_dir(d):
        if d and d not in created_dirs:
            fs.mkdir(d, 0o755)
            created_dirs.add(d)

    if src.is_file() and src.suffix.lower() == ".ipa":
        with zipfile.ZipFile(src, "r") as zf:
            names = [n for n in zf.namelist() if n.startswith("Payload/") and ".app/" in n]
            if not names:
                raise ValueError(f"No Payload/*.app found in {src}")
            app_prefix = names[0].split(".app/", 1)[0] + ".app/"
            app_name = app_prefix.split("/")[-2]
            info_name = app_prefix + "Info.plist"
            exe_name = None
            if info_name in zf.namelist():
                info = plistlib.loads(zf.read(info_name))
                exe_name = info.get("CFBundleExecutable")
            remote_app = f"{dest_root.rstrip('/')}/{app_name}"
            ensure_dir(remote_app)
            for n in sorted(names):
                rel = n[len(app_prefix):]
                if not rel:
                    continue
                remote_path = f"{remote_app}/{rel}".rstrip("/")
                if n.endswith("/"):
                    ensure_dir(remote_path)
                    continue
                parent = remote_path.rsplit("/", 1)[0]
                ensure_dir(parent)
                data = zf.read(n)
                mode = 0o755 if (exe_name and rel == exe_name) else 0o644
                fs.put_bytes(remote_path, data, mode=mode)
                total_files += 1
                total_bytes += len(data)
                print(f"  put {remote_path} ({len(data)} B, {oct(mode)})")
            return remote_app, total_files, total_bytes

    if src.is_dir() and src.suffix.lower() == ".app":
        exe_name = None
        info_p = src / "Info.plist"
        if info_p.exists():
            info = plistlib.loads(info_p.read_bytes())
            exe_name = info.get("CFBundleExecutable")
        remote_app = f"{dest_root.rstrip('/')}/{src.name}"
        ensure_dir(remote_app)
        for item in sorted(src.rglob("*")):
            rel = item.relative_to(src).as_posix()
            remote_path = f"{remote_app}/{rel}"
            if item.is_dir():
                ensure_dir(remote_path)
            else:
                ensure_dir(remote_path.rsplit("/", 1)[0])
                data = item.read_bytes()
                mode = 0o755 if (exe_name and rel == exe_name) else 0o644
                fs.put_bytes(remote_path, data, mode=mode)
                total_files += 1
                total_bytes += len(data)
                print(f"  put {remote_path} ({len(data)} B, {oct(mode)})")
        return remote_app, total_files, total_bytes

    raise ValueError(f"Expected an unencrypted .ipa file or .app directory, got: {src}")


def main():
    check_struct()
    ap = argparse.ArgumentParser(description="Direct USB file service client (port 7000, no lockdownd)")
    ap.add_argument("--wait", type=float, default=60, help="seconds to wait for USB mux interface")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("ping")

    p_mk = sub.add_parser("mkdir")
    p_mk.add_argument("remote")
    p_mk.add_argument("--mode", default="0755")

    p_put = sub.add_parser("put")
    p_put.add_argument("local")
    p_put.add_argument("remote")
    p_put.add_argument("--mode", default=None)

    p_get = sub.add_parser("get")
    p_get.add_argument("remote")
    p_get.add_argument("local")

    p_st = sub.add_parser("stat")
    p_st.add_argument("remote")

    p_rm = sub.add_parser("rm")
    p_rm.add_argument("remote")

    p_in = sub.add_parser("install")
    p_in.add_argument("source")
    p_in.add_argument("--dest", default="/Applications")

    args = ap.parse_args()
    deadline = time.monotonic() + args.wait
    path = usblog.device_path(lvmux.MUX_GUID)
    while not path and time.monotonic() < deadline:
        time.sleep(0.5)
        path = usblog.device_path(lvmux.MUX_GUID)
    if not path:
        sys.exit("USB multiplexer interface not found (boot with lv_usb_mux=1)")
    mux = lvmux.Mux(path, verbose=args.verbose)
    try:
        fs = FSClient(mux)
        try:
            if args.cmd == "ping":
                fs.ping()
                print("LVFS OK (port 7000)")
            elif args.cmd == "mkdir":
                fs.mkdir(args.remote, int(args.mode, 8))
                print(f"mkdir {args.remote}: ok")
            elif args.cmd == "put":
                mode = int(args.mode, 8) if args.mode else None
                n = fs.put_file(args.local, args.remote, mode=mode)
                print(f"put {args.remote}: {n} bytes ok")
            elif args.cmd == "get":
                data = fs.get_bytes(args.remote)
                pathlib.Path(args.local).write_bytes(data)
                print(f"get {args.remote}: {len(data)} bytes -> {args.local}")
            elif args.cmd == "stat":
                sz = fs.stat(args.remote)
                if sz is None:
                    print(f"stat {args.remote}: not found")
                    sys.exit(1)
                print(f"stat {args.remote}: {sz} bytes")
            elif args.cmd == "rm":
                fs.unlink(args.remote)
                print(f"rm {args.remote}: ok")
            elif args.cmd == "install":
                remote_app, nf, nb = install_bundle(fs, args.source, dest_root=args.dest)
                print(f"installed {remote_app}: {nf} file(s), {nb} bytes")
        finally:
            fs.close()
    finally:
        mux.alive = False


if __name__ == "__main__":
    main()
