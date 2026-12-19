const assert = require('node:assert/strict');
const {chromium} = require('../.tmp/browser/node_modules/playwright-core');

// Simulate Studio storage against an isolated local Buck Lab server.
(async () => {
  const browser = await chromium.launch({channel:'chrome',headless:true});
  try {
    const page = await browser.newPage({viewport:{width:1450,height:1024}});
    const origin = process.env.TEST_BASE_URL || 'http://127.0.0.1:8001';
    const errors=[], transfers=[], imports=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/config.js*',route=>route.fulfill({contentType:'text/javascript',
      body:'window.BUCK_CONFIG={serverArchiveOnly:true,apiBaseUrl:location.origin};'}));
    page.on('request',request=>{
      const path=new URL(request.url()).pathname;
      if (path==='/api/datasets/from-archive') imports.push(request.postDataJSON());
      if (/\/files\/|\/datasets\/[^/]+\/csv$/.test(path) || path==='/api/datasets') transfers.push(path);
    });
    const ready=()=>page.waitForFunction(()=>state.connected && !!activeConversation && !historyLocked() && !archiveRunning);
    const sync=async()=>{await ready();await page.evaluate(()=>synchronizeArchive({currentFirst:true}));await ready();};
    const select=async()=>{
      await page.locator('#device-workspace-input').fill('bench');
      await page.locator('#device-workspace-input').press('Enter');
      await ready();
    };
    const open=async()=>{
      await page.locator('#toggle-csv-library').click();
      await page.locator('.csv-library-item').first().click();
      await ready();
      assert(await page.locator('#chart-container').isVisible());
    };
    await page.goto(origin);await ready();await select();
    await page.locator('#csv-file').setInputFiles(process.env.TEST_CSV || 'examples/plecs_buck_case16a.csv');
    await page.waitForFunction(()=>!!state.chart && !historyLocked());await sync();
    const original=await page.evaluate(()=>({id:activeConversation.id,sha:state.dataset.sha256,rows:state.dataset.rows}));
    assert(transfers.includes('/api/datasets'));
    assert.deepEqual(transfers,['/api/datasets'],'An upload must archive the CSV in the same request');
    transfers.length=0;
    await page.evaluate(()=>{$('vin').value='35';$('frequency').value='85';});
    const originalEnd=await page.locator('#end-ms').inputValue();
    await open();
    assert.equal(await page.locator('#vin').inputValue(),'35');
    assert.equal(await page.locator('#frequency').inputValue(),'85');
    assert.equal(await page.locator('#end-ms').inputValue(),originalEnd);
    assert(await page.locator('#mapping-details').evaluate(el=>el.open));
    assert.equal(imports.length,1);
    assert.equal(imports[0].copy_epoch,undefined);
    await page.locator('#new-chat').click();await ready();
    assert.equal(await page.evaluate(()=>BuckDevices.current().id),'bench');
    await page.locator('#device-workspace-restore').click();await ready();
    assert(await page.locator('#chart-container').isVisible());
    assert.equal(imports.length,2);
    assert.equal(imports[1].conversation_id,original.id);
    assert.equal(imports[1].copy_epoch,undefined);
    // A borrowed waveform must reopen during current-first recovery, even
    // before the background pass has loaded its source conversation.
    await sync();
    const borrower=await page.evaluate(async()=>{
      await api('/api/datasets/'+state.dataset.dataset_id,{method:'DELETE'});
      return activeConversation.id;
    });
    const sourceMetadata=url=>url.pathname==='/api/archive/conversations/'+original.id;
    let release;
    const hold=new Promise(resolve=>{release=resolve;});
    await page.route(sourceMetadata,async route=>{await hold;await route.continue();});
    try {
      await page.reload();
      await page.waitForFunction(id=>activeConversation?.id===id && !!state.chart && !historyLocked(),borrower);
      assert.equal(await page.evaluate(id=>conversationCache.has(id),original.id),false);
      assert.equal(await page.evaluate(()=>state.deviceWaveSource?.conversationId),original.id);
      assert.equal(await page.evaluate(()=>state.dataset.sha256),original.sha);
      assert.equal(imports.length,3);
      assert.equal(imports[2].conversation_id,original.id);
      assert.equal(imports[2].copy_epoch,undefined);
      assert.deepEqual(transfers,[]);
    } finally {
      release();
      await page.unroute(sourceMetadata);
    }
    await ready();
    // A successful HTTP response alone cannot promote a borrowed waveform
    // into a durable copy in this workspace. Keep the previous view on failure.
    const borrowed=await page.evaluate(()=>state.dataset);
    const ack={device:'bench',epoch:0,sha256:original.sha};
    for (const wave of [undefined,{...ack,device:'other'},{...ack,epoch:1},{...ack,sha256:'f'.repeat(64)}]) {
      await page.route('**/api/datasets/from-archive*',route=>route.fulfill({json:{
        ...borrowed,dataset_id:'unconfirmed',archived_wave:wave,
      }}),{times:1});
      const result=await page.evaluate(async()=>{
        const {entries}=await historicalCsvEntries();
        return importData(null,entries[0]);
      });
      assert.match(result.error,/服务器尚未确认 CSV 校验值/);
      assert.equal(imports.pop().copy_epoch,0);
      assert.equal(await page.evaluate(()=>state.dataset.dataset_id),borrowed.dataset_id);
      assert.equal(await page.evaluate(()=>state.deviceWaveSource?.conversationId),original.id);
      await ready();
    }
    await open();await sync();
    assert.equal(imports[3].copy_epoch,0);
    assert.equal(await page.evaluate(()=>state.dataset.sha256),original.sha);
    // Expire only the temporary dataset. The independent copy survives the source.
    await page.evaluate(async id=>{
      await archiveRequest('/conversations/'+id,{method:'DELETE'});
      await api('/api/datasets/'+state.dataset.dataset_id,{method:'DELETE'});
    },original.id);
    await page.reload();await ready();
    await page.waitForFunction(()=>!!state.chart && !historyLocked());
    assert.equal(imports.length,5);
    assert.equal(imports[4].conversation_id,borrower);
    assert.equal(await page.evaluate(()=>state.dataset.sha256),original.sha);
    assert.equal(await page.evaluate(()=>state.dataset.rows),original.rows);
    assert.deepEqual(transfers,[]);
    // Older backends do not advertise direct imports.
    await page.evaluate(()=>{archiveDatasetBackend=null;});
    await open();
    assert(transfers.includes('/api/datasets'));
    assert.equal(imports.length,5);
    assert.deepEqual(errors,[]);
    console.log('Hosted CSV reopen passed:',original.rows,'rows,',imports.length,'direct imports, legacy fallback verified');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
