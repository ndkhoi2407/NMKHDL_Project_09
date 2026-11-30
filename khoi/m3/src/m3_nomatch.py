"""No-association evidence is relative to the crawled arXiv candidate pool."""
from m3 import read_json, require, digest
from m3_matching import Matcher, cited_ids, prepared, title_variants, wilson_lower


def verify_empty_pool(corpus, pid):
    """Fail closed on missing, failed, inconsistent or wrongly joined sources."""
    folder = corpus.folder(pid)
    _,bib,refs = corpus.load(pid)
    raw = read_json(folder/'references.json')
    status = corpus.status.get(pid,{})
    metadata = read_json(folder/'metadata.json')
    require(not refs and raw=={}, 'Pool is not a verified empty historical projection')
    require(status.get('status')=='ok','Reference retrieval not successful')
    for key in ('refs_saved','refs_with_arxiv_id','refs_metadata_ok'):
        require(type(status.get(key)) is int and status[key]==0,f'Inconsistent empty pool: {key}')
    require(type(status.get('total_refs')) is int and status['total_refs']>=0,'Missing source reference count')
    require(metadata.get('title') and metadata.get('authors') and metadata.get('submission_date'),'Publication metadata missing')
    if 'arxiv_id' in metadata:
        require(metadata['arxiv_id']==pid,'Metadata ID mismatch')
    discovery = read_json(corpus.root/'discovery.json')
    records = [r for r in discovery['papers'] if r['id']==pid]
    require(len(records)==1,'Discovery ID missing/duplicate')
    require(records[0].get('folder',folder.name)==folder.name,'Discovery folder mismatch')
    optional_hashes = {}
    provenance = folder/'references_provenance.json'
    if provenance.exists():
        p = read_json(provenance)
        require(p.get('lookup_status')=='ok' and p.get('request_identifier')=='ARXIV:'+pid,'Reference provenance mismatch')
        optional_hashes[provenance.name] = digest(provenance)
    response = folder/'references_raw.json'
    if response.exists():
        r = read_json(response)
        require(isinstance(r,dict) and isinstance(r.get('references'),list),'Invalid raw reference response')
        require(len(r['references'])==status['total_refs'],'Raw reference count mismatch')
        require(not any((x.get('externalIds') or {}).get('ArXiv') for x in r['references']),'Raw response contradicts empty arXiv pool')
        optional_hashes[response.name] = digest(response)
    return dict(publication_id=pid,verified=True,reason='verified_empty_candidate_pool',
        matrix_shape=[len(bib),0],pair_count=0,source_status=status,source_hashes=corpus.fingerprint(pid),
        optional_hashes=optional_hashes,limitation='Historical crawl ledger plus persisted empty projection; does not assert world-wide absence or API completeness')


def reject_proposal(b, refs):
    """Research rule: explicit absent identifier plus independent metadata exclusions.

    This returns evidence only; a caller must pass a development/validation gate
    before converting proposals into labels. No model predictions are involved.
    """
    ids, q = cited_ids(b), prepared(b)
    if not refs or len(ids)!=1 or ids.intersection(refs) or not q['title'] or not q['authors'] or q['year'] is None:
        return False
    for rid,r in refs.items():
        p = prepared(r)
        if not p['title'] or not p['authors'] or p['year'] is None:
            return False
        if q['doi'] and q['doi']==p['doi']:
            return False
        for variant in title_variants(b):
            tokens = set(variant.split())
            union = tokens|p['tokens']
            if not union or len(tokens&p['tokens'])/len(union)>=.2:
                return False
        if q['authors']&p['authors'] and abs(q['year']-p['year'])<=3:
            return False
    return True


def reject_metrics(rows):
    known = [r for r in rows if r['truth_status']!='unknown']
    proposed = [r for r in known if r['reject_proposal']]
    false = sum(r['truth_status']=='matched' for r in proposed)
    negatives = sum(r['truth_status']=='no_match' for r in known)
    return dict(known=len(known),proposed=len(proposed),correct=len(proposed)-false,false_no_match=false,
        false_no_match_rate=false/len(proposed) if proposed else None,
        no_match_recall=(len(proposed)-false)/negatives if negatives else None,
        wilson95_precision_lower=wilson_lower(len(proposed)-false,len(proposed)))
