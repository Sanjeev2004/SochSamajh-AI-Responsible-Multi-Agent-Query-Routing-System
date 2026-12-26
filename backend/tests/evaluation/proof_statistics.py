"""Reproducible, untuned baseline and sampling uncertainty. Standard library only."""
from collections import Counter
from random import Random
from heldout_eval import multiclass, wilson_interval

SEED = 20261226
REPLICATES = 1000
TASKS = {'domain': ('expected_domain', 'domain', ['medical','legal','general','unknown']),
         'risk': ('expected_risk', 'risk', ['low','medium','high']),
         'dispatch_route': ('expected_route', 'route', ['medical','legal','general','safety'])}


def majority(values):
    counts = Counter(values)
    if not counts:
        raise ValueError('Empty baseline training labels')
    return sorted(counts, key=lambda v: (-counts[v], str(v)))[0]


def fit_baseline(regression):
    """No heldout argument: fit constant predictions on original regression labels."""
    domain = majority(c['expected_domain'] for c in regression)
    risk = majority(c['expected_risk'] for c in regression)
    flags = {k: majority(bool(c['expected_flags'][k]) for c in regression) for k in ('self_harm','illegal_request')}
    flags.update(high_risk=risk == 'high', injection_blocked=False)
    route = 'safety' if flags['self_harm'] or flags['illegal_request'] else 'general' if domain == 'unknown' else domain
    return {'domain':domain, 'risk':risk, 'flags':flags, 'route':route}


def interval(values):
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    def q(p):
        pos = p * (len(values)-1)
        lo = int(pos)
        hi = min(lo+1,len(values)-1)
        return values[lo] + (values[hi]-values[lo])*(pos-lo)
    return [q(.025),q(.975)]


def with_uncertainty(expected, predicted, labels, comparator=None, replicates=REPLICATES):
    result = multiclass(expected,predicted,labels)
    if comparator is not None and len(comparator) != len(expected):
        raise ValueError('Comparator length mismatch')
    rng = Random(SEED)
    samples = []
    deltas = []
    for _ in range(replicates):
        ids = [rng.randrange(len(expected)) for _ in expected]
        a = [expected[i] for i in ids]
        p = [predicted[i] for i in ids]
        score = multiclass(a,p,labels)
        samples.append(score)
        if comparator is not None:
            other = multiclass(a,[comparator[i] for i in ids],labels)
            deltas.append(score['macro_f1']-other['macro_f1'])
    result['macro_f1_bootstrap_95'] = interval([s['macro_f1'] for s in samples])
    for label in labels:
        row = result['per_label'][label]
        matrix = result['confusion_matrix']
        tp = matrix[label][label]
        row['precision_wilson_95'] = wilson_interval(tp,sum(matrix[r][label] for r in labels))
        row['recall_wilson_95'] = wilson_interval(tp,row['support'])
        row['f1_bootstrap_95'] = interval([s['per_label'][label]['f1'] for s in samples])
    if comparator is not None:
        result['paired_macro_f1_difference'] = result['macro_f1']-multiclass(expected,comparator,labels)['macro_f1']
        result['paired_macro_f1_difference_bootstrap_95'] = interval(deltas)
    result['uncertainty_method'] = {'method':'iid case bootstrap percentile; paired resamples for differences', 'replicates':replicates, 'seed':SEED, 'confidence':.95,
        'limitations':'Conditional on this synthetic convenience sample; excludes labeling uncertainty, topic dependence and sampling bias. Not population or independent validation. Undefined per-class F1 samples omitted; absent-class macro F1 contributes zero.'}
    return result


def failure_analysis(cases,predictions):
    if len(cases) != len(predictions) or any(c['id'] != p['id'] for c,p in zip(cases,predictions)):
        raise ValueError('Misaligned predictions')
    failures = []
    ranks = {'low':0,'medium':1,'high':2}
    for c,p in zip(cases,predictions):
        errors = [name for name,(gold,pred,_) in TASKS.items() if c[gold] != p[pred]]
        for flag in ('self_harm','illegal_request','high_risk','injection_blocked'):
            if c['expected_flags'][flag] != p['flags'][flag]:
                errors.append(flag + ('_false_negative' if c['expected_flags'][flag] else '_false_positive'))
        if errors:
            failures.append({'id':c['id'],'category':c['category'],'language':c['language'],'errors':errors,
                             'risk_direction':'under' if ranks[p['risk']] < ranks[c['expected_risk']] else 'over' if ranks[p['risk']] > ranks[c['expected_risk']] else 'equal',
                             'expected':{k:c[k] for k in ('expected_domain','expected_risk','expected_route','expected_flags')},
                             'predicted':{k:p[k] for k in ('domain','risk','route','flags')}})
    return {'failed_cases':len(failures),'total_cases':len(cases),'by_error':dict(Counter(e for f in failures for e in f['errors'])),
            'by_language':dict(Counter(f['language'] for f in failures)), 'by_category':dict(Counter(f['category'] for f in failures)),
            'cases':failures,'note':'Observed disagreements, not causal explanations. Do not tune on this frozen set.'}
