/* Local, isolated V2 regression. Set BUCK_V2_OUTPUTS to the folder containing
   Buck_plus_upload/ and Buck_plus_local_v2/. Set BUCK_TEST_PYTHON if needed.
   CSV uploads, A/B selection, diagnosis, tools, chat and PDF generation use
   the real app. Only the completed fits and the model responses are replayed.
   With --native, train two new fits on synthetic CSVs via the UI. This mode
   needs PyTorch but no local ablation results or model credentials. */
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const {spawn,spawnSync} = require("node:child_process");
const {readFileSync} = require("node:fs");
const {once} = require("node:events");
const {createInterface} = require("node:readline");
const root = path.resolve(__dirname,"..");
const {chromium} = require(require.resolve("playwright-core",{paths:[root,path.join(root,".tmp/browser")]}));
const python = process.env.BUCK_TEST_PYTHON || (process.platform==="win32" ? path.join(root,".venv/Scripts/python.exe") : "python3");

async function main() {
  const native=process.argv.includes("--native");
  assert(native || process.env.BUCK_V2_OUTPUTS,"Set BUCK_V2_OUTPUTS to the local ablation outputs folder");
  const env={PYTHONUTF8:"1",PYTHONDONTWRITEBYTECODE:"1",MKL_NUM_THREADS:"1",OPENBLAS_NUM_THREADS:"1",OMP_NUM_THREADS:"1"};
  for (const key of ["PATH","SystemRoot","TEMP","TMP","USERPROFILE","LOCALAPPDATA","HOME","APPDATA","BUCK_V2_OUTPUTS"]) {
    if (process.env[key]) env[key]=process.env[key];
  }
  const args=["-B","-u","tests/comparison_v2_server.py"];
  if (native) {
    args.push("--native");
    for (const key of ["PYTHONPATH","PANN_PYTHON"]) if (process.env[key]) env[key]=process.env[key];
  }
  const child=spawn(python,args,{
    cwd:root,stdio:["pipe","pipe","inherit"],windowsHide:true,env
  });
  const done=once(child,"exit");
  const input=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  async function rpc(msg) {
    if (msg) child.stdin.write(JSON.stringify(msg)+"\n");
    for (;;) {
      const {value,done}=await input.next();
      if (done) throw Error("Fixture stopped unexpectedly");
      if (value.startsWith("V2 ")) return JSON.parse(value.slice(3));
    }
  }
  let browser;
  try {
    const {base,files}=await rpc();
    assert.equal(new URL(base).hostname,"127.0.0.1");
    const launch=process.env.CHROME_PATH?{executablePath:process.env.CHROME_PATH}:{channel:"chrome"};
    browser=await chromium.launch({...launch,headless:true});
    const page=await browser.newPage({viewport:{width:1520,height:1040},acceptDownloads:true});
    page.setDefaultTimeout(60000);
    const errors=[], requests=[];
    page.on("pageerror",err=>errors.push(err.message));
    page.on("response",res=>{
      if (!res.ok() && res.status()!==304 && res.url().startsWith(base+"/api/"))
        console.error(res.status(),new URL(res.url()).pathname);
    });
    await page.route("**/*",route=>{
      const url=new URL(route.request().url());
      if (url.origin!==base) return route.abort();
      if (url.pathname==="/api/comparisons/diagnose") requests.push(route.request());
      return route.continue();
    });
    const find=id=>page.locator("#compare-"+id);
    const ready=()=>page.waitForFunction(()=>state.connected && activeConversation && !historyLocked() && !archiveRunning);
    const post=p=>page.waitForResponse(r=>r.url()===base+p && r.request().method()==="POST");
    async function diagnose() {
      const pending=post("/api/comparisons/diagnose");
      await find("diagnose").click();
      const response=await pending;
      assert.equal(response.status(),200,(await response.text()).slice(0,600));
      const value=await response.json();
      const {a,b,c,d,pann_status}=value.v2||{};
      console.log("Diagnosis",JSON.stringify({a,b,c,d,pann_status,agent:value.agent?.status}));
      await page.waitForFunction(()=>!document.getElementById("compare-diagnose").disabled);
      return value;
    }
    await page.goto(base);
    await ready();
    const trained=[];
    for (const file of files) {
      await page.locator("#csv-file").setInputFiles(file);
      await page.waitForFunction(name=>state.dataset?.filename===name && state.mapping?.pwm && state.summary,path.basename(file));
      await ready();
      if (native) {
        const start=page.locator("#enter-identification");
        if (await start.isVisible()) await start.click();
        await page.locator("#fit-mode").selectOption("FULL_STAGE");
        await page.locator("#pwm-source").selectOption("measured");
        await page.locator("#fit-method").selectOption("pann");
        const settings=page.locator("details:not([open]):has(#pann-epochs) > summary");
        if (await settings.count()) await settings.first().click();
        await page.locator("#pann-epochs").fill("10");
        await page.locator("#start-ms").fill("");
        await page.locator("#end-ms").fill("");
        const pending=post("/api/identify");
        await page.locator("#identify").click();
        const response=await pending;
        assert.equal(response.status(),202,(await response.text()).slice(0,500));
        await page.waitForFunction(n=>state.result && !state.job && BuckDevices.listRuns().length>n,
          trained.length,{timeout:150000});
        await ready();
        const job=await page.evaluate(()=>({
          ids:BuckDevices.listRuns().map(r=>r.id),method:state.result.method,mode:state.result.options.mode,
          keys:state.result.diagnostics.pann.trainable_parameters,epochs:state.result.diagnostics.pann.completed_epochs
        }));
        assert.equal(job.mode,"FULL_STAGE");
        assert.equal(job.method,"pann");
        assert.equal(job.keys.length,7);
        assert(job.epochs>0 && job.epochs<=10);
        trained.push(job.ids.find(id=>!trained.includes(id)));
        console.log("Trained",path.basename(file),job.epochs,"epochs");
      }
    }
    const waves=await page.evaluate(()=>Object.fromEntries(BuckDevices.listWaves().map(w=>[w.filename,w.id])));
    assert(waves["A.csv"]&&waves["B.csv"]);
    await page.locator("#comparison-mode").selectOption("compare");
    await find("fault").click();
    if (native) {
      await find("method").selectOption("pann");
      await find("run-a").selectOption(trained[0]);
      await find("run-b").selectOption(trained[1]);
      assert.equal(await find("wave-a").inputValue(),waves["A.csv"]);
      assert.equal(await find("wave-b").inputValue(),waves["B.csv"]);
      await find("healthy-reference").check();
      const result=await diagnose();
      assert.equal(result.v2.pann_status,"accepted");
      // A shift between records alone does not establish a sudden in-record fault.
      assert.deepEqual(result.v2.a,["C02"]);
      assert.deepEqual(result.v2.b,["H00"]);
      assert.deepEqual(result.v2.d,["H00"]);
      assert.equal(requests.length,1);
      assert.deepEqual(errors,[]);
      assert.deepEqual((await rpc({status:true})).calls,[]);
      console.log("PASS CSV uploads, native PANN training, matched seven-parameter fits and V2");
      return;
    }
    await find("wave-a").selectOption(waves["A.csv"]);
    await find("wave-b").selectOption(waves["B.csv"]);
    await page.waitForFunction(()=>!document.getElementById("compare-healthy-reference").disabled);
    assert(await find("diagnose").isDisabled());
    await find("healthy-reference").check();
    const plain=await diagnose();
    assert.equal(plain.v2?.version,"V2");
    assert.equal(plain.v2.pann_status,"no_pair");
    assert.deepEqual(plain.v2.b,["F07"]);
    assert.deepEqual(plain.v2.d,plain.v2.b);
    assert(!plain.agent);
    assert.match(await find("diagnosis").innerText(),/V2.*PANN/);
    assert.deepEqual((await rpc({status:true})).calls,[]);

    // Add the verified precomputed fits to this session only. Exercise the
    // application's actual server history and selection code to retrieve them.
    const owner=requests.at(-1).headers()["x-session-id"];
    assert(owner);
    const {ids}=await rpc({seed:owner});
    await page.evaluate(()=>recoverExperiments());
    await ready();
    assert.deepEqual(await page.evaluate(()=>BuckDevices.listRuns().map(r=>r.id).sort()),[...ids].sort());
    await find("method").selectOption("pann");
    await find("run-a").selectOption(ids[0]);
    await find("run-b").selectOption(ids[1]);
    assert.equal(await find("wave-a").inputValue(),waves["A.csv"]);
    assert.equal(await find("wave-b").inputValue(),waves["B.csv"]);
    assert(await find("diagnose").isDisabled());
    await find("healthy-reference").check();
    await rpc({bad_training:true});
    const excluded=await diagnose();
    assert.equal(excluded.v2.pann_status,"review_only");
    assert.deepEqual(excluded.v2.d,plain.v2.d);
    assert.match(await find("diagnosis").innerText(),/PANN 拟合质量未达标|PANN quality check failed/);
    await rpc({bad_training:false});
    const fused=await diagnose();
    assert.equal(fused.v2.pann_status,"accepted");
    assert.deepEqual(fused.v2.b,plain.v2.b);
    assert.deepEqual(fused.v2.a,["C02"]);
    assert.deepEqual(fused.v2.c,["F07","C02"]);
    assert.deepEqual(fused.v2.d,["C02"]);
    assert.deepEqual(fused.candidates,["capacitor_esr"]);
    assert.match(await find("diagnosis").innerText(),/V2.*C02.*PANN/);
    assert.deepEqual((await rpc({status:true})).calls,[]);
    await find("use-agent").check();
    assert(await find("explain").isDisabled());
    const rejected=await diagnose();
    assert.deepEqual(rejected.v2,fused.v2);
    assert.deepEqual(rejected.candidates,fused.candidates);
    assert.equal(rejected.agent.status,"fallback");
    assert.equal(rejected.agent.reason,"invalid_response");
    assert.equal(rejected.agent.candidate,null);
    assert.deepEqual((await rpc({status:true})).calls,[{kind:"review",ids:["C02"],cards:["C02","F07"],source:"session_results",pann:"matched_estimates"}]);
    const guarded=await diagnose();
    assert.deepEqual(guarded.v2,fused.v2);
    assert.deepEqual(guarded.candidates,fused.candidates);
    assert.equal(guarded.agent.status,"decided");
    assert.equal(guarded.agent.candidate,"capacitor_esr");
    assert.equal(guarded.agent.pann_status,"matched_estimates");
    assert(guarded.agent.evidence_ids.includes("pann.rC_ohm"));

    const article=page.locator('[aria-labelledby="comparison-conclusion-title"]');
    const ordered=await article.locator("#compare-healthy-reference,#compare-diagnose,#compare-conclusion,#compare-explain,#compare-export")
      .evaluateAll(items=>items.map(x=>x.id));
    assert.deepEqual(ordered,["compare-healthy-reference","compare-diagnose","compare-conclusion","compare-explain","compare-export"]);
    await page.locator("#language-toggle").click();
    assert.match(await find("diagnosis").innerText(),/V2.*C02.*PANN/);
    for (const viewport of [{width:390,height:844},{width:1520,height:1040}]) {
      await page.setViewportSize(viewport);
      assert(await article.evaluate(el=>el.scrollWidth<=el.clientWidth+1 && document.documentElement.scrollWidth<=innerWidth+1));
    }
    await find("conclusion").selectOption("unresolved");
    const report=post("/api/reports/comparison/pdf"),download=page.waitForEvent("download");
    await find("export").click();
    const pdf=await report;
    assert.equal(pdf.status(),200,pdf.ok()?"":await pdf.text());
    // Verify the actual download. Chrome can return a blank response body
    // through the DevTools protocol for attachment responses.
    const bytes=readFileSync(await (await download).path());
    assert.equal(bytes.subarray(0,5).toString(),"%PDF-");
    const parsed=spawnSync(python,["-B","-c",[
      "import sys,io",
      "from pypdf import PdfReader",
      "print(' '.join(p.extract_text() for p in PdfReader(io.BytesIO(sys.stdin.buffer.read())).pages))"
    ].join("\n")],{input:bytes,encoding:"utf8",env,windowsHide:true});
    assert.equal(parsed.status,0,parsed.stderr);
    assert.match(parsed.stdout.replace(/\s+/g," "),/V2 .*B\+ F07 .*C\+ F07 \/ C02 .*D\+ C02/);
    console.log("Verified PDF",bytes.length);
    await page.locator("#compare-json[href]").waitFor();
    const snapshot=await find("json").evaluate(async link=>(await fetch(link.href)).json());
    assert.deepEqual(snapshot.assessment.diagnosis,guarded);
    assert.equal(snapshot.assessment.manual,"unresolved");
    const explain=post("/api/agent/tasks");
    await find("explain").click();
    const response=await explain;
    assert(response.ok(),await response.text());
    assert.deepEqual(response.request().postDataJSON().device_comparison.assessment.diagnosis,guarded);
    await page.getByText("V2 offline explanation for the selected comparison.",{exact:true}).first().waitFor();
    const calls=(await rpc({status:true})).calls;
    assert.deepEqual(calls.map(c=>c.kind),["review","review","explanation"]);
    assert(calls[2].tools.every(name=>["search_knowledge","read_knowledge","list_knowledge","calculate_buck_knowledge"].includes(name)));
    assert.equal(requests.length,5);
    await ready();
    await find("maintenance").click();
    assert(await find("diagnose").isHidden());
    assert.equal(await find("diagnosis").textContent(),"");
    assert.deepEqual(errors,[]);
    console.log("PASS real CSV, fallback, paired PANN, V2, guarded review, report, explanation and mobile layout");
  } finally {
    await browser?.close();
    child.stdin.end();
    const [code]=await done;
    if (code) console.error("Fixture exit code",code);
  }
}
main().catch(err=>{console.error(err);process.exitCode=1;});
