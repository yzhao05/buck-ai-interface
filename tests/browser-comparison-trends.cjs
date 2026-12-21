/* Offline browser regression with deterministic identification records. */
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const root = path.resolve(__dirname,"..");
const {chromium} = require(require.resolve("playwright-core",{paths:[root,path.join(root,".tmp/browser")]}));
(async()=>{
  const browser = await chromium.launch({channel:"chrome",headless:true});
  try {
    const page = await browser.newPage({viewport:{width:1500,height:1020}});
    page.setDefaultTimeout(7000);
    const errors = [];
    page.on("pageerror",e=>errors.push(e.message));
    await page.route("**/*",route=>{
      const u = new URL(route.request().url());
      if (u.hostname!=="localhost" || u.pathname.startsWith("/api")) return route.abort();
      return route.fulfill({path:path.join(root,"frontend",u.pathname==="/"?"index.html":u.pathname)});
    });
    await page.goto("http://localhost/");
    const find = selector=>page.locator(selector);
    await find("#language-toggle").click();
    await page.evaluate(()=>{
      const runs = [56.2,56.5,55.7,55.1,55.3,54.6,54.4,53.9].map((L,i)=>({
        id:"job-"+i,created:Date.UTC(2026,9,1+i),dataset:{filename:"Buck_"+String(1+i).padStart(2,"0")+".csv"},
        result:{options:{method:i===0?"integral":"circuit_fit",mode:"FULL_STAGE"},
          parameters:{L_H:L*1e-6,C_F:[391,389,389.5,387,385.5,386,385,382][i]*1e-6,rL_ohm:.27+i*.01,
            rC_ohm:.15+i*.005,ESL_H:22e-9,Ron_ohm:.058,Cw_F:43e-12,R_ohm:6},
          diagnostics:{unobservable_parameters:i===2?["rL_ohm"]:[],weak_parameters:["Cw_F"]}}
      }));
      runs[4].dataset.filename=runs[3].dataset.filename;
      BuckDevices.listRuns=()=>[...runs].reverse().concat(runs[0]);
      BuckDeviceBaseline.value=key=>({L_H:56,C_F:390,rL_ohm:.27}[key]??null);
    });
    await find("#open-maintenance").click();
    const series = key=>find('#trend-charts [data-parameter="'+key+'"]');
    const option = key=>find('#trend-options input[value="'+key+'"]');
    const csv = id=>find('#trend-records input[value="'+id+'"]');
    const ab = ()=>page.evaluate(()=>[$("compare-run-a").value,$("compare-run-b").value]);
    const pair = await ab();
    assert.deepEqual(await find("#trend-charts section").evaluateAll(nodes=>nodes.map(n=>n.dataset.parameter)),["L_H","C_F"]);
    assert.equal(await find("#trend-charts svg").count(),2);
    assert.equal(await series("L_H").locator("circle").count(),8);
    assert.match(await series("C_F").innerText(),/382 µF/);
    assert.match(await series("L_H").innerText(),/53.9 µH/);
    assert.equal(await find(".trend-reference").count(),2);
    assert.equal(await find(".trend-chart .chart-legend + svg").count(),2);
    assert.equal(await find(".trend-chart .chart-key.dashed.baseline").count(),2);
    assert(await find(".trend-chart .chart-key").evaluateAll(keys=>keys.every(k=>getComputedStyle(k).borderTopWidth==="0px")));
    for (const [line,key,color] of [[".trend-series",".chart-key.point","rgb(16, 126, 113)"],
        [".trend-reference",".chart-key.baseline","rgb(82, 123, 50)"]]) {
      assert(await find(line).evaluateAll((lines,c)=>lines.every(l=>getComputedStyle(l).stroke===c),color));
      assert(await find(key).evaluateAll((keys,c)=>keys.every(k=>getComputedStyle(k,"::before").background.includes(c)),color));
    }
    if (process.env.TREND_PREVIEW) await find('[aria-labelledby="comparison-run-title"]').screenshot({path:path.join(root,".tmp/trend-preview.png")});
    await series("L_H").locator("svg").press("Home");
    assert.match(await series("L_H").innerText(),/56.2 µH/);
    await find("#trend-parameters summary").click();
    assert.equal(await find("#trend-options input").count(),8);
    assert(await option("rL_ohm").isDisabled());
    await option("C_F").uncheck();
    await option("rL_ohm").check();
    assert.equal(await series("rL_ohm").locator("circle").count(),7);
    assert.equal((await series("rL_ohm").locator("path").getAttribute("d")).split("M").length,3);
    assert(await option("C_F").isDisabled());
    await option("rL_ohm").uncheck();
    for (const [key,expected] of [["Cw_F","43 pF"],["rC_ohm","0.185 Ω"],["ESL_H","22 nH"],
        ["Ron_ohm","0.058 Ω"],["R_ohm","6 Ω"]]) {
      await option(key).check();
      assert((await series(key).innerText()).includes(expected),key);
      if (key==="R_ohm") assert.equal(await series(key).locator(".trend-series").evaluate(l=>getComputedStyle(l).stroke),"rgb(16, 126, 113)");
      assert.equal(await find("#trend-charts svg").count(),2);
      await option(key).uncheck();
    }
    await option("rL_ohm").check();
    await find("#trend-files summary").click();
    assert.equal(await find("#trend-records input").count(),8);
    await csv("job-7").uncheck();
    assert.match(await series("L_H").innerText(),/54.4 µH/);
    await find("#trend-none").click();
    assert.equal(await find("#trend-charts svg").count(),0);
    await csv("job-3").check();
    await csv("job-4").check();
    assert.equal(await series("L_H").locator("circle").count(),2);
    assert.deepEqual(await ab(),pair);
    await find("#compare-fault").click();
    assert(await find("#baseline-form").isVisible());
    assert(await find("#compare-trends").isHidden());
    assert(await find("#compare-parameters").isVisible());
    const tile = key=>find('#compare-parameters [data-parameter="'+key+'"]');
    const detail = find(".compare-param-detail");
    const strip = find(".compare-param-strip");
    assert.equal(await strip.locator("button").count(),8);
    assert(await strip.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    assert.equal(await strip.locator("button:first-child").getAttribute("aria-pressed"),"true");
    assert.equal(await tile("Cw_F").locator("small").innerText(),"Weak");
    assert.equal(await tile("R_ohm").locator("strong").innerText(),"—");
    await tile("Cw_F").click();
    assert.match(await detail.innerText(),/Weakly identifiable/);
    assert.equal(await detail.locator(".compare-param-baseline").count(),0);
    await tile("L_H").press("Enter");
    assert.equal(await tile("L_H").getAttribute("aria-pressed"),"true");
    assert.match(await detail.innerText(),/Baseline 56/);
    await find("#language-toggle").click();
    assert.equal(await tile("L_H").getAttribute("aria-pressed"),"true");
    assert.match(await detail.innerText(),/主电感/);
    await find("#language-toggle").click();
    if (process.env.TREND_PREVIEW) await find("#compare-parameters").screenshot({path:path.join(root,".tmp/fault-params.png")});
    await page.setViewportSize({width:390,height:844});
    await tile("R_ohm").click();
    assert.match(await detail.innerText(),/Fixed/);
    assert(await strip.evaluate(el=>el.scrollWidth>el.clientWidth && el.scrollLeft>0));
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    await page.setViewportSize({width:1500,height:1020});
    assert.deepEqual(await ab(),pair);
    await find("#compare-maintenance").click();
    assert.equal(await series("L_H").locator("circle").count(),2);
    await find("#language-toggle").click();
    assert.match(await series("L_H").innerText(),/主电感/);
    await find("#trend-all").click();
    await find("#compare-method").selectOption("integral");
    assert.equal(await series("L_H").locator("circle").count(),1);
    await find("#compare-method").selectOption("pann");
    assert.equal(await find("#trend-charts svg").count(),0);
    await find("#compare-method").selectOption("");
    await page.setViewportSize({width:390,height:844});
    await page.waitForFunction(()=>document.querySelector(".trend-chart svg")?.viewBox.baseVal.width<390);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    if (process.env.TREND_PREVIEW) {
      await find(".trend-controls").screenshot({path:path.join(root,".tmp/trend-mobile.png")});
      await find("#trend-files summary").click();
      await find("#trend-parameters summary").click();
      await find("#trend-charts").screenshot({path:path.join(root,".tmp/trend-mobile-charts.png")});
    }
    assert.deepEqual(errors,[]);
    console.log("PASS: shared baseline, ordered CSV selection, chart cap, gaps, units, filters, mobile layout and A/B isolation.");
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
