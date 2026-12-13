"""Fixture files for the attachments test: PNGs of different shapes, a HEIC, a PDF and a text file."""
import shutil, struct, subprocess, sys, zlib
from pathlib import Path

def png(path, w, h, a, b):
    rows = []
    for y in range(h):
        t = y / max(1, h - 1)
        row = bytearray()
        for x in range(w):
            u = x / max(1, w - 1)
            k = (u + t) / 2
            c = [int(a[i] * (1 - k) + b[i] * k) for i in range(3)]
            if (x // 40 + y // 40) % 2 == 0: c = [min(255, v + 18) for v in c]
            row += bytes(c)
        rows.append(b"\x00" + bytes(row))
    def ch(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(b"".join(rows))) + ch(b"IEND", b""))

def pdf(path):
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>"]
    out = b"%PDF-1.4\n"; offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out)); out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    x = len(out)
    out += f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    out += f"trailer\n<< /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode()
    Path(path).write_bytes(out)

def make(d):
    d = Path(d); d.mkdir(parents=True, exist_ok=True)
    png(d / "wide-sunset.png", 480, 180, (48, 84, 253), (255, 186, 130))
    png(d / "tall-poster.png", 180, 420, (224, 107, 255), (48, 84, 253))
    png(d / "square-logo.png", 240, 240, (20, 168, 154), (245, 165, 36))
    png(d / "_heic-src.png", 320, 240, (255, 92, 138), (123, 92, 255))
    subprocess.run(["sips", "-s", "format", "heic", str(d / "_heic-src.png"), "--out", str(d / "IMG_0057.HEIC")], check=True, capture_output=True)
    (d / "_heic-src.png").unlink()
    pdf(d / "trip-budget.pdf")
    (d / "notes.txt").write_text("Packing list\n- charger\n- passport\n")
    if shutil.which("ffmpeg"):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10", "-t", "1",
                        "-pix_fmt", "yuv420p", str(d / "clip.mp4")], capture_output=True)
    return d

if __name__ == "__main__":
    print(make(sys.argv[1]))
