#!/usr/bin/env python3
r"""Count privacy-relevant metadata in raster images, without printing any value.

Usage:
    scan_image_metadata.py [--tsv OUT] PATH [PATH ...]

Each PATH is an image file or a directory (walked for .jpg/.jpeg/.jpe/.jfif/
.png/.webp/.gif/.tif/.tiff/.heic/.avif/.bmp/.ico, any case). With no PATH,
reads newline-separated paths from stdin, for example:

    git -c core.quotepath=false ls-files | grep -iE '\.(jpe?g|png|webp)$' \
        | python3 -I scripts/scan_image_metadata.py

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
  exif       tags in the EXIF family
  xmp        tags in the XMP family
  iptc       tags in the IPTC family
  residual   any other tag outside File/ExifTool/Composite/ICC_Profile/JFIF/
             PNG-structural/RIFF/APP14 families; exiftool read errors
  c_app      JPEG APPn segments other than a bare 16-byte APP0-JFIF, APP2-ICC and
             a bare 14-byte APP14-Adobe (every APP1, Exif or XMP, counts), and
             any marker outside the standard baseline/progressive set
  c_com      JPEG COM segments
  c_trail    1 if bytes follow the JPEG EOI marker / PNG IEND / RIFF end
  c_text     PNG tEXt/zTXt/iTXt/eXIf/tIME chunks, WebP EXIF/XMP chunks
  c_unknown  PNG/WebP ancillary chunks not in a known-harmless list, malformed
             containers, unknown containers, malformed ICC profiles
  c_icc      device-identifying ICC content, read from the container bytes:
             mmod (display vendor/model/serial), ndin, vcgt, vcgp, dscm (display
             name), meta tags; dmnd/dmdd and a non-zero header device model
             unless the profile maker is IEC (the standard sRGB profile); and
             cprt/desc text that is not a known vendor or colour-space string

The colour-defining part of the ICC profile is kept on purpose; exiftool's
ICC_Profile family is therefore not counted by name, and c_icc covers it.
No orientation tag is kept either: none of the site's images needed one.

Exit status: 0 if every column is zero in every file; 1 otherwise; 2 on error.
"""
import json
import os
import re
import struct
import subprocess
import sys
import zlib

EXTS = {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".webp", ".gif", ".tif", ".tiff",
        ".heic", ".avif", ".bmp", ".ico"}

COLS = ["gps", "location", "serial", "owner", "device", "makernote", "thumb",
        "exif", "xmp", "iptc", "residual",
        "c_app", "c_com", "c_trail", "c_text", "c_unknown", "c_icc"]
BLOCKING = COLS  # every column must be zero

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


JPEG_STD = ({0xC0, 0xC1, 0xC2, 0xC3, 0xC4, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB,
             0xCC, 0xCD, 0xCE, 0xCF, 0xDA, 0xDB, 0xDC, 0xDD})
ICC_DEVICE_TAGS = {b"mmod", b"ndin", b"vcgt", b"vcgp", b"dscm", b"meta"}
# cprt/desc text must be a generic vendor or colour-space string; anything else
# (a person's name, a display name) is counted in c_icc. "c2" with "FB" or "IX" are the
# desc/cprt of the compact sRGB profiles from Facebook and imgix.
RE_ICC_TEXT = re.compile(r"^\s*(Copyright\s.*(Apple|Hewlett-Packard|IEC|International Color"
                         r"|Adobe|Google|Microsoft|Facebook|Meta).*|"
                         r"No copyright, use freely|Public Domain|CC0|FB|IX|c2|"
                         r"sRGB.*|Display P3|Display profile|Adobe RGB.*|"
                         r"Generic .*|IEC 61966.*|.*sRGB IEC61966-2\.1.*)\s*$", re.I)


def icc_check(prof, c):
    """Count device-identifying content in an ICC profile (names only)."""
    if len(prof) < 132 or prof[36:40] != b"acsp":
        c["c_unknown"] += 1
        return
    iec = prof[48:52] == b"IEC "
    if prof[52:56] != b"\0\0\0\0" and not iec:
        c["c_icc"] += 1
    n = struct.unpack(">I", prof[128:132])[0]
    if 132 + 12 * n > len(prof):
        c["c_unknown"] += 1
        return
    for k in range(n):
        sig, off, ln = struct.unpack(">4sII", prof[132 + 12 * k:144 + 12 * k])
        if sig in ICC_DEVICE_TAGS or (sig in (b"dmnd", b"dmdd") and not iec):
            c["c_icc"] += 1
        if sig in (b"cprt", b"desc") and not RE_ICC_TEXT.search(_icc_text(prof[off:off + ln])):
            c["c_icc"] += 1  # free text that is not a known profile vendor string


def _icc_text(t):
    """Decode an ICC text, textDescription or mluc element (never printed)."""
    kind = t[:4]
    if kind == b"text":
        return t[8:].split(b"\0")[0].decode("latin1")
    if kind == b"desc":
        ln = struct.unpack(">I", t[8:12])[0]
        return t[12:12 + ln].split(b"\0")[0].decode("latin1")
    if kind == b"mluc":
        cnt, rs = struct.unpack(">II", t[8:16])
        out = []
        for r in range(cnt):
            ln, off = struct.unpack(">II", t[16 + rs * r + 4:16 + rs * r + 12])
            out.append(t[off:off + ln].decode("utf-16-be", "replace"))
        return " ".join(out)
    return ""


def container_counts(path):
    c = {"c_app": 0, "c_com": 0, "c_trail": 0, "c_text": 0, "c_unknown": 0,
         "c_icc": 0}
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
    icc = {}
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
            ok = ((app == 0 and body.startswith(b"JFIF\x00") and seglen == 16) or
                  (app == 2 and body.startswith(b"ICC_PROFILE\x00")) or
                  (app == 14 and body.startswith(b"Adobe") and seglen == 14))
            if app == 2 and ok:
                icc[body[12]] = body[14:]
            if not ok:
                c["c_app"] += 1
        elif m == 0xFE:
            c["c_com"] += 1
        elif m not in JPEG_STD:
            c["c_app"] += 1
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
    if icc:
        icc_check(b"".join(icc[k] for k in sorted(icc)), c)
    eoi = i + 2
    if d[eoi:].strip(b"\x00"):
        c["c_trail"] = 1


def _png(d, c):
    i = 8
    n = len(d)
    while i + 8 <= n:
        ln = struct.unpack(">I", d[i:i + 4])[0]
        typ = d[i + 4:i + 8]
        i += 12 + ln
        if typ == b"iCCP":
            body = d[i - 4 - ln:i - 4]
            try:
                icc_check(zlib.decompress(body[body.index(b"\0") + 2:]), c)
            except (ValueError, zlib.error):
                c["c_unknown"] += 1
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
        if typ == b"ICCP":
            icc_check(d[i + 8:i + 8 + ln], c)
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
            if "ExifTool:ExifTool:Error" in rec:
                out[src]["residual"] += 1  # exiftool could not read it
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
        if fam0 == "EXIF":
            c["exif"] += 1; hit = True
        if fam0 == "XMP":
            c["xmp"] += 1; hit = True
        if fam0 == "IPTC":
            c["iptc"] += 1; hit = True
        if hit:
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
