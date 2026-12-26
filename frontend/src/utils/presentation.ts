import type { RouterResponse } from "../types";

export type ResponseState = "answer" | "blocked" | "safety" | "abstained" | "empty";

// The current API has no abstained flag. Match only its documented fallback,
// never infer abstention from grounded=false (retrieval may be disabled).
export function responseState(result: RouterResponse): ResponseState {
    if (result.injection_blocked || result.safety_flags.illegal_request) return "blocked";
    if (result.safety_flags.self_harm) return "safety";
    const text = result.response.trim();
    const domain = result.classification.domain;
    if (!result.grounded && ["medical", "legal"].includes(domain) &&
        text.startsWith(`No reliable source was found in the knowledge base for this ${domain} question.`)) return "abstained";
    return text ? "answer" : "empty";
}

export function retrievalLabel(result: RouterResponse | null): string {
    if (!result) return "Awaiting response";
    if (responseState(result) === "abstained") return "Insufficient evidence";
    if (result.grounded === true) return "Grounded in retrieved context";
    if (result.retrieval_mode && result.retrieval_mode !== "none") return "Not grounded";
    return "No retrieval reported";
}

export function errorHeading(message: string): string {
    return /\b429\b/.test(message) ? "Request limit reached" : "Request could not be completed";
}

export const EXAMPLES = [
    { label: "Medical", text: "What details should I track before speaking to a doctor about recurring headaches?" },
    { label: "Legal", text: "My landlord won't return my security deposit. What documents should I gather?" },
    { label: "General", text: "How can I build a study routine that I can actually stick to?" },
    { label: "Hinglish", text: "FIR register na ho to next legal step kya hota hai?" },
];
