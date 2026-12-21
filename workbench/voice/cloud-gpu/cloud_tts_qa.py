"""Kaggle-only QA child. Isolate CTranslate2/CUDA failures from the WAV archive."""
import json
from pathlib import Path
import sys


def evaluate(tasks, rows, output, model, check):
    from speech_review import lora_audit
    for row in rows:
        task = tasks[row["line_id"]]
        body = dict(text=task.get("expected", task["text"]), expectedReading=task["text"], numberKana=True)
        try:
            qa = check(output / row["filename"], body, model)
            yield row["filename"], lora_audit(qa, "kaggle")
        except Exception:
            continue  # Missing decisions return to the CPU queue.


if __name__ == "__main__":
    import torch  # preload Kaggle's CUDA libraries before CTranslate2
    from speech_qa_checks import check_audio, whisper_model
    root = Path(__file__).parent
    request = json.loads((root / "request.json").read_text("utf8"))
    model = whisper_model("cuda", root / "models", model=request["model"])
    rank, count = map(int, sys.argv[1:])
    with (root / f"results-{rank}.jsonl").open("w", encoding="utf8") as stream:
        for result in evaluate(request["tasks"], request["rows"][rank::count],
                               Path(request["output"]), model, check_audio):
            print(json.dumps(result, allow_nan=False), file=stream, flush=True)
