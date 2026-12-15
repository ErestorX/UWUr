"""Encrypted database bundle ("sealed" UWUr_db), so the data can live in a public repository
without being readable. The key never goes in the repository: it is read from $UWUR_KEY, from the
file named by $UWUR_KEY_FILE, or from a `uwur.key` file (repository root, then home folder).

Bundle format: MAGIC, a 16-byte scrypt salt, then a Fernet token (AES-128-CBC + HMAC-SHA256,
authenticated: a wrong key or a modified bundle is rejected) of a zip of the database folder.
Opening a bundle extracts it once into a cache folder ($UWUR_CACHE, else ~/.cache/uwur), keyed by
the bundle's hash, and the Database reads that folder as usual.
"""
import base64
import hashlib
import io
import os
import secrets
import shutil
import zipfile
from pathlib import Path, PurePosixPath

MAGIC = b"UWURDB1\n"
SALT_BYTES = 16
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}
KEY_FILE = "uwur.key"
REPO = Path(__file__).resolve().parent.parent


class SealError(ValueError):
    pass


def _fernet(passphrase: str, salt: bytes):
    try:
        from cryptography.fernet import Fernet
    except ImportError:  # pragma: no cover
        raise SealError("The encrypted database needs the 'cryptography' package: pip install cryptography") from None
    key = hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, dklen=32, **SCRYPT)
    return Fernet(base64.urlsafe_b64encode(key))


def read_key(required: bool = True) -> str | None:
    """The passphrase: $UWUR_KEY, the file $UWUR_KEY_FILE, else uwur.key in the repository root or
    the home folder (first line, surrounding whitespace ignored)."""
    if os.environ.get("UWUR_KEY"):
        return os.environ["UWUR_KEY"]
    files = [Path(os.environ["UWUR_KEY_FILE"])] if os.environ.get("UWUR_KEY_FILE") else []
    files += [REPO / KEY_FILE, Path.home() / KEY_FILE]
    for f in files:
        lines = f.read_text(encoding="utf-8").strip().splitlines() if f.is_file() else []
        if lines and lines[0].strip():
            return lines[0].strip()
    if required:
        places = ([REPO / KEY_FILE] if (REPO / "pyproject.toml").exists() else []) + [Path.home() / KEY_FILE]
        raise SealError("No key for the encrypted database: set UWUR_KEY, or put the key in "
                        + " or ".join(str(p) for p in places))
    return None


# --------------------------------------------------------------------------- sealing
def _zip_folder(src: Path) -> bytes:
    """Deterministic zip of every file under src (sorted, fixed timestamps)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted(p for p in src.rglob("*") if p.is_file()):
            info = zipfile.ZipInfo(f.relative_to(src).as_posix(), date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, f.read_bytes())
    return buf.getvalue()


def seal(src: Path, out: Path, passphrase: str) -> int:
    """Encrypt the folder `src` into the bundle `out`; returns the number of files."""
    src, out = Path(src), Path(out)
    if not src.is_dir():
        raise SealError(f"{src} is not a folder")
    payload = _zip_folder(src)
    salt = secrets.token_bytes(SALT_BYTES)
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_bytes(MAGIC + salt + _fernet(passphrase, salt).encrypt(payload))
    tmp.replace(out)  # never leave a half-written bundle
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        return len(z.namelist())


def _decrypt(bundle: Path, passphrase: str) -> bytes:
    from cryptography.fernet import InvalidToken
    data = Path(bundle).read_bytes()
    if not data.startswith(MAGIC):
        raise SealError(f"{bundle} is not a UWUr database bundle")
    salt = data[len(MAGIC):len(MAGIC) + SALT_BYTES]
    try:
        return _fernet(passphrase, salt).decrypt(data[len(MAGIC) + SALT_BYTES:])
    except InvalidToken:
        raise SealError("Wrong key, or the bundle was modified") from None


def unseal(bundle: Path, passphrase: str, dest: Path) -> int:
    """Decrypt the bundle into the folder `dest` (which must not exist); returns the number of files."""
    dest = Path(dest)
    if dest.exists():
        raise SealError(f"{dest} already exists: refusing to overwrite it")
    payload = _decrypt(bundle, passphrase)
    tmp = dest.with_name(dest.name + ".partial")
    if tmp.exists():
        shutil.rmtree(tmp)
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        names = z.namelist()
        for name in names:  # no absolute paths or ".." escaping the destination
            p = PurePosixPath(name)
            if p.is_absolute() or ".." in p.parts:
                raise SealError(f"unsafe path in bundle: {name}")
        z.extractall(tmp)
    tmp.replace(dest)
    return len(names)


def compare(a: Path, b: Path) -> list[str]:
    """Differences between two folders (missing, extra or different files)."""
    fa = {p.relative_to(a).as_posix(): p for p in Path(a).rglob("*") if p.is_file()}
    fb = {p.relative_to(b).as_posix(): p for p in Path(b).rglob("*") if p.is_file()}
    out = [f"missing: {n}" for n in sorted(fa.keys() - fb.keys())]
    out += [f"extra: {n}" for n in sorted(fb.keys() - fa.keys())]
    out += [f"differs: {n}" for n in sorted(fa.keys() & fb.keys()) if fa[n].read_bytes() != fb[n].read_bytes()]
    return out


# --------------------------------------------------------------------------- opening
def cache_root() -> Path:
    return Path(os.environ.get("UWUR_CACHE") or Path.home() / ".cache" / "uwur")


def open_bundle(bundle: Path, passphrase: str | None = None) -> Path:
    """The database folder for a bundle: extracted once into the cache, reused afterwards."""
    bundle = Path(bundle)
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()[:16]
    dest = cache_root() / f"db-{digest}"
    if (dest / "core_rules").exists():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    unseal(bundle, passphrase or read_key(), dest)
    return dest
