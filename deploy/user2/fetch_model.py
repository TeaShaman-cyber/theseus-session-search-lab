"""Fetch only the public pinned USER2 files, verify the existing model contract."""

from pathlib import Path
from urllib.request import urlretrieve
from session_search.local_user2 import FILES, verify_model

REVISION = "23f65b34cf7632032061f5cc66c14714e6d4cee4"


def main():
    model = Path("/app/model")
    model.mkdir()
    for name in (*FILES, "model.safetensors"):
        urlretrieve(
            f"https://huggingface.co/deepvk/USER2-small/resolve/{REVISION}/{name}",
            model / name,
        )
    verify_model(model)


if __name__ == "__main__":
    main()
