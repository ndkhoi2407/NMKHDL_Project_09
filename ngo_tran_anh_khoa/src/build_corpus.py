"""Build flat corpus tables from the assigned local M1 and consolidated M2."""
from pathlib import Path
import os
import json
import re
import pyarrow as pa
import pyarrow.parquet as pq
from course_schema import schema_for

ROOT = Path(os.environ.get("M3_WORKSPACE", Path(__file__).resolve().parents[1])).resolve()
OUT = ROOT / "submission"
DATA = OUT / "dataset" / "data"

def write_table(name, rows):
    folder = DATA / name
    folder.mkdir(parents=True, exist_ok=True)
    schema = schema_for(name)
    batch = []
    index = total = 0
    def flush():
        file = folder / f"part-{index:05}.parquet"
        table = pa.Table.from_pylist(batch, schema=schema)
        for field in schema:
            if not field.nullable and table[field.name].null_count:
                raise ValueError(f"Null key in {name}.{field.name}")
        pq.write_table(table, file, compression="zstd")
        assert pq.ParquetFile(file).metadata.num_rows == len(batch)
    for row in rows:
        batch.append(row)
        total += 1
        if len(batch) == 100000:
            flush()
            batch.clear()
            index += 1
    if batch:
        flush()
    print(name, total, flush=True)
    return total

def stream(path):
    with path.open(encoding="utf-8-sig") as source:
        for line in source:
            if line.strip():
                yield json.loads(line)

def bib_entries():
    # Reserve original keys before suffixing collisions, including natural suffixes.
    from collections import defaultdict
    path = ROOT / "m2_final/bibtex.jsonl"
    reserved = defaultdict(set)
    for row in stream(path):
        reserved[row["arxiv_id"]].add(row["citation_key"])
    seen = defaultdict(int)
    for row in stream(path):
        pid, key = row["arxiv_id"], row["citation_key"]
        seen[pid,key] += 1
        if seen[pid,key] > 1:
            n = seen[pid,key]
            new_key = f"{key}__m3_{n}"
            while new_key in reserved[pid]:
                n += 1
                new_key = f"{key}__m3_{n}"
            reserved[pid].add(new_key)
            row["citation_key"] = new_key
        yield row

def refs(pid):
    records = json.loads((ROOT/"data"/pid.replace(".","-")/"references.json").read_text("utf-8-sig"))
    for rid, meta in (records or {}).items():
        rid = re.sub(r"^(\d{4})-(\d{4,5})$",r"\1.\2",rid)
        if re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-zA-Z.-]+/\d{7})",rid):
            yield dict(arxiv_id=pid,ref_arxiv_id=rid,ref_title=meta.get("title"),
                       ref_authors=meta.get("authors"),ref_submission_date=meta.get("submission_date"),ref_s2_id=meta.get("semantic_scholar_id"))

def main():
    ids = [f"2608.{n}" for n in range(24007,29007)]
    def papers():
        for pid in ids:
            path = ROOT.parent/"data"/pid.replace(".","-")/"metadata.json"
            record = json.loads(path.read_text("utf-8-sig"))
            yield dict(record,arxiv_id=pid)
    counts = {"papers":write_table("papers",papers()),"references":write_table("references",(r for p in ids for r in refs(p)))}
    for name in ("bibtex","elements","hierarchy"):
        counts[name] = write_table(name, bib_entries() if name=="bibtex" else stream(ROOT.parent/"m2_final"/f"{name}.jsonl"))
    (OUT/"corpus_counts.json").write_text(json.dumps(counts,indent=2))
if __name__=="__main__":
    main()
