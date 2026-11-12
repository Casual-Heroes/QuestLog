"""Explicit root-only private CA initialization/signing; never prints keys.

This signs only Ryven's reviewed Core CSR. It does not configure nginx, issue
account tokens, enable AI, install services or reload anything.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess

CSR_SHA256 = 'c8b5942d227f13488ca0b2bde300c32ace980989ec24425a166d8ba794e60335'
ROOT = Path('/etc/questlog-ai/pki')
OPENSSL = '/usr/bin/openssl'
CONFIG = '''[ca]
default_ca = issuer
[issuer]
dir = {root}
database = $dir/index.txt
new_certs_dir = $dir/issued
certificate = $dir/ca.crt
private_key = $dir/ca.key
serial = $dir/serial
crlnumber = $dir/crlnumber
default_md = sha256
default_days = 30
default_crl_days = 30
policy = exact_name
copy_extensions = none
unique_subject = no
[exact_name]
commonName = supplied
[core_client]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature
extendedKeyUsage = clientAuth
subjectAltName = URI:urn:alfador:workload:alfador-core-server-b
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid,issuer
'''


def openssl(*args):
    result = subprocess.run([OPENSSL, *map(str, args)], stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90,
        env={'PATH': '/usr/bin:/bin', 'LANG': 'C'})
    if result.returncode:
        raise RuntimeError('OpenSSL operation failed; inspect private PKI state without exposing keys')
    return result.stdout.decode('ascii', 'strict').strip()


def provision(root, content):
    """New directory only. Test callers use an isolated temporary directory."""
    if hashlib.sha256(content).hexdigest() != CSR_SHA256:
        raise RuntimeError('CSR does not match the reviewed public request')
    if root.exists() or root.is_symlink():
        raise RuntimeError('PKI directory already exists; refusing replacement or implicit rotation')
    root.mkdir(mode=0o700)
    (root / 'issued').mkdir(mode=0o700)
    (root / 'core-server-b.csr').write_bytes(content)
    (root / 'index.txt').write_text('')
    (root / 'serial').write_text('1000\n')
    (root / 'crlnumber').write_text('1000\n')
    (root / 'openssl.cnf').write_text(CONFIG.format(root=root))
    openssl('req', '-in', root / 'core-server-b.csr', '-noout', '-verify')
    openssl('genpkey', '-algorithm', 'RSA', '-pkeyopt', 'rsa_keygen_bits:4096', '-out', root / 'ca.key')
    (root / 'ca.key').chmod(0o600)
    openssl('req', '-new', '-x509', '-sha256', '-days', '730', '-key', root / 'ca.key',
        '-out', root / 'ca.crt', '-subj', '/CN=QuestLog Alfador Private Client CA',
        '-addext', 'basicConstraints=critical,CA:TRUE,pathlen:0',
        '-addext', 'keyUsage=critical,keyCertSign,cRLSign',
        '-addext', 'subjectKeyIdentifier=hash')
    openssl('ca', '-batch', '-config', root / 'openssl.cnf', '-extensions', 'core_client',
        '-in', root / 'core-server-b.csr', '-out', root / 'core-server-b.crt', '-notext',
        '-subj', '/CN=alfador-core-server-b')
    openssl('ca', '-batch', '-config', root / 'openssl.cnf', '-gencrl', '-out', root / 'ca.crl')
    openssl('verify', '-CAfile', root / 'ca.crt', '-CRLfile', root / 'ca.crl',
        '-crl_check', '-purpose', 'sslclient', root / 'core-server-b.crt')
    for path in root.rglob('*'):
        path.chmod(0o700 if path.is_dir() else 0o600)
    return {'status': 'private_ca_initialized_core_certificate_signed',
        'csr_sha256': CSR_SHA256, 'client_certificate_days': 30, 'crl_days': 30,
        'ca_certificate': str(root / 'ca.crt'), 'client_certificate': str(root / 'core-server-b.crt'),
        'crl': str(root / 'ca.crl'),
        'client_certificate_sha256': hashlib.sha256((root / 'core-server-b.crt').read_bytes()).hexdigest(),
        'keys_emitted': False, 'ai_enabled': False, 'services_reloaded': False}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--initialize-and-sign', action='store_true', required=True)
    parser.add_argument('--csr', type=Path, required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('Run as root on Server A; never on Server B')
    os.umask(0o077)
    info = args.csr.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 65536:
        parser.error('Expected a bounded regular public CSR file, not a symlink')
    content = args.csr.read_bytes()
    if hashlib.sha256(content).hexdigest() != CSR_SHA256:
        parser.error('CSR checksum differs from the reviewed request')
    parent = ROOT.parent
    if parent.is_symlink():
        parser.error('Refusing a symlinked PKI parent')
    if not parent.exists():
        parent.mkdir(mode=0o700)
    parent_info = parent.stat()
    if parent_info.st_uid != 0 or parent_info.st_mode & 0o022:
        parser.error('PKI parent must be root-owned and not group/other writable')
    try:
        print(json.dumps(provision(ROOT, content), sort_keys=True))
    except (RuntimeError, OSError, subprocess.SubprocessError):
        parser.exit(1, 'PKI provisioning failed; existing or partial files were preserved. No activation is implied.\n')


if __name__ == '__main__':
    main()
