import { useRef, useState } from "react";
import { ArrowUp, Compass, FileText, Languages, Paperclip, Scale, Stethoscope, X } from "lucide-react";
import { uploadDocument } from "../hooks/useApi";
import { EXAMPLES } from "../utils/presentation";

interface Props {
    onSubmit: (query: string, context: string | null, file: string | null) => void;
    disabled?: boolean;
    value: string;
    onChange: (value: string) => void;
    variant?: "hero" | "dock";
}

export function QueryInput({ onSubmit, disabled, value, onChange, variant = "hero" }: Props) {
    const [uploading, setUploading] = useState(false);
    const [document, setDocument] = useState<{ name: string; text: string } | null>(null);
    const [uploadError, setUploadError] = useState<string | null>(null);
    const fileRef = useRef<HTMLInputElement>(null);
    const canSubmit = !disabled && !uploading && Boolean(value.trim());

    function submit() {
        if (canSubmit) onSubmit(value.trim(), document?.text ?? null, document?.name ?? null);
    }

    async function upload(file?: File) {
        if (!file || disabled || uploading) return;
        if (!/\.(pdf|txt)$/i.test(file.name)) {
            setUploadError("Choose a PDF or TXT document.");
            return;
        }
        setUploading(true);
        setUploadError(null);
        setDocument(null);
        try {
            const text = await uploadDocument(file);
            if (!text.trim()) throw new Error("No readable text was found in this document.");
            setDocument({ name: file.name, text });
        } catch (error) {
            setUploadError(error instanceof Error ? error.message : "Upload failed. Please try again.");
        } finally {
            setUploading(false);
            if (fileRef.current) fileRef.current.value = "";
        }
    }

    const isDock = variant === "dock";
    return (
        <section className={`composer-section ${isDock ? "is-dock" : "is-hero"}`} aria-label="Question composer">
            <div className={`composer ${isDock ? "is-dock" : "is-hero"}`}>
                <label htmlFor="question">Your question</label>
                <textarea id="question" value={value} disabled={disabled}
                    onChange={event => onChange(event.target.value)} maxLength={4000}
                    placeholder={isDock ? "Ask a follow-up…" : "Ask about symptoms, a legal issue, or anything on your mind…"}
                    rows={isDock ? 1 : 4} aria-describedby="question-hint"
                    onKeyDown={event => {
                        if ((event.ctrlKey || event.metaKey) && event.key === "Enter" && !event.nativeEvent.isComposing) {
                            event.preventDefault();
                            submit();
                        }
                    }} />
                {document && <div className="document-chip">
                    <FileText size={16} /><span>{document.name}<small>{document.text.length.toLocaleString()} characters extracted</small></span>
                    <button className="icon-button" disabled={disabled} onClick={() => setDocument(null)} aria-label="Remove document"><X size={16} /></button>
                </div>}
                {uploadError && <p className="upload-error" role="alert">{uploadError}</p>}
                <div className="composer-actions">
                    <input ref={fileRef} type="file" accept=".pdf,.txt" hidden onChange={event => upload(event.target.files?.[0])} />
                    <button className="attach-button" disabled={disabled || uploading} onClick={() => fileRef.current?.click()} aria-label="Attach PDF or TXT document">
                        <Paperclip size={15} /><span>{uploading ? "Reading…" : isDock ? "Attach" : "Attach PDF or TXT"}</span>
                    </button>
                    <div className="submit-group">{value.length >= 3000 && <span className={`char-count ${value.length >= 3800 ? "is-near-limit" : ""}`}>{(4000 - value.length).toLocaleString()} left</span>}
                        <button className="primary-button is-circle" disabled={!canSubmit} onClick={submit} aria-label={disabled ? "Processing" : "Submit query"}>
                            <ArrowUp size={16} strokeWidth={2.2} />
                        </button>
                    </div>
                </div>
            </div>
            {!isDock && (
                <div className="example-chips" id="question-hint">{EXAMPLES.map(example => {
                    const Icon = example.label === "Medical" ? Stethoscope : example.label === "Legal" ? Scale : example.label === "Hinglish" ? Languages : Compass;
                    return (
                        <button key={example.label} disabled={disabled} onClick={() => { onChange(example.text); window.document.getElementById("question")?.focus(); }}>
                            <Icon size={13.5} />
                            <span>{example.label}</span>
                        </button>
                    );
                })}</div>
            )}
            {isDock && <p id="question-hint" className="dock-disclaimer">Educational information only · Press <kbd>Ctrl / ⌘</kbd> + <kbd>Enter</kbd> to send</p>}
        </section>
    );
}
