#!/usr/bin/env python3
"""Download and configure a fastText language-identification model.

Usage:
    python scripts/download_fasttext_model.py
    python scripts/download_fasttext_model.py --model bin --timeout 120
    python scripts/download_fasttext_model.py --verify --update-config config/default.yaml
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import re
import shutil
import sys
import tempfile
import urllib.parse
from pathlib import Path
from typing import Optional
from urllib.request import urlopen
from urllib.error import URLError

logger = logging.getLogger("download_fasttext_model")

MODELS = {
    "ftz": {
        "filename": "lid.176.ftz",
        "size_mb": 1,
        "max_bytes": 2 * 1024 * 1024,
        "sha256": "8f3472cfe8738a7b6099e8e999c3cbfae0dcd15696aac7d7738a8039db603e83",
        "url": "https://dl.fbaipublicfiles.com/fasttext/supervised-models/lid.176.ftz",
    },
    "bin": {
        "filename": "lid.176.bin",
        "size_mb": 126,
        "max_bytes": 140 * 1024 * 1024,
        "sha256": "7e69ec5451bc261cc7844e49e4792a85d7f09c06789ec800fc4a44aec362764e",
        "url": "https://dl.fbaipublicfiles.com/fasttext/supervised-models/lid.176.bin",
    },
}


class DownloadError(Exception):
    """Download violated transport, size or integrity constraints."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_file(
    url: str,
    dest: Path,
    timeout: int = 60,
    chunk_size: int = 8192,
    max_bytes: int = 140 * 1024 * 1024,
    expected_sha256: str | None = None,
) -> None:
    """Download to a bounded temporary file, verify, then atomically replace dest."""
    if urllib.parse.urlsplit(url).scheme.lower() != "https":
        raise DownloadError("Only HTTPS model downloads are allowed")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer")
    if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or not 1 <= chunk_size <= 1024 * 1024:
        raise ValueError("chunk_size must be between 1 and 1048576 bytes")
    if expected_sha256 is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
        raise ValueError("expected_sha256 must be a 64-character hexadecimal digest")
    logger.info("Downloading %s -> %s", url, dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=dest.name + ".", suffix=".tmp")
    digest = hashlib.sha256()
    try:
        with os.fdopen(fd, "wb") as out:
            with urlopen(url, timeout=timeout) as response:
                final_url = response.geturl() if hasattr(response, "geturl") else url
                if urllib.parse.urlsplit(final_url).scheme.lower() != "https":
                    raise DownloadError("Redirect to a non-HTTPS model URL was rejected")
                content_length = response.headers.get("Content-Length") if response.headers else None
                if content_length and content_length.isdigit() and int(content_length) > max_bytes:
                    raise DownloadError(f"Model exceeds {max_bytes} byte limit")
                total = 0
                next_log = 256 * 1024
                while True:
                    chunk = response.read(chunk_size)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise DownloadError(f"Model exceeds {max_bytes} byte limit")
                    out.write(chunk)
                    digest.update(chunk)
                    if total >= next_log:
                        logger.info("Downloaded %.2f MB", total / 1024 / 1024)
                        next_log = total + 256 * 1024
                if total == 0:
                    raise DownloadError("Downloaded model is empty")
                out.flush()
                os.fsync(out.fileno())
        if expected_sha256 is not None and digest.hexdigest() != expected_sha256.lower():
            raise DownloadError("Model SHA-256 mismatch; existing file was preserved")
        os.replace(tmp_name, dest)
    finally:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def verify_model(path: Path) -> None:
    """Try to load the downloaded model with fasttext."""
    try:
        import fasttext

        model = fasttext.load_model(str(path))
        labels, _ = model.predict("This is a test.")
        label = labels[0]
        if isinstance(label, bytes):
            label = label.decode("utf-8")
        logger.info("Verification OK: predicted language '%s'", label.replace("__label__", ""))
    except Exception as exc:
        logger.error("Verification failed: %s", exc)
        raise


def update_config(config_path: Path, model_path: Path) -> None:
    """Update the skeleton.language_model_path line in a YAML config file.

    The update is text-based so that environment-variable placeholders
    (e.g. ``${DEEPSEEK_API_KEY}``) are not resolved and written back to disk.
    """
    import re

    text = config_path.read_text(encoding="utf-8")
    pattern = re.compile(r"^(\s*language_model_path:\s*).*?$", re.MULTILINE)
    if pattern.search(text):
        new_text = pattern.sub(r"\1" + model_path.as_posix(), text)
    else:
        # Insert under skeleton section if not present.
        skeleton_pattern = re.compile(r"^(skeleton:.*?)(\n  [a-z_]+:)", re.MULTILINE | re.DOTALL)
        match = skeleton_pattern.search(text)
        if match:
            insert_pos = match.end(1) + 1
            new_text = (
                text[:insert_pos]
                + f"  language_model_path: {model_path.as_posix()}\n"
                + text[insert_pos:]
            )
        else:
            raise ValueError("Could not locate 'skeleton' section in config")
    fd, tmp_name = tempfile.mkstemp(dir=config_path.parent, prefix=config_path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(new_text)
            output.flush()
            os.fsync(output.fileno())
        shutil.copymode(config_path, tmp_name)
        os.replace(tmp_name, config_path)
    finally:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
    logger.info("Updated %s: language_model_path = %s", config_path, model_path)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Download a fastText language-identification model."
    )
    parser.add_argument(
        "--model",
        choices=["ftz", "bin"],
        default="ftz",
        help="Model variant to download (default: ftz, small and fast)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/cache"),
        help="Directory where the model will be saved",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=120,
        help="Download timeout in seconds",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Verify the downloaded model can be loaded by fasttext",
    )
    parser.add_argument(
        "--update-config",
        type=Path,
        default=None,
        help="Update a YAML config file to point to the downloaded model",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-download even if the file already exists",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    info = MODELS[args.model]
    dest = args.output_dir / info["filename"]

    if dest.exists() and not args.force:
        expected = info.get("sha256")
        try:
            if expected and _sha256_file(dest) != expected:
                logger.error("Existing model SHA-256 mismatch; use --force to re-download: %s", dest)
                return 1
        except OSError as exc:
            logger.error("Cannot verify existing model %s: %s", dest, exc)
            return 1
        logger.info("Model already exists at %s; use --force to re-download", dest)
    else:
        logger.info(
            "Downloading fastText language model '%s' (~%d MB)",
            info["filename"],
            info["size_mb"],
        )
        try:
            download_file(
                info["url"],
                dest,
                timeout=args.timeout,
                max_bytes=info["max_bytes"],
                expected_sha256=info.get("sha256"),
            )
        except (URLError, DownloadError, OSError) as exc:
            logger.error("Download failed: %s", exc)
            return 1

    if args.verify:
        try:
            verify_model(dest)
        except Exception:
            return 1

    if args.update_config:
        try:
            update_config(args.update_config, dest)
        except Exception as exc:
            logger.error("Failed to update config: %s", exc)
            return 1

    logger.info("Model ready at %s", dest)
    logger.info("To enable fastText language detection, make sure 'language_detection: true' in your config.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
