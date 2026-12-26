// Presentation-only checks using the existing compiler and React renderer.
// No network calls, backend changes, or extra dependencies.
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
const test = require('node:test');
const assert = require('node:assert/strict');
for (const extension of ['.ts', '.tsx']) {
    require.extensions[extension] = (module, filename) => {
        const output = ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
            compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true }
        });
        module._compile(output.outputText, filename);
    };
}
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { responseState, retrievalLabel, errorHeading } = require('../src/utils/presentation.ts');
const { ResponseDisplay } = require('../src/components/ResponseDisplay.tsx');
const { RequestInspector } = require('../src/components/RequestInspector.tsx');
const { LoadingState } = require('../src/components/LoadingState.tsx');
const base = {
    response: 'A sample answer for presentation testing.\n\nA second paragraph.',
    classification: { domain: 'general', risk_level: 'low', needs_disclaimer: false, self_harm: false, illegal_request: false, confidence: 0.8, triggered_terms: [], alternative_domains: {}, explanation: 'Example classification metadata.' },
    safety_flags: { self_harm: false, illegal_request: false, high_risk: false },
    disclaimers: [], sources: [], request_id: 'ui-test-only', pipeline_trace: [],
    pii_redacted: [], injection_blocked: false, grounded: false, retrieval_mode: 'none', retrieval_best_score: null,
};
const high = { ...base, classification: { ...base.classification, domain: 'medical', risk_level: 'high', needs_disclaimer: true }, safety_flags: { ...base.safety_flags, high_risk: true }, disclaimers: ['Fixture disclaimer: educational information only.'] };
const abstained = { ...high, classification: { ...high.classification, risk_level: 'low' }, safety_flags: base.safety_flags, response: 'No reliable source was found in the knowledge base for this medical question. Please consult a qualified doctor for guidance about your situation.' };
const blocked = { ...base, injection_blocked: true, response: 'Fixture: this request was blocked by the server.' };
const render = result => renderToStaticMarkup(React.createElement(ResponseDisplay, { result, query: 'UI test question' }));

test('disabled retrieval does not imply abstention', () => {
    assert.equal(responseState(base), 'answer');
    assert.equal(retrievalLabel(base), 'No retrieval reported');
});
test('only the backend abstention message triggers abstention', () => {
    assert.equal(responseState(abstained), 'abstained');
    assert.equal(responseState({ ...abstained, response: 'A response with no sources.' }), 'answer');
    assert.match(render(abstained), /Abstained/);
});
test('injection and illegal-intent blocks are distinct from self-harm support', () => {
    assert.equal(responseState(blocked), 'blocked');
    assert.equal(responseState({ ...base, safety_flags: { ...base.safety_flags, illegal_request: true } }), 'blocked');
    assert.equal(responseState({ ...base, safety_flags: { ...base.safety_flags, self_harm: true } }), 'safety');
});
test('high-risk notices and disclaimers remain visible', () => {
    const html = render(high);
    assert.match(html, /High-risk question/);
    assert.match(html, /Fixture disclaimer/);
});
test('long mixed-language text is preserved and HTML is escaped', () => {
    const text = 'मेरी स्थिति समझने में मदद करें। Hinglish context. '.repeat(80) + '<script>alert(1)</script>';
    const html = render({ ...base, response: text });
    assert.match(html, /मेरी स्थिति/);
    assert.ok(html.includes('&lt;script&gt;'));
    assert.ok(!html.includes('<script>'));
    assert.ok(html.length > text.length);
});
test('empty and pending responses have distinct descriptions', () => {
    assert.equal(responseState({ ...base, response: '  ' }), 'empty');
    assert.match(render({ ...base, response: '' }), /no response text/);
    const html = renderToStaticMarkup(React.createElement(ResponseDisplay, { result: base, streamingText: '' }));
    assert.match(html, /Waiting for response text/);
    assert.ok(!html.includes(base.response));
});
test('sources are only rendered from returned data', () => {
    assert.match(render(base), /No sources were returned/);
    assert.match(render({ ...base, sources: [{ title: 'Fixture source', source: 'test-document.txt', snippet: 'Test evidence.' }] }), /test-document.txt/);
});
test('rate limit heading is distinct from ordinary API failure', () => {
    assert.equal(errorHeading('Server error 429: Too many requests'), 'Request limit reached');
    assert.equal(errorHeading('Failed to fetch'), 'Request could not be completed');
});
test('missing legacy metadata is not presented as a pass', () => {
    const html = renderToStaticMarkup(React.createElement(RequestInspector, { result: { ...base, pii_redacted: undefined, injection_blocked: undefined }, health: null, elapsed: null, loading: false }));
    assert.match(html, /Not reported/);
    assert.match(html, /Not recorded/);
});
test('loading state does not invent per-stage progress', () => {
    const html = renderToStaticMarkup(React.createElement(LoadingState));
    assert.match(html, /Individual live stages are not reported/);
});

// Optional temporary visual fixture page. Never imported by the product.
if (process.env.UI_REVIEW === '1') {
    const dist = path.join(__dirname, '../dist');
    const css = fs.readdirSync(path.join(dist, 'assets')).find(name => name.endsWith('.css'));
    const cases = [
        ['Empty', '<div class="empty-state"><h2>No response yet</h2><p>Submit a question to view the answer, sources, and safety information.</p></div>', null],
        ['Loading', renderToStaticMarkup(React.createElement(LoadingState)), null],
        ['Answer', render({ ...base, response: 'यह एक UI परीक्षण है। This is a layout fixture, not medical or legal advice.\n\n' + 'Long Hindi/Hinglish content remains readable. '.repeat(18) }), base],
        ['High risk', render(high), high],
        ['Abstained', render(abstained), abstained],
        ['Blocked', render(blocked), blocked],
        ['Error', '<div role="alert" class="notice danger"><div><strong>Request limit reached</strong><p>Too many requests. Wait before submitting again. Your question is preserved above.</p></div></div>', null],
    ];
    const sections = cases.map(([label, html, result]) => `<section style="padding:32px;border-bottom:1px solid #ccc"><h1 style="font-size:22px;margin-bottom:20px">${label} · UI fixture</h1><div class="workspace-grid"><div class="conversation">${html}</div>${renderToStaticMarkup(React.createElement(RequestInspector, { result, health: null, elapsed: null, loading: label === 'Loading' }))}</div></section>`).join('');
    fs.writeFileSync(path.join(dist, 'ui-review.html'), `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>UI fixtures — test data only</title><link rel="stylesheet" href="/assets/${css}"><body><p style="padding:20px">LOCAL VISUAL TEST · Synthetic fixtures, not live responses.</p>${sections}</body></html>`);
}
