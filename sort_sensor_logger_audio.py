#!/usr/bin/env python3
"""
Extract only the .mp4 audio from Sensor Logger zip exports and sort it into
four buckets: Normal, Smiling, Frowning, Pinching Nose.

How each recording gets its label (first one that works wins):
  1. The "Audio Type" questionnaire answer in the recordings CSV
  2. Keywords in the recording name (typos included):
       normal / nomal            -> Normal
       smil / simil / smile      -> Smiling
       frown / frowing / frowning-> Frowning
       nasal / pinch             -> Pinching Nose
  3. Otherwise -> _unsorted  (check these by hand)

Zips are matched to CSV rows by their timestamp + device ID
(e.g. "2026-12-12_20-42-45-1b90d6a6..."), so a renamed or typo'd file name
still finds its questionnaire answer.

Usage (in Terminal, not inside Python):
  python3 sort_sensor_logger_audio.py INPUT_FOLDER OUTPUT_FOLDER [RECORDINGS_CSV]

If RECORDINGS_CSV is left out, the script looks for a .csv file in INPUT_FOLDER.

Output:
  OUTPUT_FOLDER/Normal/..., /Smiling/..., /Frowning/..., /Pinching Nose/...,
  /_unsorted/...  and sorting_log.csv listing where every file went and why.
Each mp4 is renamed after its zip so nothing overwrites anything.
"""

import csv
import json
import re
import sys
import zipfile
from pathlib import Path

BUCKETS = ["Normal", "Smiling", "Frowning", "Pinching Nose"]

# Questionnaire answers -> bucket (answers are lower-cased and stripped first)
QUESTIONNAIRE_MAP = {
    "normal": "Normal",
    "smiling": "Smiling",
    "frowning": "Frowning",
    "pinching nose": "Pinching Nose",
}

# File-name keywords -> bucket (checked on the name part only, lower-cased)
NAME_PATTERNS = [
    (re.compile(r"no?r?mal"), "Normal"),          # normal, nomal
    (re.compile(r"s[im]+i?l(e|ing)"), "Smiling"),  # smile, smiling, similing
    (re.compile(r"frow"), "Frowning"),            # frown, frowning, frowing
    (re.compile(r"nasal|pinch"), "Pinching Nose"),
]

# "<name>-YYYY-MM-DD_HH-MM-SS-<32 hex>"  or just the timestamp part
ID_RE = re.compile(r"(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}-[0-9a-f]{32})$", re.I)


def recording_id(stem: str):
    m = ID_RE.search(stem)
    return m.group(1).lower() if m else stem.lower()


def name_part(stem: str):
    m = ID_RE.search(stem)
    return stem[: m.start()] if m else ""


def label_from_name(stem: str):
    name = name_part(stem).lower()
    for pat, bucket in NAME_PATTERNS:
        if pat.search(name):
            return bucket
    return None


def label_from_questionnaire(raw: str):
    if not raw or not raw.strip():
        return None
    try:
        answers = json.loads(raw).get("Audio Type")
    except (json.JSONDecodeError, AttributeError):
        return None
    if not answers:
        return None
    if isinstance(answers, str):
        answers = [answers]
    for a in answers:
        bucket = QUESTIONNAIRE_MAP.get(str(a).strip().lower())
        if bucket:
            return bucket
    return None


def load_csv(csv_path: Path):
    labels = {}
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            fname = (row.get("File Name") or "").strip()
            if not fname:
                continue
            q = label_from_questionnaire(row.get("Questionnaire", ""))
            if q:
                labels[recording_id(Path(fname).stem)] = q
    return labels


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)

    in_dir = Path(sys.argv[1]).expanduser()
    out_dir = Path(sys.argv[2]).expanduser()
    if len(sys.argv) > 3:
        csv_path = Path(sys.argv[3]).expanduser()
    else:
        found = sorted(in_dir.glob("*.csv"))
        csv_path = found[0] if found else None

    q_labels = {}
    if csv_path and csv_path.exists():
        q_labels = load_csv(csv_path)
        print(f"Read {len(q_labels)} questionnaire answers from {csv_path.name}")
    else:
        print("No recordings CSV found - labelling from file names only")

    zips = sorted(p for p in in_dir.rglob("*.zip") if out_dir not in p.parents)
    if not zips:
        print(f"No .zip files found in {in_dir}")
        sys.exit(1)

    out_dir.mkdir(parents=True, exist_ok=True)
    log_rows, counts = [], {}

    for zp in zips:
        rid = recording_id(zp.stem)
        q = q_labels.get(rid)
        n = label_from_name(zp.stem)
        if q:
            bucket, how = q, "questionnaire"
            if n and n != q:
                how += f" (name says {n} - CHECK)"
        elif n:
            bucket, how = n, "file name"
        else:
            bucket, how = "_unsorted", "no questionnaire answer, no keyword in name"

        try:
            with zipfile.ZipFile(zp) as zf:
                mp4s = [i for i in zf.infolist()
                        if i.filename.lower().endswith(".mp4") and not i.is_dir()]
                if not mp4s:
                    log_rows.append([zp.name, bucket, "", "NO MP4 IN ZIP"])
                    continue
                dest_dir = out_dir / bucket
                dest_dir.mkdir(exist_ok=True)
                for info in mp4s:
                    extra = "" if len(mp4s) == 1 else f"_{Path(info.filename).stem}"
                    dest = dest_dir / f"{zp.stem}{extra}.mp4"
                    with zf.open(info) as src, open(dest, "wb") as dst:
                        while chunk := src.read(1 << 20):
                            dst.write(chunk)
                    note = how + (" | EMPTY MP4" if info.file_size == 0 else "")
                    log_rows.append([zp.name, bucket, dest.name, note])
                    counts[bucket] = counts.get(bucket, 0) + 1
        except zipfile.BadZipFile:
            log_rows.append([zp.name, bucket, "", "CORRUPT / NOT A ZIP"])

    with open(out_dir / "sorting_log.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["zip_file", "bucket", "saved_as", "how_labelled"])
        w.writerows(log_rows)

    print(f"\nProcessed {len(zips)} zip files -> {out_dir}")
    for b in BUCKETS + ["_unsorted"]:
        print(f"  {b:<14} {counts.get(b, 0)}")
    flagged = [r for r in log_rows if "CHECK" in r[3] or r[3].isupper() or "EMPTY" in r[3]]
    if flagged:
        print(f"\n{len(flagged)} file(s) need a look (see sorting_log.csv):")
        for r in flagged:
            print(f"  {r[0]}: {r[3]}")


if __name__ == "__main__":
    main()
