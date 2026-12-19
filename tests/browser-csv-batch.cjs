const assert = require('node:assert/strict');
const {chromium} = require('../.tmp/browser/node_modules/playwright-core');

// Use a temporary Buck Lab backend. Do not allow browser metadata sync to
// complete during the batch, then open the vault from a clean browser context.
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try {
    const url=process.env.TEST_BASE_URL || 'http://127.0.0.1:8001';
    const errors=[], transfers=[];
    const ready=page=>page.waitForFunction(()=>state.connected && activeConversation && !historyLocked() && !archiveRunning);
    const open=async key=>{
      const page=await browser.newPage();
      page.on('pageerror',e=>errors.push(e.message));
      await page.route('**/config.js*',route=>route.fulfill({contentType:'text/javascript',
        body:'window.BUCK_CONFIG={serverArchiveOnly:true,apiBaseUrl:location.origin};'}));
      if(key)await page.addInitScript(key=>localStorage.setItem('buck-sync-key:/:'+location.origin,key),key);
      page.on('request',r=>{
        const path=new URL(r.url()).pathname;
        if(path==='/api/datasets' || path.includes('/files/'))transfers.push(path);
      });
      await page.goto(url);await ready(page);
      return page;
    };
    const sample=n=>({name:'wave-'+n+'.csv',mimeType:'text/csv',buffer:Buffer.from(
      ['time,iL,vo,pwm',...Array.from({length:150},(_,i)=>[i*1e-7,n+i/100,12,Number(i%10<5)].join(','))].join('\n'))});
    const page=await open();
    const key=await page.evaluate(()=>archiveKey);
    await page.route('**/api/archive/conversations/**',route=>route.request().method()==='POST'
      ? route.fulfill({status:503,json:{detail:'Metadata sync paused'}}) : route.continue());
    await page.route('**/api/datasets*',route=>route.fulfill({
      status:429,headers:{'Retry-After':'1'},json:{detail:'Retry'}}),{times:1});
    await page.locator('#device-workspace-input').fill('bench');
    await page.locator('#device-workspace-input').press('Enter');
    await page.locator('#csv-file').setInputFiles([sample(1),{...sample(9),buffer:Buffer.from('invalid')},sample(2),sample(3)]);
    await page.waitForFunction(()=>!historyLocked() && $('notice-text').textContent.includes('3/4'));
    assert.match(await page.locator('#notice-text').textContent(),/服务器已写入 3\/4 · 已完成波形检查 3\/4[\s\S]*wave-9\.csv/);
    const row=await page.evaluate(async()=> (await archiveRequest('/csv-inventory')).conversations
      .find(r=>r.id===activeConversation.id));
    assert.equal(row.files.length,3);
    assert.equal(row.uploads.length,3);
    assert(row.uploads.every(w=>w.device==='bench'));
    assert.equal(transfers.length,5); // 4 files + one throttled attempt.
    assert(transfers.every(path=>path==='/api/datasets'));
    await page.close();
    const fresh=await open(key);
    const names=()=>fresh.evaluate(async()=> (await historicalCsvEntries()).entries.map(e=>e.filename).sort());
    await fresh.locator('#device-workspace-input').fill('bench');
    await fresh.locator('#device-workspace-input').press('Enter');
    assert.deepEqual(await names(),['wave-1.csv','wave-2.csv','wave-3.csv']);
    await fresh.locator('#new-chat').click();await ready(fresh);
    await fresh.locator('#toggle-csv-library').click();
    await fresh.locator('.csv-library-item').filter({hasText:'wave-1.csv'}).click();
    await fresh.waitForFunction(()=>!!state.chart && !historyLocked());
    assert.equal(transfers.length,5);
    // A default-only chat can clear and immediately upload again.
    const other=await open();
    await other.locator('#csv-file').setInputFiles(sample(4));
    await other.waitForFunction(()=>!!state.chart && !historyLocked());
    await other.locator('#clear-data').click();await ready(other);
    await other.evaluate(()=>{
      const drop=new DataTransfer();
      for (const n of [5,6]) {
        const rows=Array.from({length:150},(_,i)=>[i*1e-7,n+i/100,12].join(','));
        drop.items.add(new File([['time,iL,vo',...rows].join('\n')],'wave-'+n+'.csv'));
      }
      $('dropzone').dispatchEvent(new DragEvent('drop',{dataTransfer:drop}));
    });
    await other.waitForFunction(()=>!historyLocked() && $('notice-text').textContent.includes('2/2'));
    assert.deepEqual(await other.evaluate(async()=> (await historicalCsvEntries()).entries.map(e=>e.filename).sort()),
      ['wave-5.csv','wave-6.csv']);

    // Another client clears this same conversation and uploads again before
    // the open tab's next metadata sync. The inventory sees the new epoch first.
    await ready(other);
    const remote=await other.evaluate(async()=>{
      await synchronizeArchive({currentFirst:true});
      clearTimeout(archiveTimer);
      const id=activeConversation.id, prev=activeConversation.file_epoch;
      const {record}=await archiveRequest('/conversations/'+id);
      const epoch=prev+1;
      await archiveRequest('/conversations/'+id+'?clear_from='+prev,
        {method:'POST',body:{...record,attachment:null,file_epoch:epoch}});
      return {id,epoch,key:archiveKey};
    });
    const replaced=await other.request.post(url+'/api/datasets',{
      headers:{'X-Archive-Key':remote.key,'X-Session-ID':remote.id},
      multipart:{file:sample(7),archive_epoch:String(remote.epoch)}
    });
    assert.equal(replaced.status(),200);
    await other.locator('#toggle-csv-library').click();
    await other.locator('.csv-library-item').filter({hasText:'wave-7.csv'}).click();
    await other.waitForFunction(()=>state.dataset?.filename==='wave-7.csv' && !!state.chart && !historyLocked());
    assert.equal(await other.evaluate(()=>activeConversation.file_epoch),remote.epoch);
    await other.evaluate(()=>synchronizeArchive({currentFirst:true}));
    assert.equal(await other.evaluate(async()=>(
      await archiveRequest('/conversations/'+activeConversation.id)).record.attachment?.csvEpoch),remote.epoch);
    assert.deepEqual(errors,[]);
    console.log('PASS: multi-select, throttling, partial failure, interrupted sync, new browser, clear and multi-file drop.');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
