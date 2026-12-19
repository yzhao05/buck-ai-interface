const assert = require('node:assert/strict');
const {chromium} = require('../.tmp/browser/node_modules/playwright-core');

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    headless: true,
  });
  try {
    const page = await browser.newPage();
    const browserErrors = [];
    page.on('pageerror', error => browserErrors.push(error.message));
    await page.route('**/api/health', async route => {
      const health = await (await route.fetch()).json();
      await route.fulfill({json: {...health, archive_enabled: false}});
    });
    const ready = () => page.waitForFunction(() => state.connected && activeConversation && !historyLocked());
    const truthInputs = () => page.locator('#truth-comparison input:visible').evaluateAll(nodes =>
      nodes.map(node => node.id).sort());
    const fields = (...names) => names.map(name => 'truth-' + name).sort();
    const comparison = () => page.evaluate(() => parameterComparison());
    const calculate = () => page.locator('#calculate-parameter-error').click();
    const selectResult = async id => {
      await page.locator('#toggle-result-library').click();
      await page.locator(`#result-library-list [data-result-id="${id}"]`).click();
      await page.waitForFunction(id => state.resultId === id && !state.busy, id);
    };
    await page.goto(process.env.BUCK_TEST_URL || 'http://127.0.0.1:8001');
    await ready();
    await page.locator('#load-demo').click();
    await page.waitForFunction(() => state.mapping && !historyLocked());
    await page.locator('#enter-identification').click();
    await page.locator('#fit-method').selectOption('weighted_integral');
    await page.locator('#identify').click();
    await page.waitForFunction(() => state.result && !state.job);
    const idealId = await page.evaluate(() => state.resultId);
    assert.deepEqual(await truthInputs(), fields('l','c'));

    // Make two distinct saved results from the real run. Keep the left-hand
    // draft in ideal mode while selecting these nonideal results in the library.
    const allId = 'truth-seven-free', mixedId = 'truth-mixed-free', jointId='truth-joint-free';
    await page.evaluate(({allId, mixedId, jointId}) => {
      const original = activeConversation.experiments.find(run => run.id === state.resultId);
      const parts = {L_H:68e-6, C_F:330e-6, rL_ohm:.22, Cw_F:45e-12, rC_ohm:.12, ESL_H:22e-9, Ron_ohm:.11};
      for (const id of [allId,mixedId,jointId]) {
        const mixed = id === mixedId;
        const run = structuredClone(original);
        run.id = id;
        run.result.method = 'circuit_fit';
        run.result.R_estimated = false;
        const opts = run.result.options;
        Object.assign(opts, {mode:'FULL_STAGE', method:'circuit_fit', include_parasitics:true});
        for (const [,option] of BuckCircuit.parts) opts[option] = null;
        if (mixed) Object.assign(opts, {inductance_h:68e-6, capacitance_f:0, switch_resistance_ohm:.11});
        Object.assign(run.result.parameters, parts);
        Object.assign(run.result.diagnostics, {
          fixed_step_s:2e-9, weak_parameters:['Cw_F'],
          unobservable_parameters:mixed ? ['rC_ohm','ESL_H'] : [],
          parameter_status:Object.fromEntries(BuckCircuit.parts.map(([key,option]) =>
            [key,opts[option] === 0 ? 'ignored' : opts[option] == null ? 'estimate' : 'fixed'])),
        });
        if (id === jointId) {
          run.result.method = 'weighted_integral';
          Object.assign(opts, {mode:'LC_RL_RC',method:'weighted_integral',joint_zero_is_fixed:true,inductor_resistance_ohm:0});
          run.result.diagnostics = {};
        }
        activeConversation.experiments.push(run);
      }
      persistConversation();
    }, {allId, mixedId, jointId});
    await page.route('**/api/jobs/truth-*-free', route => route.fulfill({status:404, json:{detail:'Expired'}}));
    await selectResult(allId);
    assert.deepEqual(await truthInputs(), fields('l','rl','cw','c','rc','esl','ron'));
    for (const [name,value] of Object.entries({l:'68',rl:'.2',cw:'50',c:'330',rc:'.12',esl:'20',ron:'.11'})) {
      await page.locator('#truth-' + name).fill(value);
    }
    await calculate();
    const all = await comparison();
    assert.deepEqual(all.ground_truth, {L_H:68e-6,rL_ohm:.2,Cw_F:50e-12,C_F:330e-6,rC_ohm:.12,ESL_H:20e-9,Ron_ohm:.11});
    for (const [key,pct] of Object.entries({L:0,rL:10,Cw:10,C:0,rC:0,ESL:10,Ron:0})) {
      assert(Math.abs(all.relative_error_pct[key] - pct) < 1e-9, key);
    }
    await selectResult(mixedId);
    assert.deepEqual(await truthInputs(), fields('rl','cw'));
    assert.equal(await page.locator('#truth-cw').inputValue(), '');
    await page.locator('#truth-rl').fill('0');
    await calculate();
    const zero = await comparison();
    assert.deepEqual(zero.ground_truth, {rL_ohm:0});
    assert.deepEqual(zero.relative_error_pct, {rL:null});
    await page.locator('#language-toggle').click();
    assert(!/[\u3400-\u9fff]/.test(await page.locator('#truth-comparison').innerText()));
    assert(!/NaN|Infinity|0%/.test(await page.locator('#parameter-error-rl').innerText()));
    await page.locator('#truth-cw').fill('50');
    assert.equal(await comparison(), null);
    await calculate();
    const mixed = await comparison();
    assert.deepEqual(mixed.ground_truth, {rL_ohm:0,Cw_F:50e-12});
    const pdfReady = page.waitForResponse(r => r.url().endsWith('/api/reports/pdf'));
    await page.evaluate(() => exportReports({filesOnly:true}));
    const pdf = await pdfReady;
    assert.deepEqual(pdf.request().postDataJSON().result.parameter_comparison, mixed);
    assert.equal(pdf.status(), 200);
    const pdfHeader = await page.evaluate(async () =>
      (await (await fetch($('report-pdf-link').href)).blob()).slice(0,5).text());
    assert.equal(pdfHeader, '%PDF-');
    const exported = await page.evaluate(async () =>
      (await (await fetch($('report-json-link').href)).json()).result.parameter_comparison);
    assert.deepEqual(exported, mixed);
    await selectResult(jointId);
    assert.deepEqual(await truthInputs(), fields('l','c','rc'));
    await selectResult(idealId);
    assert.deepEqual(await truthInputs(), fields('l','c'));
    assert.equal(await comparison(), null);
    await selectResult(mixedId);
    assert.deepEqual(await comparison(), mixed);
    await page.reload(); await ready();
    await page.waitForFunction(id => state.resultId === id && state.result, mixedId);
    assert.deepEqual(await comparison(), mixed);
    await selectResult(allId);
    assert.deepEqual(await comparison(), all);
    assert.deepEqual(browserErrors, []);
    console.log('PASS: seven parameters, fixed/ignored/unobservable filtering, SI conversion, zero and partial references, language and history.');
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
