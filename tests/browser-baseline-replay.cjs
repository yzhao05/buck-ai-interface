/* Run against a local test server. The healthy Case C fixture is independent PLECS data. */
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {gunzipSync}=require('node:zlib');
const {chromium}=require(require.resolve('playwright-core',{paths:[__dirname,path.resolve(__dirname,'../.tmp/browser')]}));

(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try {
    const page=await browser.newPage({viewport:{width:1500,height:1000}});
    const errors=[];
    page.on('pageerror',err=>errors.push(err.message));
    await page.goto(process.env.TEST_BASE_URL);
    await page.waitForFunction(()=>state.connected && activeConversation && !historyLocked());
    const file=gunzipSync(fs.readFileSync(path.join(__dirname,'../examples/case_c_fault_lab/samples/healthy_C.csv.gz')));
    await page.locator('#csv-file').setInputFiles({name:'healthy-C.csv',mimeType:'text/csv',buffer:file});
    await page.waitForFunction(()=>state.mapping?.pwm && !historyLocked());
    await page.locator('#comparison-mode').selectOption('compare');
    const parts={L_uH:82,rL_ohm:.31,Cw_pF:39,C_uF:470,rC_ohm:.18,ESL_nH:18,Ron_ohm:.052};
    for(const [key,value] of Object.entries(parts)) await page.locator('#baseline-'+key).fill(String(value));
    const ready=page.waitForResponse(r=>r.url().endsWith('/model-reference'));
    await page.locator('#baseline-save').click();
    const reply=await ready;
    assert.equal(reply.status(),200,await reply.text());
    const {model_reference:replay}=await reply.json();
    assert.deepEqual(replay.parameters,parts);
    assert(replay.current_rmse_A<1e-4 && replay.voltage_rmse_V<1e-4);
    console.log('Case C weighted RMSE',replay.current_rmse_A,'A',replay.voltage_rmse_V,'V');
    await page.waitForFunction(()=>document.querySelector('#compare-replay-info').textContent.includes('RMSE'));
    assert(await page.locator('#compare-healthy-reference').isHidden());
    assert.equal(await page.locator('#compare-current path').count(),2);
    const report=page.waitForResponse(r=>r.url().endsWith('/api/reports/comparison/pdf'));
    await page.locator('#compare-export').click();
    const pdf=await report;
    assert.equal(pdf.status(),200);
    const {comparison}=pdf.request().postDataJSON();
    assert.deepEqual(comparison.waves[0].model_reference,replay);
    assert.equal(comparison.assessment.reference_healthy,false);
    assert.equal(comparison.waves[1].filename,'healthy-C.csv');
    await page.locator('#baseline-C_uF').fill('330');
    const changed=page.waitForResponse(r=>r.url().endsWith('/model-reference'));
    await page.locator('#baseline-save').click();
    const updated=(await (await changed).json()).model_reference;
    assert.equal(updated.parameters.C_uF,330);
    assert(updated.voltage_rmse_V > 0.001);
    console.log('Changing only C to 330 uF:',updated.voltage_rmse_V,'V');
    await page.locator('#compare-reference-source').selectOption('measured');
    assert(await page.locator('#compare-healthy-reference').isHidden());
    await page.locator('#compare-fault').click();
    assert(await page.locator('#compare-healthy-reference').isVisible());
    assert(await page.locator('#compare-replay-info').isHidden());
    assert.deepEqual(errors,[]);
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
