/* Exercise both fault panels and the actual Agent request in an isolated offline browser. */
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const root = path.resolve(__dirname,"..");
const {chromium} = require(require.resolve("playwright-core",{paths:[root,path.join(root,".tmp/browser")]}));
const mapping={time:"time", current:"iL", voltage:"vo", pwm:"pwm", time_unit:"s", current_unit:"A", voltage_unit:"V"};
const reference = {current_mean_A:2,voltage_mean_V:12,current_pp_A:.4,voltage_pp_V:.7,
  current_ripple_A:.3,voltage_ripple_V:.5,current_peak_A:2.2,current_min_A:1.8,voltage_peak_V:12.4,
  voltage_min_V:11.7,on_slope_A_per_us:.1,off_slope_A_per_us:-.12,duty_pct:50,gate_edges:4,dv_di_ohm:.18};
function segment(start_s, end_s, cycles, changes={}) {
  const observed={...reference,...changes};
  const delta=Object.fromEntries(Object.entries(observed).map(([k,v])=>[k,v===null ? null : v-reference[k]]));
  return {start_s,end_s,cycles,observed,reference,delta};
}
// Legacy titles from earlier results must not override the current menu and candidate names.
const item={id:"fault-f12",code:"gate_drive_loss",fault_id:"F12",name:"门极驱动丢失",name_en:"Gate drive loss",
  mechanism:"参考导通期间门极保持低电平。",mechanism_en:"The gate stays low while the reference is high.",
  observations:["门极跳变减少 4 次。"],observations_en:["Four fewer gate edges."],
  support:"门极跳变减少",support_en:"Fewer edges",contradiction:"门极正常",contradiction_en:"Normal edges",
  alternatives:"MOSFET Vgs 过低",alternatives_en:"Low MOSFET Vgs",verify:"检查原始列",verify_en:"Review <raw> data"};
const diagnosis={status:"abnormal",reason:"change",interpretation:"ambiguous",event_time_s:.000403,
  candidates:["gate_drive_loss","gate_source_damage"],evidence:{recovered_episodes:1},
  physical_features:{event_time_s:.000403,period_s:1e-5,
    before:segment(.000383,.000403,2),after:segment(.000403,.000423,2,
      {current_mean_A:1.5,gate_edges:0,on_slope_A_per_us:null,duty_pct:0}),
    tail:segment(.00042,.0005,8,{gate_edges:0,duty_pct:0}),
    recovery:{status:"persistent",abnormal_cycles:8,observed_cycles:9,recovery_count:0,first_recovery_s:null}},
  knowledge_scope:"ambiguous",knowledge_evidence:[item,{...item,id:"fault-f13",code:"gate_source_damage",
    fault_id:"F13",name:"栅源钳位",name_en:"Gate clamp"}]};

(async()=>{
  const browser=await chromium.launch({channel:"chrome",headless:true});
  try {
    const page=await browser.newPage({viewport:{width:1500,height:1050}});
    page.setDefaultTimeout(8000);
    const errors=[], agent=[], pairs=[], direct=[];
    let response=diagnosis;
    page.on("pageerror",e=>errors.push(e.message));
    // Chromium may omit multipart file bodies from route.request(). Read string fields before upload.
    await page.exposeFunction("recordPair",pair=>pairs.push(pair));
    await page.addInitScript(()=>{
      const send=window.fetch;
      window.fetch=async(url,init)=>{
        if (String(url).endsWith("/api/comparisons/diagnose")) {
          await window.recordPair(Object.fromEntries([...init.body].filter(([,value])=>typeof value==="string")));
        }
        return send(url,init);
      };
    });
    await page.route("**/*",route=>{
      const req=route.request(),url=new URL(req.url()),p=url.pathname;
      if (url.hostname!=="localhost") return route.abort();
      if (!p.startsWith("/api")) return route.fulfill({path:path.join(root,"frontend",p==="/"?"index.html":p)});
      if (p==="/api/datasets") return route.fulfill({json:{filename:"ref.csv",dataset_id:"reference",rows:500,
        columns:["time","iL","vo","pwm"],suggested_mapping:mapping}});
      if (p==="/api/datasets/subject") return route.fulfill({json:{dataset_id:"subject"}});
      if (p==="/api/tasks/stop") return route.fulfill({json:{status:"stopped"}});
      if (p==="/api/knowledge/faults") return route.fulfill({json:{entries:[{
        ...item,component:"gate_driver",component_name:"驱动电路",component_name_en:"Gate driver",case_type:"fault",aliases:["驱动丢失"]
      }]}});
      if (p==="/api/comparisons/diagnose") return route.fulfill({json:response});
      if (p==="/api/fault-diagnosis") {
        direct.push(req.postDataJSON());
        return route.fulfill({json:response});
      }
      if (p==="/api/agent/tasks") {
        agent.push(req.postDataJSON());
        return route.fulfill({json:{id:"evidence-check"}});
      }
      if (p==="/api/agent/tasks/evidence-check/events") return route.fulfill({contentType:"application/x-ndjson",
        body:JSON.stringify({kind:"end",data:{state:"completed",result:{mode:"deepseek",answer:"Evidence received."}}})+"\n"});
      return route.abort();
    });
    await page.goto("http://localhost/");
    await page.waitForFunction(()=>activeConversation && !historyLocked());
    await page.evaluate(async mapping=>{
      base=location.origin;
      const waves=[],runs=[];
      for (let i=0;i<2;i++) {
        const filename=["ref.csv","subject.csv"][i],created=Date.UTC(2026,9,1+i);
        const file=new File(["time,iL,vo,pwm\n0,"+i+",12,1\n0.000005,1,11,0"],filename);
        const sha256=await csvDigest(file);
        waves.push({id:"wave"+i,filename,sha256,created,mapping,file,
          chart:{time_s:[0,.000005],current_A:[i,1],voltage_V:[12,11],pwm:[1,0]},summary:{rows:2}});
        runs.push({id:"run"+i,created,dataset:{filename,sha256},result:{
          filename,file_sha256:sha256,mapping,method:"pann",train_end_s:.00041,options:{mode:"FULL_STAGE",method:"pann",pwm_source:"measured"},
          parameters:{L_H:82e-6,C_F:470e-6},metrics:{current_nrmse_pct:i+.3,voltage_nrmse_pct:i+.5},
          quality:"需复核",review_reasons:[{code:"condition_number"}],
          diagnostics:{pann:{completed_epochs:36,stop_reason:"numerical_stationarity",
            fault_window:i?{fit_end_s:.0004}:undefined}}}});
      }
      BuckDevices.listRuns=()=>runs;
      BuckDevices.listWaves=()=>waves;
      BuckDevices.loadWave=async id=>waves.find(w=>w.id===id);
      state.dataset={...runs[1].dataset,dataset_id:"subject"};
      state.mapping=mapping;
      state.connected=true;
      controls();
      BuckComparisonView.openFaultView();
    },mapping);
    const find=s=>page.locator(s);
    const pair=find("#compare-fault-evidence"),standalone=find("#fault-result");
    async function checkNames(f06,f12,f13) {
      for (const [code,label] of [["shorted_turns",f06],["gate_drive_loss",f12],["gate_source_damage",f13]]) {
        assert.equal(await find('#compare-conclusion option[value="'+code+'"]').textContent(),label);
      }
      for (const summary of [find("#compare-diagnosis"),standalone]) {
        assert((await summary.textContent()).includes(f12+" / "+f13));
      }
      for (const box of [pair,standalone]) {
        assert.deepEqual(await box.locator(".fault-knowledge article strong").allTextContents(),["F12 · "+f12,"F13 · "+f13]);
      }
    }
    await find("#compare-healthy-reference").check();
    await find("#compare-diagnose").click();
    await pair.waitFor();
    await find("#fault-file").setInputFiles({name:"ref.csv",mimeType:"text/csv",buffer:Buffer.from("time,iL,vo,pwm\n0,1,2,0")});
    await find("#fault-run").click();
    await standalone.waitFor();
    for (const req of [pairs[0],direct[0]]) {
      assert(!("use_agent" in req) && !("agent_pair" in req) && !("agent_language" in req));
    }
    await checkNames("电感内部线圈短路","MOSFET 驱动信号丢失","MOSFET Vgs 过低");
    assert.equal(await find('#compare-conclusion option[value="gate_source_damage"]').evaluate(o=>o.parentElement.label),"MOSFET 故障");
    assert.equal(await find('#compare-conclusion option[value="gate_drive_loss"]').evaluate(o=>o.parentElement.label),"驱动电路故障");
    assert.match(await find("#compare-diagnosis").textContent(),/存在多个可能原因/);
    for (const box of [pair,standalone]) {
      assert.match(await box.innerText(),/异常周期.*8 \/ 9/);
      assert.equal(await box.locator(".fault-features table").count(),3);
      assert.equal(await box.locator(".fault-knowledge article").count(),2);
      assert.match(await box.innerText(),/F12[\s\S]*F13/);
      assert.match(await box.innerText(),/时间窗有重叠/);
      const cells=field=>box.locator('[data-window="after"] [data-feature="'+field+'"] td').allTextContents();
      assert.deepEqual(await cells("on_slope_A_per_us"),["0.1","—","—"]);
      assert.deepEqual(await cells("current_mean_A"),["2","1.5","-0.5"]);
      assert.deepEqual(await cells("gate_edges"),["4","0","-4"]);
      assert.deepEqual(await cells("duty_pct"),["50","0","-50"]);
      await box.locator(".fault-knowledge summary").first().click();
      assert.match(await box.innerText(),/支持证据[\s\S]*矛盾证据[\s\S]*进一步验证/);
    }
    assert.equal(agent.length,0);
    await find("#compare-conclusion").selectOption("unresolved");
    assert(await pair.locator(".fault-knowledge details").first().evaluate(el=>el.open));
    const selection=await page.evaluate(()=>BuckWorkspaceCommands.selection());
    await find("#fault-library > summary").click();
    await find("#fault-library-component").selectOption("gate_driver");
    await find("#fault-library-search").fill("驱动丢失");
    await find("#fault-library-results details > summary").click();
    assert.equal(await page.evaluate(()=>BuckWorkspaceCommands.selection()),selection);
    assert(await pair.locator(".fault-knowledge details").first().evaluate(el=>el.open));
    assert(await find("#compare-healthy-reference").isChecked());
    assert.equal(await find("#compare-conclusion").inputValue(),"unresolved");
    assert.equal(agent.length,0);
    await find("#compare-explain").click();
    await page.getByText("Evidence received.",{exact:true}).first().waitFor();
    assert.equal(agent.length,1);
    const data=agent[0].device_comparison;
    assert.deepEqual(data.assessment.diagnosis,diagnosis);
    assert.deepEqual(data.assessment.candidate_labels,["MOSFET 驱动信号丢失","MOSFET Vgs 过低"]);
    assert.deepEqual(data.runs.map(r=>r.id),["run0","run1"]);
    const b=data.runs[1];
    assert.equal(b.current_nrmse_pct,1.3);
    assert.equal(b.voltage_nrmse_pct,1.5);
    assert.equal(b.pann_fit_end_s,.0004);
    assert.equal(b.pann_completed_epochs,36);
    assert.equal(b.pann_stop_reason,"numerical_stationarity");
    assert.equal(b.quality,"需复核");
    assert.deepEqual(b.review_reasons,["condition_number"]);
    assert(!("pann_fit_end_s" in data.runs[0]));
    // Workspace commands cannot authorize model access. The user opts in independently in each pane.
    const optIn=find("#compare-use-agent"), directOptIn=find("#fault-use-agent"), decision=find("#compare-fault-decision");
    await page.evaluate(async()=>{
      const id=crypto.randomUUID();
      await BuckWorkspaceCommands.apply({id,steps:[{op:"set",target:"compare-use-agent",value:"true"}]},
        {request_id:id,scope:BuckDevices.current().scope,comparison:BuckWorkspaceCommands.selection()});
    });
    assert(!(await optIn.isChecked()));
    const initial={...diagnosis,candidates:["shorted_turns","core_damage","capacitance_loss"],knowledge_evidence:[]};
    const review={status:"decided",candidate:"core_damage",summary:"Check <raw> data.",support:["Slope increased."],
      contradictions:["Limited cycles."],next_check:"Validate L.",evidence_ids:["tail.delta.on_slope_A_per_us"],
      observations:["tail.delta.on_slope_A_per_us · A=0.1, B=0.16"],source_ids:["fault-f07"],
      tools:["lookup_fault","measure_waveform"],pann_status:"pre_event_only",reason:null};
    response={...initial,agent:review};
    await optIn.check();
    assert(await pair.isHidden());
    // Stop an in-flight review, then simulate a response that arrived after cancellation.
    await page.evaluate(()=>{
      const request=BuckDevices.comparisonRequest;
      BuckDevices.comparisonRequest=()=>new Promise(resolve=>{
        BuckDevices.comparisonRequest=request;
        window.finishReview=resolve;
      });
    });
    await find("#compare-diagnose").click();
    assert.match(await find("#compare-action-status").textContent(),/正在提取特征/);
    await page.evaluate(()=>stopCurrentTasks());
    await page.evaluate(result=>window.finishReview(result),response);
    assert.match(await find("#compare-action-status").textContent(),/当前任务已停止/);
    assert(await decision.isHidden());
    assert(await find("#compare-explain").isDisabled());
    // A successful HTTP status alone must not unlock review explanations.
    response={};
    await find("#compare-diagnose").click();
    await page.waitForFunction(()=>!document.querySelector("#compare-diagnose").disabled);
    assert.match(await find("#compare-action-status").textContent(),/响应内容与接口格式不符/);
    assert(await find("#compare-explain").isDisabled());
    response={...initial,agent:review};
    await find("#compare-diagnose").click();
    await decision.waitFor();
    assert.equal(pairs.at(-1).use_agent,"true");
    assert.equal(pairs.at(-1).agent_language,"zh");
    const submitted=JSON.parse(pairs.at(-1).agent_pair);
    assert.deepEqual(submitted.assessment,{reference_healthy:true});
    assert.deepEqual(submitted.workspace,{id:"",name:""});
    assert(!JSON.stringify(submitted).match(/ref\.csv|subject\.csv|run0|run1|display_envelope/));
    assert.deepEqual(submitted.runs.map(r=>r.pwm_source),["measured","measured"]);
    assert.deepEqual(submitted.runs.map(r=>r.train_end_s),[.00041,.00041]);
    assert.equal(submitted.runs[1].pann_fit_end_s,.0004);
    for (const wave of submitted.waves) assert.deepEqual(Object.keys(wave).sort(),["filename","id","sha256","signals"]);
    assert.deepEqual(submitted.waves.map(w=>w.sha256),submitted.runs.map(r=>r.sha256));
    assert.deepEqual(submitted.waves.map(w=>w.signals),submitted.runs.map(r=>r.signals));
    assert(submitted.parameters.some(p=>p.key==="L_H" && p.a===82 && p.b===82));
    assert.match(await decision.innerText(),/F07 · 电感量突降[\s\S]*支持证据[\s\S]*反向证据[\s\S]*异常前/);
    assert.match(await find("#compare-diagnosis").textContent(),/Python 初判[\s\S]*电感内部线圈短路 \/ 电感量突降 \/ 电容量突降/);
    assert.equal(await find("#compare-conclusion").inputValue(),"unresolved");
    assert(!(await directOptIn.isChecked()));
    await decision.locator("summary").click();
    assert.match(await decision.innerText(),/A=0.1, B=0.16[\s\S]*fault-f07[\s\S]*追加波形计算/);
    assert.equal(await decision.locator("raw").count(),0);
    await find("#compare-explain").click();
    await page.waitForFunction(()=>!document.querySelector("#compare-explain").disabled);
    assert.deepEqual(agent.at(-1).device_comparison.assessment.diagnosis.agent,review);
    // Changing only the runs invalidates a model assessment. Reversed runs must never be sent as a match.
    await find("#compare-run-a").selectOption("run1");
    assert(await decision.isHidden());
    assert(!(await optIn.isChecked()));
    await optIn.check();
    response={...initial,agent:{...review,status:"uncertain",candidate:null,pann_status:"no_pair"}};
    await find("#compare-diagnose").click();
    await decision.waitFor();
    assert(!("agent_pair" in pairs.at(-1)));
    assert.match(await decision.innerText(),/证据不足，原因待定[\s\S]*没有匹配的两次 PANN/);
    await optIn.uncheck();
    await find("#compare-run-a").selectOption("run0");
    response=diagnosis;
    await find("#compare-diagnose").click();
    await pair.waitFor();
    await find("#language-toggle").click();
    await checkNames("Internal Inductor Winding Short","Loss of MOSFET Gate Drive","Low MOSFET Vgs");
    for (const box of [pair,standalone]) {
      assert.doesNotMatch(await box.textContent(),/[\u4e00-\u9fff]/);
      assert.match(await box.textContent(),/Four fewer gate edges/);
      assert.match(await box.textContent(),/Review <raw> data/);
      assert.equal(await box.locator("raw").count(),0);
    }
    await page.setViewportSize({width:390,height:844});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    await find("#compare-healthy-reference").uncheck();
    assert(await pair.isHidden());
    assert.equal(await pair.textContent(),"");
    assert(await standalone.isVisible());
    await directOptIn.check();
    response={...initial,agent:review};
    await find("#fault-run").click();
    await standalone.locator(".fault-decision").waitFor();
    assert.equal(direct.at(-1).use_agent,true);
    assert.equal(direct.at(-1).agent_language,"en");
    assert(!("agent_pair" in direct.at(-1)));
    assert.match(await standalone.innerText(),/DeepSeek assessment[\s\S]*F07[\s\S]*Supporting evidence[\s\S]*Initial Python assessment/);
    assert.equal(await standalone.locator("raw").count(),0);
    await standalone.locator(".fault-decision summary").click();
    assert.doesNotMatch(await standalone.textContent(),/[\u4e00-\u9fff]/);
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    response={...initial,candidates:["output_load_step"],agent:{...review,candidate:"output_load_step",source_ids:["fault-t01"]}};
    await find("#fault-run").click();
    await standalone.getByText("T01 · Sudden Load Increase",{exact:true}).waitFor();
    response={...initial,agent:{status:"fallback",reason:"timeout",candidate:null}};
    await find("#fault-run").click();
    await standalone.getByText("DeepSeek timed out.",{exact:true}).waitFor();
    assert.match(await standalone.innerText(),/Initial Python assessment[\s\S]*Internal Inductor Winding Short/);
    await directOptIn.uncheck();
    assert(await standalone.isHidden());
    response={status:"normal",reason:"quiet",interpretation:"baseline_match",candidates:[],
      physical_features:{period_s:1e-5,event_time_s:null,before:null,after:null,tail:segment(.00042,.0005,8),
        recovery:{status:"no_event",observed_cycles:0,abnormal_cycles:0,recovery_count:0,first_recovery_s:null}},
      knowledge_scope:"quiet",knowledge_evidence:[]};
    await find("#fault-run").click();
    await standalone.getByText("End of record",{exact:false}).first().waitFor();
    assert.equal(await standalone.locator("table").count(),1);
    assert.equal(await standalone.locator(".fault-knowledge article").count(),0);
    assert.match(await standalone.innerText(),/No Abnormality Detected/);
    for (const [scope,text] of [["out_of_domain","Outside Diagnostic Range"],["too_distant","Abnormality Detected, Cause Unknown"]]) {
      response={status:"abnormal",reason:"change",interpretation:"ambiguous",candidates:[],knowledge_scope:scope,knowledge_evidence:[]};
      await find("#fault-run").click();
      await standalone.getByText(text,{exact:true}).waitFor();
      assert.doesNotMatch(await standalone.innerText(),/Multiple Possible Causes/);
    }
    response={status:"abnormal",reason:"change",interpretation:"ambiguous",candidates:["capacitance_loss","capacitor_esr"]};
    await find("#fault-run").click();
    await standalone.getByText("Sudden Capacitance Drop / Sudden Capacitor ESR Increase",{exact:true}).waitFor();
    response={status:"inconclusive",reason:"baseline_mismatch",interpretation:"insufficient",candidates:[],
      physical_features:null,knowledge_scope:"insufficient",knowledge_evidence:[]};
    await find("#fault-run").click();
    await standalone.getByText(/Insufficient comparable waveform evidence/).waitFor();
    assert.match(await standalone.innerText(),/Insufficient Data/);
    assert.equal(await standalone.locator("table, article").count(),0);
    await find("#fault-map > summary").click();
    await find("#fault-current_unit").selectOption("mA");
    assert(await standalone.isHidden());
    // An archive sync can replace the mapping without replacing the record ID.
    // Do not keep the previous diagnosis or let the Agent trust a conflicting hash.
    await find("#compare-healthy-reference").check();
    await find("#compare-diagnose").click();
    await pair.waitFor();
    // Archive tie-breaking can replace a run without changing its timestamps or file.
    await page.evaluate(()=>{
      const runs=BuckDevices.listRuns();
      BuckDevices.listRuns=()=>runs.map((run,i)=>!i ? run : {...run,result:{...run.result,
        parameters:{...run.result.parameters,L_H:123e-6}}});
      document.dispatchEvent(new Event("buck-device-change"));
    });
    assert(await pair.isHidden());
    assert.match(await find('#compare-parameters [data-parameter="L_H"]').innerText(),/\+50\.00%/);
    await find("#compare-healthy-reference").check();
    await find("#compare-diagnose").click();
    await pair.waitFor();
    await page.evaluate(()=>{
      const runs=BuckDevices.listRuns(), waves=BuckDevices.listWaves();
      BuckDevices.listRuns=()=>runs.map((run,i)=>i ? {...run,result:{...run.result,file_sha256:"a".repeat(64)}} : run);
      BuckDevices.listWaves=()=>waves.map((wave,i)=>i ? wave : {...wave,mapping:{...wave.mapping,current_unit:"mA"}});
      BuckDevices.loadWave=async id=>BuckDevices.listWaves().find(w=>w.id===id);
      document.dispatchEvent(new Event("buck-device-change"));
    });
    await page.waitForFunction(()=>!document.querySelector("#compare-healthy-reference").checked);
    assert(await pair.isHidden());
    await find("#compare-explain").click();
    await page.waitForFunction(()=>!document.querySelector("#compare-explain").disabled);
    const refreshed=agent.at(-1).device_comparison;
    assert.equal(refreshed.assessment.diagnosis,null);
    assert.equal(refreshed.waves[0].signals[5],"mA");
    assert.equal(refreshed.runs[1].sha256,"");
    // A chat selection can be waiting for the baseline and its manual catalogue.
    // Never show the old traces under new filenames or allow a mixed export.
    const pending=await page.evaluate(async()=>{
      const original=BuckDeviceBaseline.ready;
      let release;
      BuckDeviceBaseline.ready=()=>new Promise(resolve=>{release=resolve;});
      try {
        const selecting=BuckComparisonView.compareFromChat({wave_a:"wave1",wave_b:"wave0",then:"view"});
        const state={wave:document.querySelector("#compare-wave-a").value,
          hidden:document.querySelector("#compare-plots").hidden,
          blocked:document.querySelector("#compare-export").disabled};
        release();
        await selecting;
        return state;
      } finally { BuckDeviceBaseline.ready=original; }
    });
    assert.deepEqual(pending,{wave:"wave1",hidden:true,blocked:true});
    assert(await find("#compare-plots").isVisible());
    assert(await find("#compare-export").isEnabled());
    assert.deepEqual(errors,[]);
    console.log("PASS: both fault views, opt-in, decisions, uncertainty, fallback, aligned PANN evidence, isolation, i18n and mobile.");
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
