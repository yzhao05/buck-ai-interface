const path=require("node:path");
const {chromium}=require(require.resolve("playwright-core",{paths:[__dirname,path.resolve(__dirname,"../.tmp/browser")]}));
const launch=process.env.CHROME_PATH ? {executablePath:process.env.CHROME_PATH} : {channel:"chrome"};
const assert=require('node:assert/strict'),fs=require('node:fs');
(async()=>{
 const browser=await chromium.launch({...launch,headless:true});
 const page=await browser.newPage({viewport:{width:1500,height:1050}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 let fits=0;page.on('request',r=>{if(r.url().endsWith('/api/identify'))fits++;});
 const ready=()=>page.locator('#send-chat:not([disabled])').waitFor({timeout:60000});
 const openMenu=async()=>{await ready();await page.locator('#toggle-csv-library').click();await ready();};
 const closeMenu=async()=>{await page.locator('#toggle-csv-library').focus();await page.keyboard.press('Escape');};
 try{
  await page.goto(process.env.TEST_BASE_URL || 'http://127.0.0.1:8001');await ready();
  await openMenu();assert((await page.locator('#csv-library-status').textContent()).includes('暂无历史'));await closeMenu();
  const raw=fs.readFileSync('examples/plecs_buck_case16a.csv','utf8');
  const upload=async(name,text)=>{await page.locator('#csv-file').setInputFiles({name,mimeType:'text/csv',buffer:Buffer.from(text)});await ready();};
  await upload('first.csv',raw);
  assert(await page.locator('#analysis-panel').isVisible());
  assert(await page.locator('#chart-container').isVisible());
  assert(await page.locator('#identification-form').isHidden());
  assert(await page.locator('#results-card').isHidden());
  assert(await page.locator('#current-chart path').count()>0);
  const source=await page.evaluate(()=>({id:activeConversation.id,sha:state.dataset.sha256,prefix:conversationPrefix}));
  await page.locator('#enter-identification').click();
  await page.locator('#fit-method').selectOption('weighted_integral');
  await page.locator('#end-ms').fill('0.8');
  await page.locator('#identify').click();
  await page.waitForFunction(()=>state.result && !state.job);
  await ready();
  await upload('second.csv',raw.replaceAll('12.', '12.1'));
  const secondSha=await page.evaluate(()=>state.dataset.sha256);assert.notEqual(secondSha,source.sha);
  await upload('first.csv',raw.replaceAll('12.', '12.2'));
  const variantSha=await page.evaluate(()=>state.dataset.sha256);
  // The unfitted second upload is no longer the active attachment either.
  await upload('first.csv',raw);
  await page.locator('#sync-now').click();await ready();
  await page.locator('#new-chat').click();await ready();
  const destination=await page.evaluate(()=>activeConversation.id);
  await openMenu();assert.equal(await page.locator('.csv-library-item').count(),3,'Include replaced files and distinct same-name uploads');
  const first=()=>page.locator(`.csv-library-item[data-sha256="${source.sha}"]`);
  await first().click();await ready();
  assert.equal(await page.evaluate(()=>activeConversation.id),destination,'Load into current chat without switching');
  assert.equal(await page.locator('#file-name').textContent(),'first.csv');
  assert(await page.locator('#chart-container').isVisible());
  await page.locator('#sync-now').click();await ready();
  // The most recent upload can outlive its bytes. An older browser copy must load
  // without querying a full conversation or attempting the missing file download.
  const recovery=await page.evaluate(async ({sha,destination})=>{
    const {entries}=await historicalCsvEntries();
    const entry=entries.find(row=>row.sha256===sha), requests=[];
    const load=BuckAttachments.load, request=archiveRequest, activeFile=state.csvFile;
    try {
      state.csvFile=null;
      const broken={blob:{arrayBuffer:async()=>{throw new Error('Unreadable local file');}}};
      BuckAttachments.load=(scope,...args)=>scope===conversationPrefix+destination ? broken : load(scope,...args);
      archiveRequest=(path,options)=>{requests.push(path);return request(path,options);};
      // A copy can arrive after the menu inventory was taken.
      for (const item of [entry,...entry.alternatives]) item.localCopy=false;
      const recovered=await historicalCsvFile(entry);
      return {sha:await csvDigest(recovered),requests};
    } finally {BuckAttachments.load=load;archiveRequest=request;state.csvFile=activeFile;}
  },{sha:source.sha,destination});
  assert.equal(recovery.sha,source.sha);
  assert.deepEqual(recovery.requests,[`/conversations/${source.id}/file-generation`]);
  // Remove both local source blobs: the menu must still discover the old,
  // no-longer-attached first file from the server archive.
  await page.evaluate(async source=>{clearTimeout(archiveTimer);archiveApplying=true;await BuckAttachments.remove(source.prefix+source.id);},source);
  await page.route('**/api/archive/csv-inventory*', route=>route.abort());
  await openMenu();
  assert.equal(await page.locator('.csv-library-item').count(),3,'Unique uploads survive an unavailable archive index');
  assert.equal(await first().count(),1,'The same CSV is only listed once across conversations');
  assert.match(await page.locator('#csv-library-status').innerText(),/暂时无法查询/);
  assert.doesNotMatch(await page.locator('#csv-library-list').innerText(),/尚未找到文件副本/);
  await closeMenu();
  await page.unroute('**/api/archive/csv-inventory*');
  // An upload receipt can remain even if neither store has the file.
  await page.route('**/api/archive/csv-inventory*',async route=>{
    const response=await route.fetch(), inventory=await response.json();
    inventory.conversations=inventory.conversations.filter(c=>c.id!==source.id);
    await route.fulfill({json:inventory});
  },{times:1});
  const absent=page.locator(`.csv-library-item[data-sha256="${variantSha}"]`);
  await openMenu();assert.match(await absent.innerText(),/尚未找到文件副本/);
  await page.route('**/files/'+variantSha+'?epoch=0',route=>route.fulfill({status:404,json:{detail:'Archived CSV not found'}}),{times:1});
  await absent.click();await ready();
  assert.equal(await page.evaluate(()=>state.dataset.sha256),source.sha);
  assert.match(await page.locator('#notice-text').textContent(),/重新上传原文件/);
  await openMenu();assert.equal(await page.locator('.csv-library-item').count(),3);
  assert.equal(await page.locator('.csv-library-item strong').filter({hasText:'first.csv'}).count(),2);
  assert.match(await page.locator(`.csv-library-item[data-sha256="${variantSha}"] small`).innerText(),new RegExp(variantSha.slice(0,8)));
  // A stale preferred source must not shadow the valid identical copy.
  assert.equal(await first().getAttribute('data-conversation-id'),destination);
  const lookup='**/api/archive/conversations/'+destination+'/file-generation';
  await page.route(lookup,route=>route.fulfill({json:{deleted:true}}),{times:1});
  const recovered=page.waitForResponse(r=>r.url().includes('/'+source.id+'/files/'+source.sha));
  await first().click();await recovered;await ready();
  await openMenu();
  const second=()=>page.locator(`.csv-library-item[data-conversation-id="${source.id}"][data-sha256="${secondSha}"]`);
  await second().click();await ready();
  assert.equal(await page.locator('#file-name').textContent(),'second.csv','Remote-only history restores into current chat');
  assert.equal(await page.evaluate(()=>activeConversation.id),destination);
  await page.locator('#language-toggle').click();await openMenu();
  assert(!/[\u3400-\u9fff]/.test(await page.locator('#csv-library-menu').innerText()));
  await page.screenshot({path:'runtime/csv-library-desktop.png',fullPage:true});
  for(const width of [900,390,320]){
   await page.setViewportSize({width,height:900});
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  }
  await page.screenshot({path:'runtime/csv-library-mobile.png',fullPage:true});
  await page.setViewportSize({width:1500,height:1050});
  // A deletion after listing must not resurrect a source CSV or replace the
  // valid current file. It must disappear from the next menu refresh.
  await page.evaluate(id=>archiveRequest(`/conversations/${id}`,{method:'DELETE'}),source.id);
  await page.locator(`.csv-library-item[data-sha256="${variantSha}"]`).click();await ready();
  assert.equal(await page.locator('#file-name').textContent(),'second.csv');
  assert((await page.locator('#notice-text').textContent()).includes('deleted'));
  await openMenu();assert.equal(await page.locator(`.csv-library-item[data-conversation-id="${source.id}"]`).count(),0);await closeMenu();
  assert.equal(await page.evaluate(async id=>[...(await configurationCatalog({includeRemote:true})).values()]
    .some(item=>item.kind==="csv" && item.entry.conversationId===id),source.id),false,
    'Chat must honor the same deletion as the menu');
  await page.evaluate(()=>{archiveApplying=false;});
  await page.locator('#sync-now').click();await ready();
  await page.reload();await ready();
  assert.equal(await page.locator('#file-name').textContent(),'second.csv');
  assert(await page.locator('#chart-container').isVisible());
  await page.locator('#clear-data').click();await ready();
  await openMenu();assert.equal(await page.locator('.csv-library-item').count(),0,'Clear removes all retained files of this conversation');await closeMenu();
  // Generic columns require a manual correction. Success must open the
  // waveform preview even when the original automatic mapping failed.
  const reordered='signal1,signal2,signal3\n'+raw.trim().split(/\r?\n/).slice(1).map(row=>{
   const values=row.split(',');return [values[1],values[0],values[2]].join(',');
  }).join('\n');
  await upload('needs-mapping.csv',reordered);
  assert.equal(await page.locator('#stat-points').textContent(),'Data import or validation failed');
  assert(await page.locator('#analysis-panel').isHidden());
  await page.locator('#map-time').selectOption('signal2');
  await page.locator('#map-current').selectOption('signal1');
  await page.locator('#apply-mapping').click();await ready();
  assert(await page.locator('#chart-container').isVisible(),'Corrected mappings must automatically show waveforms');
  assert(await page.locator('#identification-form').isHidden());
  assert.equal(fits,1,'Only the explicitly requested identification should run');
  assert.deepEqual(errors,[]);
  console.log('PASS: automatic waveform, replaced-file history, current-chat reuse, remote-only recovery, deletion/clear protection, reload, bilingual menu and responsive layout.');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
