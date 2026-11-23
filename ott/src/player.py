#!/usr/bin/env python3
"""Video viewer: asks the local overlay node for a flow and shows its frames.

    python3 player.py S16/F1 [--port 5002] [--headless] [--frames N] [--save out.mjpeg]

Connects to 127.0.0.1:PORT (the node's TCP port + 2) and sends WATCH; the node activates
the flow (as 'play' does) and sends each rebuilt JPEG frame preceded by its length (4 bytes).
Closing the window (or Ctrl+C) disconnects, and the node deactivates the flow if no one
else plays it. Without a display or Pillow, --headless only prints the frame rate.
"""
import argparse
import io
import queue
import socket
import struct
import sys
import threading
import time

from messages import recv_exact, send_msg

FRAME_LEN = struct.Struct("!I")
SCALE = 2                         # window zoom (the test videos are small to fit 1 Mbit/s links)


def frames(sock):
    """Yield the JPEG frames sent by the node until it disconnects."""
    while True:
        head = recv_exact(sock, FRAME_LEN.size)
        if head is None:
            return
        jpeg = recv_exact(sock, FRAME_LEN.unpack(head)[0])
        if jpeg is None:
            return
        yield jpeg


def headless(sock, args, out):
    count, start, last = 0, time.monotonic(), time.monotonic()
    for jpeg in frames(sock):
        count += 1
        if out:
            out.write(jpeg)
        now = time.monotonic()
        if now - last >= 2:
            print(f"{args.flow}: {count} frames, {count / (now - start):.1f} fps", flush=True)
            last = now
        if args.frames and count >= args.frames:
            break
    print(f"{args.flow}: {count} frames received", flush=True)


def window(sock, args, out):
    import tkinter as tk
    from PIL import Image, ImageTk

    q = queue.Queue(maxsize=2)

    def reader():
        try:
            for jpeg in frames(sock):
                if q.full():
                    q.get_nowait()                # keep only the newest frames
                q.put(jpeg)
        except OSError:                           # socket closed when the window closes
            pass
        q.put(None)

    root = tk.Tk()
    root.title(f"OTT - {args.flow}")
    label = tk.Label(root, text=f"waiting for {args.flow} ...", width=64, height=18)
    label.pack()
    status = tk.Label(root, anchor="w")
    status.pack(fill="x")
    count = {"n": 0, "t": time.monotonic()}

    def show():
        try:
            while True:
                jpeg = q.get_nowait()
                if jpeg is None:
                    status.config(text="stream closed by the node")
                    return
                if out:
                    out.write(jpeg)
                im = Image.open(io.BytesIO(jpeg))
                img = ImageTk.PhotoImage(im.resize((im.width * SCALE, im.height * SCALE)))
                label.config(image=img, width=img.width(), height=img.height())
                label.image = img
                count["n"] += 1
                if args.frames and count["n"] >= args.frames:
                    root.destroy()
                    return
        except queue.Empty:
            pass
        fps = count["n"] / max(time.monotonic() - count["t"], 1e-6)
        status.config(text=f"{args.flow}  |  {count['n']} frames  |  {fps:.1f} fps")
        root.after(20, show)

    threading.Thread(target=reader, daemon=True).start()
    root.after(20, show)
    root.mainloop()


def main():
    ap = argparse.ArgumentParser(description="OTT video viewer")
    ap.add_argument("flow", help="SERVER/FLOW, e.g. S16/F1")
    ap.add_argument("--port", type=int, default=5002, help="node's viewer port (TCP port + 2)")
    ap.add_argument("--headless", action="store_true", help="no window, print the frame rate")
    ap.add_argument("--frames", type=int, default=0, help="stop after N frames (0 = never)")
    ap.add_argument("--save", metavar="FILE", help="also save the frames as an MJPEG file")
    args = ap.parse_args()
    if "/" not in args.flow:
        ap.error("flow must be SERVER/FLOW")
    try:
        sock = socket.create_connection(("127.0.0.1", args.port), timeout=3)
    except OSError as e:
        sys.exit(f"cannot reach the node on 127.0.0.1:{args.port} ({e}); is it running?")
    sock.settimeout(None)
    send_msg(sock, {"type": "WATCH", "flow": args.flow})
    out = open(args.save, "wb") if args.save else None
    try:
        if args.headless:
            headless(sock, args, out)
        else:
            try:
                window(sock, args, out)
            except ImportError:
                sys.exit("the window needs tkinter and Pillow "
                         "(sudo apt install python3-tk python3-pil python3-pil.imagetk); "
                         "or use --headless")
            except Exception as e:                # e.g. no display
                if type(e).__name__ != "TclError":
                    raise
                sys.exit(f"cannot open a window ({e}); use --headless or check $DISPLAY")
    except KeyboardInterrupt:
        pass
    finally:
        if out:
            out.close()
        sock.close()


if __name__ == "__main__":
    main()
