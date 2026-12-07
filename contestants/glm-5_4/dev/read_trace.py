#!/usr/bin/env python3
"""Read bot trace files (GLM54_TRACE). Usage:
  uv run python dev/read_trace.py <file-or-dir> [--from T] [--to T] [--every N] [--errors]
"""
import glob
import json
import sys


def load(path):
    if glob.glob(path + "/*.jsonl") and not path.endswith(".jsonl"):
        files = sorted(glob.glob(path + "/*.jsonl"))
    else:
        files = [path]
    out = []
    for f in files:
        rows = []
        errs = []
        cur_err = None
        for line in open(f):
            if cur_err is not None:
                if line[:1] in (" ", "\n", "\t", "File", "Trace") or line.startswith("  "):
                    cur_err.append(line)
                    continue
                errs.append("".join(cur_err))
                cur_err = None
            if line.startswith("ERR "):
                cur_err = [line[4:]]
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                pass
        if cur_err:
            errs.append("".join(cur_err))
        out.append((f, rows, errs))
    return out


def main():
    a = sys.argv[1:]
    path = a[0]
    t_from = -1e9
    t_to = 1e9
    every = 1
    show_err = False
    i = 1
    while i < len(a):
        if a[i] == "--from":
            t_from = float(a[i + 1]); i += 2
        elif a[i] == "--to":
            t_to = float(a[i + 1]); i += 2
        elif a[i] == "--every":
            every = int(a[i + 1]); i += 2
        elif a[i] == "--errors":
            show_err = True; i += 1
        else:
            i += 1
    for f, rows, errs in load(path):
        print(f"== {f}: rows={len(rows)} errors={len(errs)}")
        if show_err:
            for e in errs[:5]:
                print(e)
        k = 0
        for r in rows:
            t = r.get("t", 0.0)
            if t_from <= t <= t_to:
                if k % every == 0:
                    print(json.dumps(r, ensure_ascii=False))
                k += 1


if __name__ == "__main__":
    main()
