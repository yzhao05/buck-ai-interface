const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require(process.env.PLAYWRIGHT_PATH || '../.tmp/browser/node_modules/playwright-core');

(async () => {
  const browser = await chromium.launch({
    executablePath:process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe', headless:true
  });
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.pathname === '/api/health') return route.fulfill({json:{chat_mode:'deepseek',archive_enabled:false}});
      if (url.pathname.startsWith('/api/')) return route.fulfill({json:{}});
      return route.fulfill({path:path.join(__dirname, '../frontend', url.pathname === '/' ? 'index.html' : url.pathname)});
    });
    await page.goto('http://127.0.0.1:5501/');
    await page.waitForFunction(() => state.connected && activeConversation);
    const render = (method, diagnostics) => page.evaluate(({method, diagnostics}) => {
      state.result = {options:{method, mode:'FULL_STAGE'}, diagnostics,
        parameters:{L_H:68e-6, C_F:330e-6, R_ohm:6}, metrics:{current_nrmse_pct:0, voltage_nrmse_pct:0}};
      displayAssessment();
    }, {method, diagnostics});
    const assessment = page.locator('#training-assessment');
    const label = page.locator('#solver-assessment-label');
    const evidence = page.locator('#circuitfit-evidence');
    const multistart = {selected_start:'training_integral', comparable_starts:2, distinct_starts:3, lc_consensus:true,
      lc_span_pct:{L_H:0.12, C_F:0.94}, trials:[
        {start:'training_integral', start_SI:{L_H:65e-6, C_F:320e-6}, fitted_SI:{L_H:68e-6,C_F:330e-6},
          normalized_train_rmse:.001},
        {start:'user_initial', start_SI:{L_H:50e-6,C_F:100e-6}, fitted_SI:{L_H:68e-6,C_F:660e-6},
          fit_status:'higher_residual', normalized_train_rmse:.012}
      ]};
    await render('circuit_fit', {multistart});
    assert.equal(await label.textContent(), '求解情况');
    assert.match(await assessment.textContent(), /不同初值.*一致/);
    assert.match(await evidence.innerText(), /训练段积分起点 \(L = 65 µH, C = 320 µF\)/);
    assert.match(await evidence.innerText(), /2 \/ 3/);
    assert.match(await evidence.innerText(), /L 0.12% · C 0.94%/);
    assert.match(await evidence.innerText(), /C = 660 µF/);
    assert.equal(await evidence.evaluate(el=>el.hidden), false);
    assert.equal(await page.locator('#training-evidence').evaluate(el=>el.hidden), true);
    await page.locator('#language-toggle').click();
    assert.equal(await label.textContent(), 'Solver assessment');
    assert.match(await evidence.innerText(), /Selected optimization start: Training-segment integral start/);
    assert.doesNotMatch(await evidence.innerText(), /[\u3400-\u9fff]/);
    await render('circuit_fit', {multistart:{...multistart, selected_start:'full_refinement', distinct_starts:2,
      lc_consensus:false, lc_span_pct:{L_H:.3,C_F:7.1}, trials:[
        {start:'nominal',start_id:0,start_SI:{L_H:100e-6,C_F:100e-6}},
        {start:'scaled',start_id:1,start_SI:{L_H:50e-6,C_F:200e-6}},
        {start:'full_refinement',start_id:1,start_SI:{L_H:68e-6,C_F:330e-6}}
      ]}});
    assert.match(await evidence.innerText(), /Scaled start \(L = 50 µH, C = 200 µF\) → Full-segment refinement/);
    assert.match(await assessment.textContent(), /needs review/);
    assert.match(await evidence.innerText(), /2 \/ 2/);
    assert.match(await evidence.innerText(), /C 7.1%/);
    await render('circuit_fit', {multistart:{...multistart, comparable_starts:1, lc_span_pct:{}, lc_consensus:false}});
    assert.match(await assessment.textContent(), /Insufficient evidence/);
    assert.doesNotMatch(await evidence.innerText(), /range \/ mean/);
    await render('circuit_fit', {});
    assert.match(await assessment.textContent(), /no comparison across starting points/);
    assert.equal(await evidence.evaluate(el=>el.hidden), true);
    const fixed = await page.evaluate(()=>Object.fromEntries(BuckCircuit.parts.map(([k])=>[k,'fixed'])));
    await render('circuit_fit', {parameter_status:fixed});
    assert.match(await assessment.textContent(), /Only the circuit waveform was replayed/);
    await render('pann', {pann:{convergence:{status:'insufficient_history',thresholds:{window_epochs:20,required_stable_checks:3}}}});
    assert.equal(await label.textContent(), 'Training stability');
    assert.equal(await page.locator('#training-evidence').evaluate(el=>el.hidden), false);
    await render('weighted_integral', {});
    assert.match(await assessment.textContent(), /integral estimation has no iterative training/);
    assert.equal(await evidence.evaluate(el=>el.hidden), true);
    assert.deepEqual(errors, []);
    console.log('PASS: CircuitFit starts, agreement, missing diagnostics, replay, PANN and integral result cards in both languages.');
  } finally {
    await browser.close();
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
