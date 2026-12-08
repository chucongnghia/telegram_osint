"""Shared local OCR evidence for collectors and durable watches."""
from .analyzer import analyze
from .image_ocr import LocalOCR, OCRError


def apply_ocr_record(rec: dict, path: str, *, engine=None) -> None:
    """Attach bounded local OCR evidence without replacing the original message."""
    pipeline = rec.setdefault("pipeline_status", {})
    try:
        result = (engine or LocalOCR()).recognize(path)
        if not isinstance(result, dict) or not isinstance(result.get("text"), str):
            raise OCRError("invalid_output", "OCR result must contain text.")
    except Exception as exc:
        code = exc.code if isinstance(exc, OCRError) else "ocr_error"
        rec["ocr"] = {"status": "error", "text": "", "words": [],
                      "provider": "tesseract", "error_code": code}
        pipeline["ocr_done"] = False
        pipeline["ocr_error"] = code
    else:
        # Keep full shared result provenance (version, languages, source hash,
        # preprocessing and limitations), not just a normalized text projection.
        rec["ocr"] = {**result, "status": "success", "error_code": None}
        rec["ocr_text"] = result["text"]
        pipeline.pop("ocr_error", None)
        pipeline["ocr_done"] = True       # an empty successful scan is still done
    rec["analysis"] = analyze(rec, ocr_text=rec.get("ocr_text", ""))

