# Shared Windows runtime for the StreamPick GUI and CLI.
from pathlib import Path
from PyInstaller.utils.hooks import collect_all,collect_data_files,collect_dynamic_libs,collect_submodules
here=Path(SPECPATH)
src=here.parent
from PyInstaller.utils.win32.versioninfo import VSVersionInfo, FixedFileInfo, StringFileInfo, StringTable, StringStruct, VarFileInfo, VarStruct
import re

version = re.search(r'^__version__ = "([\d.]+)"', (src/'stream_pick/__init__.py').read_text('utf-8'), re.M)[1]
numbers = tuple(map(int, version.split('.'))) + (0,)

def version_info(name):
    fields = dict(FileVersion=version, ProductVersion=version, ProductName="StreamPick",
                  OriginalFilename=name + ".exe", FileDescription=name, InternalName=name)
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers, mask=63, flags=0,
                          OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
        kids=[StringFileInfo([StringTable('040904B0', [StringStruct(k, v) for k, v in fields.items()])]),
              VarFileInfo([VarStruct('Translation', [1033, 1200])])])

datas=[(str(src/'assets'/asset),'assets') for asset in ('icon.ico','icon.png')]
binaries=[]
hidden=['pystray','pystray._win32']
for package in ['streamlink','yt_dlp','xhshow','cv2']:
    d,b,h=collect_all(package)
    datas+=d
    binaries+=b
    hidden+=h
datas+=collect_data_files('playwright')+collect_data_files('mediapipe')
binaries+=collect_dynamic_libs('mediapipe')
hidden+=collect_submodules('mediapipe.python.solutions')
a=Analysis([str(src/'cli_entry.py'),str(src/'gui_entry.py')],pathex=[str(src)],binaries=binaries,datas=datas,hiddenimports=hidden,
           excludes=['jax','jaxlib','scipy','pandas','tensorflow','torch','sklearn'],noarchive=False,optimize=0)
pyz=PYZ(a.pure)
def entry(name):
    scripts=[s for s in a.scripts if s[0] not in ('cli_entry','gui_entry') or s[0]==name]
    assert scripts[-1][0]==name
    return scripts
base=dict(icon=str(src/'assets/icon.ico'),debug=False,strip=False,upx=False)
cli=EXE(pyz,entry('cli_entry'),[],name='stream-pick',version=version_info('stream-pick'),console=True,exclude_binaries=True,**base)
gui=EXE(pyz,entry('gui_entry'),[],name='StreamPick',version=version_info('StreamPick'),console=False,exclude_binaries=True,**base)
bundle=COLLECT(cli,gui,a.binaries,a.datas,strip=False,upx=False,name='StreamPick')
