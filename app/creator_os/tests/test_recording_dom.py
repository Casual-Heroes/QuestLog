"""Real Chromium DOM smoke test; local fixtures only, no live account or HTTP."""
import copy
import html
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import RequestFactory, SimpleTestCase, override_settings

from app.creator_os import recording_views as views


@override_settings(CREATOR_OS_ENABLED=True, CREATOR_RECORDING_ENABLED=True, QUESTLOG_LABS_FEATURE_GRANTS={})
class RecordingDOMTests(SimpleTestCase):
    def test_inbox_link_opens_exact_session_and_late_history_marker(self):
        candidates = list((Path.home() / '.cache/ms-playwright').glob('chromium_headless_shell-*/chrome-linux/headless_shell'))
        chromium = Path(os.getenv('QUESTLOG_TEST_CHROMIUM', '')) if os.getenv('QUESTLOG_TEST_CHROMIUM') else (candidates[-1] if candidates else None)
        if not chromium or not chromium.is_file():
            self.skipTest('Chromium unavailable')
        if subprocess.run([str(chromium), '--version'], capture_output=True).returncode:
            self.skipTest('Chromium runtime dependencies unavailable')
        templates = copy.deepcopy(settings.TEMPLATES)
        for template in templates:
            template.setdefault('OPTIONS', {})['context_processors'] = []
        admin = SimpleNamespace(id=1, username='fixture-owner', is_admin=True, is_banned=False, is_disabled=False)
        with override_settings(TEMPLATES=templates), patch.object(views, 'get_web_user', return_value=admin), patch.object(views, '_rate_limit'):
            rendered = views.recording_page(RequestFactory().get('/creatoros/recording/')).content.decode()
        main = re.search(r'<main id="recording-app".*?</main>', rendered, re.S).group(0)
        source = (Path(__file__).parents[1] / 'static/creator_os/recording.20261103-durable-notes.js').read_text()
        fixture = r'''
const seen = [], errors = [];
window.addEventListener('error', e => errors.push(e.message));
window.addEventListener('unhandledrejection', e => errors.push(String(e.reason)));
const saved = {id:'linked_recording',name:'Original saved session',game:'Crimson Desert',notes:'',
 fps:60,resolve_start:'01:00:00:00',status:'ended',revision:2,current_elapsed_ms:200000,
 controls_armed:false,active_segment:null,recording_media_id:10,
 entries:Array.from({length:150},(_,i)=>({id:'entry_'+String(i).padStart(4,'0'),category:'commentary',
 name:'Moment '+i,notes:'Actual context '+i,timestamp_ms:i*1000,end_ms:null}))};
window.fetch = async (url, options={}) => {
 seen.push(url);
 if(options.cache!=='no-store') throw new Error('Private response must not be cached');
 if(options.body) throw new Error('Opening inbox link must not write or arm');
 let result;
 if(url.endsWith('/media/')) result={sources:[{id:10,title:'Owned recording'}]};
 else if(url.includes('?offset=')) result={sessions:[],active:{id:'different_active_recording'},limit:25};
 else if(url.includes('/linked_recording/')) result={session:saved};
 else throw new Error('Unexpected session request');
 return {ok:true,json:async()=>structuredClone(result)};
};
'''
        checks = r'''
(async()=>{
 try {
  for(let i=0;i<100 && !document.getElementById('selected-recording-marker');i++) await new Promise(r=>setTimeout(r,20));
  const row=document.getElementById('selected-recording-marker');
  if(!row || !row.textContent.includes('Actual context 149')) throw new Error('Exact linked marker was not rendered');
  if(document.getElementById('recording-history').children.length!==150) throw new Error('Late history marker hidden by pagination');
  if(document.getElementById('recording-name').textContent!=='Original saved session') throw new Error('Selected session was replaced');
  if(document.getElementById('recording-setup').elements.namedItem('recording_media_id').value!=='10') throw new Error('Source not restored');
  if(seen.some(url=>url.includes('/different_active_recording/'))) throw new Error('Retargeted the active recording');
  if(errors.length) throw new Error(errors.join('; '));
  document.getElementById('dom-result').textContent=JSON.stringify({passed:true});
 }catch(e){document.getElementById('dom-result').textContent=JSON.stringify({passed:false,error:e.message});}
})();
'''
        with tempfile.TemporaryDirectory(prefix='questlog-inbox-link-') as directory:
            page = Path(directory) / 'fixture.html'
            page.write_text('<!doctype html><html><body>' + main + '<pre id="dom-result"></pre><script>' + fixture +
                            '</script><script>' + source + '</script><script>' + checks + '</script></body></html>')
            result = subprocess.run([str(chromium), '--headless', '--no-sandbox', '--disable-gpu',
                '--disable-background-networking', '--disable-dev-shm-usage', '--no-first-run',
                '--host-resolver-rules=MAP * ~NOTFOUND', '--user-data-dir=' + directory + '/profile',
                '--dump-dom', '--virtual-time-budget=5000', page.as_uri() + '?session=linked_recording&entry=entry_0149'],
                capture_output=True, text=True, timeout=30)
        match = re.search(r'<pre id="dom-result">(.*?)</pre>', result.stdout, re.S)
        self.assertIsNotNone(match, 'Chromium did not produce a link test result')
        report = json.loads(html.unescape(match.group(1)))
        self.assertTrue(report.get('passed'), report)

    def test_real_dom_boot_create_mark_pause_resume_end(self):
        configured = os.getenv('QUESTLOG_TEST_CHROMIUM', '')
        candidates = list((Path.home() / '.cache/ms-playwright').glob('chromium_headless_shell-*/chrome-linux/headless_shell'))
        chromium = Path(configured) if configured else (candidates[-1] if candidates else None)
        if chromium is None or not chromium.is_file():
            self.skipTest('Set QUESTLOG_TEST_CHROMIUM to run the real DOM smoke test')
        probe = subprocess.run([str(chromium), '--version'], capture_output=True, text=True, timeout=5)
        if probe.returncode != 0:
            self.skipTest('Chromium runtime dependencies unavailable; supply an isolated test runtime')
        templates = copy.deepcopy(settings.TEMPLATES)
        for template in templates:
            template.setdefault('OPTIONS', {})['context_processors'] = []
        admin = SimpleNamespace(id=1, username='fixture-owner', is_admin=True, is_banned=False, is_disabled=False)
        with override_settings(TEMPLATES=templates), patch.object(views, 'get_web_user', return_value=admin), patch.object(views, '_rate_limit'):
            rendered = views.recording_page(RequestFactory().get('/creatoros/recording/')).content.decode()
        main = re.search(r'<main id="recording-app".*?</main>', rendered, re.S).group(0)
        source = (Path(__file__).parents[1] / 'static/creator_os/recording.20261103-durable-notes.js').read_text()
        fixture = r'''
let saved = null, creates = 0, summaryPolls = 0, detailReads = 0;
const browserErrors = [];
window.addEventListener('error', event => browserErrors.push(event.message));
window.addEventListener('unhandledrejection', event => browserErrors.push(String(event.reason)));
window.confirm = () => true;
window.URL.createObjectURL = () => 'blob:fixture';
window.URL.revokeObjectURL = () => {};
HTMLAnchorElement.prototype.click = function () { window.fixtureDownloadName = this.download; };
window.fetch = async (url, options = {}) => {
  if (options.cache !== 'no-store') throw new Error('Private fetch must bypass cache');
  if (url.endsWith('/media/')) return {ok:true, json:async()=>({sources:[{id:10,title:'Browser source'}]})};
  if (url.includes('/export/json/')) return {ok:true, text:async()=>JSON.stringify(saved),
    headers:{get:()=> 'attachment; filename="Browser workflow fixture.json"'}};
  const payload = options.body ? JSON.parse(options.body) : null;
  let result;
  if (payload && url === '/api/creatoros/recordings/') {
    creates++;
    saved = {...payload, id:'browser_fixture', revision:1, status:'recording',
      current_elapsed_ms:1000, entries:[], active_segment:null, controls_armed:false};
    result = {session:saved};
  } else if (payload) {
    saved.revision++;
    if (payload.action === 'metadata') { saved.meld_sync = payload.meld_sync; saved.recording_media_id = payload.recording_media_id; }
    if (payload.action === 'mark') saved.entries.push({id:'entry_fixture', category:payload.category,
      name:'Funny fixture', notes:'', timestamp_ms:1000, end_ms:null});
    if (payload.action === 'pause') { saved.status = 'paused'; saved.manual_pause = true; }
    if (payload.action === 'resume') { saved.status = 'recording'; saved.manual_pause = false; }
    if (payload.action === 'end') saved.status = 'ended';
    result = {session:saved};
  } else if (url.includes('?offset=')) {
    result = {sessions:[], active:saved?.status === 'recording' ? saved : null, limit:25};
  } else if (url.includes('?summary=1')) {
    summaryPolls++;
    const {entries, notes, ...summary} = saved;
    result = {session:{...summary, entry_count:entries.length}};
  } else { detailReads++; result = {session:saved}; }
  return {ok:true, json:async()=>structuredClone(result)};
};
'''
        checks = r'''
(async () => {
 const wait = async (predicate, limit=2000) => { const end=performance.now()+limit; while(performance.now()<end) { if(predicate()) return; await new Promise(r=>setTimeout(r,20)); } throw new Error('UI condition timed out'); };
 const check = (value, text) => { if(!value) throw new Error(text); };
 try {
  await wait(()=>document.getElementById('recording-app').dataset.recordingReady === 'true');
  const form = document.getElementById('recording-setup');
  form.elements.namedItem('name').value = 'Browser workflow fixture';
  form.elements.namedItem('game').value = 'Crimson Desert';
  form.elements.namedItem('notes').value = 'Keep these fields';
  form.elements.namedItem('capture_mode').value = 'timed';
  form.elements.namedItem('capture_mode').dispatchEvent(new Event('change'));
  form.elements.namedItem('capture_hours').value = '1.5';
  document.getElementById('recording-start').click();
  await wait(()=>saved && document.getElementById('recording-name').textContent === 'Browser workflow fixture');
  check(creates === 1 && saved.capture_minutes === 90, 'Exactly one minute-compatible create required');
  check(form.elements.namedItem('name').value === 'Browser workflow fixture', 'Form data was cleared');
  document.querySelector('[data-mark="funny"]').click();
  await wait(()=>document.getElementById('recording-history').children.length === 1);
  const external = {id:'external_boss',category:'boss',name:'External boss',notes:'',timestamp_ms:2000,end_ms:null};
  saved.entries.push(external); saved.active_segment = {...external}; saved.revision++;
  saved.current_elapsed_ms = 10000;
  await wait(()=>document.getElementById('active-segment').textContent.includes('External boss'), 5200);
  check(document.getElementById('recording-history').children.length === 2, 'External segment start must render history');
  check(document.getElementById('recording-details').textContent.includes('2 entries'), 'External count must render');
  check(document.getElementById('recording-clock').textContent >= '00:00:10', 'External clock must synchronize');
  saved.entries[1].end_ms = 12000; saved.active_segment = null; saved.revision++;
  await wait(()=>document.getElementById('active-segment').textContent === 'No segment active', 5200);
  check(document.getElementById('recording-history').textContent.includes('00:00:10'), 'External segment stop must render duration');
  saved.entries.push({id:'external_item',category:'item',name:'External item',notes:'',timestamp_ms:13000,end_ms:null});
  saved.revision++; saved.controls_armed = true;
  await wait(()=>document.getElementById('recording-history').textContent.includes('External item'), 5200);
  check(form.elements.namedItem('arm_controls').checked, 'External authorization state must render');
  check(summaryPolls >= 3 && detailReads >= 3, 'External revisions must fetch summary then detail');
  Object.defineProperty(document, 'visibilityState', {configurable:true, value:'hidden'});
  document.dispatchEvent(new Event('visibilitychange'));
  saved.name = 'Visible again'; saved.revision++;
  Object.defineProperty(document, 'visibilityState', {configurable:true, value:'visible'});
  document.dispatchEvent(new Event('visibilitychange'));
  await wait(()=>document.getElementById('recording-name').textContent === 'Visible again', 500);
  form.elements.namedItem('meld_sync').checked = true;
  form.elements.namedItem('meld_sync').dispatchEvent(new Event('change'));
  check(document.getElementById('recording-start').textContent === 'Save setup & wait for Meld', 'Meld setup button must be explicit');
  await wait(()=>form.elements.namedItem('recording_media_id').options.length > 1);
  form.elements.namedItem('recording_media_id').value = '10';
  document.getElementById('save-recording-details').click();
  await wait(()=>saved.meld_sync === true);
  check(saved.recording_media_id === 10, 'Owned source selection must be submitted as metadata');
  document.querySelector('[data-transport="pause"]').click();
  await wait(()=>document.getElementById('recording-status').textContent.startsWith('PAUSED'));
  document.querySelector('[data-transport="resume"]').click();
  await wait(()=>document.getElementById('recording-status').textContent.startsWith('RECORDING'));
  document.querySelector('[data-transport="end"]').click();
  await wait(()=>document.getElementById('recording-status').textContent.startsWith('ENDED'));
  document.querySelector('[data-export="json"]').click();
  await wait(()=>window.fixtureDownloadName);
  check(window.fixtureDownloadName === 'Browser workflow fixture.json', 'Export must use session name, not internal ID');
  check(browserErrors.length === 0, 'Browser console errors: ' + browserErrors.join('; '));
  document.getElementById('dom-result').textContent = JSON.stringify({passed:true, creates, markers:saved.entries.length, status:saved.status, download:window.fixtureDownloadName});
 } catch(error) { document.getElementById('dom-result').textContent = JSON.stringify({passed:false, error:error.message}); }
})();
'''
        with tempfile.TemporaryDirectory(prefix='questlog-recording-dom-') as directory:
            page = Path(directory) / 'fixture.html'
            page.write_text('<!doctype html><html><body>' + main + '<pre id="dom-result"></pre><script>' + fixture +
                            '</script><script>' + source + '</script><script>' + checks + '</script></body></html>')
            result = subprocess.run([str(chromium), '--headless', '--no-sandbox', '--disable-gpu',
                '--disable-background-networking', '--disable-dev-shm-usage', '--no-first-run',
                '--host-resolver-rules=MAP * ~NOTFOUND', '--user-data-dir=' + directory + '/profile',
                '--dump-dom', '--virtual-time-budget=24000', page.as_uri()],
                capture_output=True, text=True, timeout=30)
        match = re.search(r'<pre id="dom-result">(.*?)</pre>', result.stdout, re.S)
        self.assertIsNotNone(match, 'Chromium did not produce a DOM test result')
        report = json.loads(html.unescape(match.group(1)))
        self.assertTrue(report.get('passed'), report)
        self.assertEqual(report['creates'], 1)
        self.assertEqual(report['markers'], 3)
        self.assertEqual(report['status'], 'ended')
        self.assertEqual(report['download'], 'Browser workflow fixture.json')
