/* Run against a local app. FAULT_SUBJECT and FAULT_HEALTHY exercise the real diagnosis endpoint. */
const assert = require('node:assert/strict');
const {basename, resolve} = require('node:path');
const {chromium} = require(require.resolve('playwright-core', {paths:[__dirname, resolve(__dirname, '../.tmp/browser')]}));

function fixture(name, header) {
  const rows = Array.from({length:600}, (_,i) => [i * 1e-7, 2 + .1 * Math.sin(i / 10),
    12 + .02 * Math.cos(i / 15), (i % 50 < 25 ? 1 : 0)].join(','));
  return {name,mimeType:'text/csv',buffer:Buffer.from([header,...rows].join('\n'))};
}
(async () => {
  const live = Boolean(process.env.FAULT_SUBJECT || process.env.FAULT_HEALTHY);
  if (live) assert(process.env.FAULT_SUBJECT && process.env.FAULT_HEALTHY);
  const subject = process.env.FAULT_SUBJECT || fixture('subject.csv','time,iL,vo,pwm');
  const healthy = process.env.FAULT_HEALTHY || fixture('healthy.csv','time,iL,vo,actual_gate');
  const launch = process.env.CHROME_PATH ? {executablePath:process.env.CHROME_PATH} : {channel:'chrome'};
  const browser = await chromium.launch({...launch, headless:true});
  const page = await browser.newPage({viewport:{width:1600,height:1000}});
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  let sent;
  if (!live) await page.route('**/api/fault-diagnosis', route => {
    sent = route.request().postDataJSON();
    return route.fulfill({json:{status:'abnormal',interpretation:'ambiguous',event_time_s:.000403,
      candidates:['mosfet_open','gate_drive_loss'],reason:'change',
      evidence:{peak_current_delta_A:1.4,peak_voltage_delta_V:4,baseline_cycles:10,period_s:.00001}}});
  });
  try {
    await page.goto(process.env.TEST_BASE_URL || 'http://127.0.0.1:8000');
    await page.waitForSelector('#send-chat:not([disabled])');
    await page.locator('#csv-file').setInputFiles(subject);
    await page.waitForSelector('#chart-container:not([hidden])');
    const fault = page.locator('#fault-panel');
    assert(await fault.isHidden());
    assert(await page.locator('#fault-choose').isDisabled());
    await page.locator('#comparison-mode').selectOption('compare');
    assert(await fault.isHidden());
    await page.locator('#compare-fault').click();
    assert(await fault.isVisible());
    const mapReceipt=await page.evaluate(async()=>{
      const id=crypto.randomUUID();
      return BuckWorkspaceCommands.apply({id,steps:[{op:'expand',target:'fault-map'}]},
        {request_id:id,scope:BuckDevices.current().scope,comparison:BuckWorkspaceCommands.selection()});
    });
    assert.match(mapReceipt,/请先选择健康参考 CSV|Choose the healthy reference CSV first/);
    // A pending native picker must stay bound to the view in which it was requested.
    await page.evaluate(async()=>{
      const id=crypto.randomUUID(), ctx={request_id:id,scope:BuckDevices.current().scope,
        comparison:BuckWorkspaceCommands.selection(),conversation:activeConversation.id};
      await BuckWorkspaceCommands.apply({id,steps:[{op:'activate',target:'fault-choose'}]},ctx);
      const article=document.createElement('article');
      if (!ctx.resume) throw Error('Missing picker continuation');
      let opened=false;
      ctx.resume=()=>{opened=true;};
      BuckWorkspaceCommands.continuation(article,ctx);
      const mode=document.getElementById('comparison-mode');
      mode.value='single';mode.dispatchEvent(new Event('change'));
      article.querySelector('button').click();
      if (opened) throw Error('Stale picker opened in single view');
    });
    await page.locator('#comparison-mode').selectOption('compare');
    if (!await fault.evaluate(el=>el.open)) await fault.locator(':scope > summary').click();
    const recordUpload = page.waitForResponse(response => {
      const url=new URL(response.url());
      return url.pathname==='/api/datasets' && url.searchParams.get('reference_purpose')==='fault';
    });
    await page.locator('#fault-file').setInputFiles(healthy);
    const faultReference = await (await recordUpload).json();
    const run = page.locator('#fault-run');
    await page.waitForSelector('#fault-run:not([disabled])');
    assert.equal(await page.locator('#file-name').textContent(),live ? basename(subject) : subject.name);
    assert.equal(await page.locator('#fault-subject-name').textContent(),live ? basename(subject) : subject.name);
    if (!live) {
      // A chat configuration can upload a diagnostic reference after this form is filled.
      // Neither server handle should evict or silently replace the other one.
      const chatFixture = fixture('chat-reference.csv','time,iL,vo,pwm');
      await page.evaluate(async ({id, csv}) => {
        const data=new FormData();
        data.append('file',new File([csv],'chat-reference.csv'));
        const chat=await api('/api/datasets?reference=true',{method:'POST',body:data});
        await Promise.all([api('/api/datasets/'+chat.dataset_id), api('/api/datasets/'+id)]);
      }, {id:faultReference.dataset_id, csv:chatFixture.buffer.toString()});
    }
    const gate = await page.locator('#fault-pwm').inputValue();
    await page.locator('#fault-map > summary').click();
    await page.locator('#fault-pwm').selectOption(await page.locator('#fault-current').inputValue());
    assert(await run.isDisabled());
    await page.locator('#fault-pwm').selectOption(gate);
    const responseEvent = page.waitForResponse(r => r.url().endsWith('/api/fault-diagnosis'));
    await run.click(); const response = await responseEvent;
    assert.equal(response.status(),200,await response.text());
    const responseBody = await response.json();
    const result = page.locator('#fault-result');
    await result.waitFor();
    await page.locator('#comparison-mode').selectOption('single');
    assert(await fault.isHidden());
    assert(await run.isDisabled());
    await page.evaluate(async () => {
      const id=crypto.randomUUID();
      await BuckWorkspaceCommands.apply({id,steps:[{op:'expand',target:'fault-panel'}]}, {
        request_id:id, scope:BuckDevices.current().scope, comparison:BuckWorkspaceCommands.selection()
      });
    });
    assert.equal(await page.locator('#comparison-mode').inputValue(),'compare');
    assert(await result.isVisible());
    if (live) {
      console.log('Live diagnosis', responseBody.status, responseBody.interpretation, responseBody.event_time_s, responseBody.candidates);
      if(process.env.FAULT_EXPECTED_STATUS) assert.equal(responseBody.status,process.env.FAULT_EXPECTED_STATUS);
    } else {
      assert.notEqual(sent.dataset_id,sent.reference_dataset_id);
      assert.equal(sent.mapping.pwm,'pwm');
      assert.equal(sent.reference_mapping.pwm,'actual_gate');
      assert((await result.textContent()).includes('403 µs'));
    }
    if (await page.locator('html').getAttribute('lang') !== 'en') await page.locator('#language-toggle').click();
    assert(!/[\u4e00-\u9fff]/.test(await page.locator('#fault-panel').textContent()));
    if(!live) assert((await result.textContent()).includes('MOSFET Fails to Turn On / Loss of MOSFET Gate Drive'));
    await page.locator('#fault-current_unit').selectOption('mA');
    assert(await result.isHidden());
    if (!live) {
      await page.unroute('**/api/fault-diagnosis');
      await page.route('**/api/fault-diagnosis', route => route.fulfill({json:{
        status:'inconclusive', interpretation:'insufficient', reason:'baseline_mismatch', candidates:[], event_time_s:null, evidence:{}
      }}));
      await run.click(); await result.waitFor();
      assert((await result.textContent()).includes('pre-event waveforms already differ'));
      await page.unroute('**/api/fault-diagnosis');
      await page.route('**/api/fault-diagnosis', route => route.fulfill({status:404,json:{detail:'Missing reference'}}));
      await run.click();
      await page.waitForFunction(() => document.querySelector('#fault-status').textContent.includes('expired'));
      assert(await result.isHidden()); assert(await run.isDisabled());
    }
    await page.locator('#new-chat').click();
    await page.waitForSelector('#fault-panel[hidden]',{state:'attached'});
    assert.equal(await page.locator('#fault-reference-name').textContent(),'');
    assert.equal(await page.locator('#fault-subject-name').textContent(),'');
    assert.equal(await page.locator('#fault-time option').count(),0);
    assert.deepEqual(errors,[]);
    console.log('PASS: reference import, separate signal mapping, fault result, translation and stale state.');
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
