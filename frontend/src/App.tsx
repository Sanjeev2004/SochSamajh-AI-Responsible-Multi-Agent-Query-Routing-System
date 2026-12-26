import { useEffect, useRef, useState } from "react";
import { Check, CircleHelp, History, Menu, MessageSquare, Plus, ShieldCheck, ThumbsDown, ThumbsUp, X } from "lucide-react";
import { getHealth, routeQueryStream, sendFeedback } from "./hooks/useApi";
import { HealthResponse, HistoryItem, RouterResponse } from "./types";
import { QueryInput } from "./components/QueryInput";
import { ResponseDisplay } from "./components/ResponseDisplay";
import { RequestInspector } from "./components/RequestInspector";
import { EXAMPLES, errorHeading } from "./utils/presentation";
import { LoadingState } from "./components/LoadingState";

export default function App() {
    const [draft, setDraft] = useState("");
    const [health, setHealth] = useState<HealthResponse | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [loading, setLoading] = useState(false);
    const [streamingText, setStreamingText] = useState<string | null>(null);
    const [result, setResult] = useState<RouterResponse | null>(null);
    const [query, setQuery] = useState("");
    const [file, setFile] = useState<string | null>(null);
    const [elapsed, setElapsed] = useState<number | null>(null);
    const [composerKey, setComposerKey] = useState(0);
    const [sidebarOpen, setSidebarOpen] = useState(false);
    const [feedback, setFeedback] = useState<"idle" | "sending" | "sent">("idle");
    const [feedbackError, setFeedbackError] = useState(false);
    const [history, setHistory] = useState<HistoryItem[]>(() => {
        try {
            const saved = JSON.parse(localStorage.getItem("sochsamajh_history") || "[]");
            return Array.isArray(saved) ? saved.filter(item => item?.result?.classification && item?.result?.safety_flags && typeof item.query === "string").slice(0, 20) : [];
        } catch { return []; }
    });
    const abortRef = useRef<AbortController | null>(null);
    const generation = useRef(0);
    useEffect(() => {
        try { localStorage.setItem("sochsamajh_history", JSON.stringify(history)); } catch { /* Storage may be disabled. */ }
    }, [history]);
    useEffect(() => {
        let active = true;
        const refresh = () => getHealth().then(data => { if (active) setHealth(data); });
        refresh();
        const timer = setInterval(refresh, 15000);
        return () => { active = false; clearInterval(timer); abortRef.current?.abort(); };
    }, []);

    function reset() {
        generation.current++;
        abortRef.current?.abort();
        setLoading(false);
        setResult(null);
        setStreamingText(null);
        setError(null);
        setDraft("");
        setQuery("");
        setFile(null);
        setElapsed(null);
        setFeedback("idle");
        setFeedbackError(false);
        setComposerKey(key => key + 1);
        setSidebarOpen(false);
    }

    function submit(text: string, context: string | null, fileName: string | null) {
        abortRef.current?.abort();
        const id = ++generation.current;
        const started = performance.now();
        setQuery(text);
        setFile(fileName);
        setLoading(true);
        setStreamingText("");
        setResult(null);
        setError(null);
        setElapsed(null);
        setFeedback("idle");
        setFeedbackError(false);
        let pending: RouterResponse | null = null;
        abortRef.current = routeQueryStream(text, context, {
            onMetadata(data) {
                if (id !== generation.current) return;
                pending = {
                    response: "", classification: data.classification,
                    disclaimers: data.disclaimers ?? [], safety_flags: data.safety_flags,
                    request_id: data.request_id, sources: [], pipeline_trace: data.pipeline_trace ?? [],
                    pii_redacted: data.pii_redacted, injection_blocked: data.injection_blocked,
                    grounded: data.grounded, retrieval_best_score: data.retrieval_best_score,
                    retrieval_mode: data.retrieval_mode,
                };
                setResult(pending);
            },
            onToken(token) {
                if (id === generation.current) setStreamingText(previous => (previous ?? "") + token);
            },
            onDone(data) {
                if (id !== generation.current) return;
                if (!pending) {
                    setError("The response was incomplete. Please try again.");
                    setLoading(false);
                    setStreamingText(null);
                    return;
                }
                const complete = { ...pending, response: data.full_text, request_id: data.request_id, sources: data.sources ?? [], pipeline_trace: data.pipeline_trace ?? pending.pipeline_trace };
                setResult(complete);
                setStreamingText(null);
                setLoading(false);
                setElapsed((performance.now() - started) / 1000);
                setHistory(previous => [{ id: data.request_id, query: text, result: complete, timestamp: new Date().toISOString(), attached_file: fileName ?? undefined }, ...previous.filter(item => item.id !== data.request_id)].slice(0, 20));
            },
            onError(message) {
                if (id === generation.current) {
                    setError(message); setStreamingText(null); setLoading(false); setResult(null);
                }
            },
        });
    }

    async function rate(rating: "up" | "down") {
        if (!result || loading || feedback !== "idle") return;
        const id = generation.current;
        setFeedback("sending");
        setFeedbackError(false);
        try {
            await sendFeedback(result.request_id, query, result.response, rating);
            if (id === generation.current) setFeedback("sent");
        } catch {
            if (id === generation.current) { setFeedback("idle"); setFeedbackError(true); }
        }
    }

    function chooseExample(text: string) {
        setDraft(text);
        setSidebarOpen(false);
        document.getElementById("question")?.focus();
    }
    function selectHistory(item: HistoryItem) {
        generation.current++;
        setResult(item.result);
        setQuery(item.query);
        setFile(item.attached_file ?? null);
        setStreamingText(null);
        setError(null);
        setElapsed(null);
        setFeedback("idle");
        setFeedbackError(false);
        setSidebarOpen(false);
    }
    return (
        <div className="app-shell">
            <a className="skip-link" href="#workspace">Skip to workspace</a>
            <aside className={`sidebar ${sidebarOpen ? "is-open" : ""}`} aria-label="Workspace navigation">
                <div className="rail-brand"><a href="#workspace" className="brand"><ShieldCheck size={21} /><span>SochSamajh <b>AI</b></span></a>
                    <button className="icon-button mobile-menu" aria-label={sidebarOpen ? "Close navigation" : "Open navigation"} aria-expanded={sidebarOpen} aria-controls="rail-content" onClick={() => setSidebarOpen(!sidebarOpen)}>{sidebarOpen ? <X size={20} /> : <Menu size={20} />}</button>
                </div>
                <div id="rail-content" className="rail-content">
                    <button className="new-query" onClick={reset}><Plus size={16} />New query</button>
                    <div className="rail-label"><History size={14} />Recent queries</div>
                    <div className="history-list">{history.length ? history.map(item => <button key={item.id} disabled={loading} aria-current={result?.request_id === item.id ? "true" : undefined} className="history-item" onClick={() => selectHistory(item)}><MessageSquare size={14} /><span>{item.query}<small>{item.result.classification.domain}</small></span></button>) : <p className="rail-empty">No recent queries.<br />Completed responses appear here.</p>}</div>
                    <div className="rail-examples"><div className="rail-label">Example prompts</div>{EXAMPLES.map(example => <button disabled={loading} key={example.label} onClick={() => chooseExample(example.text)}><span>{example.label}</span><small>{example.text}</small></button>)}</div>
                    <p className="rail-footer">Recent queries are saved in this browser.</p>
                </div>
            </aside>
            <div className="main-shell">
                <header className="topbar"><span>Workspace <span className="slash">/</span> <strong>Query console</strong></span><span className="service-status"><span className="connection-dot" />{health === null ? "Connecting" : health.status === "ok" ? "Service connected" : "Service unavailable"}</span></header>
                <main id="workspace" className="workspace" tabIndex={-1}>
                    <div className="workspace-grid">
                        <div className="conversation">
                            <header className="page-heading"><h1>New query</h1><p>Ask a medical, legal, or general question. Review the response and its routing details.</p></header>
                            <QueryInput key={composerKey} value={draft} onChange={setDraft} onSubmit={submit} disabled={loading} />
                            {error && <div role="alert" className="notice danger error-banner"><CircleHelp size={19} /><div><strong>{errorHeading(error)}</strong><p>{/\b429\b/.test(error) ? "Too many requests. Wait before submitting again. Your question is preserved above." : "Your question is preserved above. Check the connection and try again."}</p><details><summary>Technical details</summary><p>{error}</p></details></div></div>}
                            {loading && <><LoadingState hasMetadata={!!result} hasText={!!streamingText} /><button className="text-button cancel-button" onClick={() => { generation.current++; abortRef.current?.abort(); setLoading(false); setStreamingText(null); setResult(null); }}><X size={14} />Stop request</button></>}
                            {!result && !loading && !error && <section className="empty-state"><MessageSquare size={22} /><h2>No response yet</h2><p>Submit a question to view the answer, sources, and safety information.</p><small>Educational information only. Not a substitute for professional advice.</small></section>}
                            {result && <><ResponseDisplay result={result} query={query} attachedFile={file ?? undefined} streamingText={streamingText} />{!loading && <div className="feedback-bar"><span>{feedback === "sent" ? <><Check size={15} />Feedback recorded</> : "Was this response useful?"}</span>{feedback !== "sent" && <div><button disabled={feedback === "sending"} onClick={() => rate("up")}><ThumbsUp size={15} />Helpful</button><button disabled={feedback === "sending"} onClick={() => rate("down")}><ThumbsDown size={15} />Needs work</button></div>}{feedbackError && <p role="alert">Feedback could not be saved. Please try again.</p>}</div>}</>}
                        </div>
                        <RequestInspector result={result} health={health} elapsed={elapsed} loading={loading} />
                    </div>
                </main>
            </div>
        </div>
    );
}
