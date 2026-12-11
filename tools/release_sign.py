"""Подписывает манифест стабильного канала ключом Ed25519 на машине выпуска."""
import argparse
import base64
import hashlib
import json
import re
import sys
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import build_client

sys.path.insert(0, str(Path(build_client.ROOT) / "tracker"))
import release  # noqa: E402

# Срок манифеста. Клиент отвергает больше release.MAX_LIFETIME (60 суток); release.parse ниже проверяет то же,
# так что манифест, который клиент не примет, отсюда не выйдет.
LIFETIME_DAYS = 30
VERSION_LINE = re.compile(r'VERSION = "([0-9]+(?:\.[0-9]+)+)"\s*')


def sign(payload, url, key_id, private_key, seq, min_version, now=None):
    payload = Path(payload)
    with zipfile.ZipFile(payload) as archive:
        names = set(archive.namelist())
        required = {"tracker/overlay.py", "tracker/installed.py", "config.json", "docs/data/const.json",
                    "catalog/index.json"}
        if not required <= names:
            raise ValueError("Нужен полный пакет обновления из build_client.py --beta-payload")
        match = VERSION_LINE.fullmatch(archive.read("tracker/version.py").decode("utf-8"))
        if match is None:
            raise ValueError("Пакет должен содержать номер версии")
        version = match.group(1)
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", key_id):
        raise ValueError("Некорректный идентификатор ключа")
    now = now or datetime.now(timezone.utc)

    def timestamp(value):
        return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    with payload.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    data = {
        "schema": 1, "seq": seq, "issued": timestamp(now), "expires": timestamp(now + timedelta(days=LIFETIME_DAYS)),
        "channels": {"stable": {"version": version, "min_version": min_version, "rollout": 100,
                               "size": payload.stat().st_size, "sha256": digest, "urls": [url]}},
    }
    raw = (json.dumps(data, indent=2) + "\n").encode("utf-8")
    release.parse(raw)
    signature = key_id + ":" + base64.b64encode(private_key.sign(raw)).decode("ascii")
    return raw, signature


def payload_url(payload, config=Path(build_client.ROOT) / "tools" / "beta.json"):
    """Адрес пакета из конфигурации сборки: {version} берётся из самого пакета."""
    with zipfile.ZipFile(payload) as archive:
        match = VERSION_LINE.fullmatch(archive.read("tracker/version.py").decode("utf-8"))
    if match is None:
        raise ValueError("Пакет должен содержать номер версии")
    return json.loads(Path(config).read_text(encoding="utf-8"))["payload_url"].format(version=match.group(1))


def main():
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("payload", type=Path)
    ap.add_argument("--url", help="адрес пакета; по умолчанию payload_url из tools/beta.json")
    ap.add_argument("--key-id", required=True)
    ap.add_argument("--key-file", required=True, type=Path)
    ap.add_argument("--seq", required=True, type=int)
    ap.add_argument("--min-version", default="0.1.0")
    ap.add_argument("--out", default=Path("dist/manifest.json"), type=Path)
    args = ap.parse_args()
    key = load_pem_private_key(args.key_file.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        ap.error("нужен приватный ключ Ed25519")
    url = args.url or payload_url(args.payload)
    raw, signature = sign(args.payload, url, args.key_id, key, args.seq, args.min_version)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(raw)
    args.out.with_suffix(args.out.suffix + ".sig").write_text(signature + "\n", encoding="ascii")
    print(f"Манифест подписан: {url}. Публичный ключ {args.key_id}:{key.public_key().public_bytes_raw().hex()}")


if __name__ == "__main__":
    main()
