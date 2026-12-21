/* Exercise two real PLECS imports, fits, and separate devices through the workspace UI. */
'use strict';
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {gunzipSync} = require('node:zlib');
const root = path.resolve(__dirname, '..');
const {chromium} = require(require.resolve('playwright-core', {paths:[root, path.join(root, '.tmp/browser')]}));
const samples = path.join(root, 'examples/case_c_fault_lab/samples');
const sample = (name, filename) => ({
  name:filename, mimeType:'text/csv',
  buffer:gunzipSync(readFileSync(path.join(samples, name + '.csv.gz')))
});

(async () => {
  const launch = process.env.CHROME_PATH ? {executablePath:process.env.CHROME_PATH} : {channel:'chrome'};
  const browser = await chromium.launch({...launch, headless:true});
  const page = await browser.newPage({viewport:{width:1600, height:1050}, acceptDownloads:true});
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const ready = () => page.waitForFunction(() => activeConversation && state.connected && !historyLocked() && !archiveRunning);
  async function device(name) {
    const input = page.locator('#device-workspace-input');
    await input.fill(name);
    await input.press('Enter');
    await page.waitForFunction(label => BuckDevices.current().name === label, name);
    await ready();
  }
  async function upload(file) {
    await page.locator('#csv-file').setInputFiles(file);
    await page.waitForFunction(name => state.dataset?.filename === name && state.summary && !historyLocked(), file.name);
    await ready();
  }
  async function fit() {
    if (!await page.evaluate(() => state.identificationOpen)) await page.locator('#enter-identification').click();
    await page.locator('#fit-method').selectOption('weighted_integral');
    await page.locator('#fit-mode').selectOption('LC');
    await page.locator('#pwm-source').selectOption('measured');
    await page.locator('#fixed-r').fill('6');
    await page.locator('#identify').click();
    await page.waitForFunction(() => state.result?.parameters && !state.job && !historyLocked());
    await ready();
    return page.evaluate(() => state.resultId);
  }
  try {
    await page.goto(process.env.TEST_BASE_URL || 'http://127.0.0.1:8001');
    await ready();
    await device('Bench A');
    await upload(sample('healthy_C', 'baseline.csv'));
    const first = await fit();
    await upload(sample('Run_1a95006e7b', 'test.csv'));
    const second = await fit();
    assert.notEqual(first, second);
    await page.locator('#comparison-mode').selectOption('compare');
    // Even a mapped gate cannot turn a weighted-integral result into a PANN fit.
    await page.locator('#compare-method').selectOption('pann');
    for (const name of ['wave-a','wave-b','run-a','run-b']) {
      assert.equal(await page.locator('#compare-'+name+' option').count(),1);
      assert.equal(await page.locator('#compare-'+name).inputValue(),'');
    }
    await page.locator('#compare-method').selectOption('weighted_integral');
    const baseline = page.locator('#baseline-fields');
    const confirmed = {L_uH:'82.123456789', rL_ohm:'0.31', Cw_pF:'39', C_uF:'470', rC_ohm:'0.18', ESL_nH:'18', Ron_ohm:'0'};
    await baseline.locator('input:enabled').first().waitFor();
    for (const [name,value] of Object.entries(confirmed)) await baseline.locator('[name="'+name+'"]').fill(value);
    const saved = page.waitForResponse(r => r.url().includes('/api/archive/device-baseline') && r.request().method()==='POST');
    await page.locator('#baseline-save').click();
    assert.equal((await saved).status(),200);
    // Simulate another tab updating the same private device baseline.
    confirmed.C_uF='471';
    await page.evaluate(async value=>{
      const url='/device-baseline?device=Bench%20A', previous=await archiveRequest(url);
      await archiveRequest(url,{method:'POST',body:{revision:previous.revision,parameters:{...previous.parameters,C_uF:value}}});
    },Number(confirmed.C_uF));
    await baseline.locator('[name="C_uF"]').fill('999');
    await page.locator('#baseline-save').click();
    await page.locator('#baseline-reload:visible').waitFor();
    assert.equal(await page.evaluate(()=>BuckDeviceBaseline.value('C_F')),null);
    await page.locator('#baseline-reload').click();
    await page.locator('#compare-reference-source').selectOption('measured');
    await page.waitForFunction(()=>BuckDeviceBaseline.value('C_F')===471);
    await page.waitForFunction(() => BuckDevices.listWaves().length === 2 && BuckDevices.listRuns().length === 2);
    const ids = await page.evaluate(() => Object.fromEntries(BuckDevices.listWaves().map(wave => [wave.filename, wave.id])));
    assert(ids['baseline.csv'] && ids['test.csv']);
    assert.equal(await page.locator('#compare-wave-a').inputValue(), ids['baseline.csv']);
    assert.equal(await page.locator('#compare-wave-b').inputValue(), ids['test.csv']);
    assert.equal(await page.locator('#compare-run-a').inputValue(), first);
    assert.equal(await page.locator('#compare-run-b').inputValue(), second);
    await page.waitForFunction(() => ['compare-current','compare-voltage'].every(id =>
      document.getElementById(id)?.querySelectorAll('polyline,path').length >= 2));
    const conclusion = page.locator('#compare-conclusion');
    const options = () => conclusion.evaluate(el => [...el.options].map(o => o.value));
    assert.deepEqual(await options(), ['', 'healthy','capacitance_loss','capacitor_esr','capacitance_loss_esr_rise',
      'inductance_loss','winding_resistance_rise','inductance_loss_dcr_rise','lc_loss','unresolved']);
    assert.deepEqual(await conclusion.locator('optgroup option').allTextContents(),['电容量下降','电容内阻增大',
      '电容量下降且内阻增大','电感量下降','电感绕组电阻增大','电感量下降且绕组电阻增大','电感和电容同时退化']);
    const checkManualExport = async (key, name) => {
      assert.equal(await conclusion.inputValue(), key);
      const ready = page.waitForResponse(r => r.url().endsWith('/api/reports/comparison/pdf') && r.request().method()==='POST');
      await page.locator('#compare-export').click();
      const report = await ready;
      assert.equal(report.status(), 200);
      await page.waitForSelector('#compare-json[href]');
      const json = await page.locator('#compare-json').evaluate(async a => (await fetch(a.href)).json());
      const assessment = (json.comparison || json).assessment;
      assert.equal(assessment.manual, key);
      assert.equal(assessment.manual_label, name);
    };
    await conclusion.selectOption('inductance_loss_dcr_rise');
    assert.match(await conclusion.locator('option:checked').getAttribute('label'),/^M06 · 电感量下降且绕组电阻增大 · L ↓ +DCR ↑$/);
    await checkManualExport('inductance_loss_dcr_rise', '电感量下降且绕组电阻增大');
    await page.locator('#language-toggle').click();
    await checkManualExport('inductance_loss_dcr_rise', 'Inductance Loss and DCR Increase');
    await page.locator('#language-toggle').click();
    await conclusion.selectOption('capacitor_esr');
    await page.locator('#compare-fault').click();
    assert.equal(await conclusion.inputValue(), '');
    assert.deepEqual(await options(), ['', 'healthy','capacitor_leakage','capacitor_short','capacitor_open',
      'intermittent_contact','winding_open','shorted_turns','core_damage','mosfet_open','mosfet_short',
      'gate_source_damage','diode_open','diode_short','gate_drive_loss','output_load_step','unresolved']);
    await conclusion.selectOption('gate_source_damage');
    await checkManualExport('gate_source_damage','MOSFET Vgs 过低');
    await page.locator('#language-toggle').click();
    await checkManualExport('gate_source_damage','Low MOSFET Vgs');
    await page.locator('#language-toggle').click();
    assert.equal(await page.locator('#compare-wave-a').inputValue(), ids['baseline.csv']);
    assert.equal(await page.locator('#compare-wave-b').inputValue(), ids['test.csv']);
    await page.locator('#compare-healthy-reference').check();
    const diagnosis = page.waitForResponse(r => r.url().includes('/api/comparisons/diagnose') && r.request().method() === 'POST');
    await page.locator('#compare-diagnose').click();
    const diagnosed = await diagnosis;
    assert.equal(diagnosed.status(), 200, await diagnosed.text());
    assert((await diagnosed.text()).includes('mosfet_short'));
    await ready();
    await page.waitForFunction(() => document.querySelector('#compare-diagnosis').innerText.includes('MOSFET'));
    await page.locator('#compare-conclusion').selectOption('unresolved');
    const parameter = page.locator('#compare-parameters [data-parameter="L_H"]');
    await parameter.click();
    assert.equal(await parameter.getAttribute('aria-pressed'), 'true');
    const detail = page.locator('#compare-parameters .compare-param-detail');
    assert((await detail.innerText()).includes('µH'));
    assert.equal(await detail.locator('.compare-param-value').count(), 2);
    assert((await detail.locator('.compare-param-baseline').innerText()).includes(confirmed.L_uH));
    const reportReady = page.waitForResponse(r => r.url().endsWith('/api/reports/comparison/pdf') && r.request().method() === 'POST');
    await page.locator('#compare-export').click();
    const report = await reportReady;
    assert.equal(report.status(), 200);
    await page.waitForSelector('#compare-json[href]');
    assert.equal(await page.locator('#compare-pdf').evaluate(async link => {
      const blob = await (await fetch(link.href)).blob();
      return blob.slice(0, 5).text();
    }), '%PDF-');
    const exported = await page.locator('#compare-json').evaluate(async a => (await fetch(a.href)).json());
    const comparison = exported.comparison || exported;
    assert.deepEqual(comparison.runs.map(run => run.id), [first,second]);
    assert.deepEqual(comparison.waves.map(wave => wave.filename), ['baseline.csv','test.csv']);
    assert.equal(comparison.workspace.name,'Bench A');
    assert.equal(comparison.parameters.find(row=>row.key==='L_H').baseline,Number(confirmed.L_uH));
    assert.equal(comparison.assessment.manual,'unresolved');
    assert.deepEqual(comparison.assessment.diagnosis.candidates,['mosfet_short']);
    assert.deepEqual(comparison.assessment.candidate_labels,['MOSFET 漏源短路']);

    // Check the real frontend request/stream path without sending an experimental record to a live AI.
    let agent;
    await page.route('**/api/agent/tasks', route => {
      agent = route.request().postDataJSON();
      return route.fulfill({json:{id:'test-device-comparison'}});
    });
    await page.route('**/api/agent/tasks/test-device-comparison/events*', route =>
      route.fulfill({contentType:'application/x-ndjson',body:JSON.stringify({kind:'end',data:{
        state:'completed',result:{mode:'deepseek',answer:'Reviewed the two selected device records.'}
      }})+'\n'}));
    await page.locator('#compare-explain').click();
    await page.getByText('Reviewed the two selected device records.',{exact:true}).first().waitFor();
    assert.deepEqual(agent.device_comparison.runs.map(run => run.id),[first,second]);
    assert.equal(agent.device_comparison.workspace.name,'Bench A');
    assert.equal(agent.device_comparison.parameters.find(row=>row.key==='L_H').baseline,Number(confirmed.L_uH));
    for (const key of ['manual','reference_healthy','diagnosis']) {
      assert.deepEqual(agent.device_comparison.assessment[key],comparison.assessment[key]);
    }
    await page.locator('#language-toggle').click();
    assert(!/[\u4e00-\u9fff]/.test(await page.locator('#comparison-panel').innerText()));
    await page.setViewportSize({width:390,height:844});
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth+1));
    await page.setViewportSize({width:1600,height:1050});
    await page.locator('#language-toggle').click();
    await page.locator('#compare-maintenance').click();
    assert.equal(await conclusion.inputValue(), '');
    assert(await page.locator('#fault-panel').isHidden());
    assert(await page.locator('#compare-diagnose').isHidden());
    assert.equal(await page.locator('#compare-healthy-reference').isChecked(),false);
    assert.equal(await page.locator('#compare-diagnosis').textContent(), '');
    assert(await page.locator('#compare-downloads').isHidden());
    const priorConversation = await page.evaluate(() => activeConversation.id);
    await device('Bench B');
    await baseline.locator('input:enabled').first().waitFor();
    assert.deepEqual(await baseline.locator('input').evaluateAll(inputs => inputs.map(i=>i.value)), Array(7).fill(''));
    assert.deepEqual(await page.evaluate(() => [BuckDevices.listWaves().length, BuckDevices.listRuns().length]), [0, 0]);
    await upload(sample('healthy_C', 'bench-b-only.csv'));
    assert.deepEqual(await page.evaluate(() => BuckDevices.listWaves().map(w => w.filename)), ['bench-b-only.csv']);
    const bFirst = await fit();
    await upload(sample('Run_1a95006e7b', 'bench-b-second.csv'));
    const bSecond = await fit();
    assert.deepEqual(await page.evaluate(() => BuckDevices.listRuns().map(run => run.id).sort()),[bFirst,bSecond].sort());
    assert.deepEqual(await page.evaluate(() => BuckDevices.listWaves().map(w => w.filename).sort()),['bench-b-only.csv','bench-b-second.csv']);
    const automaticReads=[];
    const trackRead=request=>{
      const path=new URL(request.url()).pathname;
      if (path.includes('/files/') || ['/api/datasets','/api/analyze','/api/comparisons/waveform'].includes(path)) automaticReads.push(path);
    };
    page.on('request',trackRead);
    await page.locator('#device-workspace-toggle').click();
    await page.locator('#device-workspace-list [role="option"]').filter({hasText:'Bench A'}).click();
    await page.waitForFunction(() => BuckDevices.current().name === 'Bench A');
    await ready();
    assert.deepEqual(await page.evaluate(() => BuckDevices.listWaves().map(w => w.filename).sort()), ['baseline.csv','test.csv']);
    assert.equal(await page.locator('#compare-wave-a').inputValue(),'');
    await baseline.locator('input:enabled').first().waitFor();
    for (const [name,value] of Object.entries(confirmed)) assert.equal(await baseline.locator('[name="'+name+'"]').inputValue(),value);
    assert.equal(await page.locator('#compare-wave-b').inputValue(),'');
    assert.equal(await page.evaluate(()=>state.dataset),null);
    page.off('request',trackRead);
    assert.deepEqual(automaticReads,[]);
    await page.locator('#compare-reference-source').selectOption('measured');
    await page.locator('#compare-wave-a').selectOption(ids['baseline.csv']);
    await page.locator('#compare-wave-b').selectOption(ids['test.csv']);
    await page.locator('#compare-plots').waitFor();
    await page.reload();
    await ready();
    assert.equal(await page.evaluate(() => BuckDevices.current().name), 'Bench A');
    await page.evaluate(()=>showWaveform());
    await page.locator('#comparison-mode').selectOption('compare');
    await baseline.locator('input:enabled').first().waitFor();
    assert.equal(await baseline.locator('[name="L_uH"]').inputValue(),confirmed.L_uH);
    assert.deepEqual(await page.evaluate(() => BuckDevices.listRuns().map(run => run.id).sort()), [first,second].sort());
    await page.locator('#new-chat').click();
    await page.waitForFunction(prev => activeConversation?.id !== prev, priorConversation);
    await ready();
    await device('Bench A');
    assert.deepEqual(await page.evaluate(() => BuckDevices.listRuns().map(run => run.id).sort()), [first,second].sort());
    assert.deepEqual(errors, []);
    console.log('PASS: two devices with four real fits, measured overlays, MOSFET diagnosis, comparison report and Agent request, isolation, reload and cross-conversation recovery.');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode=1; });
