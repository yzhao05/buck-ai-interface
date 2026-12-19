const assert = require('node:assert/strict');
const {chromium} = require('../.tmp/browser/node_modules/playwright-core');
const fixture = require('./harness-browser-fixture.cjs');

(async () => {
  const browser = await chromium.launch({channel:'chrome', headless:true});
  try {
    for (const [language, status, fault] of [['zh','no_csv',false], ['en','csv_loaded',false], ['zh','pwm_mapped',true], ['en','no_csv',true]]) {
      const page = await browser.newPage();
      const calls = [], errors = [];
      page.on('pageerror', error => errors.push(error.message));
      await fixture.install(page);
      await page.route('**/api/chat', route => {
        calls.push(route.request().postDataJSON());
        return route.fulfill({json:{mode:'deepseek', answer:'Guide received'}});
      });
      await page.goto(process.env.TEST_BASE_URL || 'http://127.0.0.1:8001');
      await page.waitForFunction(() => state.connected && activeConversation && !historyLocked());
      if (language === 'en') await page.locator('#language-toggle').click();
      if (status !== 'no_csv') {
        const gate = status === 'pwm_mapped';
        const rows = Array.from({length:180}, (_,i) => [i*1e-7, 2+i*.001, 12+.1*Math.sin(i), ...(gate ? [Number(i%10<4)] : [])].join(','));
        await page.locator('#csv-file').setInputFiles({name:'subject.csv', mimeType:'text/csv',
          buffer:Buffer.from([gate ? 'time,iL,vo,pwm' : 'time,iL,vo', ...rows].join('\n'))});
        await page.waitForFunction(() => state.summary && !historyLocked());
      }
      await page.locator('#chat-input').fill('Draft question');
      await page.evaluate(() => {
        $('chat-pdf').value = JSON.stringify({name:'draft.pdf',text:'Pending question about this manual'});
        renderChatImages();
      });
      const maintenance = page.locator('#open-maintenance'), diagnosis = page.locator('#open-fault-diagnosis');
      assert.match(await maintenance.innerText(), language === 'en' ? /Degradation Monitoring/ : /参数退化监测/);
      assert.match(await diagnosis.innerText(), language === 'en' ? /Fault Diagnosis/ : /突发故障诊断/);
      const entry = fault ? diagnosis : maintenance;
      if (language === 'en') {
        await page.evaluate(() => {state.connected=false; controls();});
        await entry.click();
        assert.match(await page.locator('#notice-text').innerText(), /Connect to the backend/);
        assert.equal(calls.length,0);
        await page.evaluate(() => {state.connected=true; controls();});
      }
      if (status === 'no_csv') {
        await page.evaluate(() => {state.syncBusy=true; controls();});
        await entry.click();
        await entry.click();
        assert.equal(await page.locator('#comparison-mode').inputValue(),'compare');
        assert.match(await page.locator('#notice-text').innerText(), language === 'en' ? /current task finishes/ : /当前任务结束后/);
        assert.equal(calls.length,0);
        await page.locator('#comparison-mode').selectOption('single');
        await page.evaluate(() => {state.syncBusy=false; controls();});
        assert.equal(await page.evaluate(() => state.chatBusy),false);
        assert.equal(calls.length,0);
        await page.evaluate(() => {state.syncBusy=true; controls();});
        await entry.click();
        await entry.click();
        await page.evaluate(() => {state.syncBusy=false; controls();});
      } else {
        await entry.click();
      }
      await page.waitForFunction(() => !state.chatBusy && document.querySelector('.message.assistant .message-content')?.textContent.includes('Guide received'));
      assert.equal(calls.length,1);
      assert.equal(calls[0].language,language);
      assert.equal(calls[0].maintenance_guide,status);
      assert.equal(calls[0].pdf,undefined);
      assert.equal(await page.locator('#comparison-mode').inputValue(),'compare');
      assert.equal(await page.locator('#fault-panel').isVisible(),fault && status !== 'no_csv');
      assert.match(calls[0].message, fault ? /Fault Diagnosis|突发故障诊断/ : /Degradation Monitoring|参数退化监测/);
      assert.equal(await page.locator('#compare-diagnose').isVisible(),fault);
      assert(await page.locator('#baseline-form').isVisible());
      assert(await page.locator('[aria-labelledby="device-baseline-title"] + .comparison-entries').isVisible());
      assert.equal(await page.locator('#compare-trends').isVisible(),!fault);
      assert.equal(await page.locator('#comparison-panel').getAttribute('data-view'),fault ? 'fault' : 'maintenance');
      assert.equal(await page.locator('#chat-input').inputValue(),'Draft question');
      assert.equal(await page.evaluate(() => chatPdf()?.name),'draft.pdf');
      if (status !== 'no_csv') {
        const digest = await page.evaluate(() => state.dataset.sha256);
        let fits = 0;
        await page.route('**/api/identify', route => { fits++; return route.abort(); });
        await page.route('**/api/chat', route => {
          const request = route.request().postDataJSON();
          assert.equal(request.waveform_review,true);
          assert.ok(request.dataset_id && request.mapping);
          assert.equal(request.pdf,undefined);
          return route.fulfill({json:{mode:'deepseek',answer:'Waveform checked',
            waveform_review:{sha256:digest,needs_review:status==='pwm_mapped'}}});
        });
        await page.locator('#comparison-mode').selectOption('single');
        await page.locator('#analyze-waveform').click();
        await page.waitForFunction(() => !state.chatBusy && reviewedWave===state.summary);
        assert.equal(await page.locator('#comparison-mode').inputValue(),status==='pwm_mapped'?'compare':'single');
        assert.equal(await page.locator('#chat-input').inputValue(),'Draft question');
        assert.equal(fits,0);
      }
      assert.deepEqual(errors,[]);
      await page.close();
    }
    console.log('PASS: bilingual maintenance entry, offline notice, CSV mapping state, one guide request and draft preservation.');
  } finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode=1;});
