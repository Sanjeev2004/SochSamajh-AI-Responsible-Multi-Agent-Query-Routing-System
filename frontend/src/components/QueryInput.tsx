import { useRef, useState } from "react";
import { ArrowUp, FileText, Paperclip, X } from "lucide-react";
import { uploadDocument } from "../hooks/useApi";
import { EXAMPLES } from "../utils/presentation";

interface Props {
    onSubmit: (query: string, context: string | null, file: string | null) => void;
    disabled?: boolean;
    value: string;
    onChange: (value: string) => void;
}

export function QueryInput({ onSubmit, disabled, value, onChange }: Props) {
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

    return (
        <section className="composer-section" aria-label="Question composer">
            <div className="composer">
                <label htmlFor="question">Your question</label>
                <textarea id="question" value={value} disabled={disabled}
                    onChange={event => onChange(event.target.value)} maxLength={4000}
                    placeholder="Describe your situation. Include relevant context, a timeline, or your location."
                    rows={5} aria-describedby="question-hint"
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
                    <button className="attach-button" disabled={disabled || uploading} onClick={() => fileRef.current?.click()}>
                        <Paperclip size={16} />{uploading ? "Reading document…" : "Attach document"}<small>PDF / TXT</small>
                    </button>
                    <div className="submit-group"><span className="metadata char-count">{value.length.toLocaleString()} / 4,000</span>
                        <button className="primary-button" disabled={!canSubmit} onClick={submit}>{disabled ? "Processing…" : "Submit query"}<ArrowUp size={16} /></button>
                    </div>
                </div>
            </div>
            <div id="question-hint" className="composer-hint"><span>Include only the personal details needed.</span><span><kbd>Ctrl / ⌘</kbd> + <kbd>Enter</kbd> to submit</span></div>
            <div className="example-chips"><span>Try an example</span>{EXAMPLES.slice(0, 3).map(example =>
                <button key={example.label} disabled={disabled} onClick={() => { onChange(example.text); window.document.getElementById("question")?.focus(); }}>{example.label}</button>
            )}</div>
        </section>
    );
}
