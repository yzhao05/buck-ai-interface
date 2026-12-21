/* Against an isolated test server, exercise CSV ownership, trends and baselines together. */
"use strict";
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require(require.resolve("playwright-core",{paths:[__dirname,path.resolve(__dirname,"../.tmp/browser")]}));
const launch=process.env.CHROME_PATH ? {executablePath:process.env.CHROME_PATH} : {channel:"chrome"};

(async()=>{
  const browser=await chromium.launch({...launch,headless:true});
  try {
    const page=await browser.newPage({viewport:{width:1550,height:1000}});
    page.setDefaultTimeout(30000);
    const errors=[];
    page.on("pageerror",e=>errors.push(e.message));
    await page.route("**/config.js*",r=>r.fulfill({contentType:"text/javascript",
      body:"window.BUCK_CONFIG={studioBackend:true,apiBaseUrl:location.origin};"}));
    const find=s=>page.locator(s);
    const ready=()=>page.waitForFunction(()=>state.connected && activeConversation && !historyLocked() && !archiveRunning);
    const input=find("#device-workspace-input");
    const choose=async name=>{
      await ready();
      await input.fill(name);
      await input.press("Enter");
      await page.waitForFunction(n=>BuckDevices.current().id===n,name);
      await ready();
    };
    const baselineReady=()=>page.evaluate(()=>BuckDeviceBaseline.ready());
    await page.goto(process.env.TEST_BASE_URL);
    await ready();
    // Drop directly while the new workspace name still has focus.
    for (const [device,L] of [["A",47],["B",82]]) {
      await input.fill(device);
      await page.evaluate(value=>{
        const rows=Array.from({length:150},(_,i)=>[i*1e-7,value+i/100,12,Number(i%10<5)].join(","));
        const drop=new DataTransfer();
        drop.items.add(new File([["time,iL,vo,pwm",...rows].join("\n")],"same.csv",{type:"text/csv"}));
        $("dropzone").dispatchEvent(new DragEvent("drop",{dataTransfer:drop}));
      },L);
      await page.waitForFunction(()=>!historyLocked());
      assert.equal(await page.evaluate(()=>BuckDevices.current().id),device);
      assert(await page.evaluate(()=>Boolean(state.summary)),await find("#notice-text").textContent());
      await ready();
      await page.evaluate(({device,L})=>{
        const {filename,sha256}=state.dataset, now=Date.now();
        // A is an older run with no job tag. Its upload unambiguously belongs to A.
        if (device==="B") BuckDevices.jobStarted("job-B");
        activeConversation.experiments.push({id:"job-"+device,created:now,updated:now,dataset:{filename,sha256},
          result:{mapping:state.mapping,options:{mode:"LC",method:"integral"},parameters:{L_H:L*1e-6,C_F:470e-6,R_ohm:6}}});
        persistConversation();controls();
        BuckComparisonView.openView("maintenance");
      },{device,L});
      await baselineReady();
      assert.equal(await find("#baseline-L_uH").inputValue(),"");
      assert.deepEqual(await find("#trend-records input").evaluateAll(list=>list.map(i=>i.value)),["job-"+device]);
      assert.match(await find(".trend-readout").first().innerText(),new RegExp(L+" µH"));
      const values={L_uH:L,rL_ohm:.31,Cw_pF:39,C_uF:470,rC_ohm:.18,ESL_nH:18,Ron_ohm:0};
      for (const [key,value] of Object.entries(values)) await find("#baseline-"+key).fill(String(value));
      const replay=device==="A" && page.waitForRequest(req=>req.url().endsWith("/api/comparisons/model-reference"));
      await find("#baseline-save").click();
      await baselineReady();
      if (replay) await replay;
      assert.equal(await page.evaluate(()=>BuckDeviceBaseline.value("L_H")),L);
      assert.deepEqual(await page.evaluate(async()=>(await historicalCsvEntries()).entries.map(e=>e.sha256)),
        [await page.evaluate(()=>state.dataset.sha256)]);
    }
    await choose("");
    await baselineReady();
    assert.equal(await find("#trend-records input").count(),0);
    assert.equal(await find(".trend-chart").count(),0);
    assert.equal(await page.evaluate(async()=>(await historicalCsvEntries()).entries.length),0);
    let release,arrived;
    const gate=new Promise(resolve=>{release=resolve;});
    const started=new Promise(resolve=>{arrived=resolve;});
    await page.route("**/api/archive/baselines/read",async route=>{
      const response=await route.fetch();
      arrived();await gate;
      await route.fulfill({response});
    },{times:1});
    await choose("A");
    await started;
    await choose("B");
    await baselineReady();
    const delayed=page.waitForResponse(r=>r.url().endsWith("/baselines/read"));
    release();
    await (await delayed).finished();
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(resolve)));
    assert.equal(await find("#baseline-L_uH").inputValue(),"82");
    assert.match(await find(".trend-readout").first().innerText(),/82 µH/);
    await find("#comparison-mode").selectOption({index:0});
    await choose("A");
    assert.equal(await find("#baseline-L_uH").inputValue(),"");
    assert.equal(await find(".trend-chart").count(),0);
    await page.evaluate(()=>BuckComparisonView.openView("maintenance"));
    await baselineReady();
    assert.equal(await find("#baseline-L_uH").inputValue(),"47");
    assert.match(await find(".trend-readout").first().innerText(),/47 µH/);
    // An old untagged run cannot move to A when matching bytes are uploaded
    // again after clearing the default workspace or borrowed from another chat.
    const legacy=await page.evaluate(()=>{
      const old={...activeConversation.experiments.find(r=>r.id==="job-A"),created:10,id:"legacy-clear"};
      const record={...activeConversation,file_epoch:20,experiments:[old],attachment:null,
        device_catalog:{waves:[{epoch:20,sha256:old.dataset.sha256,device:"A"}]}};
      const reuploaded=BuckDevices.ownsRun(old.id,record);
      record.file_epoch=0;
      record.attachment={dataset:old.dataset,device:"A",deviceSource:{conversationId:crypto.randomUUID()}};
      const borrowed=BuckDevices.ownsRun(old.id,record);
      // The background merge can supply a newly completed experiment before
      // the active editor has adopted its workspace tags.
      const key=activeConversation.id, previous=conversationCache.get(key);
      const synced={...old,id:"remote-only",created:Date.now()};
      conversationCache.set(key,{...activeConversation,experiments:[synced],
        device_catalog:{jobs:{[synced.id]:"A"}}});
      const afterSync=resultLibraryRuns().some(r=>r.id===synced.id);
      conversationCache.set(key,previous);
      return {reuploaded,borrowed,afterSync};
    });
    assert.deepEqual(legacy,{reuploaded:false,borrowed:false,afterSync:true});
    assert.deepEqual(errors,[]);
    console.log("PASS: workspace CSV drop, same filenames, legacy runs, hidden panels and delayed baseline.");
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
