#!/usr/bin/env python3
"""Drive the running phone through a list of steps, logging everything (bench.py's reader).

iOS turns the lock screen off ~6 s after it came on when nothing touches it (run ul1217): swipe within 4 s of
"wake", no screenshot in between. Elsewhere the display goes off after a longer idle time, and the framebuffer keeps the last frame, so a screenshot
looks normal while touches only wake the screen: "wake" presses Power until the kernel logs
"display on" (or finds it on already: then a touch keeps it on).

usage: steps.py TAG --log FILE "wake; unlock; tap 894 524; wait 10; shot msg; cmd lv:swipe ...; fastboot"
steps: wake | unlock (wake, swipe up, tap the cellular alert's OK) | on (unlock only if the screen is off) | tap X Y | swipe X1 Y1 X2 Y2 MS [HOLD]
       | cmd TEXT | wait S | until S TEXT (wait until the log holds TEXT, S seconds at most) | lock (Power, if the screen is on) | shot NAME (screenshots\\ui_TAG_NAME.png) | fastboot
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bench      # noqa: E402
import usblog     # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tag")
    ap.add_argument("steps")
    ap.add_argument("--log")
    a = ap.parse_args()
    path = usblog.device_path()
    if path is None:
        print("steps: no device", file=sys.stderr)
        return 2
    phone = usblog.Phone(path)
    log = open(a.log, "ab") if a.log else None
    rd = bench.Reader(phone, log)
    rd.start()

    def wake():
        # Power wakes a dark screen but locks an awake one: pressed only when the kernel's last word
        # (the log since connecting holds the backlog) was "display off"
        time.sleep(0.5)
        everything = rd.since(0)
        off, on = everything.rfind(b"display off"), everything.rfind(b"display on")
        if on > off:
            return
        # (neither in the backlog: the screen went dark before this connection, or never did. A press
        # that answers "display off" locked an awake screen - the second press wakes it.)
        for _ in range(2):
            m = rd.mark()
            bench.cmd(phone, "lv:power", 0.5)
            got = b""
            for _ in range(12):
                got = rd.since(m)
                if b"display on" in got or b"display off" in got:
                    break
                time.sleep(0.5)
            if b"display on" in got:
                time.sleep(1.5)
                return

    try:
        time.sleep(1)
        for step in [s.strip() for s in a.steps.split(";") if s.strip()]:
            w = step.split()
            print("step:", step, flush=True)
            if w[0] == "wake":
                wake()
            elif w[0] == "unlock":
                wake()
                bench.cmd(phone, "lv:swipe 540 2200 540 900 250", 4.5)
                bench.cmd(phone, "lv:tap 736 1373", 1.5)
            elif w[0] == "on":
                # between two calls the screen may have locked itself: unlock only then
                time.sleep(0.5)
                everything = rd.since(0)
                on, off = everything.rfind(b"display on"), everything.rfind(b"display off")
                if on < 0 and off < 0:          # this call's log does not say: a screenshot of a dark panel is black
                    rd.shot_done.clear()
                    rd.shot = bytearray()
                    bench.cmd(phone, "lv:shot", 0.5)
                    if rd.shot_done.wait(20):
                        on = 0 if any(rd.shot_raw[0][i] > 8 for i in range(0, len(rd.shot_raw[0]), 4093 * 4)) else -1
                    else:
                        rd.shot = None
                if not on > off:
                    wake()
                    bench.cmd(phone, "lv:swipe 540 2200 540 900 250", 4.5)
            elif w[0] in ("tap", "swipe"):
                # the kernel moves the finger inside the USB handler: the next command waits for it
                held = (int(w[5]) + int(w[6] if len(w) > 6 else 0)) / 1000.0 if w[0] == "swipe" else 0
                bench.cmd(phone, "lv:" + step, 0.6 + held)
            elif w[0] == "dtap":                # dtap X Y: a double tap
                bench.cmd(phone, "lv:tap " + " ".join(w[1:]), 0.08)
                bench.cmd(phone, "lv:tap " + " ".join(w[1:]), 0.6)
            elif w[0] == "swshot":
                # swshot NAME X1 Y1 X2 Y2 MS HOLD AT: a screenshot AT ms into the hold (xnu 1375)
                rd.shot_done.clear()
                rd.shot = bytearray()
                bench.cmd(phone, "lv:swipe " + " ".join(w[2:]), 0.6 + (int(w[6]) + int(w[7])) / 1000.0)
                if rd.shot_done.wait(20):
                    raw, sw, sh, stride = rd.shot_raw
                    usblog.save_png(os.path.join(bench.SHOTS, f"ui_{a.tag}_{w[1]}.png"), raw, sw, sh, stride)
                else:
                    rd.shot = None
                    print("steps: no screenshot from", step, file=sys.stderr)
            elif w[0] == "blob":
                # blob NAME CMD...: a command that sends memory like a screenshot (lv:encdump), into dump/blob_TAG_NAME.bin
                rd.shot_done.clear()
                rd.shot = bytearray()
                bench.cmd(phone, " ".join(w[2:]), 0.5)
                if rd.shot_done.wait(120):
                    raw = rd.shot_raw[0]
                    path = os.path.join(os.path.dirname(os.path.abspath(a.log)) if a.log else ".", f"blob_{a.tag}_{w[1]}.bin")
                    with open(path, "wb") as f:
                        f.write(raw)
                    print("steps: blob %u bytes: %s" % (len(raw), path), file=sys.stderr)
                else:
                    held, rd.shot = rd.shot, None
                    if held:
                        with rd.lock:
                            rd.buf += held
                        if rd.log:
                            rd.log.write(held)
                            rd.log.flush()
                    print("steps: no blob from", step, file=sys.stderr)
            elif w[0] == "camraw":
                # camraw NAME [MODE]: lv:camraw, its raw frame (xnu 1392) into dump/cam_TAG_NAME.raw
                rd.shot_done.clear()
                rd.shot = bytearray()
                bench.cmd(phone, "lv:camraw" + (" " + w[2] if len(w) > 2 else ""), 0.5)
                if rd.shot_done.wait(60):
                    raw, cw, ch, cs = rd.shot_raw
                    path = os.path.join(os.path.dirname(os.path.abspath(a.log)) if a.log else ".", f"cam_{a.tag}_{w[1]}.raw")
                    with open(path, "wb") as f:
                        f.write(raw)
                    print("steps: raw frame %ux%u, %u bytes a line: %s" % (cw, ch, cs, path), file=sys.stderr)
                else:
                    held, rd.shot = rd.shot, None       # the log lines held while a frame was expected
                    if held:
                        with rd.lock:
                            rd.buf += held
                        if rd.log:
                            rd.log.write(held)
                            rd.log.flush()
                    print("steps: no raw frame from", step, file=sys.stderr)
            elif w[0] == "cmd":
                bench.cmd(phone, step[4:], 0.5)
            elif w[0] == "lock":
                everything = rd.since(0)        # Power, only if the screen is on
                if everything.rfind(b"display on") > everything.rfind(b"display off"):
                    bench.cmd(phone, "lv:power", 2)
            elif w[0] == "wait":
                time.sleep(float(w[1]))
            elif w[0] == "until":
                text, end = step.split(None, 2)[2].encode(), time.time() + float(w[1])
                while text not in rd.since(0) and time.time() < end:
                    time.sleep(0.2)
            elif w[0] == "shot":
                bench.screenshot(phone, rd, f"ui_{a.tag}_{w[1]}.png")
            elif w[0] == "fastboot":
                bench.cmd(phone, "lv:fastboot", 2)
                break
            else:
                print("steps: unknown step", step, file=sys.stderr)
    finally:
        phone.close()
        if log:
            log.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
