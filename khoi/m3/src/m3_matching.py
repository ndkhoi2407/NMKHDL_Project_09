"""Conservative, label-independent rules for the offline M3 experiment.

Scores rank evidence; they are NOT probabilities. No-match requires a separate
development-set validation gate. All candidates belong to the supplied pool.
"""
from functools import lru_cache
from difflib import SequenceMatcher
import re
import unicodedata
from urllib.parse import unquote

from m3 import arxiv, norm

VERSION = 'traditional-v5'


def cited_ids(b):
    # Never interpret the citing arxiv_id or a bare journal number as a cited ID.
    ids = set()
    for field in ('url', 'journal', 'eprint', 'doi', 'note'):
        value = unquote(str(b.get(field) or ''))
        pattern = r'(?:arxiv\s*:\s*|arxiv\.org/(?:abs|pdf)/|10\.48550/arxiv\.)([a-zA-Z][\w.-]*/\d{7}(?:v\d+)?|\d{4}\.\d{4,5}(?:v\d+)?)'
        found = re.findall(pattern, value, re.I)
        if field == 'eprint':
            found.append(value)
        for item in found:
            try:
                ids.add(arxiv(item))
            except ValueError:
                pass
    return ids


def normalized_doi(value):
    value = unquote(str(value or '')).strip().strip('{}')
    value = re.sub(r'^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)', '', value, flags=re.I)
    return value.casefold() if re.fullmatch(r'10\.\d{4,9}/\S+', value) else ''


@lru_cache(maxsize=65536)
def title(value):
    # Unicode and LaTeX spellings of Greek letters carry the same evidence.
    # Normalize compatibility characters BEFORE Greek transliteration (e.g. 𝛼).
    value = unicodedata.normalize('NFKC', value)
    greek = dict(zip('αβγδεζηθικλμνξοπρστυφχψω',
                     'alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau upsilon phi chi psi omega'.split()))
    value = ''.join(' ' + greek[c] + ' ' if c in greek else c for c in value.casefold())
    return norm(value).replace('_', ' ')


def title_variants(b):
    primary = title(str(b.get('title') or ''))
    variants = [primary]
    # Historical M2 bibitem parsing sometimes shifted a full title into authors
    # and a journal abbreviation into title. Recover evidence in memory only.
    # Do not invent a title from citation keys or from a candidate's metadata.
    if len(primary.split()) <= 2 or not any(c.isalpha() for c in primary):
        authors = b.get('authors') or []
        for author in ([authors] if isinstance(authors, str) else authors):
            candidate = title(str(author))
            if len(candidate.split()) >= 6 and len(candidate) >= 35:
                variants.append(candidate)
    return variants


@lru_cache(maxsize=65536)
def surnames(authors):
    result = set()
    for author in authors:
        words = norm(author.split(',')[0] if ',' in author else author).split()
        if words and words[-1] not in ('al', 'others', 'collaboration'):
            result.add(words[-1])
    return frozenset(result)


def prepared(b):
    t = title(str(b.get('title') or ''))
    authors = b.get('authors') or []
    if isinstance(authors, str):
        authors = [authors]
    year = str(b.get('year') or '')
    return dict(title=t, tokens=set(t.split()), authors=surnames(tuple(authors)),
                year=int(year) if year.isdigit() else None,
                doi=normalized_doi(b.get('doi')))


class Matcher:
    def __init__(self, refs):
        self.refs = refs
        self.prepared = {rid: prepared(r) for rid, r in refs.items()}

    def decide(self, b, allow_no_match=False):
        q = prepared(b)
        variants = title_variants(b)
        ids = cited_ids(b)
        ranks = []
        exact = set()
        for rid, r in self.prepared.items():
            similarities = []
            for variant in variants:
                tokens = set(variant.split())
                common = len(tokens & r['tokens'])
                union = len(tokens | r['tokens'])
                jac = common / union if union else 0
                seq = SequenceMatcher(None, variant, r['title'], autojunk=False).ratio() if jac >= .4 else 0
                similarities.append((jac, seq, variant))
            jac, seq, best_title = max(similarities)
            au = len(q['authors'] & r['authors']) / min(len(q['authors']), len(r['authors'])) if q['authors'] and r['authors'] else 0
            dy = abs(q['year'] - r['year']) if q['year'] and r['year'] else None
            hit = rid in ids or bool(q['doi'] and q['doi'] == r['doi'])
            if hit:
                exact.add(rid)
            score = .70 * jac + .20 * seq + .08 * au + .02 * (1 / (1 + dy) if dy is not None else 0)
            ranks.append(dict(id=rid, score=score, title_jaccard=jac, title_sequence=seq,
                              author_overlap=au, year_delta=dy,
                              title_recovered=best_title != q['title'], title_tokens=len(best_title.split())))
        ranks.sort(key=lambda x: (-x['score'], x['id']))
        top = ranks[0] if ranks else {}
        margin = top.get('score', 0) - (ranks[1]['score'] if len(ranks) > 1 else 0)
        result = dict(matched_arxiv_id='', status='unknown', score=top.get('score', 0),
                      reason='similarity_threshold', top=top, margin=margin,
                      candidates=ranks[:5], no_match_proposal=False)
        # Multiple cited identifiers cannot establish one target, even when none
        # occurs in this incomplete pool. A differing DOI is a veto, not a zero
        # feature that can be outweighed by a similar title.
        if len(ids) > 1:
            result['reason'] = 'conflicting_identifiers'
            return result
        if len(exact) == 1 and (not ids or ids == exact):
            rid = next(iter(exact))
            # Explicit identifiers can still disagree with the supplied title.
            evidence = next(r for r in ranks if r['id'] == rid)
            if q['doi'] and self.prepared[rid]['doi'] and q['doi'] != self.prepared[rid]['doi']:
                result['reason'] = 'conflicting_identifiers'
            elif q['title'] and self.prepared[rid]['title'] and evidence['title_jaccard'] < .15:
                result['reason'] = 'identifier_metadata_conflict'
            elif q['authors'] and self.prepared[rid]['authors'] and not (q['authors'] & self.prepared[rid]['authors']):
                # Even an exact identifier may be a parser error. Missing author
                # evidence is different from two present, disjoint author lists.
                result['reason'] = 'identifier_author_conflict'
            else:
                result.update(matched_arxiv_id=rid, status='matched', reason='exact_identifier', score=1.0)
            return result
        if len(exact) > 1 or (exact and ids != exact and ids):
            result['reason'] = 'conflicting_identifiers'
            return result
        if not ranks:
            result['reason'] = 'missing_candidates'
        elif not q['title'] or not any(r['title'] for r in self.prepared.values()):
            result['reason'] = 'missing_metadata'
        elif ids and not ids.intersection(self.refs):
            result['reason'] = 'explicit_id_outside_pool'
            result['no_match_proposal'] = all(r['title'] for r in self.prepared.values()) and top['title_jaccard'] < .2
        elif q['doi'] and self.prepared[top['id']]['doi'] and q['doi'] != self.prepared[top['id']]['doi']:
            result['reason'] = 'conflicting_identifiers'
        elif margin < .06 and top['title_jaccard'] >= .4:
            result['reason'] = 'ambiguous_matches'
        elif (top['title_jaccard'] >= .85 and top['title_sequence'] >= .94
              and top['author_overlap'] >= .5 and margin >= .06
              and (top['year_delta'] is not None and top['year_delta'] <= 2)):
            result.update(matched_arxiv_id=top['id'], status='matched', reason='title_author_year')
        elif (top['title_jaccard'] == 1 and top['title_tokens'] >= 6
              and top['author_overlap'] >= .5 and margin >= .06
              and (top['year_delta'] is None or top['year_delta'] <= 3)):
            result.update(matched_arxiv_id=top['id'], status='matched', reason='exact_long_title_author')
        elif not q['authors'] or q['year'] is None or not self.prepared[top['id']]['authors'] or self.prepared[top['id']]['year'] is None:
            result['reason'] = 'missing_metadata'
        elif top['title_jaccard'] < .2:
            result['reason'] = 'low_overlap_unproven_absence'
        if allow_no_match and result['no_match_proposal']:
            result.update(status='no_match', reason='validated_explicit_absent_id')
        return result


def wilson_lower(correct, total):
    if not total:
        return 0.0
    z = 1.96
    p = correct / total
    return (p + z*z/(2*total) - z*((p*(1-p)+z*z/(4*total))/total)**.5)/(1+z*z/total)


def no_match_gate(decisions):
    # Predeclared policy: never tune this gate on validation or test labels.
    proposed = [d for d in decisions if d['no_match_proposal']]
    correct = sum(d['truth_status'] == 'no_match' for d in proposed)
    lower = wilson_lower(correct, len(proposed))
    return dict(enabled=len(proposed) >= 30 and lower >= .9,
                proposed=len(proposed), correct=correct, wilson95_lower=lower,
                minimum_samples=30, required_lower=.9)
