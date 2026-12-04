"""Synthetic AST review fixture; never merge this experimental branch."""


def sample_process_local_hash(text: str) -> int:
    """A legitimate process-local hash used only as a positive AST control."""
    return hash(text)
