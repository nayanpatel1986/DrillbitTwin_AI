import hashlib
import ssl
from pathlib import Path


CA_FILE = Path(__file__).resolve().parents[1] / "data" / "central-ca.pem"


def validate_ca(pem: str) -> tuple[str, str]:
    value = (pem or "").strip()
    if not value or "-----BEGIN CERTIFICATE-----" not in value:
        raise ValueError("Select a PEM-encoded CA certificate")
    try:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cadata=value)
        der = ssl.PEM_cert_to_DER_cert(value)
    except (ssl.SSLError, ValueError) as exc:
        raise ValueError("The selected file is not a valid PEM certificate") from exc
    return value + "\n", hashlib.sha256(der).hexdigest().upper()


def save_ca(pem: str) -> str:
    value, fingerprint = validate_ca(pem)
    CA_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp_file = CA_FILE.with_suffix(".pem.tmp")
    temp_file.write_text(value, encoding="ascii")
    temp_file.replace(CA_FILE)
    return fingerprint


def ca_status() -> dict:
    if not CA_FILE.is_file():
        return {"caConfigured": False, "caFingerprint": None}
    try:
        pem = CA_FILE.read_text(encoding="ascii")
        _, fingerprint = validate_ca(pem)
        return {"caConfigured": True, "caFingerprint": fingerprint}
    except (OSError, ValueError):
        return {"caConfigured": False, "caFingerprint": None}


def ssl_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    if CA_FILE.is_file():
        context.load_verify_locations(cafile=str(CA_FILE))
    return context
