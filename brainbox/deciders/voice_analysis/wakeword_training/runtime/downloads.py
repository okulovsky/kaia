"""Streaming resource downloads with bounded retries and persistent partial files."""

import os
import re
import time
from pathlib import Path

import requests

from .hf_auth import download_headers


def download_http(url, partial, label, attempts=5):
    partial = Path(partial)
    for attempt in range(attempts):
        offset = partial.stat().st_size if partial.exists() else 0
        headers = {**download_headers(url), "Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        try:
            with requests.get(url, headers=headers, stream=True, timeout=(15, 120)) as response:
                if response.status_code == 416:
                    match = re.fullmatch(r"bytes \*/(\d+)", response.headers.get("Content-Range", ""))
                    if match and offset > 0 and offset == int(match[1]):
                        return
                response.raise_for_status()
                if response.status_code not in (200, 206):
                    raise ValueError("unexpected resource download status: " + str(response.status_code))
                if response.headers.get("Content-Encoding", "identity").lower() not in ("identity", ""):
                    raise ValueError("compressed transfer cannot be safely resumed")
                total = None
                if response.status_code == 206:
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
                    if not match or int(match[1]) != offset or not offset <= int(match[2]) < int(match[3]):
                        raise ValueError("invalid HTTP range for " + label)
                    total = int(match[3])
                    length = response.headers.get("Content-Length")
                    if length is not None and int(length) != int(match[2]) - offset + 1:
                        raise ValueError("invalid HTTP range length for " + label)
                elif response.headers.get("Content-Length") is not None:
                    total = int(response.headers["Content-Length"])
                append = response.status_code == 206 and offset > 0
                if offset and not append:
                    print(f"{label}: server ignored Range; restarting the download.", flush=True)
                print(f"Downloading {label}: {offset if append else 0} bytes already saved.", flush=True)
                with partial.open("ab" if append else "wb") as output:
                    for chunk in response.iter_content(1024 * 1024):
                        if total is not None and output.tell() + len(chunk) > total:
                            raise ValueError("resource download exceeds declared length: " + label)
                        output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                size = partial.stat().st_size
                if not size or (total is not None and size < total):
                    raise requests.exceptions.ChunkedEncodingError("resource response ended before the full download: " + label)
                return
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as error:
            size = partial.stat().st_size if partial.exists() else 0
            if attempt + 1 == attempts:
                raise RuntimeError(
                    f"Download failed for {label} after {attempts} attempts; {size} bytes remain in {partial.name}. "
                    "Repeat Install to resume."
                ) from error
            delay = min(2 ** (attempt + 1), 30)
            print(f"{label}: connection interrupted; {size} bytes saved. Retry {attempt + 2}/{attempts} in {delay}s.", flush=True)
            time.sleep(delay)
