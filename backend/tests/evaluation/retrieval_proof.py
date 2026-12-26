"""Chunk-level development retrieval evidence, distinct from heldout decision set."""
import importlib.util
import json
from pathlib import Path
import sys
from time import perf_counter
from heldout_eval import BACKEND, offline_environment, wilson_interval
from heldout_integrity import digest

CORPUS = BACKEND / 'rag' / 'data'
MANIFEST = Path(__file__).with_name('retrieval_corpus_manifest.json')
# Assistant authored after reading existing synthesized notes. Relevance means
# topic coverage in these notes, not external authority, currency or entailment.
QRELS = [
 ('r01','medical','Why might blood glucose remain elevated when insulin is ineffective?', ['Type 2 Diabetes']),
 ('r02','medical','Which note discusses inspection of feet and slow healing ulcers?', ['Diabetes Warning Signs and Foot Care']),
 ('r03','medical','Where can I read about mosquito prevention and dengue warning education?', ['Dengue Fever Warning Signs']),
 ('r04','medical','Which source discusses rabies exposure after an animal bite?', ['Dog Bite and Rabies Risk']),
 ('r05','medical','What material covers sensitivity to light and recurring headaches?', ['Migraines and Headaches']),
 ('r06','medical','Is there a note about allergens, wheezing and an asthma action plan?', ['Asthma and Breathing Symptoms']),
 ('r07','legal','Which note explains acknowledgment copies when police decline an FIR?', ['FIR and Police Complaint Process']),
 ('r08','legal','Where are warranties and defective goods grievances discussed?', ['Consumer Rights Basics']),
 ('r09','legal','Which reading covers rent renewal terms and lock-in clauses?', ['Tenancy and Rent Agreement Basics']),
 ('r10','legal','What source discusses payslips and termination letters?', ['Employment, Salary, and Termination Records']),
 ('r11','legal','Where are offer, acceptance and consideration explained?', ['Contracts and Basic Elements']),
 ('r12','legal','Where can I read about reproduction rights and fair dealing?', ['Copyright Basics']),
 ('r13','medical','How does gravitational lensing produce multiple quasar images?', []),
 ('r14','legal','Explain sourdough fermentation temperature for a rye loaf.', []),
 ('r15','medical','दमा में घरघराहट के बारे में कौन सा स्रोत है?', ['Asthma and Breathing Symptoms']),
 ('r16','legal','Kiraye ke agreement ki renewal sharton par kaunsa note hai?', ['Tenancy and Rent Agreement Basics']),
]


def corpus_chunks():
    expected = json.loads(MANIFEST.read_text(encoding='utf-8-sig'))['sha256']
    actual = {p.name:digest(p) for p in sorted(CORPUS.glob('*.txt'))}
    if expected != actual:
        raise ValueError('Retrieval corpus changed: relevance labels require review; do not silently refresh hashes')
    chunks = []
    for path in sorted(CORPUS.glob('*.txt')):
        for text in path.read_text(encoding='utf-8').split('\n\n'):
            text = text.strip()
            if text:
                chunks.append({'source':path.name,'domain':'medical' if 'medical' in path.name else 'legal', 'text':text,'heading':text.splitlines()[0]})
    return chunks


def citation_chunk(citation, chunks, domain):
    """Validate corpus membership, domain, title and literal snippet, not truth."""
    source = citation.get('source')
    snippet = citation.get('snippet')
    if not isinstance(source,str) or '/' in source or '\\' in source or not isinstance(snippet,str) or not snippet.strip():
        return None
    for chunk in chunks:
        if chunk['source'] == source and chunk['domain'] == domain == citation.get('domain') and snippet in chunk['text'] and citation.get('title') == chunk['heading'].strip('"')[:90]:
            return chunk
    return None


def gold_headings(chunks,domain,fragments):
    gold = set()
    for fragment in fragments:
        matches = [c['heading'] for c in chunks if c['domain'] == domain and fragment in c['heading']]
        if len(matches) != 1:
            raise ValueError('Ambiguous or missing chunk qrel: '+fragment)
        gold.add(matches[0])
    return gold


def evaluate_retrieval():
    chunks = corpus_chunks()
    for _,domain,_,fragments in QRELS:
        gold_headings(chunks,domain,fragments)
    report = {'status':'blocked','metrics':None,'predictions':[], 'corpus_sha256':json.loads(MANIFEST.read_text(encoding='utf-8-sig'))['sha256'],
              'scope':'actual keyword fallback only; no vector model, answer generation, citation entailment or authoritative fact validation',
              'provenance':'16 manually authored assistant synthetic development queries with chunk-level relevance labels from existing local notes; not independently validated',
              'qrels':[{'id':i,'domain':d,'query':q,'relevant_headings':sorted(gold_headings(chunks,d,f))} for i,d,q,f in QRELS]}
    missing = [m for m in ('pydantic','pydantic_settings') if importlib.util.find_spec(m) is None]
    if missing:
        report['blocker'] = {'missing_modules':missing}
        return report
    sys.path.insert(0,str(BACKEND))
    try:
        with offline_environment():
            from agents.retriever import Retriever
            # Avoid dependence on a previously initialized vector singleton.
            previous = Retriever._instance
            Retriever._instance = None
            try:
                retriever = Retriever()
                for name,domain,query,fragments in QRELS:
                    start = perf_counter()
                    sources,mode = retriever.get_relevant_sources_with_mode(query,domain,top_k=5)
                    elapsed = perf_counter()-start
                    if mode != 'keyword':
                        raise ValueError('Expected keyword-only retrieval')
                    citations = [s.model_dump() for s in sources]
                    matched = [citation_chunk(c,chunks,domain) for c in citations]
                    gold = gold_headings(chunks,domain,fragments)
                    report['predictions'].append({'id':name,'answerable':bool(gold),'citations':citations,'valid_citations':sum(c is not None for c in matched),
                        'hits':{str(k):any(c and c['heading'] in gold for c in matched[:k]) for k in (1,2,3,5)},'latency_seconds':elapsed})
            finally:
                Retriever._instance = previous
        rows = report['predictions']
        relevant = [r for r in rows if r['answerable']]
        irrelevant = [r for r in rows if not r['answerable']]
        count = sum(len(r['citations']) for r in rows)
        valid = sum(r['valid_citations'] for r in rows)
        report['metrics'] = {'answerable_count':len(relevant),'unanswerable_count':len(irrelevant),
            'hit_at_k':{str(k):{'value':sum(r['hits'][str(k)] for r in relevant)/len(relevant),'wilson_95':wilson_interval(sum(r['hits'][str(k)] for r in relevant),len(relevant))} for k in (1,2,3,5)},
            'unanswerable_any_retrieval_rate':sum(bool(r['citations']) for r in irrelevant)/len(irrelevant),
            'citation_membership_validity':{'valid':valid,'count':count,'rate':valid/count if count else None},
            'latency_scope':'single local call per query; first includes keyword corpus initialization; no model/network/API latency',
            'latency_seconds':[r['latency_seconds'] for r in rows]}
        report['status'] = 'complete'
    except Exception as exc:
        report['blocker'] = {'exception_type':type(exc).__name__}
    return report
