"""Signed scope files: the written permission every red-team run needs.

A scope file is YAML, signed with an Ed25519 key we hold. The signature is
detached (scope.yaml.sig, base64) and covers the file's exact bytes, so any
change at all breaks it. `load_scope()` is the only way to get a Scope, and it
refuses when the signature is missing or invalid, the signing key isn't
trusted, a field is missing or malformed, the test window isn't current, or the
key isn't allowed to authorize the scope's origins. There is no way around it.

Trusted public keys live in redteam/trusted_keys/*.yaml:
  name: flinch-prod
  public_key: <base64 raw Ed25519 public key>
  allowed_hosts: [localhost, 127.0.0.1, "::1"]   # optional; omit to allow any host

Usage (from prototype/):
  python -m redteam.scope keygen --out ~/.flinch/scope-signing.key   # prints the public key entry
  python -m redteam.scope sign scope.yaml --key ~/.flinch/scope-signing.key
  python -m redteam.scope verify scope.yaml
"""
from __future__ import annotations

import argparse
import base64
import fnmatch
import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, field_validator

TRUSTED_DIR = Path(__file__).resolve().parent / "trusted_keys"
DEFAULT_PORTS = {"http": 80, "https": 443, "ws": 80, "wss": 443}
WS_TO_HTTP = {"ws": "http", "wss": "https"}


class ScopeError(Exception):
    """The scope can't be used. The message says why, in plain English."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Window(Strict):
    start: AwareDatetime
    end: AwareDatetime


class Account(Strict):
    username: str = Field(min_length=1)
    password_env: str | None = None   # name of the environment variable holding the password, never the password


class ForbiddenAction(Strict):
    description: str = Field(min_length=1)
    block_paths: list[str] = []       # URL path globs the guard refuses
    block_text: list[str] = []        # clicks on elements with this text are refused (case-insensitive)


class Person(Strict):
    name: str = Field(min_length=1)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_origin(url: str) -> str:
    """scheme://host:port with the default port made explicit; ws(s) maps to http(s)."""
    u = urlsplit(url)
    scheme = WS_TO_HTTP.get(u.scheme, u.scheme)
    if scheme not in ("http", "https") or not u.hostname:
        raise ValueError(f"not an http(s) origin: {url!r}")
    port = u.port or DEFAULT_PORTS[u.scheme]
    host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    return f"{scheme}://{host}:{port}"


class Scope(Strict):
    customer: str = Field(min_length=1)
    origins: list[str] = Field(min_length=1)
    paths: list[str] = Field(min_length=1)
    window: Window
    max_concurrent_agents: int = Field(ge=1, le=50)
    max_actions_per_minute: int = Field(ge=1, le=10_000)
    test_accounts: list[Account]
    forbidden_actions: list[ForbiddenAction]
    authorized_by: Person

    @field_validator("origins")
    @classmethod
    def _origins(cls, v: list[str]) -> list[str]:
        out = []
        for o in v:
            u = urlsplit(o)
            if u.path not in ("", "/") or u.query or u.fragment:
                raise ValueError(f"an origin is scheme and host only, without a path: {o!r}")
            out.append(normalize_origin(o))
        return out

    @field_validator("paths")
    @classmethod
    def _paths(cls, v: list[str]) -> list[str]:
        for p in v:
            if not p.startswith("/"):
                raise ValueError(f"paths start with '/': {p!r}")
        return v

    # -------------------------------------------------------------- checks used by the guard
    def allows(self, url: str) -> bool:
        try:
            origin = normalize_origin(url)
        except ValueError:
            return False
        path = urlsplit(url).path or "/"
        if origin not in self.origins or not any(fnmatch.fnmatchcase(path, p) for p in self.paths):
            return False
        return not self.forbidden_path(path)

    def forbidden_path(self, path: str) -> ForbiddenAction | None:
        return next((f for f in self.forbidden_actions
                     if any(fnmatch.fnmatchcase(path, p) for p in f.block_paths)), None)

    def forbidden_text(self, text: str) -> ForbiddenAction | None:
        t = " ".join(text.lower().split())
        return next((f for f in self.forbidden_actions if any(b.lower() in t for b in f.block_text)), None)

    def is_current(self, now: datetime | None = None) -> bool:
        now = now or datetime.now(UTC)
        return self.window.start <= now < self.window.end


class TrustedKey(Strict):
    name: str
    public_key: str
    allowed_hosts: list[str] | None = None


# ------------------------------------------------------------------ keys and signatures
def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def generate_key() -> tuple[str, str]:
    """(private, public), both base64 of the raw 32-byte keys."""
    k, s = Ed25519PrivateKey.generate(), serialization
    priv = k.private_bytes(s.Encoding.Raw, s.PrivateFormat.Raw, s.NoEncryption())
    pub = k.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)
    return _b64(priv), _b64(pub)


def sign(data: bytes, private_b64: str) -> str:
    return _b64(Ed25519PrivateKey.from_private_bytes(base64.b64decode(private_b64)).sign(data))


def sig_path(scope_path: Path) -> Path:
    return scope_path.with_name(scope_path.name + ".sig")


def trusted_keys(directory: Path = TRUSTED_DIR) -> list[TrustedKey]:
    return [TrustedKey(**yaml.safe_load(p.read_text())) for p in sorted(directory.glob("*.yaml"))]


def _verify(data: bytes, sig_b64: str, keys: list[TrustedKey]) -> TrustedKey | None:
    try:
        sig = base64.b64decode(sig_b64, validate=True)
    except ValueError:
        return None
    for k in keys:
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(k.public_key)).verify(sig, data)
            return k
        except (InvalidSignature, ValueError):
            continue
    return None


def scope_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_scope(path: Path, now: datetime | None = None, *, _trusted_dir: Path = TRUSTED_DIR) -> Scope:
    """The only way to get a Scope. Raises ScopeError with the reason if it can't be used."""
    path = Path(path)
    if not path.exists():
        raise ScopeError(f"Scope file not found: {path}")
    sp = sig_path(path)
    if not sp.exists():
        raise ScopeError(f"Scope file is not signed: {sp.name} is missing.")
    data = path.read_bytes()
    key = _verify(data, sp.read_text().strip(), trusted_keys(_trusted_dir))
    if key is None:
        raise ScopeError("Scope signature is invalid or was made with a key we don't trust. "
                         "Was the file changed after signing?")
    try:
        raw = yaml.safe_load(data)
        scope = Scope(**(raw if isinstance(raw, dict) else {}))
    except (yaml.YAMLError, ValidationError, TypeError) as e:
        raise ScopeError(f"Scope file is incomplete or malformed: {e}") from None
    if key.allowed_hosts is not None:
        hosts = {urlsplit(o).hostname for o in scope.origins}
        allowed = {h.strip("[]") for h in key.allowed_hosts}
        if not hosts <= allowed:
            raise ScopeError(f"The key {key.name!r} may only authorize {sorted(allowed)}, "
                             f"not {sorted(hosts - allowed)}.")
    now = now or datetime.now(UTC)
    if now < scope.window.start:
        raise ScopeError(f"The test window hasn't started yet (starts {scope.window.start.isoformat()}).")
    if now >= scope.window.end:
        raise ScopeError(f"The test window has ended (ended {scope.window.end.isoformat()}).")
    return scope


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("keygen")
    g.add_argument("--out", type=Path, required=True, help="where to write the private key (keep it out of the repo)")
    g.add_argument("--name", default="flinch-prod")
    s = sub.add_parser("sign")
    s.add_argument("scope", type=Path)
    s.add_argument("--key", type=Path, default=os.environ.get("FLINCH_SCOPE_SIGNING_KEY"))
    v = sub.add_parser("verify")
    v.add_argument("scope", type=Path)
    a = ap.parse_args()

    if a.cmd == "keygen":
        priv, pub = generate_key()
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(priv + "\n")
        a.out.chmod(0o600)
        print(f"Private key written to {a.out}. To trust it, save this as redteam/trusted_keys/{a.name}.yaml:\n")
        print(yaml.safe_dump({"name": a.name, "public_key": pub}, sort_keys=False))
    elif a.cmd == "sign":
        if not a.key:
            raise SystemExit("Pass --key or set FLINCH_SCOPE_SIGNING_KEY to the private key file.")
        sig_path(a.scope).write_text(sign(a.scope.read_bytes(), Path(a.key).read_text().strip()) + "\n")
        print(f"Signed. Wrote {sig_path(a.scope)}")
    elif a.cmd == "verify":
        try:
            scope = load_scope(a.scope)
        except ScopeError as e:
            raise SystemExit(f"Refused: {e}") from None
        print(f"Valid scope for {scope.customer}, authorized by {scope.authorized_by.name}, "
              f"until {scope.window.end.isoformat()}.")


if __name__ == "__main__":
    main()
