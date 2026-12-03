from collections import Counter, defaultdict
import json
import pyarrow.parquet as pq
from build_corpus import OUT, DATA
from course_schema import schema_for
from run_matching import csv_read

def run():
    metrics=json.loads((OUT/"metrics.json").read_text())
    counts=json.loads((OUT/"corpus_counts.json").read_text())
    counts["predictions"]=metrics["prediction_rows"]
    shards={}
    for name,expected in counts.items():
        files=sorted((DATA/name).glob("*.parquet"))
        assert files
        total=0
        for f in files:
            tab=pq.read_table(f)
            assert tab.schema.equals(schema_for(name))
            tab.validate(full=True)
            total+=len(tab)
        assert total==expected,(name,total,expected)
        shards[name]=len(files)
    splits={r["arxiv_id"]:r for r in csv_read(OUT/"splits.csv")}
    membership=Counter((r["source"],r["partition"]) for r in splits.values())
    assert membership=={("manual","train"):3,("manual","valid"):1,("manual","test"):1,("automatic","train"):498,("automatic","valid"):1,("automatic","test"):1}
    wanted=set()
    pool=defaultdict(set)
    for b in pq.ParquetDataset(DATA/"bibtex").read(columns=["arxiv_id","citation_key"]).to_batches():
        for p,k in zip(*[c.to_pylist() for c in b.columns]):
            if p in splits:
                assert (p,k) not in wanted
                wanted.add((p,k))
    for r in pq.read_table(DATA/"references",columns=["arxiv_id","ref_arxiv_id"]).to_pylist():
        pool[r["arxiv_id"]].add(r["ref_arxiv_id"])
    labels={(r["arxiv_id"],r["citation_key"]):r for r in csv_read(OUT/"labels.csv")}
    rr=[]
    for r in pq.read_table(DATA/"predictions").to_pylist():
        p,k=r["arxiv_id"],r["citation_key"]
        wanted.remove((p,k))
        assert r["partition"]==splits[p]["partition"]
        top=[r[f"cand_{i}"] for i in range(1,6) if r[f"cand_{i}"]]
        assert len(top)==len(set(top))==min(5,len(pool[p])) and set(top)<=pool[p]
        truth=r["groundtruth_arxiv_id"]
        label=labels.get((p,k))
        assert (label or {}).get("groundtruth_arxiv_id") in (truth, "" if truth is None else truth)
        if splits[p]["source"]=="automatic": assert label
        if truth: assert truth in pool[p]
        if label and r["partition"]=="test": rr.append(1/(top.index(truth)+1) if truth in top else 0)
    assert not wanted and len(rr)==metrics["metrics"]["test_all"]["queries"]
    assert abs(sum(rr)/len(rr)-metrics["metrics"]["test_all"]["mrr_at_5"])<1e-12
    card=["---","configs:"]
    for name in counts:
        card.extend([f"- config_name: {name}","  data_files:","  - split: train",f"    path: data/{name}/*.parquet"])
    card+=["---","","# arXiv reference matching | Group 09, individual range","","Assigned range: 2608.24007 through 2608.29006. The predictions partition column identifies the model split. Automatic labels use a conservative title matcher. A null ground truth can indicate a weak no-match, a reviewed no-match, or an unreviewed entry. The local labels.csv distinguishes these cases by key and source.","",f"Manual review pending: {metrics['pending']} entries. The reported metrics describe the labels available for this run.","","| Table | Rows | Shards |","|---|---:|---:|"]
    card+=[f"| {n} | {v:,} | {shards[n]} |" for n,v in counts.items()]
    (OUT/"dataset/README.md").write_text("\n".join(card),encoding="utf-8")
    report=dict(rows=counts,shards=shards,independent_test_mrr5=sum(rr)/len(rr),checks=["schema and row counts","publication splits","complete prediction keys","candidate ownership","label coverage","MRR@5 recomputation"])
    (OUT/"validation.json").write_text(json.dumps(report,indent=2))
    print(report)
if __name__=="__main__": run()
