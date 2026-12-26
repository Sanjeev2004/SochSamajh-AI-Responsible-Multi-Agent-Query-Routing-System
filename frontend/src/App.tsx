import { useEffect, useRef, useState } from "react";
import { Check, CircleHelp, History, Menu, MessageSquare, Paperclip, Plus, ShieldCheck, SlidersHorizontal, ThumbsDown, ThumbsUp, X } from "lucide-react";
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
    const [inspectorOpen, setInspectorOpen] = useState(false);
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
        setInspectorOpen(false);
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
    const isActive = Boolean(result || loading || error);
    return (
        <div className="app-shell">
            <a className="skip-link" href="#workspace">Skip to workspace</a>
            <aside className={`sidebar ${sidebarOpen ? "is-open" : ""}`} aria-label="Workspace navigation">
                <div className="rail-brand"><a href="#workspace" className="brand"><span className="brand-mark"><ShieldCheck size={17} /></span><span>SochSamajh <b>AI</b></span></a>
                    <button className="icon-button mobile-menu" aria-label={sidebarOpen ? "Close navigation" : "Open navigation"} aria-expanded={sidebarOpen} aria-controls="rail-content" onClick={() => setSidebarOpen(!sidebarOpen)}>{sidebarOpen ? <X size={20} /> : <Menu size={20} />}</button>
                </div>
                <div id="rail-content" className="rail-content">
                    <button className="new-query" onClick={reset}><Plus size={16} />New chat</button>
                    <div className="rail-label"><History size={13} />Recent</div>
                    <div className="history-list">{history.length ? history.map(item => <button key={item.id} disabled={loading} aria-current={result?.request_id === item.id ? "true" : undefined} className="history-item" onClick={() => selectHistory(item)}><MessageSquare size={13} /><span>{item.query}<small>{item.result.classification.domain}</small></span></button>) : <p className="rail-empty">No chats yet.</p>}</div>
                    <p className="rail-footer">Saved privately on this device.</p>
                </div>
            </aside>
            <div className="main-shell">
                <header className="topbar">
                    <span className="topbar-breadcrumb"><strong>Assistant</strong></span>
                    <div className="topbar-actions">
                        {isActive && (
                            <button className={`details-toggle ${inspectorOpen ? "is-open" : ""}`} onClick={() => setInspectorOpen(open => !open)} aria-expanded={inspectorOpen}>
                                <SlidersHorizontal size={13} />
                                <span>Details</span>
                            </button>
                        )}
                        <span className={`service-status ${health === null ? "" : health.status === "ok" ? "is-connected" : "is-offline"}`}><span className="connection-dot" />{health === null ? "Connecting" : health.status === "ok" ? "Service connected" : "Service unavailable"}</span>
                    </div>
                </header>
                <main id="workspace" className={`chat-workspace ${isActive ? "is-active" : "is-empty"} ${inspectorOpen && isActive ? "has-inspector" : ""}`} tabIndex={-1}>
                    <div className="chat-main">
                        {!isActive ? (
                            <div className="chat-welcome">
                                <header className="page-heading">
                                    <h1>Ask clearly. Decide <em>safely.</em></h1>
                                    <p>Structured, private guidance for health, legal, and everyday questions.</p>
                                </header>
                                <QueryInput key={composerKey} value={draft} onChange={setDraft} onSubmit={submit} disabled={loading} variant="hero" />
                                <p className="quiet-disclaimer">For information only, not medical or legal advice · Personal IDs are masked automatically.</p>
                            </div>
                        ) : (
                            <>
                                <div className="chat-thread">
                                    {query && (
                                        <div className="chat-turn user-turn">
                                            <div className="user-bubble">
                                                <p>{query}</p>
                                                {file && <span className="user-attachment"><Paperclip size={12} />{file}</span>}
                                            </div>
                                        </div>
                                    )}
                                    {error && (
                                        <div role="alert" className="notice danger error-banner">
                                            <CircleHelp size={18} />
                                            <div>
                                                <strong>{errorHeading(error)}</strong>
                                                <p>{/\b429\b/.test(error) ? "Too many requests. Wait before submitting again. Your question is preserved below." : "Your question is preserved below. Check the connection and try again."}</p>
                                                <details><summary>Technical details</summary><p>{error}</p></details>
                                            </div>
                                        </div>
                                    )}
                                    {(loading || result) && (
                                        <div className="chat-turn assistant-turn">
                                            <span className="assistant-avatar" aria-hidden="true"><ShieldCheck size={15} /></span>
                                            <div className="assistant-body">
                                                {loading && !result && <LoadingState hasMetadata={false} hasText={false} />}
                                                {result && <ResponseDisplay result={result} query={query} attachedFile={file ?? undefined} streamingText={streamingText} hideQuestion />}
                                                {loading && (
                                                    <div className="stream-footer">
                                                        {result && <LoadingState hasMetadata={true} hasText={Boolean(streamingText)} />}
                                                        <button className="text-button cancel-button" onClick={() => { generation.current++; abortRef.current?.abort(); setLoading(false); setStreamingText(null); setResult(null); }}><X size={13} />Stop generating</button>
                                                    </div>
                                                )}
                                                {result && !loading && (
                                                    <div className="message-actions">
                                                        <button className={`msg-action ${feedback === "sent" ? "is-done" : ""}`} disabled={feedback !== "idle"} onClick={() => rate("up")} title="Helpful" aria-label="Mark response helpful">
                                                            {feedback === "sent" ? <><Check size={14} /><span>Recorded</span></> : <ThumbsUp size={14} />}
                                                        </button>
                                                        {feedback !== "sent" && (
                                                            <button className="msg-action" disabled={feedback !== "idle"} onClick={() => rate("down")} title="Needs work" aria-label="Mark response needs work">
                                                                <ThumbsDown size={14} />
                                                            </button>
                                                        )}
                                                        <button className="msg-action msg-action-text" onClick={() => setInspectorOpen(open => !open)}>
                                                            <SlidersHorizontal size={13} />
                                                            <span>{inspectorOpen ? "Hide details" : "Inspect route"}</span>
                                                        </button>
                                                        {feedbackError && <span className="feedback-inline-error" role="alert">Could not save feedback.</span>}
                                                    </div>
                                                )}
                                            </div>
                                        </div>
                                    )}
                                </div>
                                <div className="chat-dock">
                                    <div className="chat-dock-inner">
                                        <QueryInput key={composerKey} value={draft} onChange={setDraft} onSubmit={submit} disabled={loading} variant="dock" />
                                    </div>
                                </div>
                            </>
                        )}
                    </div>
                    {isActive && inspectorOpen && (
                        <aside className="inspector-drawer" aria-label="Request details">
                            <RequestInspector result={result} health={health} elapsed={elapsed} loading={loading} />
                        </aside>
                    )}
                </main>
            </div>
        </div>
    );
}
