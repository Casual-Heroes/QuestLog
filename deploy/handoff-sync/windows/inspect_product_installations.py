"""Native product paths and public package evidence; no installation or startup."""
import hashlib,json,os,subprocess,sys,uuid
from pathlib import Path
from collect_native_worker_status import send,DESTINATIONS

def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda:f.read(1048576),b''):h.update(block)
    return h.hexdigest()

def shell(code):
    return subprocess.check_output(['powershell.exe','-NoProfile','-NonInteractive','-Command',
        "$ErrorActionPreference='Stop'; "+code],text=True,stderr=subprocess.DEVNULL,timeout=40).strip()

def public_file(p):
    if not p.is_file() or p.is_symlink():return None
    return {'path':str(p),'bytes':p.stat().st_size,'sha256':sha(p)}

def main():
    if sys.platform!='win32' or os.environ.get('USERNAME','').lower()!='tom':raise RuntimeError('native_tom_terminal_required')
    local=Path(os.environ['LOCALAPPDATA']);appdata=Path(os.environ['APPDATA'])
    result={'schema':'questlog.product-installations.native-inventory.v1','changes_performed':False,'products':{}}
    raw=shell("@(Get-CimInstance Win32_Process | Where-Object {$_.Name -in @('Alfador Desktop.exe','ffxiv_dx11.exe','ffxiv.exe','Wow.exe','WowClassic.exe','Wow-64.exe')} | Select-Object Name,ProcessId,ExecutablePath) | ConvertTo-Json -Compress")
    result['processes']=json.loads(raw) if raw else []
    if isinstance(result['processes'],dict):result['processes']=[result['processes']]
    desktop=Path(r'G:\Alfa-Releases\windows-portable\Alfador Desktop-win32-x64')
    result['products']['desktop']={'expected_target':str(desktop),'exists':desktop.is_dir(),
        'executable':public_file(desktop/'Alfador Desktop.exe'),'asar':public_file(desktop/'resources/app.asar'),
        'matching_running_paths':[p.get('ExecutablePath') for p in result['processes'] if p['Name']=='Alfador Desktop.exe']}
    # Only public DLL/manifests in known Dalamud plugin directories; never load
    # launcher settings, credentials, game saves or plugin user configuration.
    plugins=[]
    for root in [appdata/'XIVLauncher/devPlugins',appdata/'XIVLauncher/installedPlugins']:
        if not root.is_dir() or root.is_symlink():continue
        count=0
        for directory,children,files in os.walk(root,followlinks=False):
            count+=1
            if count>1500:break
            children[:]=[n for n in children if not (Path(directory)/n).is_symlink()]
            for n in files:
                if n.lower().endswith('.dll') and n.lower().startswith(('alfador','alfaxiv','alfa.ffxiv')):
                    plugins.append(public_file(Path(directory)/n))
    result['products']['ffxiv']={'installed_plugin_candidates':plugins,'automatic_loading_authorized':False}
    game_roots=[]
    for process in result['processes']:
        if process['Name'].lower().startswith('wow') and process.get('ExecutablePath'):game_roots.append(Path(process['ExecutablePath']).parent)
    # Bounded local game-directory discovery; skip private/system/source trees.
    for top in [Path('G:/'),Path('D:/'),Path('C:/Program Files (x86)'),Path('C:/Games')]:
        if not top.is_dir():continue
        visited=0
        for directory,children,files in os.walk(top,followlinks=False):
            visited+=1
            if visited>2000:break
            path=Path(directory);depth=len(path.relative_to(top).parts)
            children[:]=[n for n in children if depth<3 and n.lower() not in
                {'onedrive','projects','users','windows','programdata','system volume information','$recycle.bin','.git','node_modules','appdata'}
                and not (path/n).is_symlink()]
            if any(n.lower() in ('wow.exe','wowclassic.exe','wow-64.exe') for n in files):game_roots.append(path)
    wow=[]
    for root in sorted(set(game_roots)):
        addons=root/'Interface/AddOns'
        if not addons.is_dir() or addons.is_symlink():continue
        entries=[]
        for folder in addons.iterdir():
            if folder.is_dir() and not folder.is_symlink() and folder.name.lower().startswith('alfador'):
                entries.append({'path':str(folder),'toc_files':[public_file(p) for p in folder.glob('*.toc')]})
        wow.append({'game_root':str(root),'addon_root':str(addons),'existing_addons':entries})
    result['products']['wow']={'game_installations':wow,'edition_not_inferred_from_executable':True}
    result['workers']={}
    for role in ['desktop','ffxiv','wow']:
        p=local/'QuestLogNativePreparation/20261121-findings02'/role/'config/config.json'
        if not p.is_file():continue
        c=json.loads(p.read_text());result['workers'][role]={'worker_id':c['profile']['worker_id'],
            'config_sha256':sha(p),'recipes':c['recipes'],'required_checks':c['required_checks'],
            'editions':c.get('editions'),'runtime_dir':c['runtime_dir']}
    output=Path(os.environ['TEMP'])/('WINDOWS-PRODUCT-INSTALLATIONS-20261121-'+uuid.uuid4().hex+'.json')
    output.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    deliveries={team:send(output,Path(os.environ['USERPROFILE'])/'.ssh/config',host,destination)
        for team,(host,destination) in DESTINATIONS.items()}
    print(json.dumps({'status':'native_product_installation_inventory_delivered','products':result['products'],
        'deliveries':deliveries,'changes_performed':False}))

if __name__=='__main__':main()
