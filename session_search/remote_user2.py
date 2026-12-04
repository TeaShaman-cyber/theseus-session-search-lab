"""MaxSim encoder facade: pinned tokenizer, remote inference, no local weights."""

from .local_semantic import RECIPE, require
from .local_user2 import FILES, verify_tokenizer_files
from .user2_windows import WINDOW_RECIPE, plan_stream_document


def load_tokenizer(path):
    path = verify_tokenizer_files(path)
    require({p.name for p in path.iterdir()} == set(FILES), "TOKENIZER_FILE_ROSTER")
    import transformers
    import tokenizers

    require(
        (transformers.__version__, tokenizers.__version__) == ("4.57.1", "0.22.1"),
        "TOKENIZER_RUNTIME_MISMATCH",
    )
    return transformers.AutoTokenizer.from_pretrained(
        str(path), local_files_only=True, trust_remote_code=False
    )


class RemoteUser2Encoder:
    """The operator independently verifies token coverage; cloud executes the model."""

    def __init__(self, client, tokenizer):
        self.client = client
        self.tokenizer = tokenizer

    def encode(self, texts, *, query):
        return self.client.execute(
            {
                "recipe": RECIPE,
                "kind": "query" if query else "document",
                "texts": texts,
            }
        )["vectors"]

    def encode_window_stream(self, text):
        plan = plan_stream_document(self.tokenizer, text)
        result = self.client.execute(
            {
                "recipe": WINDOW_RECIPE,
                "kind": "document",
                "texts": [text],
            }
        )
        require(result["token_count"] == plan[-1].end, "WINDOW_TOKEN_COUNT")
        return WINDOW_RECIPE, iter(result["windows"])
