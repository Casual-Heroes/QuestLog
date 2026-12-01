"""Bounded presentation of model findings without losing the original result."""
import hashlib
from .state import Halt,canonical

def model_summary(value):
    if not isinstance(value,str) or not value.strip():raise Halt('nonempty_model_summary_required')
    full=value.strip()
    if len(full.encode())>65536:raise Halt('model_findings_local_limit_exceeded')
    if len(full)<=1200:return full,full
    suffix='\n[Shortened for the task report; findings are retained in the result receipt and original turn.]'
    return full[:1200-len(suffix)].rstrip()+suffix,full

def attach(receipt,full):
    """Keep the existing 12KB receipt boundary, including Unicode/step overhead."""
    if not full:return receipt
    original=len(full);pin=hashlib.sha256(full.encode()).hexdigest()
    def candidate(length):
        return {**receipt,'findings':{'text':full[:length],'sha256':pin,
            'original_characters':original,'truncated':length<original}}
    high=min(len(full),8192);low=0
    while low<high:
        mid=(low+high+1)//2
        if len(canonical(candidate(mid)))<=12000:low=mid
        else:high=mid-1
    if low==0:raise Halt('findings_receipt_budget_exhausted')
    return candidate(low)
