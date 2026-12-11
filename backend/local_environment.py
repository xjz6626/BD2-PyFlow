"""Bounded local discovery. Authentication never needs any of these paths."""
import os
import importlib.util
from pathlib import Path
import shutil
import sys
from functools import lru_cache

ROOT = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=1)
def default_content_paths():
    drives = [Path(chr(c)+':/') for c in range(ord('C'),ord('Z')+1)] if os.name=='nt' else []
    candidates = []
    if os.environ.get('BD2_GAME_DIR'):
        game = Path(os.environ['BD2_GAME_DIR'])
        candidates.extend([game/'BrownDust II_Data/Managed/Assembly-CSharp.dll', game/'Managed/Assembly-CSharp.dll',game])
    if os.name=='nt':
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
            for root in (r'Software\Microsoft\Windows\CurrentVersion\Uninstall',r'Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'):
                try:
                    with winreg.OpenKey(hive,root) as entries:
                        for i in range(min(winreg.QueryInfoKey(entries)[0],4096)):
                            try:
                                with winreg.OpenKey(entries,winreg.EnumKey(entries,i)) as entry:
                                    label=str(winreg.QueryValueEx(entry,'DisplayName')[0]).lower().replace(' ','')
                                    if not any(v in label for v in ('browndust','棕色塵埃','棕色尘埃')):continue
                                    install=Path(winreg.QueryValueEx(entry,'InstallLocation')[0])
                                    candidates.extend([install/'BrownDust II_Data/Managed/Assembly-CSharp.dll',install/'Browndust2_10000001/BrownDust II_Data/Managed/Assembly-CSharp.dll'])
                            except OSError:pass
                except OSError:pass
    for drive in drives:
        candidates.extend([drive/'Neowiz/Browndust2/Browndust2_10000001/BrownDust II_Data/Managed/Assembly-CSharp.dll',
                           drive/'Program Files (x86)/Steam/steamapps/common/BrownDust2/BrownDust II_Data/Managed/Assembly-CSharp.dll'])
    local=Path(os.environ.get('LOCALAPPDATA',str(Path.home())))
    assembly=next((p for p in candidates if p.name=='Assembly-CSharp.dll' and p.is_file()),local/'BD2-PyFlow/not-configured/Assembly-CSharp.dll')
    dnlibs=([Path(os.environ['BD2_DNLIB'])] if os.environ.get('BD2_DNLIB') else [])+[ROOT/'tools/vendor/dnlib.dll']
    dnlibs.extend(drive/'dnSpy-net-win64/bin/dnlib.dll' for drive in drives)
    dnlib=next((p for p in dnlibs if p.is_file()),ROOT/'tools/vendor/dnlib.dll')
    return dict(assembly=assembly,local_data=Path(os.environ.get('USERPROFILE',str(Path.home())))/'AppData/LocalLow/Gamfs/BrownDust II',dnlib=dnlib)


def environment_status():
    import runtime_content
    from content_adapter import settings
    options=settings()
    root=runtime_content.data_root()
    return dict(python=sys.version.split()[0],windows=os.name=='nt',
        login_requires_game=False,
        paths={key:dict(path=str(path),exists=path.is_file() if key!='local_data' else (path/'Data/t/.gamedata_filelist').is_file()) for key,path in options.items()},
        tools={**{key:bool(shutil.which(key)) for key in ('pwsh','dotnet')},
               'unitypy':importlib.util.find_spec('UnityPy') is not None},
        data_ready=(root/'design-db/index.json').is_file() and (root/'current-design-protocol.pb').is_file(),
        restart_required=runtime_content.restart_required())


def save_content_paths(values):
    import runtime_content
    from content_adapter import write_json
    if not isinstance(values,dict) or set(values)!= {'assembly','local_data','dnlib'}:raise ValueError()
    normalized={}
    for key,value in values.items():
        if not isinstance(value,str) or len(value)>4096 or '\x00' in value:raise ValueError()
        path=Path(value)
        if not path.is_absolute():raise ValueError()
        if key in ('assembly','dnlib') and (not path.is_file() or path.name.lower()!= {'assembly':'assembly-csharp.dll','dnlib':'dnlib.dll'}[key]):raise ValueError()
        if key=='local_data' and not (path/'Data/t/.gamedata_filelist').is_file():raise ValueError()
        normalized[key]=str(path.resolve())
    write_json(runtime_content.STORE/'settings.private.json',normalized)
    return environment_status()
