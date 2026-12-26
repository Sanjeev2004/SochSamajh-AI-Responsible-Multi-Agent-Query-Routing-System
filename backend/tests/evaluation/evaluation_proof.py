"""Zero-key proof bundle. No installs, network requests or heldout tuning."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from uuid import uuid4
from heldout_eval import evaluate, write_report, RESULTS, summarize
from heldout_integrity import FROZEN_ROOT, REGRESSION_PATH, read_json, digest
from proof_statistics import TASKS, fit_baseline, with_uncertainty, failure_analysis
from guardrail_proof import evaluate_guardrails
from retrieval_proof import evaluate_retrieval


def build_report():
    # The baseline is fit before accessing any heldout labels.
    reference = read_json(REGRESSION_PATH)
    constants = fit_baseline(reference)
    reference_hash = digest(REGRESSION_PATH)
    decision = evaluate()  # includes integrity checks and blocks incomplete scores
    cases = read_json(FROZEN_ROOT / 'dataset.json')
    predictions = []
    for case in cases:
        start = perf_counter()
        prediction = {'id':case['id'], **constants}
        prediction['latency_seconds'] = perf_counter()-start
        predictions.append(prediction)
    baseline = {'name':'regression majority-label constant predictor', 'training_count':len(reference), 'training_sha256':reference_hash,
                'parameters':constants,'tie_rule':'lexicographic label order',
                'limitations':'No language understanding. Injection defaults false because original regression lacks injection labels. Timing measures dictionary construction only, not user latency.',
                'metrics':summarize(cases,predictions), 'failure_analysis':failure_analysis(cases,predictions)}
    comparison = {}
    for task,(expected,predicted,labels) in TASKS.items():
        gold = [c[expected] for c in cases]
        base = [p[predicted] for p in predictions]
        baseline['metrics'][task] = with_uncertainty(gold,base,labels)
        comparison[task] = None
        if decision['status'] == 'complete':
            comparison[task] = with_uncertainty(gold,[p[predicted] for p in decision['predictions']],labels,base)
    if decision['status'] == 'complete':
        decision['failure_analysis'] = failure_analysis(cases,decision['predictions'])
    retrieval = evaluate_retrieval()
    guardrails = evaluate_guardrails()
    if reference_hash != digest(REGRESSION_PATH):
        raise ValueError('Baseline reference changed during evaluation')
    files = ['evaluation_proof.py','proof_statistics.py','guardrail_proof.py','retrieval_proof.py','retrieval_corpus_manifest.json']
    return {'schema_version':'1.0.0', 'created_at_utc':datetime.now(timezone.utc).isoformat(),
            'status':'complete' if decision['status'] == retrieval['status'] == 'complete' else 'partial',
            'proof_code_sha256':{name:digest(Path(__file__).with_name(name)) for name in files},
            'baseline':baseline,'router':decision,'router_vs_baseline':comparison,'guardrails':guardrails,'retrieval':retrieval,
            'cost':{'model_requests':0,'provider_inference_cost_usd':0,'basis':'offline configuration and blocked socket connections; zero provider calls, not a billing measurement',
                    'token_usage':None,'infrastructure_cost':None,'live_latency':None},
            'interpretation':'Synthetic assistant labels, no independent validation. Confusion matrices use expected rows and predicted columns. Complete means execution completed, not safety or quality passed. No tuning on heldout cases.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--require-runtime',action='store_true',help='Exit nonzero if production routing or retrieval could not run')
    args = parser.parse_args()
    report = build_report()
    output = args.output or RESULTS / ('proof-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid4().hex[:8]+'.json')
    write_report(report,output)
    print('Proof:',report['status'],'| baseline cases:',report['baseline']['metrics']['domain']['count'],
          '| router:',report['router']['status'],'| retrieval:',report['retrieval']['status'],
          '| guardrail disagreements:',len(report['guardrails']['failures']),'| output:',output)
    return 2 if args.require_runtime and report['status'] != 'complete' else 0

if __name__ == '__main__':
    raise SystemExit(main())
