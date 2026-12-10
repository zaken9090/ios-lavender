#!/usr/bin/env python3
"""The PC side of the phone's second USB interface: Apple's USB multiplexer (xnu patch 1353, lv_usb_mux=1).

Opens TCP-like connections to ports of the phone through the cable, the way usbmuxd does for an iPhone.
Windows only, through winusb.dll like usblog.py (which may run at the same time: it uses the other interface).

usage: lvmux.py --probe                 ask lockdownd (port 62078) what it is and which iOS runs
       lvmux.py --forward 2222:22 ...   listen on 127.0.0.1:2222 and pass every connection on to port 22
       lvmux.py --echo 2000000          send that many bytes to the multiplexer's own echo port (7), compare what returns
  --wait N   how long to wait for the interface to appear (default 60)
  -v         print every multiplexer packet

The probe prints no identifiers of the phone (serial number, UDID, addresses).
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import plistlib
import queue
import socket
import struct
import sys
import threading
import time

import usblog
from usblog import winusb

MUX_GUID = "{7B1E8D2A-5C3F-4E6B-9A1D-4C41564E4453}"
EP_IN, EP_OUT = 0x82, 0x02
SHORT_PACKET_TERMINATE = 0x01
PROTO_VERSION, PROTO_SETUP, PROTO_TCP = 0, 2, 6
TH_SYN, TH_RST, TH_ACK = 0x02, 0x04, 0x10
WINDOW = 131072
CHUNK = 16000


class Closed(Exception):
    pass


class Conn:
    def __init__(self, mux, sport, dport):
        self.mux, self.sport, self.dport = mux, sport, dport
        self.seq, self.ack = 0, 0               # our next byte, the phone's next byte
        self.dev_acked, self.dev_win = 0, 0
        self.rx = queue.Queue()
        self.opened = threading.Event()
        self.room = threading.Condition()
        self.closed = False
        self.refused = False

    def send(self, data):
        view = memoryview(data)
        while len(view):
            with self.room:
                while not self.closed and self.dev_win - (self.seq - self.dev_acked) <= 0:
                    self.room.wait(1)
                if self.closed:
                    raise Closed()
                n = min(len(view), CHUNK, self.dev_win - (self.seq - self.dev_acked))
                self.mux.tcp(self, TH_ACK, bytes(view[:n]))
                self.seq += n
            view = view[n:]

    def recv(self, timeout=None):
        """The next piece of data; b"" when the phone closed."""
        try:
            return self.rx.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError()

    def recv_exact(self, n, timeout=10):
        out = b""
        while len(out) < n:
            piece = self.recv(timeout)
            if not piece:
                raise Closed()
            out += piece
            if len(out) > n:                    # put the rest back in front
                rest, out = out[n:], out[:n]
                q = queue.Queue()
                q.put(rest)
                while not self.rx.empty():
                    q.put(self.rx.get())
                self.rx = q
        return out

    def close(self):
        if not self.closed:
            self.mux.tcp(self, TH_RST)
            self.mux.forget(self)


class Mux:
    def __init__(self, path, verbose=False):
        self.dev = usblog.Phone.__new__(usblog.Phone)
        self.dev.file = usblog.kernel32.CreateFileW(path, 0xC0000000, 3, None, 3, 0x40000000, None)
        if self.dev.file == usblog.INVALID:
            raise OSError(ctypes.get_last_error(), "CreateFile failed")
        self.dev.usb = ctypes.c_void_p()
        if not winusb.WinUsb_Initialize(self.dev.file, ctypes.byref(self.dev.usb)):
            raise OSError(ctypes.get_last_error(), "WinUsb_Initialize failed")
        timeout = wt.ULONG(200)
        winusb.WinUsb_SetPipePolicy(self.dev.usb, EP_IN, usblog.PIPE_TRANSFER_TIMEOUT, 4, ctypes.byref(timeout))
        timeout = wt.ULONG(2000)
        winusb.WinUsb_SetPipePolicy(self.dev.usb, EP_OUT, usblog.PIPE_TRANSFER_TIMEOUT, 4, ctypes.byref(timeout))
        on = ctypes.c_ubyte(1)                  # a packet that fills its last USB packet ends with an empty one
        winusb.WinUsb_SetPipePolicy(self.dev.usb, EP_OUT, SHORT_PACKET_TERMINATE, 1, ctypes.byref(on))
        self.verbose = verbose
        self.v2 = False
        self.tx_seq, self.rx_seq = 0, 0xffff
        self.conns = {}
        self.next_port = 1
        self.lock = threading.Lock()
        self.version = threading.Event()
        self.alive = True
        threading.Thread(target=self.reader, daemon=True).start()
        self.send(PROTO_VERSION, struct.pack(">III", 2, 0, 0))
        if not self.version.wait(5):
            raise OSError("the phone did not answer the version packet")
        self.v2 = True
        self.tx_seq, self.rx_seq = 0, 0xffff
        self.send(PROTO_SETUP, b"\x07")

    def send(self, proto, payload):
        with self.lock:
            if self.v2:
                head = struct.pack(">IIIHH", proto, 16 + len(payload), 0xfeedface, self.tx_seq, self.rx_seq)
                self.tx_seq = (self.tx_seq + 1) & 0xffff
            else:
                head = struct.pack(">II", proto, 8 + len(payload))
            data = head + payload
            sent = wt.ULONG()
            if not winusb.WinUsb_WritePipe(self.dev.usb, EP_OUT, data, len(data), ctypes.byref(sent), None):
                raise OSError(ctypes.get_last_error(), "write failed")

    def tcp(self, c, flags, data=b""):
        if self.verbose:
            print("  > port %u flags %02x seq %u ack %u len %u" % (c.dport, flags, c.seq, c.ack, len(data)), file=sys.stderr)
        self.send(PROTO_TCP, struct.pack(">HHIIBBHHH", c.sport, c.dport, c.seq, c.ack, 5 << 4, flags, WINDOW >> 8, 0, 0) + data)

    def forget(self, c):
        c.closed = True
        self.conns.pop(c.sport, None)
        c.rx.put(b"")
        c.opened.set()
        with c.room:
            c.room.notify_all()

    def reader(self):
        buf = ctypes.create_string_buffer(0x10000)
        got = wt.ULONG()
        while self.alive:
            if not winusb.WinUsb_ReadPipe(self.dev.usb, EP_IN, buf, len(buf), ctypes.byref(got), None):
                if ctypes.get_last_error() == usblog.ERROR_SEM_TIMEOUT:
                    continue
                self.alive = False
                for c in list(self.conns.values()):
                    self.forget(c)
                return
            self.packet(buf.raw[:got.value])

    def packet(self, pkt):
        if len(pkt) < 8:
            return
        proto, length = struct.unpack(">II", pkt[:8])
        if length != len(pkt):
            print("lvmux: a packet of %u bytes that says %u" % (len(pkt), length), file=sys.stderr)
            return
        if proto == PROTO_VERSION:
            self.version.set()
            return
        if proto != PROTO_TCP or len(pkt) < 36:
            return
        self.rx_seq = struct.unpack(">H", pkt[12:14])[0]
        dport, sport, seq, ack, off, flags, win = struct.unpack(">HHIIBBH", pkt[16:32])
        data = pkt[16 + (off >> 4) * 4:]
        if self.verbose:
            print("  < port %u flags %02x seq %u ack %u win %u len %u" % (dport, flags, seq, ack, win << 8, len(data)), file=sys.stderr)
        c = self.conns.get(sport)
        if c is None or c.dport != dport:
            return
        if flags & TH_RST:
            c.refused = not c.opened.is_set()
            self.forget(c)
            return
        with c.room:
            c.dev_acked, c.dev_win = ack, win << 8
            c.room.notify_all()
        if flags == TH_SYN | TH_ACK:
            c.seq += 1
            c.ack = seq + 1
            self.tcp(c, TH_ACK)
            c.opened.set()
        elif data:
            c.ack += len(data)
            c.rx.put(data)
            self.tcp(c, TH_ACK)

    def connect(self, dport, timeout=8):
        with self.lock:
            sport = self.next_port
            self.next_port += 1
        c = Conn(self, sport, dport)
        self.conns[sport] = c
        self.tcp(c, TH_SYN)
        if not c.opened.wait(timeout) or c.closed:
            self.conns.pop(sport, None)
            raise ConnectionRefusedError("port %u: %s" % (dport, "refused" if c.refused else "no answer"))
        return c


def lockdown(c, **request):
    body = plistlib.dumps(dict(request, Label="lvmux"))
    c.send(struct.pack(">I", len(body)) + body)
    n = struct.unpack(">I", c.recv_exact(4))[0]
    return plistlib.loads(c.recv_exact(n))


def probe(mux):
    t0 = time.time()
    c = mux.connect(62078)
    print("lockdownd answers on port 62078 (%.0f ms)" % ((time.time() - t0) * 1000))
    print("  type:", lockdown(c, Request="QueryType").get("Type"))
    for key in ("ProductVersion", "BuildVersion", "DeviceClass", "ProductType"):     # nothing that names this phone
        answer = lockdown(c, Request="GetValue", Key=key)
        print("  %s: %s" % (key, answer.get("Value", answer.get("Error"))))
    c.close()


def echo(mux, total):
    import os
    c = mux.connect(7)
    data = os.urandom(total)
    back = bytearray()
    t0 = time.time()

    def writer():
        sizes, at, i = (1, 475, 476, 477, 988, 4096, 16000, 60000, 3), 0, 0     # 476 and 988 fill their last USB packet
        while at < total:
            n = min(sizes[i % len(sizes)], total - at)
            c.send(data[at:at + n])
            at += n
            i += 1

    threading.Thread(target=writer, daemon=True).start()
    while len(back) < total:
        try:
            piece = c.recv(15)
        except TimeoutError:
            print("echo: nothing for 15 s: sent %u, the phone acknowledged %u, its window %u, reader alive %s" %
                  (c.seq - 1, c.dev_acked - 1, c.dev_win, mux.alive), file=sys.stderr)
            break
        if not piece:
            break
        back += piece
    dt = time.time() - t0
    c.close()
    ok = bytes(back) == data
    print("echo: %u of %u bytes back in %.2f s (%.0f KiB/s each way): %s" % (len(back), total, dt, total / 1024 / dt,
                                                                             "the same" if ok else "DIFFERENT"))
    return ok


def pump_in(sock, c):
    try:
        while True:
            data = sock.recv(CHUNK)
            if not data:
                break
            c.send(data)
    except (OSError, Closed):
        pass
    c.close()
    sock.close()


def pump_out(sock, c):
    try:
        while True:
            data = c.rx.get()
            if not data:
                break
            sock.sendall(data)
    except OSError:
        pass
    c.close()
    sock.close()


def forward(mux, local, dport):
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", local))
    srv.listen(8)
    print("127.0.0.1:%u -> the phone's port %u" % (local, dport))
    while mux.alive:
        sock, _ = srv.accept()
        try:
            c = mux.connect(dport)
        except ConnectionRefusedError as e:
            print("lvmux:", e, file=sys.stderr)
            sock.close()
            continue
        threading.Thread(target=pump_in, args=(sock, c), daemon=True).start()
        threading.Thread(target=pump_out, args=(sock, c), daemon=True).start()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--forward", action="append", default=[], metavar="LOCAL:PORT")
    ap.add_argument("--echo", type=int, metavar="BYTES")
    ap.add_argument("--wait", type=float, default=60)
    ap.add_argument("-v", action="store_true")
    args = ap.parse_args()
    end = time.time() + args.wait
    path = usblog.device_path(MUX_GUID)
    while path is None and time.time() < end:
        time.sleep(0.5)
        path = usblog.device_path(MUX_GUID)
    if path is None:
        sys.exit("lvmux: no multiplexer interface (is the phone booted with lv_usb_mux=1?)")
    mux = Mux(path, args.v)
    print("multiplexer: version 2 agreed")
    if args.echo and not echo(mux, args.echo):
        sys.exit(1)
    if args.probe:
        probe(mux)
    threads = []
    for spec in args.forward:
        local, dport = (int(x) for x in spec.split(":"))
        t = threading.Thread(target=forward, args=(mux, local, dport), daemon=True)
        t.start()
        threads.append(t)
    try:
        while threads and mux.alive:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
