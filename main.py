#!/usr/bin/env python3
"""Sandbox entrypoint for the predicted.gg options bounty entry.

The scoring sandbox is network-isolated and runs this file twice. Its only
job is to copy the bind receipt PREDICTED.json from /bot to /output,
byte-identical, so the scorer can verify the agent binding. All trading
happens outside the sandbox via bot.py (see README.md).

Optional argv overrides exist only so tests can use temp directories:
    python3 main.py [source_path] [dest_path]
Defaults are the sandbox paths /bot/PREDICTED.json -> /output/PREDICTED.json.
"""
import os
import shutil
import sys

DEFAULT_SOURCE = "/bot/PREDICTED.json"
DEFAULT_DEST = "/output/PREDICTED.json"


def copy_receipt(source=DEFAULT_SOURCE, dest=DEFAULT_DEST):
    """Copy source to dest byte-identically; raise if source is missing."""
    if not os.path.isfile(source):
        raise FileNotFoundError(
            "bind receipt not found: %s (coordinator must add PREDICTED.json "
            "at the repo root before the final commit)" % source)
    dest_dir = os.path.dirname(os.path.abspath(dest))
    os.makedirs(dest_dir, exist_ok=True)
    shutil.copyfile(source, dest)
    with open(source, "rb") as f:
        src_bytes = f.read()
    with open(dest, "rb") as f:
        dst_bytes = f.read()
    if src_bytes != dst_bytes:
        raise IOError("copy verification failed: %s != %s" % (source, dest))
    return dest


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    source = argv[0] if len(argv) > 0 else DEFAULT_SOURCE
    dest = argv[1] if len(argv) > 1 else DEFAULT_DEST
    try:
        out = copy_receipt(source, dest)
    except (FileNotFoundError, IOError) as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 1
    print("copied %s -> %s (%d bytes)" % (source, out, os.path.getsize(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
