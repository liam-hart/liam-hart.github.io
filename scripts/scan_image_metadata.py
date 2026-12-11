#!/usr/bin/env python3
"""Count privacy-relevant metadata in raster images, without printing any value.

Usage:
    scan_image_metadata.py [--tsv OUT] PATH [PATH ...]

Each PATH is an image file or a directory (walked for .jpg/.jpeg/.png/.webp/
.gif/.tif/.tiff/.heic/.avif). With no PATH, reads newline-separated paths from
stdin (for example `git ls-files -- '*.jpg' | scan_image_metadata.py`).

Two independent readers are used per file:

1. exiftool (-a -u -e -G0:1, JSON) gives tag names only. Values are never
   printed, logged or written; only names are matched.
2. A container walk (JPEG segments, PNG chunks, RIFF/WebP chunks) counts
   metadata-bearing blocks, so a block exiftool does not decode still shows up.

Columns (counts per file):
  gps        tags named GPS* or in a GPS group (EXIF, XMP, any family)
  location   place tags: City, Country, State, Sublocation, Location*, *Latitude/*Longitude
  serial     tags whose name contains "Serial"
  owner      Owner/Artist/Creator/Author/By-line/Copyright/Rights/Credit/Contact
  device     Make/Model/Lens*/Software/HostComputer/CreatorTool/UniqueCameraModel
  makernote  MakerNotes group or MakerNote* tag
  thumb      ThumbnailImage/PreviewImage/JpgFromRaw/OtherImage/MPImage*/ThumbnailTIFF
  exif       tags in the EXIF family, excluding IFD0:Orientation
  xmp        tags in the XMP family
  iptc       tags in the IPTC family
  residual   any other tag outside File/ExifTool/Composite/ICC_Profile/JFIF/
             PNG-structural/RIFF/APP14 families, and outside EXIF:IFD0:Orientation
  c_app      JPEG APPn segments other than APP0-JFIF, APP2-ICC, APP14-Adobe
  c_com      JPEG COM segments
  c_trail    1 if bytes follow the JPEG EOI marker / PNG IEND / RIFF end
  c_text     PNG tEXt/zTXt/iTXt/eXIf/tIME chunks, WebP EXIF/XMP chunks
  c_unknown  PNG/WebP ancillary chunks not in a known-harmless list

The ICC profile is kept on purpose and not counted; its descriptive tags are
generic profile strings (ICC family), not device or owner tags.

Exit status: 0 if gps, location, serial, owner, makernote, thumb, xmp, iptc,
residual and every c_* column are zero in every file; 1 otherwise; 2 on error.
"""
import json
import os
import re
import struct
import subprocess
import sys

EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".tif", ".tiff", ".heic", ".avif"}

COLS = ["gps", "location", "serial", "owner", "device", "makernote", "thumb",
        "exif", "xmp", "iptc", "residual",
        "c_app", "c_com", "c_trail", "c_text", "c_unknown"]
# Columns that must be zero after stripping. "device" and "exif" are reported
# for information: device names cannot survive with exif == 0 anyway.
BLOCKING = ["gps", "location", "serial", "owner", "device", "makernote", "thumb",
            "exif", "xmp", "iptc", "residual",
            "c_app", "c_com", "c_trail", "c_text", "c_unknown"]

RE_GPS = re.compile(r"gps", re.I)
RE_LOC = re.compile(r"(^|[^a-z])(city|country|countrycode|province|state|"
                    r"sublocation|location\w*|latitude|longitude|altitude)$", re.I)
RE_SERIAL = re.compile(r"serial", re.I)
RE_OWNER = re.compile(r"owner|artist|^creator$|creator(?!tool)|author|by-?line|"
                      r"copyright|rights|credit|contact|usercomment|xpauthor", re.I)
RE_DEVICE = re.compile(r"^(make|model|lensmake|lensmodel|lensinfo|lensid|lens|"
                       r"software|hostcomputer|creatortool|uniquecameramodel|"
                       r"localizedcameramodel|cameramodelname|devicemodel\w*|"
                       r"devicemake\w*)$", re.I)
RE_THUMB = re.compile(r"thumbnail(image|tiff|offset|length)|previewimage|"
                      r"jpgfromraw|otherimage|mpimage\d*|previewpil", re.I)

ALLOWED_FAMILY0 = {"File", "ExifTool", "Composite", "ICC_Profile", "JFIF",
                   "RIFF", "APP14"}
# PNG tags exiftool derives from structural chunks (IHDR, PLTE, tRNS, gAMA,
# cHRM, sRGB, pHYs, bKGD, iCCP name, sBIT). Any other PNG tag is text.
PNG_STRUCT = {"ImageWidth", "ImageHeight", "BitDepth", "ColorType", "Compression",
              "Filter", "Interlace", "Palette", "Transparency", "Gamma",
              "WhitePointX", "WhitePointY", "RedX", "RedY", "GreenX", "GreenY",
              "BlueX", "BlueY", "SRGBRendering", "PixelsPerUnitX",
              "PixelsPerUnitY", "PixelUnits", "BackgroundColor", "ProfileName",
              "SignificantBits", "AnimationFrames", "AnimationPlays"}

PNG_HARMLESS = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM",
                b"sRGB", b"iCCP", b"pHYs", b"bKGD", b"sBIT", b"acTL", b"fcTL",
                b"fdAT", b"cICP", b"mDCv", b"cLLi", b"hIST", b"sPLT"}
PNG_TEXT = {b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME"}
WEBP_HARMLESS = {b"VP8 ", b"VP8L", b"VP8X", b"ALPH", b"ANIM", b"ANMF", b"ICCP"}
WEBP_TEXT = {b"EXIF", b"XMP "}


def container_counts(path):
    c = {"c_app": 0, "c_com": 0, "c_trail": 0, "c_text": 0, "c_unknown": 0}
    with open(path, "rb") as f:
        data = f.read()
    if data[:2] == b"\xff\xd8":
        _jpeg(data, c)
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        _png(data, c)
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        _webp(data, c)
    else:
        c["c_unknown"] += 1  # unknown container: flag for a human
    return c


def _jpeg(d, c):
    i = 2
    n = len(d)
    while i + 2 <= n:
        if d[i] != 0xFF:
            c["c_unknown"] += 1
            return
        m = d[i + 1]
        if m == 0xFF:
            i += 1
            continue
        if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        if m == 0xD9:
            break
        if i + 4 > n:
            c["c_unknown"] += 1
            return
        seglen = struct.unpack(">H", d[i + 2:i + 4])[0]
        body = d[i + 4:i + 2 + seglen]
        if 0xE0 <= m <= 0xEF:
            app = m - 0xE0
            ok = ((app == 0 and body.startswith(b"JFIF\x00")) or
                  (app == 2 and body.startswith(b"ICC_PROFILE\x00")) or
                  (app == 14 and body.startswith(b"Adobe")) or
                  (app == 1 and _orientation_only_exif(body)))
            if not ok:
                c["c_app"] += 1
        elif m == 0xFE:
            c["c_com"] += 1
        if m == 0xDA:  # start of scan: walk entropy data to EOI
            j = i + 2 + seglen
            while j + 1 < n:
                if d[j] == 0xFF and d[j + 1] not in (0x00,) and not (0xD0 <= d[j + 1] <= 0xD7):
                    break
                j += 1
            i = j
            continue
        i += 2 + seglen
    else:
        c["c_unknown"] += 1  # no EOI found
        return
    eoi = i + 2
    if d[eoi:].strip(b"\x00"):
        c["c_trail"] = 1


def _orientation_only_exif(body):
    """True if an APP1 Exif block holds IFD0 with only Orientation (0x0112)."""
    if not body.startswith(b"Exif\x00\x00"):
        return False
    t = body[6:]
    if t[:2] == b"II":
        e = "<"
    elif t[:2] == b"MM":
        e = ">"
    else:
        return False
    try:
        off = struct.unpack(e + "I", t[4:8])[0]
        cnt = struct.unpack(e + "H", t[off:off + 2])[0]
        tags = [struct.unpack(e + "H", t[off + 2 + 12 * k:off + 4 + 12 * k])[0]
                for k in range(cnt)]
        nxt = struct.unpack(e + "I", t[off + 2 + 12 * cnt:off + 6 + 12 * cnt])[0]
    except struct.error:
        return False
    return tags == [0x0112] and nxt == 0


def _png(d, c):
    i = 8
    n = len(d)
    while i + 8 <= n:
        ln = struct.unpack(">I", d[i:i + 4])[0]
        typ = d[i + 4:i + 8]
        i += 12 + ln
        if typ in PNG_TEXT:
            c["c_text"] += 1
        elif typ not in PNG_HARMLESS:
            c["c_unknown"] += 1
        if typ == b"IEND":
            if d[i:].strip(b"\x00"):
                c["c_trail"] = 1
            return
    c["c_unknown"] += 1  # no IEND


def _webp(d, c):
    riff_end = 8 + struct.unpack("<I", d[4:8])[0]
    i = 12
    while i + 8 <= min(riff_end, len(d)):
        typ = d[i:i + 4]
        ln = struct.unpack("<I", d[i + 4:i + 8])[0]
        if typ in WEBP_TEXT:
            c["c_text"] += 1
        elif typ not in WEBP_HARMLESS:
            c["c_unknown"] += 1
        i += 8 + ln + (ln & 1)
    if d[riff_end:].strip(b"\x00"):
        c["c_trail"] = 1


def exif_counts(paths):
    """Return {path: counts} from exiftool tag names. Values are discarded."""
    out = {}
    for k in range(0, len(paths), 200):
        chunk = paths[k:k + 200]
        p = subprocess.run(["exiftool", "-j", "-a", "-u", "-e", "-G0:1",
                            "-charset", "filename=utf8", "-@", "-"],
                           input="\n".join(chunk).encode(), capture_output=True)
        if not p.stdout.strip():
            raise SystemExit(f"exiftool produced no output (exit {p.returncode})")
        for rec in json.loads(p.stdout):
            src = rec.get("SourceFile")
            out[src] = classify(rec.keys())
    return out


def classify(keys):
    c = {k: 0 for k in COLS if not k.startswith("c_")}
    for key in keys:
        if key == "SourceFile":
            continue
        parts = key.split(":")
        fam0, fam1, tag = (parts + ["", ""])[:3] if len(parts) == 3 else (parts[0], "", parts[-1])
        if fam0 in ("File", "ExifTool", "Composite"):
            continue
        if fam0 == "ICC_Profile":
            continue
        is_orient = fam0 == "EXIF" and fam1 == "IFD0" and tag == "Orientation"
        hit = False
        if RE_GPS.search(tag) or fam1 == "GPS" or "GPS" in fam1:
            c["gps"] += 1; hit = True
        if RE_LOC.search(tag) and not RE_GPS.search(tag):
            c["location"] += 1; hit = True
        if RE_SERIAL.search(tag):
            c["serial"] += 1; hit = True
        if RE_OWNER.search(tag):
            c["owner"] += 1; hit = True
        if RE_DEVICE.search(tag):
            c["device"] += 1; hit = True
        if fam0 == "MakerNotes" or tag.lower().startswith("makernote"):
            c["makernote"] += 1; hit = True
        if RE_THUMB.search(tag):
            c["thumb"] += 1; hit = True
        if fam0 == "EXIF" and not is_orient:
            c["exif"] += 1; hit = True
        if fam0 == "XMP":
            c["xmp"] += 1; hit = True
        if fam0 == "IPTC":
            c["iptc"] += 1; hit = True
        if hit or is_orient:
            continue
        if fam0 in ALLOWED_FAMILY0:
            continue
        if fam0 == "PNG" and tag in PNG_STRUCT:
            continue
        c["residual"] += 1
    return c


def gather(argv):
    items = argv or [l.strip() for l in sys.stdin if l.strip()]
    files = []
    for it in items:
        if os.path.isdir(it):
            for root, _, names in os.walk(it):
                for nm in names:
                    if os.path.splitext(nm)[1].lower() in EXTS:
                        files.append(os.path.join(root, nm))
        elif os.path.isfile(it):
            files.append(it)
        else:
            print(f"missing: {it}", file=sys.stderr)
            raise SystemExit(2)
    return sorted(set(files))


def main():
    args = sys.argv[1:]
    tsv = None
    if args[:1] == ["--tsv"]:
        tsv, args = args[1], args[2:]
    files = gather(args)
    if not files:
        print("no files", file=sys.stderr)
        return 2
    ex = exif_counts(files)
    rows, totals, flagged = [], {k: 0 for k in COLS}, {k: 0 for k in COLS}
    for f in files:
        r = dict(ex.get(f) or {k: 0 for k in COLS if not k.startswith("c_")})
        if f not in ex:
            r["residual"] += 1  # exiftool did not read it: flag
        r.update(container_counts(f))
        rows.append((f, r))
        for k in COLS:
            totals[k] += r[k]
            flagged[k] += 1 if r[k] else 0
    if tsv:
        with open(tsv, "w") as fh:
            fh.write("path\t" + "\t".join(COLS) + "\n")
            for f, r in rows:
                fh.write(f + "\t" + "\t".join(str(r[k]) for k in COLS) + "\n")
    print(f"files\t{len(files)}")
    print("column\ttags\tfiles_with_any")
    for k in COLS:
        print(f"{k}\t{totals[k]}\t{flagged[k]}")
    bad = [f for f, r in rows if any(r[k] for k in BLOCKING)]
    print(f"files_failing\t{len(bad)}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
