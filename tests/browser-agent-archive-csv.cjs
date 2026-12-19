const assert = require('node:assert/strict');
const fs = require('node:fs');
const {chromium} = require(process.env.PLAYWRIGHT_PATH || '../.tmp/browser/node_modules/playwright-core');

// Run against an isolated local server. Only the model response is simulated.
(async()=>{
  const launch=process.env.CHROME_PATH ? {executablePath:process.env.CHROME_PATH} : {channel:'chrome'};
  const browser=await chromium.launch({...launch,headless:true});
  try {
    const page=await browser.newPage({viewport:{width:1450,height:1024}});
    const errors=[], transfers=[], imports=[];
    page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/config.js*',route=>route.fulfill({contentType:'text/javascript',
      body:'window.BUCK_CONFIG={serverArchiveOnly:true,apiBaseUrl:location.origin};'}));
    page.on('request',request=>{
      const url=new URL(request.url());
      if(url.pathname==='/api/datasets/from-archive')
        imports.push({body:request.postDataJSON(),query:url.searchParams});
      if(url.pathname==='/api/datasets' || /\/files\/|\/datasets\/[^/]+\/csv$/.test(url.pathname))
        transfers.push(url.pathname);
    });
    const ready=()=>page.waitForFunction(()=>state.connected && activeConversation && !historyLocked() && !archiveRunning);
    const sync=async()=>{await ready();await page.evaluate(()=>synchronizeArchive());await ready();};
    const upload=async(name,buffer)=>{
      await page.locator('#csv-file').setInputFiles({name,mimeType:'text/csv',buffer});
      await page.waitForFunction(name=>state.dataset?.filename===name && state.chart && !historyLocked(),name);
      return page.evaluate(()=>state.dataset.sha256);
    };
    const choose=async(name,reference=false)=>{
      const selected=await page.evaluate(async({name,reference})=>{
        let selected;
        BuckHarness.request=async body=>{
          const menu=body.ui_context.catalog.filter(item=>item.kind==='csv');
          const csv=menu.find(item=>item.name===name);
          selected={names:menu.map(item=>item.name).sort(),id:csv?.id};
          return {mode:'deepseek',answer:'Selected',ui_action:{
            id:body.ui_context.request_id,type:'configure_identification',changes:{},
            start_after_apply:false,open_panel:false,
            ...(reference ? {analysis:{reference_csv_id:csv?.id}} : {assets:{csv_id:csv?.id}})
          }};
        };
        await sendMessage((reference?'选择诊断参考 ':'加载历史 CSV ')+name);
        return selected;
      },{name,reference});
      await ready();
      assert.deepEqual(selected?.names,['case16.csv','reference.csv']);
      return selected.id;
    };
    await page.goto(process.env.TEST_BASE_URL || 'http://127.0.0.1:8001');await ready();
    await page.locator('#device-workspace-input').fill('bench');
    await page.locator('#device-workspace-input').press('Enter');
    const raw=fs.readFileSync('examples/plecs_buck_case16a.csv');
    const target=await upload('case16.csv',raw);
    const reference=await upload('reference.csv',Buffer.concat([raw,Buffer.from('\n')]));
    assert.notEqual(reference,target);
    await sync();
    const original=await page.evaluate(()=>activeConversation.id);
    await page.locator('#new-chat').click();await ready();
    const destination=await page.evaluate(()=>activeConversation.id);
    assert.notEqual(destination,original);
    await sync();
    await page.reload();await ready();
    assert.equal(await page.evaluate(()=>activeConversation.id),destination);
    assert.equal(await page.evaluate(()=>BuckDevices.current().id),'bench');
    assert.equal(await page.evaluate(()=>state.dataset),null);
    // A rejected Agent action must not give the destination a file or upload record.
    await page.evaluate(async target=>{
      const catalog=await configurationCatalog({includeRemote:true});
      const action={assets:{csv_id:'csv:'+target},mapping:{current:'does-not-exist'}};
      try {
        await prepareConfigurationExtras(action,{catalog,fingerprint:configurationFingerprint()});
        throw Error('Invalid mapping unexpectedly accepted');
      } catch(error) {
        if (!error.message.includes('current')) throw error;
      }
      const dest=(await archiveRequest('/csv-inventory')).conversations.find(r=>r.id===activeConversation.id);
      if (dest.files.length || dest.uploads.length) throw Error('Rejected action retained an archive copy');
    },target);
    transfers.length=imports.length=0;
    assert.equal(await choose('case16.csv'),'csv:'+target);
    assert.equal(await page.evaluate(()=>state.dataset?.sha256),target);
    assert(await page.locator('#chart-container').isVisible());
    assert.equal(imports.length,1);
    assert.equal(imports[0].body.conversation_id,original);
    assert.equal(imports[0].body.copy_epoch,undefined);
    assert.equal(await page.evaluate(()=>state.csvFile),null);
    await page.locator('#enter-identification').click();
    await page.locator('#fit-method').selectOption('weighted_integral');
    await page.locator('#end-ms').fill('0.8');
    await page.locator('#identify').click();
    await page.waitForFunction(()=>state.result && !historyLocked());
    assert.equal(await choose('reference.csv',true),'csv:'+reference);
    assert.equal(await page.evaluate(()=>selectedDiagnosticReference()?.filename),'reference.csv');
    assert.equal(imports.length,2);
    assert.equal(imports[1].query.get('reference'),'true');
    assert.equal(imports[1].body.copy_epoch,undefined);
    assert.equal(await page.evaluate(()=>state.dataset.sha256),target);
    await sync();
    const saved=await page.evaluate(async()=> (await archiveRequest('/csv-inventory')).conversations
      .find(record=>record.id===activeConversation.id));
    assert.deepEqual(saved.files.map(file=>file.sha256),[target]);
    assert.deepEqual(saved.uploads.map(w=>w.device),['bench']);
    assert.deepEqual(transfers,[]);
    // An older backend still supports the browser download and upload path.
    await page.evaluate(()=>{archiveDatasetBackend=null;archiveUploadBackend=null;});
    await choose('reference.csv');
    assert.equal(await page.evaluate(()=>state.dataset.sha256),reference);
    assert(transfers.includes('/api/datasets'));
    assert(transfers.some(path=>path.endsWith('/files/'+reference)));
    assert.equal(imports.length,2);
    assert.deepEqual(errors,[]);
    console.log('PASS: Agent restores archived CSV and diagnostic reference across chats without transferring bytes.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
