from __future__ import annotations

from typing import Dict, List, Tuple
import io
import os
import re

try:
    from pypdf import PdfReader  # type: ignore
except Exception:
    PdfReader = None  # type: ignore

try:
    from PIL import Image  # type: ignore
except Exception:
    Image = None  # type: ignore

try:
    import pytesseract  # type: ignore
except Exception:
    pytesseract = None  # type: ignore

_STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "if", "then", "than", "so", "because",
    "as", "of", "to", "in", "on", "for", "with", "at", "by", "from", "into",
    "about", "over", "after", "before", "between", "during", "without", "within",
    "is", "are", "was", "were", "be", "been", "being", "it", "this", "that", "these",
    "those", "we", "you", "they", "he", "she", "i", "me", "my", "our", "your",
    "their", "its", "not", "no", "yes", "can", "could", "should", "would", "may",
    "might", "will", "just", "also", "more", "most", "some", "any", "all", "each",
    "other", "such", "very", "there", "here", "when", "where", "which",
    "who", "whom", "what", "why", "how", "up", "down", "out", "off", "again",
}


def _read_pdf_pages(reader: "PdfReader", max_pages: int, max_chars: int) -> Tuple[List[str], int]:
    pages = reader.pages or []
    texts: List[str] = []
    total_chars = 0
    for page in pages[: max(1, max_pages)]:
        try:
            page_text = page.extract_text() or ""
        except Exception:
            page_text = ""
        if page_text:
            texts.append(page_text)
            total_chars += len(page_text)
        if total_chars >= max_chars:
            break
    if total_chars > max_chars and texts:
        joined = "\n".join(texts)
        joined = joined[:max_chars]
        texts = [joined]
    return texts, len(pages)


def _normalize_text(text: str) -> str:
    if not text:
        return ""
    # fix common hyphenation line breaks
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    text = text.replace("\r", "\n")
    text = re.sub(r"\n+", "\n", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _extract_lines(raw: str, max_lines: int = 200) -> List[str]:
    lines: List[str] = []
    for line in raw.splitlines():
        clean = re.sub(r"\s+", " ", line).strip()
        if len(clean) < 3:
            continue
        lines.append(clean)
        if len(lines) >= max_lines:
            break
    return lines


def _is_heading(line: str) -> bool:
    if not line:
        return False
    if len(line) < 3 or len(line) > 80:
        return False
    words = line.split()
    if len(words) > 10:
        return False
    if line.endswith(":"):
        return True
    if line.isupper() and len(line) >= 4:
        return True
    if re.match(r"^\d+[\).]?\s+\w+", line):
        return True
    title_words = sum(1 for w in words if w[:1].isupper())
    if title_words >= max(2, int(len(words) * 0.6)):
        return True
    return False


def _extract_headings(lines: List[str], max_headings: int = 12) -> List[str]:
    headings: List[str] = []
    seen: set = set()
    for line in lines:
        if not _is_heading(line):
            continue
        key = line.lower()
        if key in seen:
            continue
        seen.add(key)
        headings.append(line)
        if len(headings) >= max_headings:
            break
    return headings


def _split_sentences(text: str, max_sentences: int = 80) -> List[str]:
    if not text:
        return []
    raw = re.split(r"(?<=[.!?])\s+", text.strip())
    out: List[str] = []
    for s in raw:
        s = re.sub(r"\s+", " ", s).strip()
        if len(s) < 3:
            continue
        out.append(s)
        if len(out) >= max_sentences:
            break
    return out


def _word_counts(text: str) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for token in re.findall(r"[A-Za-z][A-Za-z0-9_-]{1,}", text.lower()):
        if token in _STOPWORDS:
            continue
        counts[token] = counts.get(token, 0) + 1
    return counts


def _word_scores(text: str) -> Dict[str, float]:
    counts = _word_counts(text)
    if not counts:
        return {}
    max_count = max(counts.values())
    return {k: v / max_count for k, v in counts.items()}


def _score_sentences(sentences: List[str], word_scores: Dict[str, float]) -> List[Tuple[int, float]]:
    scored: List[Tuple[int, float]] = []
    total = max(1, len(sentences))
    for idx, sent in enumerate(sentences):
        score = 0.0
        for token in re.findall(r"[A-Za-z][A-Za-z0-9_-]{1,}", sent.lower()):
            score += word_scores.get(token, 0.0)
        position_boost = 0.2 * (1.0 - (idx / total))
        length = len(sent)
        if length > 260:
            score *= 0.7
        elif length > 200:
            score *= 0.85
        scored.append((idx, score + position_boost))
    return scored


def _select_top_sentences(sentences: List[str], scores: List[Tuple[int, float]], limit: int) -> List[str]:
    if not sentences:
        return []
    if len(sentences) <= limit:
        return sentences
    ranked = sorted(scores, key=lambda x: x[1], reverse=True)[:limit]
    ordered_idx = sorted(idx for idx, _ in ranked)
    return [sentences[i] for i in ordered_idx]


def _extract_ocr_text(
    reader: "PdfReader",
    max_pages: int,
    max_images: int,
    max_chars: int,
) -> str:
    if Image is None or pytesseract is None:
        return ""
    texts: List[str] = []
    total_chars = 0
    pages = reader.pages or []
    for page in pages[: max(1, max_pages)]:
        images = getattr(page, "images", None)
        if not images:
            continue
        count = 0
        for img in images:
            if count >= max_images:
                break
            data = getattr(img, "data", None)
            if not data:
                continue
            try:
                pil_img = Image.open(io.BytesIO(data))
                if pil_img.mode not in ("RGB", "L"):
                    pil_img = pil_img.convert("RGB")
                text = pytesseract.image_to_string(pil_img) or ""
            except Exception:
                text = ""
            if text:
                texts.append(text)
                total_chars += len(text)
            count += 1
            if total_chars >= max_chars:
                break
        if total_chars >= max_chars:
            break
    combined = "\n".join(texts)
    if len(combined) > max_chars:
        combined = combined[:max_chars]
    return combined


def summarize_pdf(
    path: str,
    max_pages: int = 6,
    max_chars: int = 12000,
    max_sentences: int = 6,
    max_highlights: int = 6,
    max_keywords: int = 10,
    ocr_enabled: bool = False,
    ocr_max_pages: int = 2,
    ocr_max_images: int = 2,
    ocr_min_text_chars: int = 200,
) -> Dict[str, object]:
    if not path or not os.path.exists(path):
        return {"success": False, "error": f"PDF not found: {path}"}
    if PdfReader is None:
        return {"success": False, "error": "PDF parser unavailable (install pypdf)."}

    reader = PdfReader(path)
    pages, page_count = _read_pdf_pages(reader, max_pages=max_pages, max_chars=max_chars)
    raw_text = "\n".join(pages)
    cleaned = _normalize_text(raw_text)
    ocr_used = False

    if (not cleaned or len(cleaned) < ocr_min_text_chars) and ocr_enabled:
        ocr_text = _extract_ocr_text(
            reader,
            max_pages=ocr_max_pages,
            max_images=ocr_max_images,
            max_chars=max_chars,
        )
        ocr_text = _normalize_text(ocr_text)
        if ocr_text:
            cleaned = ocr_text
            ocr_used = True

    if not cleaned:
        return {"success": False, "error": "No extractable text found in PDF."}

    lines = _extract_lines(raw_text)
    headings = _extract_headings(lines)

    sentences = _split_sentences(cleaned, max_sentences=120)
    if not sentences:
        return {"success": False, "error": "Unable to segment PDF text."}

    scores = _word_scores(cleaned)
    sentence_scores = _score_sentences(sentences, scores)
    summary_sentences = _select_top_sentences(sentences, sentence_scores, max_sentences)

    summary = " ".join(summary_sentences).strip()
    if len(summary) > 3000:
        summary = summary[:3000].rstrip() + "..."

    highlight_sentences = []
    if sentences:
        ranked = sorted(sentence_scores, key=lambda x: x[1], reverse=True)
        for idx, _score in ranked:
            sentence = sentences[idx]
            if sentence in summary_sentences:
                continue
            highlight_sentences.append(sentence)
            if len(highlight_sentences) >= max_highlights:
                break

    counts = _word_counts(cleaned)
    keywords = [k for k, _ in sorted(counts.items(), key=lambda x: x[1], reverse=True)[:max_keywords]]

    return {
        "success": True,
        "summary": summary,
        "highlights": highlight_sentences,
        "keywords": keywords,
        "headings": headings,
        "page_count": page_count,
        "chars": len(cleaned),
        "ocr_used": ocr_used,
    }


def analyze_pdfs(
    paths: List[str],
    max_pages: int = 6,
    max_chars: int = 12000,
    max_sentences: int = 6,
    max_highlights: int = 6,
    max_keywords: int = 10,
    ocr_enabled: bool = False,
    ocr_max_pages: int = 2,
    ocr_max_images: int = 2,
    ocr_min_text_chars: int = 200,
) -> Tuple[List[Dict[str, object]], Dict[str, str]]:
    results: List[Dict[str, object]] = []
    errors: Dict[str, str] = {}
    for path in paths:
        res = summarize_pdf(
            path,
            max_pages=max_pages,
            max_chars=max_chars,
            max_sentences=max_sentences,
            max_highlights=max_highlights,
            max_keywords=max_keywords,
            ocr_enabled=ocr_enabled,
            ocr_max_pages=ocr_max_pages,
            ocr_max_images=ocr_max_images,
            ocr_min_text_chars=ocr_min_text_chars,
        )
        if res.get("success"):
            res["file"] = path
            results.append(res)
        else:
            errors[path] = str(res.get("error", "Failed to analyze PDF."))
    return results, errors
