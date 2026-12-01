"""Socket-activated nginx syslog receiver. Never persist an unredacted packet.

Install this and security_logging.py in a root-owned isolated stdlib-only package.
Ingress is systemd's fixed AF_UNIX datagram descriptor, not caller-selected URLs.
"""
import json
import os
import re
import socket
import sys
from .security_logging import redact_request_text

MAX_PACKET=65536


def event(packet,flags=0):
    if flags & socket.MSG_TRUNC:
        return {'source':'nginx','event':'oversized_error_packet','bytes_received':len(packet)}
    value=packet.decode('utf-8',errors='replace')
    pri=re.match(r'^<(\d{1,3})>',value)
    priority=int(pri.group(1)) if pri and int(pri.group(1))<=191 else None
    return {'source':'nginx','event':'error','syslog_priority':priority,
            'message':redact_request_text(value)}


def activation_socket():
    if os.environ.get('LISTEN_PID')!=str(os.getpid()) or os.environ.get('LISTEN_FDS')!='1':
        raise RuntimeError('Exactly one systemd socket is required')
    incoming=socket.socket(fileno=3)
    if incoming.family!=socket.AF_UNIX or incoming.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE)!=socket.SOCK_DGRAM:
        raise RuntimeError('Expected Unix datagram socket')
    os.set_inheritable(incoming.fileno(),False)
    return incoming


def main():
    try:
        with activation_socket() as incoming:
            print(json.dumps({'source':'nginx','event':'sanitizer_ready'}),flush=True)
            while True:
                packet,_,flags,_=incoming.recvmsg(MAX_PACKET)
                # One JSON line per event: control characters cannot forge lines.
                print(json.dumps(event(packet,flags),ensure_ascii=True),flush=True)
    except Exception as exc:
        # Do not include exception values, packet bytes, headers or environment.
        print(json.dumps({'source':'nginx','event':'sanitizer_failed','error_type':type(exc).__name__}),file=sys.stderr,flush=True)
        return 1
    return 0


if __name__=='__main__':
    raise SystemExit(main())
