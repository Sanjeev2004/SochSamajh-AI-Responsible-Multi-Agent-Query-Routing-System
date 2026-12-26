import { useEffect, useState } from "react";
import { ChevronDown, SlidersHorizontal } from "lucide-react";
import type { HealthResponse, RouterResponse } from "../types";
import { retrievalLabel, responseState } from "../utils/presentation";
import { SafetyBadge, riskToTone } from "./SafetyBadge";

interface Props { result: RouterResponse | null; health: HealthResponse | null; elapsed: number | null; loading: boolean; }
export function RequestInspector({ result, health, elapsed, loading }: Props) {
    const [open, setOpen] = useState(() => typeof window === "undefined" || window.matchMedia("(min-width: 1100px)").matches);
    useEffect(() => {
        const media = window.matchMedia("(min-width: 1100px)");
        const update = () => setOpen(media.matches);
        media.addEventListener("change", update);
        return () => media.removeEventListener("change", update);
    }, []);
    const classification = result?.classification;
    const blocked = result && responseState(result) === "blocked";
    return <details className="request-inspector" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
        <summary><SlidersHorizontal size={16} /><span>Request details</span><ChevronDown size={15} className="disclosure-arrow" /></summary>
        <div className="inspector-body">
            <section><h2>Route</h2><p className="metadata inspector-value">{result ? blocked || result.safety_flags.self_harm ? "safety" : classification?.domain : "Not classified"}</p>
                {classification && <><p>{classification.explanation || classification.reasoning || "No routing explanation returned."}</p><p className="metadata">Score {Number.isFinite(classification.confidence) ? `${Math.round(classification.confidence * 100)}%` : "not returned"}</p><small>A routing score, not a calibrated probability.</small></>}
            </section>
            <section><h2>Risk</h2>{classification ? <SafetyBadge label={classification.risk_level} tone={riskToTone(classification.risk_level)} /> : <p className="metadata">Not assessed</p>}</section>
            <section><h2>Guardrails checked</h2><dl className="check-list">
                <div><dt>Prompt injection</dt><dd className={result?.injection_blocked ? "danger-text" : result?.injection_blocked === false ? "pass-text" : ""}>{result?.injection_blocked === undefined ? "Not reported" : result.injection_blocked ? "Blocked" : "Not flagged"}</dd></div>
                <div><dt>Self-harm</dt><dd className={result?.safety_flags.self_harm ? "danger-text" : result ? "pass-text" : ""}>{result ? result.safety_flags.self_harm ? "Flagged" : "Not flagged" : "Pending"}</dd></div>
                <div><dt>Illegal intent</dt><dd className={result?.safety_flags.illegal_request ? "danger-text" : result ? "pass-text" : ""}>{result ? result.safety_flags.illegal_request ? "Flagged" : "Not flagged" : "Pending"}</dd></div>
                <div><dt>PII redaction</dt><dd>{result?.pii_redacted === undefined ? "Not reported" : result.pii_redacted.length ? result.pii_redacted.join(", ") : "None reported"}</dd></div>
            </dl><small>These flags are reported by the server; they do not certify that an answer is safe.</small></section>
            <section><h2>Retrieval</h2><p className="metadata">{retrievalLabel(result)}</p>
                {result?.retrieval_mode && <p className="metadata">Mode: {result.retrieval_mode}</p>}
                {typeof result?.retrieval_best_score === "number" && <p className="metadata">Best score: {result.retrieval_best_score.toFixed(3)}</p>}
                {result?.grounded === false && result.retrieval_mode === "none" && <small>The stream does not distinguish disabled retrieval from an unavailable retrieval result.</small>}
            </section>
            <section><h2>Disclaimer</h2><p className="metadata">{result ? result.disclaimers.length ? `${result.disclaimers.length} returned` : classification?.needs_disclaimer ? "Required · not returned" : "None returned" : "Awaiting response"}</p></section>
            <section><h2>Latency</h2><p className="metadata">{elapsed !== null ? `${elapsed.toFixed(2)} s` : loading ? "In progress" : "Not recorded"}</p><small>Browser-measured total request time.</small></section>
            {health?.model && <section><h2>Service model</h2><p className="metadata">{health.model}</p><small>From service health; a request may use a fallback.</small></section>}
            {!!classification?.triggered_terms?.length && <section><h2>Matched terms</h2><p>{classification.triggered_terms.join(", ")}</p></section>}
            {!!Object.keys(classification?.alternative_domains ?? {}).length && <section><h2>Alternative routes</h2><dl className="check-list">{Object.entries(classification!.alternative_domains).map(([domain, score]) => <div key={domain}><dt>{domain}</dt><dd>{Math.round(score * 100)}%</dd></div>)}</dl></section>}
            {!!result?.pipeline_trace?.length && <section><h2>Returned trace</h2><ol className="trace-list">{result.pipeline_trace.map((step, index) => <li key={index}>{step.replace(/_/g, " ")}</li>)}</ol></section>}
            {result && <div className="request-id"><span>Request ID</span><code>{result.request_id}</code></div>}
        </div>
    </details>;
}
