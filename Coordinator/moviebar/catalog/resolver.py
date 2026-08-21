"""Model source resolution: HF repo / GitHub URL / local folder (design doc §8.1, §8.4).

★ Security (§19.2): HTTPS-only downloads, redirect tracking stops on host change,
private-IP destinations are rejected when direct URLs are allowed.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "MovieBar"
MODEL_STORE_DIR = APP_SUPPORT_DIR / "models" / "store"

SourceType = Literal["hf_repo", "hf_cache", "github", "local_folder", "direct_url"]

GITHUB_REPO_RE = re.compile(r"^https://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/?$")
GITHUB_FILE_RE = re.compile(r"^https://(github\.com/.+/releases/download/|raw\.githubusercontent\.com/)")
HF_URL_RE = re.compile(r"^https://huggingface\.co/(?P<repo_id>[^/]+/[^/]+)/?$")


class SsrfBlockedError(Exception):
    pass


def is_private_ip(host: str) -> bool:
    try:
        addrs = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return True  # fail closed
    for family, _, _, _, sockaddr in addrs:
        ip = ipaddress.ip_address(sockaddr[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return True
    return False


def assert_public_https_host(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise SsrfBlockedError(f"only https URLs are allowed: {url}")
    if is_private_ip(parsed.hostname or ""):
        raise SsrfBlockedError(f"refusing to reach a private/internal address: {parsed.hostname}")


@dataclass
class ResolvedSource:
    source: SourceType
    identifier: str  # hf repo id, github url, or local path
    revision: str | None = None
    is_runtime_candidate: bool = False


def classify_input(user_input: str) -> ResolvedSource:
    """§8.1/§8.1 GitHub disambiguation: repo root -> ask if it's a runtime; file link -> model."""
    if user_input.startswith("/") or user_input.startswith("~"):
        return ResolvedSource(source="local_folder", identifier=user_input)

    if HF_URL_RE.match(user_input):
        repo_id = HF_URL_RE.match(user_input).group("repo_id")
        return ResolvedSource(source="hf_repo", identifier=repo_id)

    if "/" in user_input and not user_input.startswith("http") and user_input.count("/") == 1:
        return ResolvedSource(source="hf_repo", identifier=user_input)

    if GITHUB_FILE_RE.match(user_input):
        return ResolvedSource(source="direct_url", identifier=user_input)

    m = GITHUB_REPO_RE.match(user_input)
    if m:
        return ResolvedSource(source="github", identifier=user_input, is_runtime_candidate=True)

    if user_input.startswith("https://"):
        return ResolvedSource(source="direct_url", identifier=user_input)

    raise ValueError(f"could not classify model source: {user_input!r}")


def normalized_model_id(source: SourceType, real_path_or_repo: str, revision: str = "") -> str:
    """<source>:<sha256(real_path or hf_repo_id+revision)[:16]> (design doc §8.4)."""
    basis = f"{real_path_or_repo}:{revision}"
    digest = hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]
    return f"{source}:{digest}"


def download_hf_repo(repo_id: str, *, revision: str | None = None) -> Path:
    from huggingface_hub import snapshot_download

    target = MODEL_STORE_DIR / normalized_model_id("hf_repo", repo_id, revision or "")
    target.mkdir(parents=True, exist_ok=True)
    snapshot_download(repo_id, revision=revision, local_dir=str(target))
    return target


def is_github_runtime_candidate(local_clone_or_url_probe: Path) -> bool:
    """True if the repo root looks like a Python package (pyproject.toml/setup.py) — a
    runtime, not model weights (design doc §8.1)."""
    return (local_clone_or_url_probe / "pyproject.toml").exists() or (local_clone_or_url_probe / "setup.py").exists()
