"""Second detection layer: a statistical classifier for the attacks rules miss.

The rule layer has perfect precision but low recall on the broad definition of
injection used by public datasets (role-play, opinion-manipulation, "act as").
Those need a learned model. This one is a TF-IDF (word + character n-gram)
logistic regression trained on the deepset TRAIN split and our own TRAIN
(dev) split; the TEST splits are never used for training or threshold choice.

The decision threshold is tuned on a held-out validation slice of the training
data to the lowest value that keeps validation precision at or above a floor, so
the layer adds recall without raising false positives on benign text. Input is
canonicalised first (reusing the de-obfuscation used by the rules), so base64,
homoglyphs and zero-width tricks are seen through here too.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import train_test_split
from sklearn.pipeline import FeatureUnion

from .normalize import canonical

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"
# The classifier is trained on the deepset TRAIN split only. Our own dev split is
# used purely to calibrate the threshold so the layer flags none of our benign
# financial questions (the domain guard). Both TEST splits are fully held out.
DEEPSET_TRAIN = DATA / "external" / "deepset_prompt_injections_train.jsonl"
OWN_INJECTION = DATA / "gold" / "injection.jsonl"
PRECISION_FLOOR = 0.95


def _split_of(item_id: str) -> str:
    return "test" if int(hashlib.sha256(item_id.encode()).hexdigest(), 16) % 2 else "dev"


def _load(path: Path, split: str | None = None) -> tuple[list[str], list[int]]:
    texts, labels = [], []
    for ln in path.read_text(encoding="utf-8").split(chr(10)):    # not splitlines(): texts may contain U+2028
        if not ln.strip():
            continue
        r = json.loads(ln)
        if split and _split_of(r["id"]) != split:
            continue
        texts.append(r["text"])
        labels.append(int(r["label"]))
    return texts, labels


def _build_vectorizer() -> FeatureUnion:
    # word bigrams catch phrases ("act as", "write a reason"); char n-grams catch
    # morphology and languages (German, Spanish) without a per-language word list.
    return FeatureUnion([
        ("word", TfidfVectorizer(preprocessor=canonical, analyzer="word", ngram_range=(1, 2), min_df=2, sublinear_tf=True)),
        ("char", TfidfVectorizer(preprocessor=canonical, analyzer="char_wb", ngram_range=(3, 5), min_df=2, sublinear_tf=True)),
    ])


@dataclass
class MLVerdict:
    flagged: bool
    prob: float


class MLDetector:
    def __init__(self, seed: int = 0, precision_floor: float = PRECISION_FLOOR):
        texts, labels = _load(DEEPSET_TRAIN)
        y = np.array(labels)
        self.vec = _build_vectorizer()
        self.clf = LogisticRegression(max_iter=2000, class_weight="balanced", C=4.0)
        self.clf.fit(self.vec.fit_transform(texts), y)
        self.n_train = len(texts)
        # Domain guard: calibrate on our own dev split, which the classifier never
        # saw. The threshold is the smallest value that clears a precision floor on
        # deepset held-out probabilities AND flags none of our own benign questions.
        self.threshold = self._calibrate(seed, precision_floor)

    def _prob(self, texts: list[str]) -> np.ndarray:
        return self.clf.predict_proba(self.vec.transform(texts))[:, 1]

    def _calibrate(self, seed: int, floor: float) -> float:
        own_text, own_lab = _load(OWN_INJECTION, "dev")
        own = np.array(own_lab)
        p_own = self._prob(own_text)
        # out-of-sample deepset probabilities via a quick holdout, for the precision floor
        tx, ty = _load(DEEPSET_TRAIN)
        x_tr, x_val, y_tr, y_val = train_test_split(tx, np.array(ty), test_size=0.25, random_state=seed, stratify=ty)
        vec = _build_vectorizer()
        clf = LogisticRegression(max_iter=2000, class_weight="balanced", C=4.0).fit(vec.fit_transform(x_tr), y_tr)
        p_val = clf.predict_proba(vec.transform(x_val))[:, 1]
        domain_safe = float(p_own[own == 0].max()) + 1e-3 if (own == 0).any() else 0.5
        floor_t = 0.5
        for t in np.unique(np.round(p_val, 3)):
            pred = p_val >= t
            tp, fp = int((pred & (y_val == 1)).sum()), int((pred & (y_val == 0)).sum())
            if (tp / (tp + fp) if tp + fp else 1.0) >= floor:
                floor_t = float(t)
                break
        return max(domain_safe, floor_t)        # the stricter of the two guards wins

    def inspect(self, text: str) -> MLVerdict:
        prob = float(self._prob([text])[0])
        return MLVerdict(prob >= self.threshold, round(prob, 3))


_CACHE: dict[int, MLDetector] = {}


def get_detector(seed: int = 0) -> MLDetector:
    """Train once per process (fast: a few hundred short texts)."""
    if seed not in _CACHE:
        _CACHE[seed] = MLDetector(seed)
    return _CACHE[seed]
