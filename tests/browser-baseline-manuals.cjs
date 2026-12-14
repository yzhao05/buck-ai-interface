"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const root=path.resolve(__dirname,"..");
const {chromium}=require(require.resolve("playwright-core",{paths:[root,path.join(root,".tmp/browser")]}));
(async()=>{
  const browser=await chromium.launch({channel:"chrome",headless:true});
  try {
    const page=await browser.newPage({viewport:{width:1550,height:980}});
    page.setDefaultTimeout(12000);
    const errors=[];
    page.on("pageerror",e=>{errors.push(e.message); console.error(e.message);});
    await page.goto(process.env.TEST_BASE_URL || "http://127.0.0.1:8000");
    await page.waitForFunction(()=>activeConversation && state.connected && !historyLocked() && !archiveRunning);
    const find=s=>page.locator(s);
    async function device(name) {
      await find("#device-workspace-input").fill(name);
      await find("#device-workspace-input").press("Enter");
      await page.waitForFunction(n=>BuckDevices.current().name===n,name);
      await page.waitForFunction(()=>!archiveRunning && !historyLocked());
      await page.evaluate(()=>BuckDeviceBaseline.ready());
    }
    await device("LC test");
    await page.evaluate(()=>BuckComparisonView.openView("maintenance"));
    await find("#baseline-manual-panel summary").click();
    await find("#manual-L-source").selectOption("08");
    await find("#manual-C-source").selectOption("02");
    assert.equal(await find('#manual-L-source option[value="02"]').count(),0);
    await find("#manual-C-basis").selectOption("fra_standard");
    assert.equal(await find("#manual-C-drop").inputValue(),"25");
    if(await find('#manual-L-part option[value="manual-08-slf12565t-470m2r4-pf-spec"]').count()){
      await find("#manual-L-part").selectOption("manual-08-slf12565t-470m2r4-pf-spec");
      await find("#baseline-manuals button").first().click();
      assert.equal(await find("#baseline-L_uH").inputValue(),"47");
    }
    const values={L_uH:82,rL_ohm:.31,Cw_pF:39,C_uF:470,rC_ohm:.18,ESL_nH:18,Ron_ohm:.052};
    for (const [name,v] of Object.entries(values)) await find("#baseline-"+name).fill(String(v));
    await find("#manual-L-drop").fill("15");
    await find("#manual-C-esr").fill("80");
    await find("#language-toggle").click();
    assert.equal(await find("#manual-L-drop").inputValue(),"15");
    const response=page.waitForResponse(r=>r.url().includes('/api/archive/device-baseline') && r.request().method()==="POST");
    await find("#baseline-save").click();
    assert.equal((await response).status(),200);
    await page.evaluate(()=>BuckDeviceBaseline.ready());
    await device("LC other");
    assert.equal(await find("#manual-C-source").inputValue(),"");
    await device("LC test");
    assert.equal(await find("#manual-L-source").inputValue(),"08");
    assert.equal(await find("#manual-L-drop").inputValue(),"15");
    assert.equal(await find("#manual-C-esr").inputValue(),"80");
    await page.evaluate(()=>{
      BuckDevices.listRuns=()=>[{id:"lc1",dataset:{filename:"test.csv"},created:Date.now(),
        result:{options:{mode:"FULL_STAGE",method:"pann"},diagnostics:{parameter_status:{L_H:"estimate",C_F:"estimate",rC_ohm:"estimate"}},
          parameters:{L_H:69.7e-6,C_F:352.5e-6,rC_ohm:.36}}}];
    });
    await find("#compare-method").dispatchEvent("change");
    await page.waitForFunction(()=>document.querySelectorAll("#trend-screen .exceeded").length===3);
    if(process.env.LC_PREVIEW) {
      await page.setViewportSize({width:1550,height:2150});
      await find("#language-toggle").click();
      await find("#baseline-manual-panel").screenshot({path:process.env.LC_PREVIEW});
    }
    await find("#trend-files summary").click();
    await find("#trend-none").click();
    assert(await find("#trend-screen").isHidden());
    assert.deepEqual(errors,[]);
    console.log("L/C manual workspace passed");
  } finally { await browser.close(); }
})().catch(err=>{console.error(err);process.exitCode=1;});