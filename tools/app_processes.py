"""List only this workspace's app servers, never environment or raw arguments."""
from pathlib import Path
import json
import psutil

root=str(Path(__file__).resolve().parents[1]).casefold()
found=[]
for process in psutil.process_iter(['pid','name','cmdline','cwd']):
    try:
        info=process.info
        args=info['cmdline'] or []
        if (info['cwd'] or '').casefold()!=root:continue
        # Inspect invocation tokens: a shell script that mentions a launch command
        # is not itself the app server and must never be selected for stopping.
        acceptance=any(Path(arg).name=='serve_acceptance.py' for arg in args)
        main=any(Path(arg).name in ('uvicorn','uvicorn.exe') and args[i+1:i+2]==['app.main:app'] for i,arg in enumerate(args))
        if acceptance or main:
            found.append({'pid':info['pid'],'name':info['name'],'app':'acceptance' if acceptance else 'main'})
    except (psutil.Error,OSError):pass
print(json.dumps(found))
