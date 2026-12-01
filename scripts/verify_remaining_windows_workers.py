"""Return Desktop native proof and both installed Windows worker statuses."""
import subprocess,sys
from pathlib import Path

def main():
 root=Path(__file__).resolve().parent
 proof=subprocess.run([sys.executable,'-B',str(root/'diagnose_remaining_windows_workers.py')])
 status=subprocess.run([sys.executable,'-B',str(root/'inspect_windows_candidate12.py')])
 if proof.returncode or status.returncode:raise SystemExit(1)

if __name__=='__main__':main()
