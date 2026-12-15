const assert=require('node:assert/strict');
const path=require('node:path');
const {chromium}=require(require.resolve('playwright-core',{paths:[__dirname,path.resolve(__dirname,'../.tmp/browser')]}));

(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try {
    const page=await browser.newPage({viewport:{width:1500,height:1000}});
    const errors=[];
    page.on('pageerror',err=>errors.push(err.message));
    await page.goto(process.env.TEST_BASE_URL);
    await page.waitForFunction(()=>state.connected && activeConversation && !historyLocked());
    for (const [n,gate] of [[1,false],[2,true],[3,false],[4,true]]) {
      const name=n+'.csv';
      const lines=Array.from({length:150},(_,i)=>[i*1e-7,2+n+i*.001,12+.1*Math.sin(i),...(gate?[Number(n===4 && i%10<4)]:[])].join(','));
      await page.locator('#csv-file').setInputFiles({name,mimeType:'text/csv',
        buffer:Buffer.from([gate?'time,iL,vo,pwm':'time,iL,vo',...lines].join('\n'))});
      await page.waitForFunction(f=>state.dataset?.filename===f && state.summary && !historyLocked(),name);
      const charts=page.locator('#chart-container svg:visible');
      assert.equal(await charts.count(),gate ? 3 : 2);
      if (gate) {
        const path=page.locator('#pwm-chart path');
        const d=await path.getAttribute('d');
        assert.match(d,/H[\d.]+V[\d.]+/);
        assert.equal(new Set([...d.matchAll(/V([\d.]+)/g)].map(m=>m[1])).size,n===4 ? 2 : 1);
        await page.locator('#view-tail').click();
        assert.equal(await charts.count(),3);
        assert.match(await path.getAttribute('d'),/^M/);
        await page.locator('#view-full').click();
      } else assert.equal(await page.locator('#pwm-chart path').count(),0);
    }
    async function checkTraces(selector,styles) {
      const traces=await page.locator(selector).evaluate(svg=>{
        const keys=svg.parentElement.previousElementSibling.querySelectorAll('.chart-key');
        return {
          dashed:[...keys].map(k=>k.classList.contains('dashed')),
          swatches:[...keys].map(k=>getComputedStyle(k,'::before').background),
          colors:[...svg.querySelectorAll('path')].map(p=>getComputedStyle(p).stroke),
          patterns:[...svg.querySelectorAll('path')].map(p=>p.getAttribute('stroke-dasharray') || 'none')
        };
      });
      assert.deepEqual(traces.patterns,styles,selector);
      assert.deepEqual(traces.dashed,styles.map(s=>s!=='none'),selector);
      const singleColor=selector.startsWith('#compare-') ? 'rgb(0, 0, 0)' : 'rgb(24, 134, 117)';
      assert.deepEqual(traces.colors,styles.length===2 ? ['rgb(18, 101, 176)','rgb(212, 92, 11)'] : styles.map(()=>singleColor),selector);
      assert(traces.swatches.every((s,i)=>s.includes(traces.colors[i])),selector);
    }
    // The prediction overlay can appear on either signal independently.
    await page.evaluate(()=>{
      const {current_A,voltage_V}=state.chart;
      state.chart={...state.chart,predicted_current_A:current_A.slice(),predicted_voltage_V:voltage_V.slice()};
      drawCharts();
    });
    await checkTraces('#current-chart',['none','5 3']);
    await checkTraces('#voltage-chart',['none','5 3']);
    await checkTraces('#pwm-chart',['none']);
    await page.evaluate(()=>{delete state.chart.predicted_voltage_V;drawCharts();});
    await checkTraces('#current-chart',['none','5 3']);
    await checkTraces('#voltage-chart',['none']);
    await page.evaluate(()=>{delete state.chart.predicted_current_A;drawCharts();});
    await checkTraces('#current-chart',['none']);
    await page.locator('#comparison-mode').selectOption('compare');
    const ids=await page.evaluate(()=>Object.fromEntries(BuckDevices.listWaves().map(w=>[w.filename,w.id])));
    for(const [a,b,expected] of [[1,2,['5 3']],[2,1,['none']],[2,4,['none','5 3']],[1,3,[]]]) {
      await page.locator('#compare-wave-a').selectOption(ids[a+'.csv']);
      await page.locator('#compare-wave-b').selectOption(ids[b+'.csv']);
      await page.waitForFunction(([a,b])=>{
        const count=i=>i%2===0?'3':'2';
        return [['a',a],['b',b]].every(([s,i])=>
          document.querySelector('#compare-signals-'+s).textContent.startsWith(count(i)+' '));
      },[a,b]);
      await page.waitForFunction(expected=>{
        const paths=[...document.querySelectorAll('#compare-pwm path')];
        return JSON.stringify(paths.map(p=>p.getAttribute('stroke-dasharray')))===JSON.stringify(expected);
      },expected);
      assert.equal(await page.locator('#compare-pwm-wrap').isVisible(),expected.length>0);
      await checkTraces('#compare-current',['none','5 3']);
      await checkTraces('#compare-voltage',['none','5 3']);
      await checkTraces('#compare-pwm',expected);
      if (expected.length===1) {
        const label=await page.locator('#compare-pwm-title').innerText();
        assert.match(label,a%2===0 ? /仅 A|A only/ : /仅 B|B only/);
        assert.equal(await page.locator('#compare-pwm').getAttribute('aria-labelledby'),'compare-pwm-title');
      }
    }
    const outcome=await page.evaluate(async ids=>{
      const ready=BuckDeviceBaseline.ready;
      let release;
      BuckDeviceBaseline.ready=()=>new Promise(resolve=>{release=resolve;});
      try {
        const pending=BuckComparisonView.compareFromChat({selection:'current',then:'export'});
        const select=document.querySelector('#compare-wave-b');
        select.value=ids['2.csv'];
        select.dispatchEvent(new Event('change',{bubbles:true}));
        release();
        return await pending.then(()=>null,error=>error.message);
      } finally {BuckDeviceBaseline.ready=ready;}
    },ids);
    assert.match(outcome,/对比选择已变化|comparison selection changed/i);
    assert.deepEqual(errors,[]);
    console.log('PASS: 2/3, 3/2, 3/3 and 2/2 mapped channels, including a constant zero gate.');
  } finally {await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
