"""Run the approved FFXIV transition and detailed Desktop preparation once."""
import subprocess,sys
from pathlib import Path

def main():
 root=Path(__file__).resolve().parent
 ffxiv=subprocess.run([sys.executable,'-B',str(root/'finish_windows_worker_bootstrap.py'),
  '--apply-ffxiv-and-prepare-desktop','--ffxiv-only'])
 desktop=subprocess.run([sys.executable,'-B',str(root/'inspect_desktop_sandbox_acls.py')])
 if ffxiv.returncode or desktop.returncode:raise SystemExit(1)

if __name__=='__main__':main()
