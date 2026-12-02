/* Optional LIVE_WORKSPACE_CHAT=1 uses the configured DeepSeek backend with synthetic measurements. */
const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require(require.resolve('playwright-core',{paths:[__dirname,path.resolve(__dirname,'../.tmp/browser')]}));
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try {
    const page=await browser.newPage({viewport:{width:1500,height:1000}});
    const errors=[];page.on('pageerror',error=>errors.push(error.message));
    page.on('dialog',async d=>{console.log('Dialog:',d.type());await d.dismiss();});
    await page.goto(process.env.TEST_BASE_URL);
    const ready=()=>page.waitForFunction(()=>activeConversation && state.connected && !historyLocked());
    await ready();
    for(const [name,offset] of [['reference.csv',0],['subject.csv',.2]]) {
      const data=Array.from({length:701},(_,i)=>[i*1e-7,2+offset+Math.sin(i/10),12+offset+.1*Math.cos(i/20),Number(i%100<45)].join(','));
      await page.locator('#csv-file').setInputFiles({name,mimeType:'text/csv',buffer:Buffer.from(['time,iL,vo,pwm',...data].join('\n'))});
      await page.waitForFunction(n=>state.dataset?.filename===n && state.summary && !historyLocked(),name);
    }
    const live=process.env.LIVE_WORKSPACE_CHAT==='1';
    const instruction='请在当前工作区立即对比波形，以 subject.csv 作为 A，reference.csv 作为 B，在右侧显示对比。';
    const values={L_uH:68,rL_ohm:0.22,Cw_pF:47,C_uF:330,rC_ohm:0.12,ESL_nH:22,Ron_ohm:0.065};
    const saveInstruction='请在当前设备保存这组已确认的设备基准参数：主电感 68 µH，绕组电阻 0.22 Ω，绕组电容 47 pF，输出电容 330 µF，ESR 0.12 Ω，ESL 22 nH，Ron 0.065 Ω。';
    if (!live) {
      let result;
      await page.route('**/api/agent/tasks',async route=>{
        const req=route.request().postDataJSON(), rows=req.workspace_context.records;
        const wave=name=>rows.find(row=>row.kind==='wave' && row.name===name).id;
        const steps=req.message===saveInstruction ? [...Object.entries(values).map(([key,n])=>({op:'set',target:'baseline-'+key,value:String(n)})),{op:'activate',target:'baseline-save'}]
          : [{op:'compare',selection:'current',wave_a:wave('subject.csv'),wave_b:wave('reference.csv')}];
        result={mode:'deepseek',answer:'',ui_action:{type:'workspace_command',id:req.workspace_context.request_id,
          steps}};
        await route.fulfill({json:{id:'ui-test'}});
      });
      await page.route('**/api/agent/tasks/ui-test/events*',r=>r.fulfill({contentType:'application/x-ndjson',
        body:JSON.stringify({kind:'end',data:{state:'completed',result}})+'\n'}));
    }
    await page.locator('#chat-input').fill(instruction);
    await page.locator('#send-chat').click();
    await page.waitForFunction(()=>activeConversation.messages.at(-1)?.role==='assistant' && !historyLocked(),null,{timeout:180000});
    const last=await page.evaluate(()=>{const m=activeConversation.messages.at(-1);return {mode:m.mode,action:m.response?.ui_action?.type,text:m.content.slice(0,500)};});
    console.log('Browser receipt',JSON.stringify(last));
    assert.equal(last.action,'workspace_command');
    await page.locator('#compare-plots:not([hidden])').waitFor();
    assert.match(await page.locator('#compare-wave-a option:checked').innerText(),/subject\.csv/);
    assert.match(await page.locator('#compare-wave-b option:checked').innerText(),/reference\.csv/);
    const prior=await page.evaluate(()=>activeConversation.messages.at(-1).id);
    await page.locator('#chat-input').fill(saveInstruction);
    await page.locator('#send-chat').click();
    await page.waitForFunction(id=>activeConversation.messages.at(-1)?.role==='assistant' && activeConversation.messages.at(-1).id!==id && !historyLocked(),prior,{timeout:180000});
    assert.deepEqual(await page.evaluate(async()=>(await archiveRequest('/device-baseline?device=')).parameters),values);
    const zoom=await page.evaluate(async()=>{
      const id=crypto.randomUUID();
      await BuckWorkspaceCommands.apply({id,steps:[{op:'zoom',start_s:20e-6,end_s:22e-6}]},
        {request_id:id,scope:BuckDevices.current().scope,comparison:BuckWorkspaceCommands.selection()});
      return {interval:state.zoom,mode:document.querySelector('#comparison-mode').value};
    });
    assert.deepEqual(zoom,{interval:[20e-6,22e-6],mode:'single'});
    assert.deepEqual(errors,[]);
    console.log('PASS',live?'live DeepSeek':'fixture','chat selected the requested A/B order and saved all seven baseline values.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
