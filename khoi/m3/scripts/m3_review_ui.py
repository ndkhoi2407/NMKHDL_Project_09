"""Local review UI with continuous CSV saves. Start with --run output/m3-review."""
import argparse
import csv
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import sys
from threading import Lock
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from m3 import Corpus, LABEL_FIELDS, ranked, read_csv, read_json, require, write_csv


def label_file(run, selection, pid):
    require(pid in selection['manual'] + selection['auto'], 'Publication outside selected pool')
    return run / ('manual_labels.csv' if pid in selection['manual'] else f'auto_parts/{pid}.csv')


def save_decision(corpus, run, selection, pid, key, action, expected, reviewer):
    path = label_file(run, selection, pid)
    rows = list(read_csv(path))
    targets = [r for r in rows if r['publication_id'] == pid and r['citation_key'] == key]
    require(len(targets) == 1, 'Entry missing/duplicate in label CSV')
    row = targets[0]
    require(row['status'] == expected, 'Label changed in another window; reload before saving')
    require(expected == 'unknown', 'Confirmed labels are protected; edit CSV deliberately if correction needed')
    refs = corpus.load(pid)[2]
    if action == 'no_match':
        row.update(status='no_match', matched_arxiv_id='', confidence='', notes='Human reviewed: no match')
    elif action == 'skip':
        row.update(status='unknown', matched_arxiv_id='', confidence='', notes='Human skipped for later review')
    else:
        require(action in refs, 'Matched ID outside same-publication reference pool')
        row.update(status='matched', matched_arxiv_id=action, confidence='', notes='Human reviewed match')
    if pid in selection['auto']:
        row['reviewer'] = reviewer
    else:
        require(row['reviewer'] == selection['owners'][pid], 'Manual reviewer owner changed')
    temp = path.with_suffix(path.suffix + '.reviewing')
    require(not temp.exists(), f'Interrupted save: inspect {temp}')
    write_csv(temp, LABEL_FIELDS, rows)
    temp.replace(path)


def page(corpus, run, selection, pid, index, message='', reviewer=''):
    _, bib, refs = corpus.load(pid)
    path = label_file(run, selection, pid)
    rows = list(read_csv(path))
    labels = {r['citation_key']: r for r in rows if r['publication_id'] == pid}
    require(len(labels) == len(bib), 'Label CSV does not cover publication')
    pending = [i for i, b in enumerate(bib) if labels[b['citation_key']]['status'] == 'unknown']
    if index < 0:
        index = pending[0] if pending else 0
    index = min(max(index, 0), len(bib) - 1)
    b = bib[index]
    label = labels[b['citation_key']]
    def h(x): return escape(str(x or ''))
    nav = ' '.join(f'<a href="/?pid={p}">{p}</a>' for p in selection['manual'])
    total_done = sum(r['status'] != 'unknown' for r in labels.values())
    lines = ['<!doctype html><meta charset="utf-8"><title>M3 Local Review</title>',
             '<style>body{font:17px system-ui;max-width:1100px;margin:30px auto;line-height:1.5} .card{border:1px solid #aaa;padding:16px;margin:15px 0}button{font-size:17px;padding:8px} .muted{color:#555} .match{background:#e7f5e8}</style>',
             '<h1>M3 Local Review</h1>', f'<p>Manual pool: {nav}</p>',
             '<form method="get">Publication ID: <input name="pid" value="'+h(pid)+'"><button>Open</button></form>',
             f'<p>{h(message)}</p><p><b>{h(pid)}</b> · Entry {index+1}/{len(bib)} · Done {total_done}/{len(bib)} · Pending {len(pending)}</p>',
             f'<p><a href="/?pid={h(pid)}&i={max(0,index-1)}">← Previous</a> · <a href="/?pid={h(pid)}&i={min(len(bib)-1,index+1)}">Next →</a> · <a href="/?pid={h(pid)}&i=-1">First pending</a></p>',
             '<div class="card"><h2>BibTeX entry</h2>',
             f'<b>{h(b["citation_key"])}</b> · {h(b.get("title"))}<br>Authors: {h("; ".join(b.get("authors") or []))}<br>Year: {h(b.get("year"))}<br>DOI: {h(b.get("doi"))}<br>Journal: {h(b.get("journal"))}<br>URL: {h(b.get("url"))}<br>Status: <b>{h(label["status"])}</b> {h(label.get("matched_arxiv_id"))}</div>',
             '<form method="post"><input type="hidden" name="pid" value="'+h(pid)+'"><input type="hidden" name="key" value="'+h(b['citation_key'])+'"><input type="hidden" name="expected" value="'+h(label['status'])+'"><input type="hidden" name="i" value="'+str(index)+'"><input type="hidden" name="csrf" value="__CSRF__">',
             'Reviewer name (auto): <input name="reviewer" value="'+h(reviewer)+'">']
    for score, rid in ranked(b, refs):
        r = refs[rid]
        lines += ['<div class="card match">',
                  f'<b>{h(rid)}</b> · similarity {score:.4f}<br>{h(r.get("title"))}<br>Authors: {h("; ".join(r.get("authors") or []))}<br>Year: {h(r.get("year"))}<br>DOI: {h(r.get("doi"))}',
                  f'<br><button name="action" value="{h(rid)}">Match this reference</button></div>']
    lines += ['<p class="muted">Top five are suggestions. Check the full same-publication candidate pool before declaring No Match.</p>',
              f'<p><a href="/?pid={h(pid)}&i={index}&all=1">Show all {len(refs)} references</a></p>',
              '<button name="action" value="no_match">No Match</button> <button name="action" value="skip">Skip / Unknown</button></form>']
    return '\n'.join(lines), refs


def serve(corpus, run, port):
    selection = read_json(run / 'selection.json')
    token = secrets.token_urlsafe(24)
    save_lock = Lock()
    class Handler(BaseHTTPRequestHandler):
        def send(self, status, body):
            data = body.replace('__CSRF__', token).encode('utf8')
            self.send_response(status)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        def do_GET(self):
            try:
                query = parse_qs(urlparse(self.path).query)
                pid = query.get('pid', [selection['manual'][0]])[0]
                index = int(query.get('i', ['-1'])[0])
                if index < 0 and query.get('all') == ['1']:
                    entries = corpus.load(pid)[1]
                    pending = {r['citation_key'] for r in read_csv(label_file(run, selection, pid))
                               if r['publication_id'] == pid and r['status'] == 'unknown'}
                    index = next((i for i, b in enumerate(entries) if b['citation_key'] in pending), 0)
                body, refs = page(corpus, run, selection, pid, index)
                if query.get('all') == ['1']:
                    entries = corpus.load(pid)[1]
                    key = entries[max(0, min(index, len(entries)-1))]['citation_key']
                    for rid, ref in sorted(refs.items()):
                        body += ('<div class="card"><b>'+escape(rid)+'</b> '+escape(str(ref.get('title') or ''))+'<br>Authors: '+escape('; '.join(ref.get('authors') or []))+'<br>Year: '+escape(str(ref.get('year') or ''))+'<br><form method="post"><input type="hidden" name="csrf" value="__CSRF__"><input type="hidden" name="pid" value="'+escape(pid)+'"><input type="hidden" name="key" value="'+escape(key)+'"><input type="hidden" name="expected" value="unknown"><input type="hidden" name="i" value="'+str(index)+'"><input name="reviewer" placeholder="Reviewer name (auto)"><button name="action" value="'+escape(rid)+'">Match</button></form></div>')
                self.send(200, body)
            except (ValueError, OSError, KeyError) as e:
                self.send(400, '<h1>Review error</h1><p>'+escape(str(e))+'</p>')
        def do_POST(self):
            try:
                require(int(self.headers.get('Content-Length','0')) <= 4096, 'Request too large')
                form = parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode('utf8'), keep_blank_values=True)
                get = lambda k: form.get(k, [''])[0]
                require(get('csrf') == token, 'Invalid local form token')
                pid, index = get('pid'), int(get('i'))
                with save_lock:
                    save_decision(corpus, run, selection, pid, get('key'), get('action'), get('expected'), get('reviewer'))
                body, _ = page(corpus, run, selection, pid, index+1, 'Saved. Open First pending to continue.', get('reviewer'))
                self.send(200, body)
            except (ValueError, OSError, KeyError) as e:
                self.send(409, '<h1>Save rejected</h1><p>'+escape(str(e))+'</p><p>Reload the entry.</p>')
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    print(f'Open http://127.0.0.1:{port}/ ; Ctrl+C to stop', flush=True)
    server.serve_forever()


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', type=Path, default=ROOT / 'output/m3-review')
    p.add_argument('--data', type=Path, default=ROOT / 'data')
    p.add_argument('--port', type=int, default=8765)

    # Custom publication ID range
    p.add_argument('--prefix', default='2608')
    p.add_argument('--start', type=int, default=19007)
    p.add_argument('--end', type=int, default=24006)

    a = p.parse_args()
    corpus = Corpus(
        a.data,
        prefix=a.prefix,
        start=a.start,
        end=a.end,
    )
    serve(corpus, a.run, a.port)
