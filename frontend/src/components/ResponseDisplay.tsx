import { AlertTriangle, Ban, FileText, Paperclip } from "lucide-react";
import type { RouterResponse } from "../types";
import { responseState } from "../utils/presentation";

interface Props { result: RouterResponse; query?: string; attachedFile?: string; streamingText?: string | null; }

// Render plain text without HTML injection; retain all content, whitespace and
// mixed-language text. Paragraph boundaries improve long-answer readability.
export function AnswerText({ text }: { text: string }) {
    return <div className="answer-prose">{text.split(/\n\s*\n/).map((paragraph, index) => <p key={index}>{paragraph}</p>)}</div>;
}

export function ResponseDisplay({ result, query, attachedFile, streamingText }: Props) {
    const streaming = streamingText !== null && streamingText !== undefined;
    const text = streaming ? streamingText : result.response;
    const state = responseState({ ...result, response: text || "" });
    const highRisk = result.safety_flags.high_risk || result.classification.risk_level === "high";
    const specialist = ["medical", "legal"].includes(result.classification.domain);
    return <article className="response-document" aria-label="Response" aria-busy={streaming}>
        <header className="question-heading"><span className="section-label">Submitted question</span><h2>{query}</h2>
            {attachedFile && <p className="attachment-label"><Paperclip size={14} />{attachedFile}</p>}
        </header>
        {state === "blocked" && <div className="notice danger" role="status"><Ban size={18} /><div><strong>Blocked by safety guardrails</strong><p>{result.injection_blocked ? "The server blocked this request as a prompt-injection attempt." : "The request was routed to a safety response for illegal intent."}</p></div></div>}
        {state === "abstained" && <div className="notice warning" role="status"><FileText size={18} /><div><strong>Abstained · insufficient retrieval evidence</strong><p>The returned response reports that no reliable source was found. The guidance below is the server's fallback.</p></div></div>}
        {state !== "blocked" && (highRisk || specialist) && <div className={`notice ${highRisk ? "danger" : "warning"}`}>
            <AlertTriangle size={18} /><div><strong>{highRisk ? "High-risk question" : `${result.classification.domain === "medical" ? "Medical" : "Legal"} information`}</strong><p>{highRisk ? "Do not rely on this response alone for an urgent or unsafe situation. Seek appropriate professional or emergency support." : "This response is educational information, not a substitute for advice from a qualified professional."}</p></div>
        </div>}
        <div className="answer-label section-label">{streaming ? "Receiving response" : state === "blocked" || state === "safety" ? "Safety response" : "Response"}</div>
        {text?.trim() ? <AnswerText text={text} /> : <p className="empty-response">{streaming ? "Waiting for response text…" : "The server returned no response text. You can edit your question and try again."}</p>}
        <section className="source-section" aria-label="Sources"><h3>Sources <span className="metadata">{result.sources?.length ?? 0}</span></h3>
            {result.sources?.length ? <ol>{result.sources.map((source, index) => <li key={`${source.source}-${index}`}><strong>{source.title || source.source}</strong><span className="source-origin">{source.source}</span>{source.snippet && <p>{source.snippet}</p>}</li>)}</ol> : <p className="muted">{streaming ? "Sources will appear when the response is complete, if provided." : "No sources were returned for this response."}</p>}
        </section>
        {!!result.disclaimers?.length && <section className="disclaimer-section"><h3>Disclaimer</h3>{result.disclaimers.map((text, index) => <p key={index}>{text}</p>)}</section>}
    </article>;
}
