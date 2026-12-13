"""Rank hard negatives with phonemenal inside the generation worker."""

import re
from functools import lru_cache
from heapq import merge
from itertools import islice, product

from .phrases import contains_target, tokenize

MAX_AUTOMATIC_CANDIDATES = 20
MIN_SCORE = 0.60


class CandidateSearch:
    def __init__(self):
        # The Chara host also imports this module for the legacy local entry point.
        from phonemenal import fallback, homophones
        from phonemenal.core import get_dict, get_phonemes

        self.fallback = fallback
        self.homophones = homophones
        self.phones = get_phonemes
        self.lexicon = sorted(
            word for word in get_dict() if re.fullmatch(r"[a-z]+", word)
        )
        self.word_candidates = lru_cache(maxsize=None)(self._word_candidates)
        self.phonetic_key = lru_cache(maxsize=None)(fallback.phonetic_key)
        self.word_pronunciations = lru_cache(maxsize=None)(self._word_pronunciations)

    def _word_candidates(self, word):
        if self.phones(word):
            matches = self.homophones.find_similar(
                word,
                candidates=self.lexicon,
                min_score=MIN_SCORE,
                max_results=len(self.lexicon),
            )
            return [(hit["word"], hit["score"]) for hit in matches]
        key = self.phonetic_key(word)
        candidates = []
        for candidate in self.lexicon:
            if candidate != word:
                score = self.fallback.similarity(key, self.phonetic_key(candidate))
                if score >= MIN_SCORE:
                    candidates.append((candidate, score))
        return candidates

    def _word_pronunciations(self, word):
        phones = self.phones(word)
        if not phones:
            return [(f"<{word}>",)]
        return [tuple(phone.rstrip("012") for phone in variant) for variant in phones]

    def pronunciations(self, tokens):
        return {
            tuple(phone for word in variant for phone in word)
            for variant in product(*(self.word_pronunciations(word) for word in tokens))
        }

    def rank(self, target, forbidden, positive_pronunciations):
        options = [[(word, 1.0), *self.word_candidates(word)] for word in target]
        levels = sorted(
            {score for choices in options for _, score in choices}, reverse=True
        )
        for level in levels:
            bucket = []
            # Choose the first position with the minimum score to visit each combination once.
            for pivot in range(len(options)):
                choices = [
                    [
                        word
                        for word, score in variants
                        if (score > level and index != pivot)
                        or (score == level and index >= pivot)
                    ]
                    for index, variants in enumerate(options)
                ]
                for tokens in product(*choices):
                    if contains_target(tokens, forbidden):
                        continue
                    if self.pronunciations(tokens) & positive_pronunciations:
                        continue
                    phrase = " ".join(tokens)
                    whole_score = 0.0
                    if len(target) > 1:
                        whole_score = self.fallback.similarity(
                            self.phonetic_key(" ".join(target)),
                            self.fallback.phonetic_key(phrase),
                        )
                    bucket.append((-level, -whole_score, phrase))
            yield from sorted(bucket)


def _unique_ranked_phrases(rankings):
    seen = set()
    for _, _, phrase in merge(*rankings):
        if phrase not in seen:
            seen.add(phrase)
            yield phrase


def negative_candidates(
    target_phrases, custom_negative_phrases=None, *, limit=MAX_AUTOMATIC_CANDIDATES
):
    targets = _phrase_tokens(target_phrases, "target_phrases")
    if not targets or not all(targets):
        raise ValueError(
            "target_phrases must contain at least one phrase and no empty phrases"
        )
    targets = tuple(dict.fromkeys(targets))
    custom = _phrase_tokens(
        [] if custom_negative_phrases is None else custom_negative_phrases,
        "custom_negative_phrases",
    )
    search = CandidateSearch()
    positive_pronunciations = set().union(
        *(search.pronunciations(target) for target in targets)
    )
    rankings = (
        search.rank(target, targets, positive_pronunciations) for target in targets
    )
    automatic = islice(_unique_ranked_phrases(rankings), limit)
    phrases = list(zip(custom_negative_phrases or [], custom))
    phrases.extend((phrase, tokenize(phrase)) for phrase in automatic)
    return _merge_phrases(search, targets, positive_pronunciations, phrases)


def _phrase_tokens(phrases, label):
    if not isinstance(phrases, list) or any(
        not isinstance(phrase, str) for phrase in phrases
    ):
        raise ValueError(f"{label} must be a list of strings")
    return [tokenize(phrase) for phrase in phrases]


def _merge_phrases(search, targets, positive_pronunciations, phrases):
    seen = set(targets)
    pronunciations = set(positive_pronunciations)
    result = []
    for phrase, tokens in phrases:
        if not tokens or tokens in seen or contains_target(tokens, targets):
            continue
        variants = search.pronunciations(tokens)
        if variants & pronunciations:
            continue
        seen.add(tokens)
        pronunciations.update(variants)
        result.append(phrase.strip())
    return result


def generate_negative_texts(settings, resources, count):
    """Keep the legacy entry point on the same candidate search."""
    return negative_candidates(
        settings.target_variants, settings.custom_negative_phrases, limit=count
    )
