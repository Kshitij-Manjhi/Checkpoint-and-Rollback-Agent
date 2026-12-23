"""Lightweight structural writing checks (no dictionary-based spellchecking).

These checks look for obvious formatting patterns such as consecutive repeated
words and repeated punctuation. They do not judge vocabulary or treat unfamiliar
words, names, or technical terms as errors.
"""
from __future__ import annotations
import re
from dataclasses import dataclass

TOKEN_RE = re.compile(r"\b[\w'-]+\b", re.UNICODE)

@dataclass
class WritingIssue:
    code: str
    message: str
    text: str = ""
    suggestion: str = ""


def _body_lines(text: str) -> list[str]:
    lines = []
    for line in text.splitlines():
        line = re.sub(r"^\s{0,3}#{1,6}\s+", "", line.strip())
        line = re.sub(r"^\s*[-*+]\s+", "", line)
        if not line or line.startswith("```") or line.startswith("http://") or line.startswith("https://"):
            continue
        lines.append(line)
    return lines



def _normalize_sentence(sentence: str) -> str:
    """Normalize a sentence for exact duplicate detection without a dictionary."""
    value = sentence.casefold().strip()
    value = value.strip('"\'`*_> ')
    value = re.sub(r"[^\w\s']+", " ", value, flags=re.UNICODE)
    return re.sub(r"\s+", " ", value).strip()

def _near_duplicate_sentence(first: str, second: str) -> bool:
    """Conservative lexical heuristic for sentences that repeat the same detail."""
    first_tokens = re.findall(r"[\w']+", _normalize_sentence(first), flags=re.UNICODE)
    second_tokens = re.findall(r"[\w']+", _normalize_sentence(second), flags=re.UNICODE)
    if min(len(first_tokens), len(second_tokens)) < 8:
        return False
    length_ratio = min(len(first_tokens), len(second_tokens)) / max(len(first_tokens), len(second_tokens))
    if length_ratio < 0.4:
        return False
    first_set, second_set = set(first_tokens), set(second_tokens)
    overlap_ratio = len(first_set & second_set) / max(1, min(len(first_set), len(second_set)))
    def ngrams(tokens, size=5):
        return {tuple(tokens[i:i + size]) for i in range(max(0, len(tokens) - size + 1))}
    shared_five_word_phrase = bool(ngrams(first_tokens) & ngrams(second_tokens))
    return (overlap_ratio >= 0.68 and len(first_set & second_set) >= 5) or (
        shared_five_word_phrase and length_ratio >= 0.4
    )


def _sentence_spans(text: str):
    """Yield (start, end, sentence, line_number) spans for plain-text sentences."""
    # This intentionally uses lightweight punctuation splitting, not a linguistic
    # parser. It is sufficient for exact repeated-sentence detection in drafts.
    pattern = re.compile(r"[^.!?\n]+[.!?]?")
    for match in pattern.finditer(text):
        raw = match.group(0)
        sentence = raw.strip()
        if not sentence:
            continue
        line_start = text.rfind("\n", 0, match.start()) + 1
        line_number = text.count("\n", 0, match.start()) + 1
        line_prefix = text[line_start:match.start()].strip()
        if line_prefix.startswith("#") or line_prefix.startswith("```"):
            continue
        if sentence.startswith(("#", "```", "http://", "https://")):
            continue
        # Avoid flagging headings, short labels, or repeated rhetorical fragments.
        if len(TOKEN_RE.findall(sentence)) < 5:
            continue
        left_trim = len(raw) - len(raw.lstrip())
        right_trim = len(raw.rstrip())
        yield match.start() + left_trim, match.start() + right_trim, sentence, line_number

def remove_later_duplicate_sentence(text: str, target_sentence: str) -> tuple[str, bool]:
    """Remove only the later occurrence of a duplicated sentence, preserving the first."""
    target_norm = _normalize_sentence(target_sentence)
    if not target_norm:
        return text, False
    spans = list(_sentence_spans(text))
    matching = [span for span in spans if _normalize_sentence(span[2]) == target_norm]
    # The issue's claim is the later occurrence. For exact duplicates it appears
    # more than once; for a near-duplicate paraphrase it appears only once.
    if not matching:
        return text, False
    start, end, _, _ = matching[-1]
    # Remove adjacent horizontal whitespace, but retain paragraph boundaries.
    while start > 0 and text[start - 1] in " \t":
        start -= 1
    while end < len(text) and text[end] in " \t":
        end += 1
    revised = text[:start] + text[end:]
    revised = re.sub(r"[ \t]{2,}", " ", revised)
    revised = re.sub(r"\n{3,}", "\n\n", revised)
    return revised.strip(), True


def check_writing_quality(text: str, use_dictionary: bool = False) -> list[WritingIssue]:
    """Return simple structural warnings; spelling and dictionary checks are disabled.

    ``use_dictionary`` is retained as an ignored compatibility argument for
    callers from earlier versions. No dictionary package is loaded or required.
    """
    del use_dictionary
    issues: list[WritingIssue] = []
    lines = _body_lines(text)
    if not lines:
        return issues

    for line in lines:
        if re.search(r"[!?.,]{2,}", line):
            issues.append(WritingIssue("MALFORMED_PUNCTUATION", "Repeated punctuation may indicate a malformed sentence.", line[:180]))
        if re.search(r"\b([A-Za-z]+)(?:\s+\1\b)", line, flags=re.IGNORECASE):
            issues.append(WritingIssue("REPEATED_WORD", "A word is repeated consecutively; check for a typing error.", line[:180]))
        stripped = line.strip()
        if re.match(r"^(and|but|because|although|which|that)\b", stripped, flags=re.IGNORECASE) and len(TOKEN_RE.findall(stripped)) > 4:
            issues.append(WritingIssue("POSSIBLE_SENTENCE_FRAGMENT", "This line starts with a conjunction or dependent word and may be a sentence fragment; check the surrounding context.", line[:180]))

    # Detect exact duplicates and conservative near-duplicates across the draft.
    # Exact normalization catches casing/punctuation changes; a lexical-overlap
    # heuristic catches obvious paraphrases such as repeating the same weapon fact.
    sentence_entries = list(_sentence_spans(text))
    reported_later_sentences: set[str] = set()
    for index, (_, _, sentence, line_number) in enumerate(sentence_entries):
        normalized = _normalize_sentence(sentence)
        for _, _, earlier_sentence, first_line in sentence_entries[:index]:
            exact_duplicate = normalized == _normalize_sentence(earlier_sentence)
            near_duplicate = not exact_duplicate and _near_duplicate_sentence(earlier_sentence, sentence)
            if exact_duplicate or near_duplicate:
                # One finding per later sentence even if it resembles multiple earlier ones.
                key = f"{line_number}:{normalized}"
                if key not in reported_later_sentences:
                    description = "repeats" if exact_duplicate else "substantially overlaps with"
                    later_label = "repeated on line" if exact_duplicate else "overlapping sentence on line"
                    issues.append(WritingIssue(
                        "DUPLICATE_SENTENCE",
                        f"This sentence {description} an earlier sentence (first occurrence on line {first_line}; {later_label} {line_number}). Remove the later sentence unless the repetition is intentional.",
                        sentence,
                        "Remove the later duplicate or redundant sentence while preserving the earlier occurrence.",
                    ))
                    reported_later_sentences.add(key)
                break

    unique = {}
    for issue in issues:
        unique[(issue.code, issue.text, issue.suggestion)] = issue
    return list(unique.values())
