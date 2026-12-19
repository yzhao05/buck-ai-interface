const assert = require('node:assert/strict');
const {chromium} = require('../.tmp/browser/node_modules/playwright-core');

// Run on an isolated local backend. A second client uploads to a named
// device while the first page still shows the default device in the same chat.
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  const url=process.env.TEST_BASE_URL || 'http://127.0.0.1:8001';
  const sample=n=>Buffer.from(['time,iL,vo,pwm',
    ...Array.from({length:150},(_,i)=>[i*1e-7,n+i/100,12,Number(i%10<5)].join(','))].join('\n'));
  try {
    for (const [hosted,warmed] of [[true,false],[true,true],[false,false]]) {
      const page=await browser.newPage(), errors=[];
      page.on('pageerror',error=>errors.push(error.message));
      await page.route('**/config.js*',route=>route.fulfill({contentType:'text/javascript',
        body:`window.BUCK_CONFIG={serverArchiveOnly:${hosted},apiBaseUrl:location.origin};`}));
      const ready=()=>page.waitForFunction(()=>state.connected && activeConversation && !historyLocked() && !archiveRunning);
      const sync=async()=>{
        await ready();
        await page.evaluate(async()=>{
          await synchronizeArchive({background:true,verify:true});
          clearTimeout(archiveTimer);
        });
        await ready();
      };
      await page.goto(url);await ready();
      await page.locator('#csv-file').setInputFiles({name:'default.csv',mimeType:'text/csv',buffer:sample(1)});
      await page.waitForFunction(()=>!!state.chart && !historyLocked());
      await sync();
      const {key,id,epoch}=await page.evaluate(()=>({
        key:archiveKey,id:activeConversation.id,epoch:activeConversation.file_epoch || 0
      }));
      const headers={'X-Archive-Key':key,'X-Session-ID':id};
      const raw=sample(2);
      const second=await page.request.post(url+'/api/datasets',{headers,multipart:{
        file:{name:'bench.csv',mimeType:'text/csv',buffer:raw},
        archive_epoch:String(epoch),archive_device:'bench'
      }});
      assert.equal(second.status(),200);
      const {sha256}=await second.json();
      if(warmed)await sync();
      assert.equal(await page.evaluate(()=>BuckDevices.current().id),'');
      assert.equal(await page.evaluate(()=>conversationCache.get(activeConversation.id)
        .device_catalog.names.includes('bench')),warmed);

      await page.locator('#clear-data').click();await ready();
      // Check again after metadata replication. A locally advanced epoch
      // must never wipe the second client's wave on a delayed retry.
      await sync();
      await page.reload();await ready();
      assert.equal(await page.evaluate(()=>activeConversation.id),id);
      const path=url+'/api/archive/conversations/'+id;
      const {record,files}=await (await page.request.get(path,{headers})).json();
      assert.equal(record.file_epoch,epoch,'A clear on the default device must preserve the shared file generation');
      assert(record.device_catalog.waves.some(w=>w.device==='bench' && w.sha256===sha256));
      assert(files.some(f=>f.sha256===sha256 && f.valid));
      const original=await page.request.get(path+'/files/'+sha256+'?epoch='+epoch,{headers});
      assert.equal(original.status(),200);
      assert.deepEqual(await original.body(),raw);
      await page.locator('#device-workspace-input').fill('bench');
      await page.locator('#device-workspace-input').press('Enter');
      await page.locator('#toggle-csv-library').click();
      await page.locator('.csv-library-item').filter({hasText:'bench.csv'}).click();
      await page.waitForFunction(sha=>state.dataset?.sha256===sha && !!state.chart && !historyLocked(),sha256);
      assert.deepEqual(errors,[]);
      await page.close();
    }
    console.log('PASS: clearing a stale default view preserves concurrent named uploads before and after background sync.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
