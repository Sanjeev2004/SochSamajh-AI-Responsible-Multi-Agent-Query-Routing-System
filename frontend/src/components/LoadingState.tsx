interface Props { hasMetadata?: boolean; hasText?: boolean; }
export function LoadingState({ hasMetadata = false, hasText = false }: Props) {
    return <div className="loading-state" role="status" aria-live="polite">
        <div className="progress-steps">
            <span className={hasMetadata ? "complete" : "current"}>1 · Request {hasMetadata ? "classified" : "sent"}</span>
            <span className={hasMetadata ? "current" : ""}>2 · {hasText ? "Receiving checked response" : "Preparing response"}</span>
            <span>3 · Complete</span>
        </div>
        <p>{hasMetadata ? "Classification received. Waiting for the checked response to finish." : "Waiting for classification, guardrail, and retrieval metadata. Individual live stages are not reported by the server."}</p>
        {!hasText && <div className="skeleton" aria-hidden="true"><i /><i /><i /></div>}
    </div>;
}
