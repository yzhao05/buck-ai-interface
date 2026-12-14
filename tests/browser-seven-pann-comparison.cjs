/* Set PANN_COMPARISON_DATA to the PLECS pann_seven_validation directory. */
'use strict';
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require(require.resolve('playwright-core',{paths:[__dirname,path.resolve(__dirname,'../.tmp/browser')]}));

(async () => {
  const browser = await chromium.launch({channel:'chrome',headless:true});
  try {
    const page = await browser.newPage({viewport:{width:1500,height:1000}});
    const ready = () => page.waitForFunction(()=>activeConversation && state.connected && !historyLocked());
    await page.goto(process.env.TEST_BASE_URL);
    await ready();
    await page.locator('#device-workspace-input').fill('PLECS B-C');
    await page.locator('#device-workspace-input').press('Enter');
    const jobs = [];
    for (const name of ['B','C']) {
      const filename = 'PANN_'+name+'_MeasuredGate_compact.csv';
      await page.locator('#csv-file').setInputFiles(path.join(process.env.PANN_COMPARISON_DATA,filename));
      await page.waitForFunction(f=>state.dataset?.filename===f && state.mapping?.pwm && !historyLocked(),filename);
      if (!await page.evaluate(()=>state.identificationOpen)) await page.locator('#enter-identification').click();
      await page.locator('#fit-mode').selectOption('FULL_STAGE');
      await page.locator('#fit-method').selectOption('pann');
      await page.locator('#pwm-source').selectOption('measured');
      for (const [id,v] of Object.entries({vin:'28',frequency:'100','fixed-r':'6','start-ms':'0','end-ms':'0.8','pann-epochs':'200'}))
        await page.locator('#'+id).fill(v);
      for (const id of await page.evaluate(()=>BuckCircuit.parts.map(p=>p[2]))) await page.locator('#'+id).fill('');
      const submitted = page.waitForResponse(r=>r.url().endsWith('/api/identify') && r.request().method()==='POST');
      await page.locator('#identify').click();
      const response = await submitted;
      assert(response.ok(),await response.text());
      const {job_id} = await response.json();
      console.log('Started',filename,job_id);
      await page.waitForFunction(id=>state.resultId===id && state.result?.parameters || (!state.job && $('job-status').innerText.includes('未完成')),job_id,{timeout:1800000});
      const result = await page.evaluate(()=>state.result);
      assert.equal(result?.diagnostics?.pann?.epochs,200);
      assert.deepEqual(Object.values(result.diagnostics.parameter_status),Array(7).fill('estimate'));
      console.log(filename,JSON.stringify(result.parameters),result.diagnostics.pann.completed_epochs);
      jobs.push(job_id);
      await ready();
    }
    await page.locator('#comparison-mode').selectOption('compare');
    const reference = {L_uH:68,rL_ohm:0.22,Cw_pF:47,C_uF:330,rC_ohm:0.12,ESL_nH:22,Ron_ohm:0.065};
    for (const [name,value] of Object.entries(reference)) await page.locator('#baseline-fields [name="'+name+'"]').fill(String(value));
    await page.locator('#baseline-save').click();
    // Exercise the same command path used by DeepSeek, with the two real PANN jobs.
    await page.evaluate(async()=>{
      const scope=BuckDevices.current().scope, selection=BuckWorkspaceCommands.selection();
      const answer=await BuckWorkspaceCommands.apply({type:'workspace_command',id:'pann-comparison',
        steps:[{op:'compare',selection:'latest',method:'pann'}]},
        {request_id:'pann-comparison',scope,comparison:selection});
      if(!answer.includes('PANN_C_MeasuredGate_compact.csv')) throw Error(answer);
    });
    await page.locator('#compare-plots:not([hidden])').waitFor();
    assert.deepEqual(await Promise.all(['a','b'].map(s=>page.locator('#compare-run-'+s).inputValue())),jobs);
    for (const [side,name] of [['a','B'],['b','C']]) {
      assert((await page.locator('#compare-wave-'+side+' option:checked').textContent()).includes('PANN_'+name+'_MeasuredGate_compact.csv'));
    }
    await page.waitForFunction(()=>document.querySelector('#trend-charts [data-parameter="L_H"] .baseline')?.textContent.includes('68'));
    assert.equal(await page.locator('#trend-charts svg').count(),2);
    for (const key of await page.evaluate(()=>BuckCircuit.parts.map(p=>p[0]))) {
      assert.equal(await page.locator('#trend-options input[value="'+key+'"]').count(),1);
    }
    if (process.env.PANN_COMPARISON_REPORT) {
      await page.locator('#compare-export').click();
      await page.locator('#compare-json[href]').waitFor();
      const download = page.waitForEvent('download');
      await page.locator('#compare-json').click();
      await (await download).saveAs(process.env.PANN_COMPARISON_REPORT);
    }
    await page.locator('#compare-method').selectOption('circuit_fit');
    assert.equal(await page.locator('#compare-run-a option').count(),1);
    // Regression fixture: a second run of C and a copy of the original job in another chat.
    const repeat = await page.evaluate(id=>{
      const list = BuckDevices.listRuns;
      const original = list().find(run=>run.id===id);
      const repeated = {...original,id:crypto.randomUUID(),created:original.created+1};
      BuckDevices.listRuns = () => [...list(),original,repeated];
      return repeated.id;
    },jobs[1]);
    await page.locator('#compare-method').selectOption('pann');
    assert.equal(await page.locator('#compare-run-a option').count(),4);
    await page.locator('#compare-run-a').selectOption(jobs[1]);
    await page.locator('#compare-run-b').selectOption(repeat);
    assert.equal(await page.locator('#compare-wave-a').inputValue(),await page.locator('#compare-wave-b').inputValue());
    assert(await page.locator('#compare-plots').isHidden());
    const exported = page.waitForResponse(r=>r.url().endsWith('/api/reports/comparison/pdf'));
    await page.locator('#compare-export').click();
    const repeatedReport = await exported;
    assert.equal(repeatedReport.status(),200);
    const comparison = repeatedReport.request().postDataJSON().comparison;
    assert.deepEqual(comparison.waves,[]);
    assert.deepEqual(comparison.runs.map(run=>run.id),[jobs[1],repeat]);
    console.log('PASS: seven-parameter PANN comparison, measured gates, saved baseline and method switching.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
