const assert = require('node:assert/strict');
const {chromium} = require('../.tmp/browser/node_modules/playwright-core');

// Run with an isolated Buck Lab backend. Each page has its own recovery code.
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  const origin=process.env.TEST_BASE_URL || 'http://127.0.0.1:8001';
  const errors=[];
  const ready=page=>page.waitForFunction(()=>state.connected && !!activeConversation &&
    !archiveBootstrap && !historyLocked() && !archiveRunning);
  const sync=async page=>{
    await ready(page);
    await page.evaluate(()=>synchronizeArchive());
    await ready(page);
  };
  const start=async()=>{
    const page=await browser.newPage();
    page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/config.js*',route=>route.fulfill({contentType:'text/javascript',
      body:'window.BUCK_CONFIG={serverArchiveOnly:true,apiBaseUrl:location.origin};'}));
    await page.goto(origin);await ready(page);
    await page.locator('#device-workspace-input').fill('bench');
    await page.locator('#device-workspace-input').press('Enter');
    return page;
  };
  const upload=async page=>{
    await page.locator('#csv-file').setInputFiles('examples/plecs_buck_case16a.csv');
    await page.waitForFunction(()=>!!state.chart && !historyLocked());
    await sync(page);
    return page.evaluate(()=>activeConversation.id);
  };
  const next=async page=>{
    const id=await page.evaluate(()=>activeConversation.id);
    await page.locator('#new-chat').click();
    await page.waitForFunction(id=>activeConversation.id!==id,id);
    await ready(page);
  };
  try {
    // Removing a source invalidates a borrowed waveform even though its
    // temporary dataset lives in the other conversation's process cache.
    const borrower=await start();
    const source=await upload(borrower);
    await next(borrower);
    await borrower.locator('#device-workspace-restore').click();
    await borrower.waitForFunction(()=>!!state.chart && !historyLocked());
    await sync(borrower);
    const target=await borrower.evaluate(async source=>{
      const id=activeConversation.id;
      const saved=await archiveRequest('/conversations/'+id);
      if(saved.record.attachment?.deviceSource?.conversationId!==source || saved.files.length)
        throw Error('Expected a borrowed waveform without a copy');
      await archiveRequest('/conversations/'+source,{method:'DELETE'});
      await api('/api/datasets/'+state.dataset.dataset_id);
      return id;
    },source);
    await borrower.reload();
    await borrower.waitForFunction(id=>activeConversation?.id===id && !archiveBootstrap && !archiveRunning && !historyLocked(),target);
    assert.equal(await borrower.evaluate(()=>state.dataset),null);
    await sync(borrower);
    assert.equal(await borrower.evaluate(()=>pendingAttachment),null);
    assert.equal(await borrower.evaluate(async()=>(
      await archiveRequest('/conversations/'+activeConversation.id)).record.attachment),null);
    assert(await borrower.locator('#chart-container').isHidden());
    assert(await borrower.locator('#file-info').isHidden());
    await borrower.close();

    // Same content in two chats. A target epoch conflict is terminal. A
    // damaged source, on the other hand, has an independent verified copy.
    const page=await start();
    const first=await upload(page);
    await next(page);
    const second=await upload(page);
    await next(page);
    const attempts=[], transfers=[];
    let failWith='Archive changed; synchronize again';
    page.on('request',request=>{
      const path=new URL(request.url()).pathname;
      if (path==='/api/datasets' || path.includes('/files/') || /\/datasets\/[^/]+\/csv$/.test(path))
        transfers.push(path);
    });
    await page.route('**/api/datasets/from-archive*',async route=>{
      attempts.push(route.request().postDataJSON().conversation_id);
      if(attempts.length===1)return route.fulfill({status:409,json:{detail:failWith}});
      await route.continue();
    });
    const restore=()=>page.evaluate(async()=>{
      const {entries}=await historicalCsvEntries();
      if(entries.length!==1 || entries[0].alternatives.length!==1)
        throw Error('Expected two private sources for one CSV');
      return importData(null,entries[0]);
    });
    assert.match((await restore()).error,/409/);
    assert.equal(attempts.length,1);
    assert.equal(await page.evaluate(()=>state.dataset),null);
    attempts.length=0;
    failWith='Archived CSV checksum failed';
    const result=await restore();
    assert(result.dataset,result.error);
    assert.deepEqual(attempts.sort(),[first,second].sort());
    assert.deepEqual(transfers,[]);
    assert(await page.locator('#chart-container').isVisible());
    await page.close();

    // A remap makes a borrowed measurement independent. A verified browser
    // backup needs one temporary upload, while a direct read needs none.
    for (const backup of [true,false]) {
      const remap=await start();
      if (backup) await remap.evaluate(()=>{archivePersistent=false;});
      const original=await upload(remap);
      const sha=await remap.evaluate(()=>state.dataset.sha256);
      await next(remap);
      if (backup) {
        assert(await remap.evaluate(async ({original,sha})=>
          !!(await BuckAttachments.load(conversationPrefix+original,sha,0))?.blob,{original,sha}));
        await remap.route('**/api/datasets/from-archive*',route=>
          route.fulfill({status:404,json:{detail:'Archived CSV not found'}}));
      }
      const bytes=[],commits=[];
      remap.on('request',request=>{
        const path=new URL(request.url()).pathname;
        if (path==='/api/datasets' || path.includes('/files/') || /\/datasets\/[^/]+\/csv$/.test(path))
          bytes.push(path);
        if (/^\/api\/datasets\/[^/]+\/archive$/.test(path)) commits.push(path);
      });
      await remap.locator('#device-workspace-restore').click();
      await ready(remap);
      assert.equal(await remap.evaluate(()=>state.deviceWaveSource?.conversationId),original);
      const datasetId=await remap.evaluate(()=>state.dataset.dataset_id);
      assert.deepEqual(bytes,backup ? ['/api/datasets'] : []);
      assert.deepEqual(commits,[]);
      await remap.locator('#current-unit').selectOption('mA');
      await remap.locator('#apply-mapping').click();
      await sync(remap);
      assert.equal(await remap.evaluate(()=>state.deviceWaveSource),null);
      const saved=await remap.evaluate(()=>archiveRequest('/conversations/'+activeConversation.id+'?verify=true'));
      assert.equal(saved.record.attachment.mapping.current_unit,'mA');
      assert(!saved.record.attachment.deviceSource);
      assert.equal(saved.files.length,1);
      assert(saved.files[0].verified && saved.files[0].valid);
      assert.equal(saved.files[0].sha256,sha);
      assert.deepEqual(commits,['/api/datasets/'+datasetId+'/archive']);
      assert.deepEqual(bytes,backup ? ['/api/datasets'] : []);
      await remap.close();
    }
    assert.deepEqual(errors,[]);
    console.log('PASS: deleted borrowed source, checksum fallback, epoch conflict and remapping direct/browser copies.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
