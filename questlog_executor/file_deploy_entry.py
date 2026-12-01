"""Absolute-path recipe entry; no cwd-dependent package/module lookup."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from questlog_executor.file_deploy import main

if __name__=='__main__':main()
