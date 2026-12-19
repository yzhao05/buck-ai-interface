/* Offline regression for the Maintenance L/C overlay and local stage CSV. */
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
    const chart = find("#trend-charts svg");
    const paths = chart.locator("path.trend-series");
    const readout = find("#trend-charts .trend-readout");
    const csv = i=>find('#trend-records input[value="job-'+i+'"]');
    const pair = ()=>page.evaluate(()=>[$("compare-run-a").value,$("compare-run-b").value]);
    const upload = (name,csvText)=>find("#trend-local-file").setInputFiles({
      name,mimeType:"text/csv",buffer:Buffer.from("\uFEFF"+csvText,"utf8")
    });
    async function checkPoint(L,C,lPct,cPct) {
      const text = await readout.innerText();
      const numberFor = unit=>Number(text.match(new RegExp("(\\d+(?:\\.\\d+)?)\\s*[µμ]"+unit))?.[1]);
      assert.equal(numberFor("H"),L,text);
      assert.equal(numberFor("F"),C,text);
      const percentages = [...text.matchAll(/([+-]?\d+(?:\.\d+)?)\s*%/g)].map(m=>Number(m[1]));
      assert.deepEqual(percentages,[lPct,cPct],text);
    }

    await page.evaluate(()=>{
      const runs = [[100,500],[80,400],[72,360],[60,250],[48,150]].map(([L,C],i)=>({
        id:"job-"+i,created:Date.UTC(2026,9,1+i),dataset:{filename:"sample_"+i+".csv"},
        result:{options:{method:"circuit_fit",mode:"FULL_STAGE"},
          parameters:{L_H:L*1e-6,C_F:C*1e-6},
          diagnostics:{unobservable_parameters:i===2?["C_F"]:[]}}
      }));
      BuckDevices.listRuns=()=>[...runs].reverse();
      BuckDeviceBaseline.value=key=>({L_H:105,C_F:510}[key]??null);
    });
    await find("#open-maintenance").click();
    const original = await pair();
    assert(original.every(Boolean));
    assert.equal(await chart.count(),2);
    await find("#trend-combined").click();
    assert.equal(await chart.count(),1);
    assert.equal(await paths.count(),2);
    // The unavailable C at index 2 breaks C alone. L stays continuous.
    assert.deepEqual(await paths.evaluateAll(nodes=>nodes.map(p=>(p.getAttribute("d").match(/M/gi)||[]).length)),[1,2]);
    await chart.press("Home");
    await checkPoint(100,500,100,100);
    await chart.press("ArrowRight");
    await checkPoint(80,400,80,80);
    await chart.press("End");
    await checkPoint(48,150,48,30);
    await chart.press("ArrowLeft");
    await checkPoint(60,250,60,50);

    await find("#trend-files summary").click();
    await csv(0).uncheck();
    await chart.press("End");
    await checkPoint(48,150,60,37.5);
    // Both percentages refer to the same first usable pair, even with a leading gap.
    await csv(1).uncheck();
    await chart.press("End");
    await checkPoint(48,150,80,60);
    await csv(1).check();
    await find("#trend-files summary").click();
    assert.deepEqual(await pair(),original);
    await find("#trend-split").click();
    assert.equal(await chart.count(),2);
    await find("#trend-parameters summary").click();
    const capacitance = find('#trend-options input[value="C_F"]');
    await capacitance.uncheck();
    assert.equal(await chart.count(),1);
    await capacitance.check();
    await find("#trend-parameters summary").click();

    await upload("broken.csv","stage,L_uH,C_uF\r\nT00,82,470\r\nT01,bad,376\r\n");
    await find("#trend-local-error").waitFor({state:"visible"});
    assert((await find("#trend-local-error").innerText()).trim());
    const stages="stage,L_uH,C_uF\r\nT00,82,470\r\nT01,73.8,376\r\nT02,65.6,329\r\n";
    await upload("stages.csv",stages);
    await find("#trend-local-clear").waitFor({state:"visible"});
    await page.waitForFunction(()=>document.querySelector("#trend-charts .trend-readout")?.textContent.includes("329"));
    // A failed replacement, even with the same filename, must drop the old preview.
    await upload("stages.csv",stages.replace("329","bad"));
    await find("#trend-local-error").waitFor({state:"visible"});
    assert(await find("#trend-local-clear").isHidden());
    assert.equal(await find("#trend-local-name").textContent(),"");
    await chart.press("End");
    await checkPoint(48,150,60,37.5);
    await upload("stages.csv",stages);
    await find("#trend-local-clear").waitFor({state:"visible"});
    assert(await find("#trend-local-error").isHidden());
    assert.equal(await chart.count(),1);
    assert.equal(await paths.count(),2);
    assert.deepEqual(await pair(),original);
    await chart.press("Home");
    await checkPoint(82,470,100,100);
    await chart.press("End");
    await checkPoint(65.6,329,80,70);
    await find("#language-toggle").click();
    assert.equal(await page.evaluate(()=>BuckI18n.language),"en");
    assert.match(await find("#trend-local-clear").innerText(),/[a-z]{3}/i);
    await chart.press("End");
    await checkPoint(65.6,329,80,70);
    await page.setViewportSize({width:390,height:844});
    await page.waitForFunction(()=>document.querySelector("#trend-charts svg")?.viewBox.baseVal.width<390);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    await chart.press("ArrowLeft");
    await checkPoint(73.8,376,90,80);

    await find("#trend-local-clear").click();
    assert.equal(await csv(0).isChecked(),false);
    assert.equal(await csv(1).isChecked(),true);
    assert.equal(await chart.count(),1);
    await chart.press("End");
    await checkPoint(48,150,60,37.5);
    await find("#trend-split").click();
    assert.equal(await chart.count(),2);
    assert.deepEqual(await pair(),original);

    // The healthy run is shared. Stage order may differ from import order.
    await page.evaluate(()=>{
      BuckDevices.listRuns=()=>["M07_T02_lc","M01_T01_c","H00_T00_Healthy","M07_T01_lc"].map((name,i)=>({
        id:"stage-"+i,created:1700000000000+i,dataset:{filename:name+".csv"},
        result:{options:{method:"integral",mode:"LC"},
          parameters:{L_H:[60,100,100,90][i]*1e-6,C_F:[300,450,500,370][i]*1e-6}}
      }));
    });
    await find("#compare-method").selectOption("integral");
    await find("#trend-combined").click();
    await find("#trend-group").selectOption("M07");
    assert.match(await find("#trend-group option:checked").textContent(),/M07 · Combined Inductor and Capacitor Degradation/);
    assert.match(await find('#trend-group option[value="M01"]').textContent(),/M01 · Capacitance Loss/);
    assert.equal(await find("#trend-count").innerText(),"3 / 3");
    await chart.press("End");
    await checkPoint(60,300,60,60);
    await chart.press("ArrowLeft");
    await checkPoint(90,370,90,74);
    await find("#trend-files summary").click();
    await find("#trend-none").click();
    await find("#trend-group").selectOption("");
    assert.equal(await find("#trend-count").innerText(),"1 / 4");
    assert.deepEqual(errors,[]);
    console.log("PASS: L/C overlay, shared base, gaps, keyboard, CSV selection, local import, language, mobile and A/B isolation.");
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
