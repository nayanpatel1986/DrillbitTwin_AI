"""Preflight for an operator-supplied persistent TLS certificate; no key is copied."""
import argparse
import ipaddress
import ssl
from datetime import datetime, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.x509.oid import ExtendedKeyUsageOID

parser = argparse.ArgumentParser()
parser.add_argument('--ip', required=True)
parser.add_argument('--cert', type=Path, required=True)
parser.add_argument('--key', type=Path, required=True)
parser.add_argument('--ca', type=Path, required=True)
args = parser.parse_args()
address = ipaddress.ip_address(args.ip)
if address.version != 4 or address.is_loopback or address.is_link_local:
    raise SystemExit('Trial address must be a non-loopback, non-link-local IPv4 address')
cert = x509.load_pem_x509_certificate(args.cert.read_bytes())
key = serialization.load_pem_private_key(args.key.read_bytes(), password=None)
if cert.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo) != \
        key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo):
    raise SystemExit('Certificate and private key do not match')
san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
if address not in san.get_values_for_type(x509.IPAddress):
    raise SystemExit('Certificate lacks the exact trial IP in an IP SAN')
eku = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
if ExtendedKeyUsageOID.SERVER_AUTH not in eku:
    raise SystemExit('Certificate is not valid for TLS server authentication')
now = datetime.now(timezone.utc)
if not cert.not_valid_before_utc <= now < cert.not_valid_after_utc:
    raise SystemExit('Certificate is not currently valid')
ssl.create_default_context(cafile=str(args.ca))
print(f'Certificate preflight passed for {address}; expires {cert.not_valid_after_utc.isoformat()}')
print('CA file parsed. Full chain and hostname verification still require the remote HTTPS client test.')
