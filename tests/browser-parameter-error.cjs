const {downloadReportFiles}=require('./report-download-helper.cjs');
const {chromium}=require('../.tmp/browser/node_modules/playwright-core');
const assert=require('node:assert/strict'), fs=require('node:fs');
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',headless:true});
 const page=await browser.newPage({viewport:{width:1500,height:1050}}),errors=[];let fits=0;
 page.on('pageerror',e=>errors.push(e.message));page.on('request',r=>{if(r.url().endsWith('/api/identify'))fits++;});
 const ready=()=>page.waitForFunction(()=>state.connected && activeConversation && !historyLocked());
 try {
  await page.goto(process.env.BUCK_TEST_URL || 'http://127.0.0.1:8001');await ready();
  assert(await page.locator('#calculate-parameter-error').isDisabled());
  await page.locator('#load-demo').click();await page.waitForFunction(()=>state.mapping&&!historyLocked());
  await page.locator('#enter-identification').click();await page.locator('#fit-method').selectOption('weighted_integral');
  await page.locator('#identify').click();await page.locator('#identify-complete-hint').waitFor();await ready();
  assert.match(await page.locator('.parameter-grid:visible').innerText(),/预测电感 L/);
  const predicted=await page.evaluate(()=>({...state.result.parameters}));
  await page.locator('#view-tail').click();
  const zoom=await page.evaluate(()=>state.zoom);
  assert(zoom,'Set waveform zoom before editing ground truth');
  const calculate=()=>page.locator('#calculate-parameter-error').click();
  await calculate();assert.match(await page.locator('#truth-error').innerText(),/大于 0/);
  await page.locator('#truth-l').fill('0');await page.locator('#truth-c').fill('500');await calculate();
  assert(await page.locator('#parameter-error-values').isHidden());
  await page.locator('#truth-l').fill('-60');await calculate();assert(await page.locator('#truth-error').isVisible());
  await page.locator('#truth-l').fill('60');await calculate();
  const expected={L:Math.abs(predicted.L_H/60e-6-1)*100,C:Math.abs(predicted.C_F/500e-6-1)*100};
  const comparison=await page.evaluate(()=>parameterComparison());
  assert.deepEqual(await page.evaluate(()=>state.zoom),zoom,'Ground-truth edits and calculation must preserve waveform zoom');
  assert(Math.abs(comparison.relative_error_pct.L-expected.L)<1e-10);
  assert(Math.abs(comparison.relative_error_pct.C-expected.C)<1e-10);
  assert(await page.locator('#identify').isDisabled(),'Ground truth must not unlock or rerun fitting');assert.equal(fits,1);
  assert.match(await page.locator('#accuracy-assessment').innerText(),/已对照/);
  assert(!/未计算参数真值误差/.test(await page.locator('#result-notes').innerText()));
  const ask=async()=>{
   const pending=page.waitForRequest(r=>r.url().endsWith('/api/agent/tasks'));
   await page.locator('#ask-error').click();
   await page.locator('#analyze-here').click();
   const request=await pending;
   await page.waitForFunction(()=>!state.chatBusy);
   const body=request.postDataJSON();
   assert.equal(body.current_result_analysis,true);
   assert.equal(body.saved_result.id,await page.evaluate(()=>state.resultId));
   assert.deepEqual(body.saved_result.result.parameters,predicted);
   assert.deepEqual(body.saved_result.ground_truth,body.ground_truth || null);
   const error=await page.evaluate(()=>activeConversation.messages.at(-1).response?.error_code);
   const answer=await page.locator('.message.assistant').last().innerText();
   if (error==='missing_api_key') {
    assert.match(answer,/DEEPSEEK_API_KEY/);
   } else {
    assert(!error,error);
    if (body.ground_truth) {
     assert.match(answer,/真实电感 60 μH/);
     assert.match(answer,/电感相对误差/);
     assert(!/未提供/.test(answer));
    } else assert.match(answer,/未计算参数相对误差/);
   }
   return body;
  };
  const chatBody=await ask();
  assert.deepEqual(chatBody.ground_truth,{result_id:await page.evaluate(()=>state.resultId),...comparison.ground_truth});
  await page.locator('#language-toggle').click();
  assert.match(await page.locator('.parameter-grid:visible').innerText(),/Predicted inductance L/);
  assert(!/[\u3400-\u9fff]/.test(await page.locator('#truth-comparison').innerText()));
  await page.reload();await ready();await page.waitForFunction(()=>state.result);
  assert.equal(await page.locator('#truth-l').inputValue(),'60');assert.equal(await page.locator('#truth-c').inputValue(),'500');
  await page.locator('#enter-identification').click();
  assert(await page.locator('#parameter-error-values').isVisible());
  const jsonWait=page.waitForEvent('download',d=>d.suggestedFilename().endsWith('.json'));
  const pdfWait=page.waitForEvent('download',d=>d.suggestedFilename().endsWith('.pdf'));
  await downloadReportFiles(page);const [json,pdf]=await Promise.all([jsonWait,pdfWait]);
  await json.saveAs('runtime/parameter-error.json');await pdf.saveAs('runtime/parameter-error-en.pdf');
  const report=JSON.parse(fs.readFileSync('runtime/parameter-error.json','utf8'));
  assert.equal(report.result.assessment.parameter_accuracy.status,'compared');
  assert.deepEqual(report.result.parameter_comparison,comparison);
  assert.deepEqual(report.result.parameter_error,comparison,'JSON must not retain parameter_error=null after comparison');
  await page.locator('#truth-l').fill('61');assert(await page.locator('#parameter-error-values').isHidden());
  assert.match(await page.locator('#accuracy-assessment').innerText(),/Unverified/);
  assert(await page.locator('#report-downloads').isHidden());
  assert.equal((await ask()).ground_truth,undefined,'Editing truth without recalculating must not send the old comparison');
  await calculate();await page.setViewportSize({width:390,height:844});
  await page.locator('#language-toggle').click();await page.locator('#truth-comparison').scrollIntoViewIfNeeded();
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  await page.screenshot({path:'runtime/parameter-error-mobile.png'});
  await page.locator('#vin').fill('29');assert(await page.locator('#parameter-error-values').isVisible());
  assert.equal(await page.locator('#truth-l').inputValue(),'61');assert(!(await page.locator('#calculate-parameter-error').isDisabled()));
  assert.deepEqual(errors,[]);
  console.log('PASS: full-precision absolute relative errors, input validation, no refit, bilingual labels, restore, export, truth edit invalidation, draft preservation and mobile layout.');
 } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
