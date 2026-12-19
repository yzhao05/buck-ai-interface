const assert = require('node:assert/strict');
const {chromium} = require('../.tmp/browser/node_modules/playwright-core');

// Simulate a partial upload on an isolated local server using Studio storage.
(async () => {
  const browser = await chromium.launch({channel:'chrome',headless:true});
  try {
    const page = await browser.newPage(), errors=[];
    page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/config.js*',route=>route.fulfill({contentType:'text/javascript',
      body:'window.BUCK_CONFIG={serverArchiveOnly:true,apiBaseUrl:location.origin};'}));
    await page.goto(process.env.TEST_BASE_URL || 'http://127.0.0.1:8001');
    await page.waitForFunction(()=>state.connected && !!activeConversation && !historyLocked() && !archiveRunning && !archiveBootstrap);
    const seed=()=>page.evaluate(async()=>{
      clearTimeout(archiveTimer);
      const ids=[], now=Date.now();
      const old=await csvDigest(new Blob(['old'])), current=await csvDigest(new Blob(['current']));
      // Three conversations lack an earlier wave. Their current CSV is intact.
      for (let i=0;i<7;i++) {
        const id=crypto.randomUUID(), path='/conversations/'+id;
        const wave=(sha256,filename)=>({id:crypto.randomUUID(),device:'bench',created:now,epoch:0,sha256,filename});
        const body={id,updated:now-i,meta_updated:now,messages:[]};
        if (i<3) {
          ids.push(id);
          body.device_catalog={names:['bench'],waves:[wave(old,'old.csv'),wave(current,'current.csv')]};
          body.attachment={dataset:{sha256:current,filename:'current.csv'},device:'bench',csvEpoch:0};
        }
        await archiveRequest(path,{method:'POST',body});
        if (i<3) {
          const form=new FormData();
          form.append('file',new Blob(['current']),'current.csv');
          await archiveRequest(path+'/files/'+current+'?epoch=0',{method:'POST',body:form});
        }
      }
      return ids;
    });
    const sync=(verify=false)=>page.evaluate(async verify=>{
      clearTimeout(archiveTimer);
      await synchronizeArchive({background:true,verify});
      clearTimeout(archiveTimer);
      return {pending:!!archiveBatchTail,status:$('sync-status').textContent};
    },verify);
    const warning=/部分 CSV 两端均无有效副本/;
    const ids=await seed();
    assert((await sync()).pending,'Expected a second batch');
    const last=await sync();
    assert(!last.pending);
    assert.match(last.status,warning,'The final batch must preserve earlier failures');
    // An old receipt may have reported success after checking only the current file.
    await page.evaluate(ids=>{
      for (const id of ids) {
        const receipt=archiveReceipt(id);
        delete receipt.checkedWaves;
        delete receipt.missingHashes;
        receipt.missing=false;
        archiveUncommitted.add(id);
      }
    },ids);
    assert.match((await sync()).status,warning);
    assert(await page.evaluate(ids=>ids.every(id=>!archiveUncommitted.has(id)),ids),
      'Missing old uploads must not prevent switching recovery codes after current edits are backed up');
    assert.match((await sync(true)).status,warning);
    const recover=ids=>page.evaluate(async ([repair,clear,remove])=>{
      const form=new FormData(), blob=new Blob(['old']);
      form.append('file',blob,'old.csv');
      await archiveRequest('/conversations/'+repair+'/files/'+await csvDigest(blob)+'?epoch=0',{method:'POST',body:form});
      await archiveRequest('/conversations/'+clear,{method:'POST',body:{id:clear,updated:Date.now(),file_epoch:1}});
      await archiveRequest('/conversations/'+remove,{method:'DELETE'});
    },ids);
    await recover(ids);
    assert.match((await sync()).status,/对话、实验记录和 CSV 已同步/);
    // Repeat the repair while the next batch is waiting for its turn.
    const next=await seed();
    assert((await sync()).pending);
    await recover(next);
    let result=await sync();
    if (result.pending) result=await sync();
    assert.match(result.status,/对话、实验记录和 CSV 已同步/);

    // A pre-archive upload may still be in the dataset cache of another chat.
    // Request its bytes under that chat's session and stop fetching once saved.
    const cache=await page.evaluate(async()=>{
      const id=crypto.randomUUID(), form=new FormData(), now=Date.now();
      const raw=['time,iL,vo,pwm',...Array.from({length:150},(_,i)=>[i*1e-7,1+i/100,12,Number(i%10<5)].join(','))].join('\n');
      form.append('file',new Blob([raw]),'cached.csv');
      const dataset=await api('/api/datasets',{method:'POST',owner:id,body:form});
      await archiveRequest('/conversations/'+id,{method:'POST',body:{
        id,updated:now,meta_updated:now,messages:[],attachment:{dataset,csvEpoch:0}
      }});
      return {id,dataset,raw};
    });
    const cachePath='**/api/datasets/'+cache.dataset.dataset_id+'/csv';
    let reads=0;
    await page.route(cachePath,route=>{
      reads++;
      return reads===1 ? route.fulfill({status:503,json:{detail:'cache offline'}}) : route.continue();
    });
    assert.match((await sync(true)).status,/服务器归档同步未完成/);
    assert.match((await sync(true)).status,/对话、实验记录和 CSV 已同步/);
    assert.equal(await page.evaluate(async({id,dataset})=>{
      const file=await archiveRequest('/conversations/'+id+'/files/'+dataset.sha256+'?epoch=0',{asBlob:true});
      return file.text();
    },cache),cache.raw);
    await sync(true);
    assert.equal(reads,2,'An archived file must not be downloaded from the temporary cache again');

    // An expired current attachment should warn without blocking a code change
    // after the draft is confirmed. An unsaved in-memory copy must still block.
    const expiredAttachment=contents=>page.evaluate(async contents=>{
      const id=crypto.randomUUID(), now=Date.now(), sha256=await csvDigest(new Blob([contents]));
      const dataset={sha256,filename:'missing.csv',dataset_id:crypto.randomUUID().replaceAll('-','')};
      await archiveRequest('/conversations/'+id,{method:'POST',body:{
        id,updated:now,meta_updated:now,messages:[],attachment:{dataset,csvEpoch:0}
      }});
      return {id,sha256};
    },contents);
    const missing=await expiredAttachment('missing');
    assert.match((await sync(true)).status,warning);
    await page.evaluate(async id=>{
      await openConversation(id);
      $('chat-input').value='Draft in a damaged archive';
      persistConversation();clearTimeout(archiveTimer);
    },missing.id);
    const pending=()=>page.evaluate(()=>archiveUncommitted.has(activeConversation.id));
    assert(await pending());
    assert.equal(await page.evaluate(()=>pendingAttachment?.dataset.sha256),missing.sha256);
    assert.match((await sync()).status,warning);
    assert(!await pending(),'Missing bytes on both sides are not an unsaved local edit');
    assert.equal(await page.evaluate(async()=>(
      await archiveRequest('/conversations/'+activeConversation.id)).record.draft),'Draft in a damaged archive');
    await page.evaluate(()=>{persistConversation();clearTimeout(archiveTimer);});
    assert.match((await sync()).status,warning);
    assert(!await pending(),'A recent receipt must preserve the same behavior');

    const filePath='**/api/archive/conversations/'+missing.id+'/files/'+missing.sha256+'?*';
    await page.route(filePath,route=>route.fulfill({status:503,json:{detail:'upload offline'}}));
    await page.evaluate(()=>{
      state.dataset=pendingAttachment.dataset;
      state.csvFile=new Blob(['missing']);
      archiveUncommitted.add(activeConversation.id);
    });
    assert.match((await sync()).status,/服务器归档同步未完成/);
    assert(await pending(),'A failed upload of the only memory copy must block a code change');
    const newCode=require('node:crypto').randomBytes(32).toString('hex');
    await page.locator('#open-settings').click();
    await page.locator('#sync-code').fill(newCode);
    await page.locator('#settings-form button[type=submit]').click();
    assert.match(await page.locator('#settings-status').textContent(),/请先同步当前档案/);
    await page.unroute(filePath);
    await page.evaluate(()=>{state.dataset=null;state.csvFile=null;});
    assert.match((await sync()).status,/对话、实验记录和 CSV 已同步/);
    assert(!await pending());
    assert.equal(await page.evaluate(async({id,sha256})=>(
      await archiveRequest('/conversations/'+id+'/files/'+sha256+'?epoch=0',{asBlob:true})).text(),missing),'missing');
    // Exercise the actual switch with a pending attachment in the active chat.
    const expired=await expiredAttachment('expired');
    assert.match((await sync(true)).status,warning);
    await page.evaluate(async id=>{await openConversation(id);clearTimeout(archiveTimer);},expired.id);
    assert.equal(await page.evaluate(()=>pendingAttachment?.dataset.sha256),expired.sha256);
    assert.match((await sync()).status,warning);
    assert(!await pending());
    await page.locator('#settings-form button[type=submit]').click();
    await page.locator('#settings-dialog').waitFor({state:'hidden'});
    assert.equal(await page.evaluate(()=>archiveKey),newCode);
    assert.deepEqual(errors,[]);
    console.log('PASS: missing CSVs, batch status, cache repair, memory protection and recovery code switching');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
