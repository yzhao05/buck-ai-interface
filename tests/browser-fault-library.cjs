/* Run against a local Buck backend, e.g. TEST_BASE_URL=http://127.0.0.1:8001. */
"use strict";
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require(require.resolve("playwright-core",{paths:[__dirname,path.resolve(__dirname,"../.tmp/browser")]}));

(async()=>{
  const browser=await chromium.launch({channel:"chrome",headless:true});
  try {
    const page=await browser.newPage({viewport:{width:1540,height:1050}});
    page.setDefaultTimeout(9500);
    const errors=[], requests=[];
    page.on("pageerror",error=>errors.push(error.message));
    let agentRequests=0;
    await page.route("**/api/agent/tasks",route=>{ agentRequests++; return route.abort(); });
    await page.route("**/api/knowledge/faults",async route=>{
      const req=route.request();
      requests.push([req.method(),req.headers()["x-session-id"]]);
      if (requests.length===1) return route.fulfill({status:503,json:{detail:"Unavailable"}});
      const response=await route.fetch();
      const data=await response.json();
      data.entries[0].mechanism+=" <b>sample</b>";
      return route.fulfill({response,json:data});
    });
    await page.goto(process.env.TEST_BASE_URL || "http://127.0.0.1:8001");
    await page.waitForFunction(()=>activeConversation && state.connected && !historyLocked());
    const find=selector=>page.locator(selector);
    const library=find("#fault-library"), list=find("#fault-library-results");
    const component=find("#fault-library-component"), query=find("#fault-library-search");
    const ids=()=>list.locator("details").evaluateAll(rows=>rows.map(row=>row.dataset.id));
    await page.evaluate(()=>BuckComparisonView.openView("maintenance"));
    assert(await library.isHidden());
    await find("#compare-fault").click();
    assert(await library.isVisible());
    assert.equal(await library.evaluate(el=>el.open),false);
    assert.equal(requests.length,0);
    assert.equal(await page.evaluate(()=>state.dataset),null);
    await find("#fault-library > summary").click();
    await find("#fault-library-retry").click();
    await list.locator("section").first().waitFor();
    assert.equal(requests.length,2);
    assert(requests.every(([method,owner])=>method==="GET" && owner));
    assert.equal((await ids()).length,16);
    assert.deepEqual(await list.locator("section").evaluateAll(groups=>groups.map(g=>g.dataset.component)),
      ["capacitor","inductor","mosfet","diode","gate_driver","load"]);
    await list.locator("details[data-id=F01] summary").click();
    assert.match(await list.innerText(),/物理机理[\s\S]*<b>sample<\/b>[\s\S]*支持证据[\s\S]*反向证据[\s\S]*进一步验证/);
    assert.equal(await list.locator("b").count(),0);
    for (const [key,expected] of Object.entries({
      capacitor:["F01","F02","F03","F04","C01","C02"],inductor:["F05","F06","F07"],
      mosfet:["F08","F09","F13"],diode:["F10","F11"],gate_driver:["F12"],load:["T01"]
    })) {
      await component.selectOption(key);
      assert.deepEqual(await ids(),expected);
      assert((await find("#fault-library-count").innerText()).includes(expected.length+" / 16"));
    }
    await query.fill("F06");
    assert.deepEqual(await ids(),[]);
    assert.match(await find("#fault-library-count").innerText(),/没有匹配/);
    await find("#fault-library-reset").click();
    assert.equal((await ids()).length,16);
    for (const [term,expected] of Object.entries({
      "电容故障":["F01","F02","F03","F04"],"电感故障":["F05","F06","F07"],
      "MOSFET 故障":["F08","F09","F13"],"二极管故障":["F10","F11"],"驱动电路故障":["F12"],
      "参数突变":["C01","C02"],"工况变化":["T01"],Vgs:["F13"]
    })) {
      await query.fill(term);
      assert.deepEqual(await ids(),expected,term);
    }
    for (const [term,id] of [["f6","F06"],["F03","F03"],["电感匝间短路","F06"],["电感内部线圈短路","F06"],
      ["栅源钳位","F13"],["gate drive loss","F12"],["LOW MOSFET Vgs","F13"],["ESR 上升","C02"],["Load Step","T01"]]) {
      await query.fill(term);
      assert.deepEqual(await ids(),[id],term);
    }
    await query.fill("纹波");
    assert((await ids()).includes("F03"));
    await query.fill("V_GS");
    await component.selectOption("gate_driver");
    assert.deepEqual(await ids(),[]);
    await query.fill("MOSFET Vgs 过低");
    assert.deepEqual(await ids(),[]);
    await query.fill("V_GS");
    await component.selectOption("mosfet");
    await list.locator("details[data-id=F13] summary").click();
    assert.match(await list.innerText(),/四列 CSV 没有独立测量 Vgs/);
    await find("#language-toggle").click();
    assert.equal(await query.inputValue(),"V_GS");
    assert.equal(await component.inputValue(),"mosfet");
    assert.match(await list.innerText(),/Low MOSFET Vgs[\s\S]*F12[\s\S]*Keep both candidates/);
    assert.doesNotMatch(await library.innerText(),/[\u4e00-\u9fff]/);
    await find("#fault-library > summary").click();
    await find("#fault-library > summary").click();
    await find("#compare-maintenance").click();
    assert(await library.isHidden());
    await find("#compare-fault").click();
    assert.deepEqual(await ids(),["F13"]);
    await page.setViewportSize({width:390,height:844});
    assert(await library.evaluate(el=>el.scrollWidth<=el.clientWidth+1 && document.documentElement.scrollWidth<=innerWidth+1));
    await find("#fault-library-reset").click();
    assert.equal((await ids()).length,16);
    assert.equal(requests.length,2);
    assert.equal(agentRequests,0);
    assert.deepEqual(errors,[]);
    console.log("PASS: fault library, real backend, lazy loading, retry, six components, bilingual search, aliases, safe text and mobile.");
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
