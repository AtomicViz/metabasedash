"""Command line interface."""

import argparse
import json
import os
import re
import sys

from . import __version__
from .codec import EncodeError, decode, encode, identify
from .diff import diff_icds, has_breaking
from .docgen import to_html, to_markdown
from .model import ICDError
from .trace import build_trace, render_markdown, render_text, to_json
from .validate import has_errors, load_icd_file


def _load(args, check=True):
    return load_icd_file(args.icd, getattr(args, "requirements", None), check=check)


def cmd_validate(args):
    try:
        icd, reqs, issues = _load(args, check=False)
    except ICDError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2
    errors = [i for i in issues if i.severity == "error"]
    warnings = [i for i in issues if i.severity == "warning"]
    for i in errors + warnings:
        print(i)
    print("%s v%s: %d packet(s), %d error(s), %d warning(s)" % (icd.name, icd.version, len(icd.packets), len(errors), len(warnings)))
    if errors:
        return 1
    if warnings and args.strict:
        return 1
    return 0


def cmd_doc(args):
    icd, reqs, issues = _load(args)
    os.makedirs(args.out, exist_ok=True)
    base = args.name or re.sub(r"[^A-Za-z0-9.]+", "_", "%s_icd_v%s" % (icd.name.lower(), icd.version))
    written = []
    if args.format in ("md", "both"):
        path = os.path.join(args.out, base + ".md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(to_markdown(icd, reqs))
        written.append(path)
    if args.format in ("html", "both"):
        path = os.path.join(args.out, base + ".html")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(to_html(icd, reqs))
        written.append(path)
    for w in written:
        print("wrote", w)
    return 0


def _packet_for(icd, key):
    p = icd.packet(key)
    if p is None:
        raise ICDError("no packet %r in ICD (packets: %s)" % (key, ", ".join(p.name for p in icd.packets)))
    return p


def cmd_encode(args):
    icd, _reqs, _ = _load(args)
    try:
        p = _packet_for(icd, args.packet)
        if args.json_file:
            with open(args.json_file, "r", encoding="utf-8") as fh:
                values = json.load(fh)
        else:
            values = json.loads(args.json)
        if not isinstance(values, dict):
            raise ICDError("values must be a JSON object of field name -> value")
        frame = encode(p, values, force=args.force)
    except (ICDError, OSError, json.JSONDecodeError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    if args.out:
        with open(args.out, "wb") as fh:
            fh.write(frame)
        print("wrote %d bytes to %s" % (len(frame), args.out), file=sys.stderr)
    print(frame.hex(" ") if args.spaced else frame.hex())
    return 0


def _read_frame(args):
    if args.file:
        with open(args.file, "rb") as fh:
            return fh.read()
    text = sys.stdin.read() if args.hex == "-" else args.hex
    try:
        return bytes.fromhex(text.replace("0x", "").replace(":", "").replace(" ", "").replace("\n", ""))
    except ValueError:
        raise ICDError("--hex is not valid hexadecimal")


def cmd_decode(args):
    icd, _reqs, _ = _load(args)
    try:
        frame = _read_frame(args)
        p = _packet_for(icd, args.packet) if args.packet else None
        res = decode(icd, frame, p)
    except (ICDError, OSError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 2
    bad_crc = res.crc_present and not res.crc_ok
    flagged = res.flagged
    if args.json:
        print(json.dumps(res.to_json(), indent=2))
    else:
        print("%s (id 0x%02X, %s, %d bytes)" % (res.packet.name, res.packet.id, res.packet.direction, len(frame)))
        shown = [fv for fv in res.fields if fv.type != "spare" or fv.flags]
        w = max(len(fv.name) for fv in shown) if shown else 4
        for fv in shown:
            tail = ""
            if fv.type in ("uint", "int") and fv.raw != fv.value:
                tail = "  (raw %s)" % fv.raw
            flag = "  <-- " + ", ".join(x.replace("_", " ") for x in fv.flags) if fv.flags else ""
            print("  %-*s  %s%s%s%s" % (w, fv.name, fv.display, (" " + fv.units) if fv.units else "", tail, flag))
        if res.crc_present:
            print("  CRC-16/%s  %s (frame 0x%04X, computed 0x%04X)" % (
                res.packet.crc.upper(), "OK" if res.crc_ok else "MISMATCH", res.crc_actual, res.crc_expected))
        for wmsg in res.warnings:
            print("  warning:", wmsg)
    if bad_crc:
        return 2
    if flagged or res.warnings:
        return 1
    return 0


def cmd_diff(args):
    try:
        old, _, _ = load_icd_file(args.old, getattr(args, "requirements", None))
        new, _, _ = load_icd_file(args.new)
    except ICDError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2
    changes = diff_icds(old, new)
    brk = [c for c in changes if c.severity == "breaking"]
    comp = [c for c in changes if c.severity == "compatible"]
    if args.json:
        print(json.dumps({"old": old.version, "new": new.version, "breaking": [c.to_json() for c in brk],
                          "compatible": [c.to_json() for c in comp]}, indent=2))
    else:
        print("%s: v%s -> v%s" % (new.name, old.version, new.version))
        for title, group in (("BREAKING", brk), ("COMPATIBLE", comp)):
            if group:
                print("\n%s (%d)" % (title, len(group)))
                for c in group:
                    print("  %-34s %-24s %s" % (c.where, c.kind, c.message))
        print("\n%d breaking, %d compatible change(s)" % (len(brk), len(comp)))
        if not changes:
            print("No interface changes.")
    return 1 if brk else 0


def cmd_trace(args):
    icd, reqs, _ = _load(args)
    if reqs is None:
        print("error: no requirements file (set icd.requirements_file or pass --requirements)", file=sys.stderr)
        return 2
    t = build_trace(icd, reqs)
    if args.format == "json":
        print(json.dumps(to_json(t), indent=2))
    elif args.format == "md":
        print(render_markdown(t, icd))
    else:
        print(render_text(t, icd))
    return 1 if (args.fail_on_uncovered and t["uncovered"]) else 0


def build_parser():
    ap = argparse.ArgumentParser(prog="icdkit", description="ICD-as-code for binary telemetry and command packets.")
    ap.add_argument("--version", action="version", version="icdkit " + __version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def with_icd(p):
        p.add_argument("icd", help="ICD YAML file")
        p.add_argument("--requirements", help="requirements YAML (default: icd.requirements_file, relative to the ICD)")

    p = sub.add_parser("validate", help="check schema and semantics")
    with_icd(p)
    p.add_argument("--strict", action="store_true", help="exit non-zero on warnings too")
    p.set_defaults(fn=cmd_validate)

    p = sub.add_parser("doc", help="generate Markdown and HTML documentation")
    with_icd(p)
    p.add_argument("-o", "--out", default=".", help="output directory (default: .)")
    p.add_argument("--format", choices=["md", "html", "both"], default="both")
    p.add_argument("--name", help="output base name (default: derived from ICD name and version)")
    p.set_defaults(fn=cmd_doc)

    p = sub.add_parser("encode", help="encode a JSON object into a frame")
    with_icd(p)
    p.add_argument("--packet", required=True, help="packet name or id")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--json", help="values as a JSON object")
    g.add_argument("--json-file", help="file containing the JSON object")
    p.add_argument("--out", help="also write raw bytes to this file")
    p.add_argument("--force", action="store_true", help="allow values outside the valid range")
    p.add_argument("--spaced", action="store_true", help="print hex with spaces between bytes")
    p.set_defaults(fn=cmd_encode)

    p = sub.add_parser("decode", help="decode a frame into engineering units")
    with_icd(p)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--hex", help="frame as hex ('-' reads stdin)")
    g.add_argument("--file", help="binary frame file")
    p.add_argument("--packet", help="packet name or id (default: identify from the id bits)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(fn=cmd_decode)

    p = sub.add_parser("diff", help="classify changes between two ICD versions")
    p.add_argument("old")
    p.add_argument("new")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_diff)

    p = sub.add_parser("trace", help="requirements traceability matrix")
    with_icd(p)
    p.add_argument("--format", choices=["text", "md", "json"], default="text")
    p.add_argument("--fail-on-uncovered", action="store_true", help="exit 1 if any requirement is uncovered")
    p.set_defaults(fn=cmd_trace)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except ICDError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0
