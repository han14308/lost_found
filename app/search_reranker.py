"""Local F1 Qwen3 reranker using the pinned evaluation snapshot."""
import os
from pathlib import Path
from threading import Lock

from matching.app import embeddings

REVISION = "e61197ed45024b0ed8a2d74b80b4d909f1255473"
TASK = ("Determine whether the document could describe the same lost item as the query. "
        "Consider item type and stated attributes. Distinguish conflicting details from missing details.")
PREFIX = ('<|im_start|>system\nJudge whether the Document meets the requirements based on the Query and '
          'the Instruct provided. Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n')
SUFFIX = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
MAX_LENGTH = 512

model_lock = Lock()
reranker = None


def text_pair_fields(name, color="", notes=""):
    lines = [f"물품명: {name}"]
    if color and embeddings.label_key(color) not in embeddings.UNKNOWN_VALUES:
        lines.append(f"색상: {color}")
    if notes:
        lines.append(f"특이사항: {notes}")
    return "\n".join(lines)


class LocalReranker:
    def __init__(self):
        configured = os.getenv("SEARCH_RERANKER_PATH")
        if not configured:
            raise ValueError("SEARCH_RERANKER_PATH is required")
        path = Path(configured).resolve(strict=True)
        if path.name != REVISION or not (path / "model.safetensors").is_file():
            raise ValueError("Expected the pinned local Qwen3 reranker safetensors snapshot")
        self.batch_size = int(os.getenv("SEARCH_RERANKER_BATCH_SIZE", "32"))
        if self.batch_size < 1:
            raise ValueError("Reranker batch size must be positive")

        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        device = os.getenv("SEARCH_RERANKER_DEVICE", "auto")
        self.device = torch.device(("cuda" if torch.cuda.is_available() else "cpu") if device == "auto" else device)
        dtype = torch.float16 if self.device.type == "cuda" else torch.float32
        self.tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, trust_remote_code=False,
                                                        padding_side="left")
        self.model = AutoModelForCausalLM.from_pretrained(
            path, local_files_only=True, trust_remote_code=False, use_safetensors=True, dtype=dtype,
        ).to(self.device).eval()
        if self.model.config.model_type != "qwen3":
            raise ValueError("Expected the Qwen3 reranker")
        self.prefix = self.tokenizer.encode(PREFIX, add_special_tokens=False)
        self.suffix = self.tokenizer.encode(SUFFIX, add_special_tokens=False)
        self.yes, self.no = self.tokenizer.convert_tokens_to_ids(["yes", "no"])

    def score(self, pairs):
        scores = []
        with self.torch.inference_mode():
            for start in range(0, len(pairs), self.batch_size):
                texts = [f"<Instruct>: {TASK}\n<Query>: {query}\n<Document>: {document}"
                         for query, document in pairs[start:start + self.batch_size]]
                tokens = self.tokenizer(
                    texts, add_special_tokens=False, truncation=True, return_attention_mask=False,
                    max_length=MAX_LENGTH - len(self.prefix) - len(self.suffix))
                sequences = [self.prefix + ids + self.suffix for ids in tokens["input_ids"]]
                inputs = self.tokenizer.pad({"input_ids": sequences}, padding=True, return_tensors="pt").to(self.device)
                last = self.model(**inputs, use_cache=False, logits_to_keep=1, return_dict=True).logits[:, -1]
                scores.extend((last[:, self.yes].float() - last[:, self.no].float()).cpu().tolist())
        return scores


def score_pairs(pairs):
    global reranker
    with model_lock:
        if reranker is None:
            reranker = LocalReranker()
        return reranker.score(pairs)
