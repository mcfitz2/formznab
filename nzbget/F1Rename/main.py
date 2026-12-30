#!/usr/bin/env python3
"""Prefix formznab video files with the job's "Formula 1 SxxEyy".

Never exits 94 (POSTPROCESS_ERROR): that marks the download failed, and
Sonarr would blocklist a good release and grab another. A rename that
cannot happen leaves things exactly as they were before this existed --
the item waits for a manual import.
"""
import os
import re
import sys

POSTPROCESS_SUCCESS = 93
POSTPROCESS_NONE = 95

# Only jobs formznab titled. Its prefix is built in formznab/rss.py.
JOB_PREFIX = re.compile(r"^(Formula 1 S\d+E\d+) ")
HAS_EPISODE = re.compile(r"S\d+E\d+", re.IGNORECASE)
VIDEO = (".mkv", ".mp4", ".m4v", ".avi", ".ts")


def planned_renames(nzb_name, directory):
    """(src, dst) pairs for every video file that needs the prefix."""
    match = JOB_PREFIX.match(nzb_name)
    if not match or not os.path.isdir(directory):
        return []
    prefix = match.group(1)
    pairs = []
    for root, _dirs, files in os.walk(directory):
        for name in files:
            if name.lower().endswith(VIDEO) and not HAS_EPISODE.search(name):
                pairs.append((os.path.join(root, name), os.path.join(root, f"{prefix} {name}")))
    return pairs


def main():
    if os.environ.get("NZBPP_TOTALSTATUS") != "SUCCESS":
        return POSTPROCESS_NONE
    pairs = planned_renames(
        os.environ.get("NZBPP_NZBNAME", ""), os.environ.get("NZBPP_DIRECTORY", "")
    )
    renamed = 0
    for src, dst in pairs:
        if os.path.exists(dst):
            print(f"[WARNING] not renaming {src}: {dst} already exists")
            continue
        try:
            os.rename(src, dst)
        except OSError as e:
            print(f"[WARNING] could not rename {src}: {e}")
            continue
        print(f"[INFO] renamed {os.path.basename(src)} -> {os.path.basename(dst)}")
        renamed += 1
    return POSTPROCESS_SUCCESS if renamed else POSTPROCESS_NONE


if __name__ == "__main__":
    sys.exit(main())

