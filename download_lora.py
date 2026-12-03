"""
LoRA download utility for entrypoint.sh and handler.py.
Atomic write (temp file → rename) prevents corrupted cache entries.
"""

import hashlib
import json
import os
import re
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import logging

logger = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)

LORA_DIR = "/ComfyUI/models/loras"
GITHUB_API = "https://api.github.com"
GITHUB_RELEASE_URL = re.compile(
    r"^https://github\.com/([\w.-]+)/([\w.-]+)/releases/download/([^?#]+)/([^/?#]+)$"
)


def _github_open(url, token, accept):
    """GET a GitHub API URL with the token.
    The token is an unredirected header: asset downloads redirect to another
    host, which must not receive it.
    """
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "lora-downloader"})
    req.add_unredirected_header("Authorization", f"Bearer {token}")
    return urllib.request.urlopen(req, timeout=60)


def download_github_asset(url, dest_path, token):
    """Download a release asset (works for private repositories).
    Returns False if url is not a GitHub release download URL.
    """
    match = GITHUB_RELEASE_URL.match(url)
    if not match:
        return False
    owner, repo, tag, name = match.groups()
    tag = urllib.parse.quote(urllib.parse.unquote(tag), safe="")
    name = urllib.parse.unquote(name)

    api_url = f"{GITHUB_API}/repos/{owner}/{repo}/releases/tags/{tag}"
    try:
        with _github_open(api_url, token, "application/vnd.github+json") as resp:
            assets = json.load(resp).get("assets", [])
    except urllib.error.HTTPError as e:
        raise RuntimeError(
            f"GitHub release lookup failed (HTTP {e.code}). "
            "Check the URL and that GITHUB_TOKEN can read this repository."
        ) from e

    asset = next((a for a in assets if a.get("name") == name), None)
    if asset is None:
        raise RuntimeError(f"Asset not found in GitHub release: {name}")

    asset_url = f"{GITHUB_API}/repos/{owner}/{repo}/releases/assets/{int(asset['id'])}"
    with _github_open(asset_url, token, "application/octet-stream") as resp:
        with open(dest_path, "wb") as f:
            shutil.copyfileobj(resp, f)
        expected = asset.get("size")
        if expected is not None and os.path.getsize(dest_path) != expected:
            raise RuntimeError(f"Incomplete download from GitHub: {name}")
    return True


def lora_filename(url):
    """Generate cache filename from URL (SHA256 first 16 chars)."""
    url_hash = hashlib.sha256(url.encode()).hexdigest()[:16]
    return f"{url_hash}.safetensors"


def download_lora(url, dest_dir=LORA_DIR):
    """Download LoRA. Skip if cached.
    Write to temp file then rename to prevent corrupted cache.
    Returns: filename (relative to dest_dir)
    """
    filename = lora_filename(url)
    dest_path = os.path.join(dest_dir, filename)

    if os.path.exists(dest_path):
        logger.info(f"LoRA cached: {filename}")
        return filename

    os.makedirs(dest_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=dest_dir, suffix=".tmp")
    os.close(fd)
    try:
        logger.info(f"Downloading LoRA: {url}")
        token = os.environ.get("GITHUB_TOKEN")
        if not (token and download_github_asset(url, tmp_path, token)):
            urllib.request.urlretrieve(url, tmp_path)
        shutil.move(tmp_path, dest_path)
        logger.info(f"LoRA ready: {filename}")
        return filename
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def download_default():
    """Download default LoRA from lora.json."""
    config_path = "/lora.json"
    if not os.path.exists(config_path):
        logger.info("No lora.json found, skipping default LoRA")
        return

    with open(config_path) as f:
        config = json.load(f)

    url = config.get("default_url", "")
    if not url:
        logger.info("No default_url in lora.json, skipping")
        return

    filename = download_lora(url)
    default_link = os.path.join(LORA_DIR, "default.safetensors")
    if os.path.islink(default_link) or os.path.exists(default_link):
        os.remove(default_link)
    os.symlink(filename, default_link)
    logger.info(f"Default LoRA linked: default.safetensors -> {filename}")


if __name__ == "__main__":
    download_default()
