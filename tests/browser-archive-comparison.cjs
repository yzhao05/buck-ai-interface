/* Exercise Studio comparisons with raw archive downloads denied. */
"use strict";
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const {gunzipSync} = require("node:zlib");
const root = path.resolve(__dirname,"..");
const {chromium} = require(require.resolve("playwright-core",{paths:[root,path.join(root,".tmp/browser")]}));

(async () => {
  const browser = await chromium.launch({channel:"chrome",headless:true});
  try {
    const page = await browser.newPage({viewport:{width:1600,height:1050}});
    page.setDefaultTimeout(30000);
    const errors=[], downloads=[], requests=[];
    page.on("pageerror", error => errors.push(error.message));
    await page.route("**/config.js*", route => route.fulfill({contentType:"text/javascript",
      body:"window.BUCK_CONFIG={studioBackend:true,apiBaseUrl:location.origin};"}));
    await page.route(/\/api\/archive\/conversations\/[^/]+\/files\//,route => {
      downloads.push(route.request().method());
      return route.fulfill({status:403});
    });
    page.on("request", req => {
      const url = new URL(req.url());
      if (url.pathname.startsWith("/api/comparisons/")) requests.push(req);
    });
    const find = s => page.locator(s);
    const ready = () => page.waitForFunction(() => state.connected && activeConversation && !historyLocked() && !archiveRunning);
    await page.goto(process.env.TEST_BASE_URL);
    await ready();
    const source = await page.evaluate(() => activeConversation.id);
    for (const name of ["healthy_C","Run_1a95006e7b"]) {
      const buffer=gunzipSync(readFileSync(path.join(root,"examples/case_c_fault_lab/samples",name+".csv.gz")));
      await find("#csv-file").setInputFiles({name:name+".csv",mimeType:"text/csv",buffer});
      await page.waitForFunction(n => state.dataset?.filename===n && state.mapping?.pwm && state.summary,name+".csv");
      await ready();
    }
    await page.evaluate(() => synchronizeArchive({currentFirst:true}));
    await ready();
    await find("#new-chat").click();
    await page.waitForFunction(id => activeConversation?.id!==id && !state.dataset,source);
    await ready();
    await page.evaluate(() => BuckComparisonView.openView("fault"));
    const ids = await page.evaluate(() => Object.fromEntries(BuckDevices.listWaves().map(w=>[w.filename,w.id])));
    await find("#compare-wave-a").selectOption(ids["healthy_C.csv"]);
    await find("#compare-wave-b").selectOption(ids["Run_1a95006e7b.csv"]);
    await page.waitForFunction(() => document.querySelectorAll("#compare-current path").length===2);
    await find("#compare-healthy-reference").check();
    const diagnosis = page.waitForResponse(r => r.url().endsWith("/api/comparisons/diagnose"));
    await find("#compare-diagnose").click();
    assert.deepEqual((await (await diagnosis).json()).candidates,["mosfet_short"]);
    await page.waitForFunction(() => document.querySelector("#compare-diagnosis").innerText.includes("MOSFET"));
    await find("#compare-maintenance").click();
    await find("#compare-reference-source").selectOption("auto");
    const values={L_uH:82,rL_ohm:.31,Cw_pF:39,C_uF:470,rC_ohm:.18,ESL_nH:18,Ron_ohm:.052};
    for (const [key,value] of Object.entries(values)) await find("#baseline-"+key).fill(String(value));
    const replay = page.waitForResponse(r => r.url().endsWith("/api/comparisons/model-reference"));
    await find("#baseline-save").click();
    assert.deepEqual((await (await replay).json()).model_reference.parameters,values);
    assert.equal(await page.evaluate(() => state.dataset),null);
    assert(requests.filter(r => r.url().endsWith("/waveform")).length>=2);
    for (const req of requests) {
      assert(req.headers()["x-archive-key"]);
      const body=req.postDataBuffer().toString();
      assert(body.includes(source));
      assert(!body.includes("filename="));
      assert(body.length<10000);
    }
    assert.deepEqual(downloads,[]);
    assert.deepEqual(errors,[]);
    console.log("Studio archive preview, A/B diagnosis and model replay passed without CSV transfers.");
  } finally { await browser.close(); }
})().catch(error => {console.error(error);process.exitCode=1;});
