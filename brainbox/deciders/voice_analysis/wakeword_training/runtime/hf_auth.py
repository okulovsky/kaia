"""Runtime authentication for direct Hugging Face downloads."""

import os
from urllib.parse import urlsplit


def download_headers(url):
    source = urlsplit(url)
    token = os.environ.get("HF_TOKEN")
    if token and source.scheme == "https" and source.hostname == "huggingface.co":
        return {"Authorization": "Bearer " + token}
    return {}
