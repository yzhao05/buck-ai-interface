/* Real browser, fresh private session. Run against a local Buck server. */
const assert = require("node:assert/strict");
const {resolve} = require("node:path");
const {chromium} = require(require.resolve("playwright-core",{paths:[__dirname,resolve(__dirname,"../.tmp/browser")]}));

function sample(name,offset) {
  const rows=Array.from({length:641},(_,i)=>[i*1e-7,2+offset+Math.sin(i/10),12+.1*Math.cos(i/20),Number(i%100<40)]);
  return {name,mimeType:"text/csv",buffer:Buffer.from(["time,iL,vo,pwm",...rows.map(row=>row.join(","))].join("\n"))};
}

(async()=>{
  const launch=process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{channel:"chrome"};
  const browser=await chromium.launch({...launch,headless:true});
  try {
    const page=await browser.newPage();
    const errors=[];
    page.on("pageerror",error=>errors.push(error.message));
    const ready=()=>page.locator("#device-workspace-input:not(:disabled)").waitFor();
    async function choose(name,existing=false) {
      await ready();
      if(existing) {
        await page.locator("#device-workspace-toggle").click();
        await page.locator("#device-workspace-list").getByRole("option",{name,exact:true}).click();
      } else {
        await page.locator("#device-workspace-input").fill(name);
        await page.locator("#device-workspace-input").press("Enter");
      }
      await page.waitForFunction(name=>BuckDevices.current().id===name,name);
      await ready();
    }
    async function upload(name,k) {
      await page.locator("#csv-file").setInputFiles(sample(name,k));
      await page.waitForFunction(name=>BuckDevices.listWaves().some(w=>w.filename===name),name);
      await ready();
    }
    async function names(){return page.evaluate(()=>BuckDevices.listWaves().map(w=>w.filename).sort());}
    await page.goto(process.env.TEST_BASE_URL || "http://127.0.0.1:8000");
    await ready();
    const pickerTest=await browser.newPage();
    try {
      await pickerTest.goto(page.url());
      const field=pickerTest.locator("#device-workspace-input");
      const arrow=pickerTest.locator("#device-workspace-toggle");
      const menu=pickerTest.locator("#device-workspace-list");
      await pickerTest.waitForFunction(()=>activeConversation && state.connected && !historyLocked());
      await pickerTest.locator("#csv-file").setInputFiles(sample("default.csv",0));
      await pickerTest.waitForFunction(()=>state.summary && !historyLocked());
      await field.fill("pann");
      await arrow.click();
      assert(await menu.getByRole("option",{name:"pann",exact:true}).count(),"Typing a device and opening its menu must retain its name");
      const imports=[];
      pickerTest.on("request",request=>{
        if(request.method()==="POST" && ["/api/datasets","/api/analyze"].includes(new URL(request.url()).pathname)) imports.push(request.url());
      });
      await menu.getByRole("option").first().click();
      await pickerTest.waitForFunction(()=>BuckDevices.current().id==="");
      assert(await pickerTest.locator("#device-workspace-restore").isVisible());
      // The restore button must respect an uncommitted device-name draft.
      await field.fill("pann");
      await pickerTest.locator("#device-workspace-restore").click();
      await pickerTest.waitForFunction(()=>BuckDevices.current().id==="pann");
      await arrow.click({timeout:3000});
      await menu.getByRole("option").first().click();
      await arrow.click();
      await menu.getByRole("option",{name:"pann",exact:true}).click();
      assert.deepEqual(imports,[]);
      assert.equal(await pickerTest.evaluate(()=>state.dataset),null);
      await pickerTest.reload();
      await pickerTest.waitForFunction(()=>activeConversation && !historyLocked());
      await arrow.click();
      assert(await menu.getByRole("option",{name:"pann",exact:true}).isVisible());
      const rows=menu.locator(".device-workspace-row");
      const remove=name=>rows.filter({has:pickerTest.getByRole("option",{name,exact:true})}).locator(".device-workspace-remove");
      const current=()=>pickerTest.evaluate(()=>BuckDevices.current().id);
      assert.equal(await rows.count(),2);
      assert.equal(await menu.locator(".device-workspace-remove").count(),2);
      if (process.env.WORKSPACE_PREVIEW) await menu.screenshot({path:process.env.WORKSPACE_PREVIEW});
      pickerTest.once("dialog",dialog=>dialog.dismiss());
      await remove("pann").click();
      assert.equal(await current(),"pann");
      assert.equal(await rows.count(),2);
      pickerTest.once("dialog",dialog=>dialog.accept());
      await rows.first().locator(".device-workspace-remove").click();
      assert.equal(await current(),"pann");
      await pickerTest.reload();
      await pickerTest.waitForFunction(()=>activeConversation && state.connected && !historyLocked());
      await arrow.click();
      assert.equal(await rows.count(),1);
      assert.equal(await remove("pann").count(),1);
      pickerTest.once("dialog",dialog=>dialog.accept());
      await remove("pann").click();
      assert.equal(await current(),"");
      assert.deepEqual(await pickerTest.evaluate(()=>BuckDevices.listWaves().map(w=>w.filename)),["default.csv"]);
      await arrow.click();
      assert.equal(await rows.count(),1);
      assert(await rows.first().locator(".device-workspace-remove").isDisabled());
      await field.fill("pann");
      await field.press("Enter");
      await arrow.click();
      assert.equal(await rows.count(),2);
      assert.equal(await current(),"pann");
    } finally { await pickerTest.close(); }
    await choose("A"); await upload("a-first.csv",0); await upload("a-second.csv",.2);
    const previousEntry=await page.evaluate(async()=>(await historicalCsvEntries()).entries[0]);
    assert.deepEqual(await names(),["a-first.csv","a-second.csv"]);
    await page.evaluate(()=>saveIdentificationPlan({version:2,parser:"deepseek",status:"paused",methods:["weighted_integral","pann"],done:[],changes:{},filename:"a-second.csv"}));
    // The first waveform needs a backend preview. Finish it after switching away.
    const previewUrl="**/api/comparisons/waveform";
    let requestArrived,releasePreview;
    const pendingRequest=new Promise(resolve=>{requestArrived=resolve;});
    const canFinish=new Promise(resolve=>{releasePreview=resolve;});
    await page.route(previewUrl,async route=>{requestArrived();await canFinish;await route.continue();});
    const latePreview=page.evaluate(async()=>{
      const wave=BuckDevices.listWaves().find(w=>w.filename==="a-first.csv");
      try {await BuckDevices.loadWave(wave.id);return "loaded";} catch(error){return error.message;}
    });
    await pendingRequest;
    // Let a historical CSV read finish only after the device changes.
    await page.evaluate(async()=>{
      const {entries}=await historicalCsvEntries();
      const first=entries.find(row=>row.filename==="a-first.csv"), load=BuckAttachments.load;
      let release;
      const delayed=new Promise(resolve=>{release=resolve;});
      BuckAttachments.load=async(...args)=>{
        const copy=await load(...args);
        await delayed;
        return copy;
      };
      window.releaseHistoricalRead=release;
      window.pendingHistoricalRead=historicalCsvFile(first).then(()=>"loaded",error=>error.message)
        .finally(()=>{BuckAttachments.load=load;});
    });
    await choose("B"); assert.deepEqual(await names(),[]);
    assert.match(await page.evaluate(()=>{window.releaseHistoricalRead();return window.pendingHistoricalRead;}),
      /会话、数据或设置已变化|changed/i);
    releasePreview();
    assert.match(await latePreview,/所选波形已不可用|waveform is no longer available/i);
    await page.unroute(previewUrl);
    assert.equal(await page.evaluate(async entry=>{
      try {await historicalCsvFile(entry);return false;} catch {return true;}
    },previousEntry),true,"A retained menu selection must expire after switching devices");
    assert.equal(await page.locator("#chart-container path").count(),0);
    assert.equal(await page.evaluate(()=>currentIdentificationPlan()),null);
    await upload("b.csv",.2);
    await page.evaluate(()=>restoreAttachment({...activeConversation.attachment,device:"A",dataset:{...state.dataset,filename:"wrong-device.csv"}}));
    assert.equal(await page.locator("#file-name").textContent(),"b.csv");
    assert.deepEqual(await page.evaluate(async()=>[...(await configurationCatalog()).values()].filter(e=>e.kind==="csv").map(e=>e.name)),["b.csv"]);
    assert.deepEqual(await page.evaluate(async()=>(await historicalCsvEntries()).entries.map(f=>f.filename)),["b.csv"]);
    await choose("A",true);
    await page.locator("#device-workspace-restore").click();await ready();
    assert.equal(await page.locator("#file-name").textContent(),"a-second.csv");
    assert.deepEqual(await names(),["a-first.csv","a-second.csv"]);
    assert.equal(await page.evaluate(()=>currentIdentificationPlan()?.filename),"a-second.csv");
    assert.deepEqual(await page.evaluate(async()=>(await historicalCsvEntries()).entries.map(f=>f.filename).sort()),["a-first.csv","a-second.csv"]);
    const owner=await page.evaluate(()=>activeConversation.id);
    await page.locator("#new-chat").click();
    await page.waitForFunction(id=>activeConversation.id!==id,owner);
    await choose("A",true);
    await page.locator("#device-workspace-restore").click();await ready();
    await page.waitForFunction(()=>state.dataset?.filename==="a-second.csv" && !historyLocked());
    assert.deepEqual(await names(),["a-first.csv","a-second.csv"]);
    assert.deepEqual(await page.evaluate(async()=>({
      owner:state.deviceWaveSource?.conversationId,
      files:(await BuckAttachments.list(csvScope())).length,
      waveCount:activeConversation.device_catalog?.waves.length,
      captured:state.dataset?.filename
    })),{owner,files:0,waveCount:0,captured:"a-second.csv"});
    await page.reload();await ready();
    await page.waitForFunction(()=>state.dataset?.filename==="a-second.csv" && !historyLocked());
    assert.equal(await page.evaluate(()=>BuckDevices.current().id),"A");
    await choose("B",true);
    await page.locator("#device-workspace-restore").click();await ready();
    await page.locator("#clear-data").click();await ready();
    await choose("A",true);
    await page.locator("#device-workspace-restore").click();await ready();
    assert.deepEqual(await names(),["a-first.csv","a-second.csv"]);
    assert.equal(await page.locator("#file-name").textContent(),"a-second.csv");
    const menu=page.locator("#device-workspace-list");
    await page.locator("#device-workspace-toggle").click();
    page.once("dialog",dialog=>dialog.accept());
    await menu.locator(".device-workspace-row").filter({has:page.getByRole("option",{name:"A",exact:true})})
      .locator(".device-workspace-remove").click();
    assert.equal(await page.evaluate(()=>state.dataset),null);
    await page.reload();
    await ready();
    await page.locator("#device-workspace-toggle").click();
    assert.equal(await menu.getByRole("option",{name:"A",exact:true}).count(),0);
    assert.equal(await menu.getByRole("option",{name:"B",exact:true}).count(),1);
    await choose("A");
    assert.deepEqual(await names(),["a-first.csv","a-second.csv"]);
    assert.deepEqual(errors,[]);
    // A file whose signal mapping failed still belongs to the importing device.
    await page.route("**/api/analyze", route=>route.fulfill({status:422,json:{detail:"No matching signal"}}));
    await page.locator("#csv-file").setInputFiles(sample("unmapped-A.csv",5));
    await page.waitForFunction(()=>state.dataset?.filename==="unmapped-A.csv" && !historyLocked());
    assert.equal(await page.evaluate(()=>state.mapping),null);
    assert.equal(await page.evaluate(async()=>(await historicalCsvEntries()).entries.some(f=>f.filename==="unmapped-A.csv")),true);
    await choose("");
    assert.equal(await page.evaluate(async()=>(await historicalCsvEntries()).entries.some(f=>f.filename==="unmapped-A.csv")),false);
    console.log("PASS: device switching, private cross-chat history, no cross-chat CSV copies, clear isolation and reload.");
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
