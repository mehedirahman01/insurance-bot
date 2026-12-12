"""Downloads the pinned ONNX files of multilingual-e5-small into a folder, for the Docker image."""

import hashlib
import sys
import urllib.request
from pathlib import Path

BASE = ("https://huggingface.co/intfloat/multilingual-e5-small/resolve/"
        "614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx/")
SHA256 = {
    "model.onnx": "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665",
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
}

if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    for name, expected in SHA256.items():
        urllib.request.urlretrieve(BASE + name, folder / name)
        with open(folder / name, "rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != expected:
                sys.exit(f"{name} does not match its checksum; the image was not built.")
