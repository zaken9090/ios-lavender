#!/usr/bin/env python3
"""Direct USB file service client and unencrypted .ipa/.app uploader (xnu patches 1624 + 1626).

Talks to TCP port 7000 inside the kernel USB multiplexer (lv_usb_mux=1) through tools/lvmux.py,
bypassing lockdownd. Supports ping, ls, mkdir, put, get, stat, exists, rm (-r/-f), rmdir,
install, and uninstall for unencrypted developer .app bundles or .ipa archives.

usage:
  lvfs.py ping
  lvfs.py ls /Applications [-l]
  lvfs.py mkdir /var/tmp/test
  lvfs.py put local.bin /var/tmp/remote.bin [--mode 0644] [--verify]
  lvfs.py get /var/tmp/remote.bin local.bin
  lvfs.py stat /var/tmp/remote.bin
  lvfs.py exists /var/tmp/remote.bin
  lvfs.py rm /var/tmp/remote.bin [-r] [-f]
  lvfs.py rmdir /var/tmp/empty-dir
  lvfs.py install path/to/App.ipa [--dest /Applications] [--verify]
  lvfs.py uninstall App.app [--dest /Applications]
"""
import argparse
import errno as errno_mod
import hashlib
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
OP_RMDIR = 7
OP_LIST = 8


def _fmt_errno(code):
    name = errno_mod.errorcode.get(code)
    return f"{code} ({name})" if name else str(code)


def _human_size(n):
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.2f} MB"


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
            raise OSError(status, f"mkdir {path} failed: errno {_fmt_errno(status)}")

    def unlink(self, path):
        status, _ = self._req(OP_UNLINK, path=path)
        if status != 0:
            raise OSError(status, f"unlink {path} failed: errno {_fmt_errno(status)}")

    def rmdir(self, path):
        status, _ = self._req(OP_RMDIR, path=path)
        if status != 0:
            raise OSError(status, f"rmdir {path} failed: errno {_fmt_errno(status)}")

    def stat(self, path):
        status, val = self._req(OP_STAT, path=path)
        if status != 0:
            return None
        return val

    def listdir(self, path, timeout=30):
        status, size = self._req(OP_LIST, path=path, timeout=timeout)
        if status != 0:
            raise OSError(status, f"ls {path} failed: errno {_fmt_errno(status)}")
        raw = self.conn.recv_exact(size, timeout=timeout) if size > 0 else b""
        entries = []
        for line in raw.decode("utf-8", errors="replace").splitlines():
            if "\t" in line:
                kind, name = line.split("\t", 1)
                entries.append((kind, name))
        return entries

    def rm_tree(self, path, force=False):
        try:
            entries = self.listdir(path)
        except OSError as exc:
            if exc.errno == errno_mod.ENOTDIR:
                self.unlink(path)
                return 1, 0
            if exc.errno == errno_mod.ENOENT and force:
                return 0, 0
            raise
        files = 0
        dirs = 0
        base = path.rstrip("/")
        for kind, name in entries:
            child = f"{base}/{name}" if base else f"/{name}"
            if kind == "d":
                f, d = self.rm_tree(child, force=force)
                files += f
                dirs += d
            else:
                try:
                    self.unlink(child)
                    files += 1
                except OSError as exc:
                    if not (force and exc.errno == errno_mod.ENOENT):
                        raise
        self.rmdir(path)
        dirs += 1
        return files, dirs

    def put_bytes(self, remote_path, data, mode=0o644, timeout=60, verify=False):
        pb = remote_path.encode("utf-8")
        # Header expected by sweet_mux.c: op(1) rsv(1) mode(2) plen(2) extra(2) fsize(4) = 12 bytes
        hdr = struct.pack(">BBHHHI", OP_PUT, 0, mode, len(pb), 0, len(data))
        self.conn.send(hdr + pb)
        if data:
            self.conn.send(data)
        resp = self.conn.recv_exact(5, timeout=timeout)
        status, val = struct.unpack(">BI", resp)
        if status != 0:
            raise OSError(status, f"put {remote_path} failed: errno {_fmt_errno(status)}, wrote {val}")
        if verify:
            got = self.get_bytes(remote_path, timeout=timeout)
            want_sha = hashlib.sha256(data).hexdigest()
            got_sha = hashlib.sha256(got).hexdigest()
            if want_sha != got_sha:
                raise IOError(f"SHA-256 mismatch on {remote_path}: sent {want_sha[:12]} != read {got_sha[:12]}")
        return val

    def put_file(self, local_path, remote_path, mode=None, verify=False):
        p = pathlib.Path(local_path)
        data = p.read_bytes()
        if mode is None:
            mode = 0o755 if os.access(p, os.X_OK) else 0o644
        if len(data) >= 100 * 1024:
            print(f"  uploading {_human_size(len(data))} -> {remote_path}...")
        return self.put_bytes(remote_path, data, mode=mode, verify=verify)

    def get_bytes(self, remote_path, timeout=60):
        status, size = self._req(OP_GET, path=remote_path, timeout=timeout)
        if status != 0:
            raise OSError(status, f"get {remote_path} failed: errno {_fmt_errno(status)}")
        if size == 0:
            return b""
        return self.conn.recv_exact(size, timeout=timeout)


def check_struct():
    assert struct.calcsize(">BBHHH") == 8
    assert struct.calcsize(">BBHHHI") == 12


def install_bundle(fs, src_path, dest_root="/Applications", verify=False):
    src = pathlib.Path(src_path)
    if not dest_root.startswith("/"):
        raise ValueError(f"--dest must be an absolute path, got: {dest_root}")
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
                fs.put_bytes(remote_path, data, mode=mode, verify=verify)
                total_files += 1
                total_bytes += len(data)
                tag = " [verified]" if verify else ""
                print(f"  put {remote_path} ({_human_size(len(data))}, {oct(mode)}){tag}")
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
                fs.put_bytes(remote_path, data, mode=mode, verify=verify)
                total_files += 1
                total_bytes += len(data)
                tag = " [verified]" if verify else ""
                print(f"  put {remote_path} ({_human_size(len(data))}, {oct(mode)}){tag}")
        return remote_app, total_files, total_bytes

    raise ValueError(f"Expected an unencrypted .ipa file or .app directory, got: {src}")


def main():
    check_struct()
    ap = argparse.ArgumentParser(description="Direct USB file service client (port 7000, no lockdownd)")
    ap.add_argument("--wait", type=float, default=60, help="seconds to wait for USB mux interface")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("ping")

    p_ls = sub.add_parser("ls")
    p_ls.add_argument("remote")
    p_ls.add_argument("-l", "--long", action="store_true", help="include file sizes via stat")

    p_mk = sub.add_parser("mkdir")
    p_mk.add_argument("remote")
    p_mk.add_argument("--mode", default="0755")

    p_put = sub.add_parser("put")
    p_put.add_argument("local")
    p_put.add_argument("remote")
    p_put.add_argument("--mode", default=None)
    p_put.add_argument("--verify", action="store_true", help="verify SHA-256 by reading file back")

    p_get = sub.add_parser("get")
    p_get.add_argument("remote")
    p_get.add_argument("local")

    p_st = sub.add_parser("stat")
    p_st.add_argument("remote")

    p_ex = sub.add_parser("exists")
    p_ex.add_argument("remote")

    p_rm = sub.add_parser("rm")
    p_rm.add_argument("remote")
    p_rm.add_argument("-r", "--recursive", action="store_true", help="remove directories recursively")
    p_rm.add_argument("-f", "--force", action="store_true", help="ignore missing paths")

    p_rd = sub.add_parser("rmdir")
    p_rd.add_argument("remote")

    p_in = sub.add_parser("install")
    p_in.add_argument("source")
    p_in.add_argument("--dest", default="/Applications")
    p_in.add_argument("--verify", action="store_true", help="verify SHA-256 of every uploaded file")

    p_un = sub.add_parser("uninstall")
    p_un.add_argument("app", help="bundle name, e.g. MyApp.app")
    p_un.add_argument("--dest", default="/Applications")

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
            elif args.cmd == "ls":
                entries = fs.listdir(args.remote)
                base = args.remote.rstrip("/")
                for kind, name in sorted(entries, key=lambda x: (x[0] != "d", x[1].lower())):
                    if args.long:
                        if kind == "f":
                            sz = fs.stat(f"{base}/{name}" if base else f"/{name}")
                            sz_s = f"{sz:>10d}" if sz is not None else f"{'?':>10s}"
                        else:
                            sz_s = f"{'-':>10s}"
                        print(f"{kind} {sz_s}  {name}")
                    else:
                        suffix = "/" if kind == "d" else ""
                        print(f"{name}{suffix}")
            elif args.cmd == "mkdir":
                fs.mkdir(args.remote, int(args.mode, 8))
                print(f"mkdir {args.remote}: ok")
            elif args.cmd == "put":
                mode = int(args.mode, 8) if args.mode else None
                n = fs.put_file(args.local, args.remote, mode=mode, verify=args.verify)
                tag = " [verified]" if args.verify else ""
                print(f"put {args.remote}: {n} bytes ok{tag}")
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
            elif args.cmd == "exists":
                sys.exit(0 if fs.stat(args.remote) is not None else 1)
            elif args.cmd == "rm":
                if args.recursive:
                    nf, nd = fs.rm_tree(args.remote, force=args.force)
                    print(f"rm -r {args.remote}: removed {nf} file(s), {nd} dir(s)")
                else:
                    try:
                        fs.unlink(args.remote)
                        print(f"rm {args.remote}: ok")
                    except OSError as exc:
                        if args.force and exc.errno == errno_mod.ENOENT:
                            print(f"rm {args.remote}: not found (ignored)")
                        else:
                            raise
            elif args.cmd == "rmdir":
                fs.rmdir(args.remote)
                print(f"rmdir {args.remote}: ok")
            elif args.cmd == "install":
                remote_app, nf, nb = install_bundle(fs, args.source, dest_root=args.dest, verify=args.verify)
                tag = " [verified]" if args.verify else ""
                print(f"installed {remote_app}: {nf} file(s), {nb} bytes{tag}")
            elif args.cmd == "uninstall":
                name = args.app if args.app.endswith(".app") else f"{args.app}.app"
                target = f"{args.dest.rstrip('/')}/{name}"
                nf, nd = fs.rm_tree(target, force=False)
                print(f"uninstalled {target}: removed {nf} file(s), {nd} dir(s)")
        finally:
            fs.close()
    finally:
        mux.alive = False


if __name__ == "__main__":
    main()