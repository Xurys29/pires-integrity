/* Teste isolado do atualizador, sem dependências e sem alterar o navegador. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.resolve(__dirname, '../../sistema_pires/static/sistema_pires/admin/thickness_series.js'), 'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));
function option(text, value) { this.text = text; this.value = value; }
function element(value) {
    return {value, dataset: {}, options: [], handlers: {}, disabled: false,
        addEventListener(name, fn) { this.handlers[name] = fn; },
        replaceChildren(...options) { this.options = options; this.value = options[0]?.value || ''; },
        add(opt) { this.options.push(opt); }};
}
async function scenario(jquery) {
    const series = element('s1'); series.dataset.seriesUrl = '/admin/series-options/';
    const position = element('p1'), company = element('c1');
    const nodes = {id_series: series, id_position: position, id_company: company};
    const requests = [];
    const window = {location: {origin: 'http://example.test'}};
    if (jquery) window.django = {jQuery: node => ({on: (name, fn) => {node.handlers.change = fn;}})};
    const context = {window, document: {readyState: 'complete', getElementById: id => nodes[id]},
        Option: option, URL, fetch: url => new Promise((resolve, reject) => requests.push({url, resolve, reject}))};
    vm.runInNewContext(source, context);
    assert.equal(requests[0].url.searchParams.get('position'), 'p1');
    requests[0].resolve({ok: true, json: async () => ({results: [{id: 's1', text: 'S1'}]})});
    await tick(); assert.equal(series.value, 's1'); assert.equal(series.disabled, false);
    position.value = 'p2'; position.handlers.change();
    assert.equal(series.value, ''); assert.equal(series.disabled, true);
    position.value = 'p3'; position.handlers.change();
    requests[2].resolve({ok: true, json: async () => ({results: [{id: 's3', text: 'S3'}]})});
    await tick();
    requests[1].resolve({ok: true, json: async () => ({results: [{id: 's2', text: 'S2 antiga'}]})});
    await tick(); assert.deepEqual(Array.from(series.options, x => x.value), ['', 's3']);
    company.value = ''; company.handlers.change();
    assert.equal(requests.length, 3); assert.equal(series.disabled, true); assert.equal(series.options.length, 1);
    company.value = 'c1'; company.handlers.change();
    requests[3].reject(new Error('Rede indisponível'));
    await tick(); assert.equal(series.disabled, true); assert.match(series.title, /Falha/);
    console.log(`[OK] ${jquery ? 'Eventos do Admin/Select2' : 'Eventos nativos'}: contexto, troca, resposta atrasada, vazio e falha de rede.`);
}
(async () => {await scenario(false); await scenario(true);})().catch(error => {console.error(error); process.exitCode = 1;});
