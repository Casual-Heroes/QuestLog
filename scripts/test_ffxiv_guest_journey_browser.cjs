/* Anonymous browser-local FFXIV planning against the actual route and shared vault. */
const {chromium} = require(process.env.PLAYWRIGHT_MODULE);
const assert = require('node:assert/strict');
const fs = require('node:fs');
(async () => {
  const origin=process.argv[2];
  const browser=await chromium.launch({headless:true});
  try {
    const page=await browser.newPage({acceptDownloads:true});
    const errors=[], writes=[];
    page.on('pageerror',error=>errors.push(error.message));
    page.on('request',request=>{
      const url=new URL(request.url());
      if (request.method()!=='GET' && (url.pathname.startsWith('/api/ffxiv/') || url.pathname.startsWith('/ffxiv/tools/journeys/'))) writes.push(url.pathname);
    });
    await page.route('**/*',route=>new URL(route.request().url()).origin===origin ? route.continue() : route.abort());
    const response=await page.goto(origin+'/ffxiv/tools/journeys/');
    assert.equal(response.status(),200);
    assert.equal(page.url(),origin+'/ffxiv/tools/journeys/');
    await page.evaluate(()=>window.QuestLogDeviceJourneyVault.save({game:'err',name:'Existing ERR draft',status:'active'}));
    await page.locator('#guest-journey-name').fill('My Eorzea adventure');
    await page.locator('#guest-current-text').fill('Level Red Mage');
    await page.locator('#guest-next-text').fill('Explore with friends');
    await page.getByRole('button',{name:'Save on This Device',exact:true}).click();
    await page.locator('#guest-journey-list').getByText('My Eorzea adventure',{exact:true}).waitFor();
    assert.equal(await page.locator('#guest-journey-list').getByText('Existing ERR draft').count(),0);
    await page.reload();
    await page.locator('#guest-journey-list').getByText('My Eorzea adventure',{exact:true}).waitFor();
    assert.equal(await page.evaluate(()=>window.QuestLogDeviceJourneyVault.list().length),2);
    await page.locator('#guest-journey-list').getByRole('button',{name:'Edit',exact:true}).click();
    assert.equal(await page.locator('#guest-current-text').inputValue(),'Level Red Mage');
    await page.locator('#guest-current-text').fill('Continue my quest');
    await page.getByRole('button',{name:'Update Private Journey',exact:true}).click();
    await page.locator('#guest-journey-list').getByRole('button',{name:'Pause',exact:true}).click();
    await page.locator('#guest-journey-list').getByRole('button',{name:'Resume',exact:true}).waitFor();
    const pending=page.waitForEvent('download');
    await page.getByRole('button',{name:'Download backup'}).click();
    const download=await pending, file=await download.path();
    const backup=JSON.parse(fs.readFileSync(file,'utf8'));
    assert.equal(backup.schema,'questlog.device-journey-export.v1');
    await page.evaluate(()=>localStorage.removeItem('questlog.device-journey-vault.v1'));
    await page.reload();
    await page.locator('#guest-journey-import').setInputFiles(file);
    await page.locator('#guest-journey-list').getByText('My Eorzea adventure',{exact:true}).waitFor();
    assert.equal(await page.evaluate(()=>window.QuestLogDeviceJourneyVault.list().length),2);
    assert.deepEqual(writes,[]);
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({status:'passed',anonymous_get_200:true,shared_vault:true,reload_persistence:true,
      edit_pause:true,backup_restore:true,err_draft_preserved:true,ffxiv_scoped_display:true,account_writes:0,browser_errors:0}));
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
