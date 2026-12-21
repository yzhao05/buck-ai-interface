/* Run against an isolated local server, with the Studio archive settings. */
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require(require.resolve("playwright-core", {
  paths:[__dirname, path.resolve(__dirname,"../.tmp/browser")]
}));

(async () => {
  const browser = await chromium.launch({channel:"chrome",headless:true});
  try {
    const page = await browser.newPage({viewport:{width:1550,height:980}});
    page.setDefaultTimeout(10000);
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.addInitScript(() => localStorage.setItem("buck-language:/","en"));
    await page.route("**/config.js*", route => route.fulfill({contentType:"text/javascript",
      body:"window.BUCK_CONFIG={studioBackend:true,apiBaseUrl:location.origin};"}));
    // Exercise the query fallback used by servers without explicit workspace support.
    await page.route("**/api/health",async route => {
      const response=await route.fetch();
      return route.fulfill({response,json:{...await response.json(),workspace_archive:false}});
    });
    let failure = "", reads = 0, manualDelay;
    await page.route("**/api/archive/**", async route => {
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/baseline-manuals")) {
        await manualDelay;
        return route.fulfill({json:{L:[null],C:[]}});
      }
      if (url.pathname.endsWith("/baselines/read")) {
        reads++;
        if (failure === "offline") return route.fulfill({status:503,json:{}});
      }
      if (url.pathname.endsWith("/device-baseline") && failure) {
        if (failure === "login") return route.fulfill({status:401,json:{}});
        if (failure === "html") return route.fulfill({contentType:"text/html",body:"<html></html>"});
        return route.fulfill({status:503,json:{}});
      }
      return route.continue();
    });
    const find = s => page.locator(s);
    const ready = () => page.waitForFunction(() => activeConversation && state.connected && !historyLocked() && !archiveRunning);
    const device = async name => {
      await find("#device-workspace-input").fill(name);
      await find("#device-workspace-input").press("Enter");
      await page.waitForFunction(n => BuckDevices.current().id === n,name);
      await ready();
      await page.evaluate(() => BuckDeviceBaseline.ready());
    };
    const reload = async () => {
      await find("#baseline-reload").click();
      await page.evaluate(() => BuckDeviceBaseline.ready());
    };
    await page.goto(process.env.TEST_BASE_URL);
    await ready();
    await device("maintainance");
    await page.evaluate(() => BuckComparisonView.openView("maintenance"));
    await page.evaluate(() => BuckDeviceBaseline.ready());
    assert.equal(await find("#baseline-fields input:enabled").count(),7,await find("#baseline-status").innerText());
    assert.match(await find("#baseline-manuals").textContent(),/unavailable/);
    failure = "login";
    await device("Bench B");
    assert.match(await find("#baseline-status").innerText(),/401/);
    assert.equal(reads,0);
    failure = "offline";
    await reload();
    assert.match(await find("#baseline-status").innerText(),/503/);
    assert.equal(await find("#baseline-fields input:enabled").count(),0);
    failure = "html";
    await reload();
    assert.equal(await find("#baseline-fields input:enabled").count(),7);
    assert(await find("#baseline-reload").isHidden());
    const values = {L_uH:82,rL_ohm:.31,Cw_pF:39,C_uF:470,rC_ohm:.18,ESL_nH:18,Ron_ohm:0};
    for (const [key,value] of Object.entries(values)) await find("#baseline-"+key).fill(String(value));
    await find("#baseline-save").click();
    await page.evaluate(() => BuckDeviceBaseline.ready());
    assert.deepEqual(await page.evaluate(() => BuckDeviceBaseline.parameters()),values);
    await device("maintainance");
    assert.equal(await find("#baseline-L_uH").inputValue(),"");
    await device("Bench B");
    assert.deepEqual(await page.evaluate(() => BuckDeviceBaseline.parameters()),values);
    // An edit in another tab must not be overwritten even through the JSON route.
    const newer = {...values,C_uF:471};
    await page.evaluate(parameters => archiveRequest("/baselines/save", {method:"POST",
      body:{device:"Bench B",revision:1,parameters}}),newer);
    await find("#baseline-C_uF").fill("999");
    await find("#baseline-save").click();
    await find("#baseline-reload:visible").waitFor();
    let release;
    manualDelay = new Promise(resolve => { release = resolve; });
    await find("#baseline-reload").click();
    await find("#baseline-C_uF:enabled").waitFor();
    assert.equal(await find("#baseline-C_uF").inputValue(),"471");
    await find("#baseline-C_uF").fill("472");
    release();
    await page.evaluate(() => BuckDeviceBaseline.ready());
    assert.equal(await find("#baseline-C_uF").inputValue(),"472");
    assert.deepEqual(await page.evaluate(() => BuckDeviceBaseline.parameters()),newer);
    assert.deepEqual(errors,[]);
    console.log("Studio baseline reload, manual isolation and device round trip passed");
  } finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode=1;});
