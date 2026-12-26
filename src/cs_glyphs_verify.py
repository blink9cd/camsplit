"""Cluster purity and bootstrap-anchor verification for cs_glyphs templates.

Pure: no I/O. Separates training validation, purity filtering, and retrain-drift checks
from cs_glyphs' geometry and decoding core so retrained models cannot drift away from
Tesseract-verified bootstrap templates.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:  # pragma: no cover - typing-only import avoids circular runtime load
    import cs_bootstrap
    import cs_glyphs

#: Majority label share required to accept a k-means cluster as a template.
CLUSTER_MIN_PURITY = 0.70
#: Minimum cosine similarity between a retrained template and its bootstrap label's
#: best template to accept the retrained model.
ANCHOR_SIM_MIN = 0.75
#: Minimum share of bootstrap-correct inked cells a retrained model must still match.
BOOTSTRAP_AGREE_MIN = 0.98
_BLANK = " "
_UNIT_EPS = 1e-6


def check_training(
    cells: Sequence[np.ndarray],
    labels: Sequence[str],
    positions: Sequence[tuple[int, int]],
) -> None:
    """Reject empty, mismatched, or multi-character training inputs."""
    if not cells:
        raise ValueError("no cells to train on")
    if not len(cells) == len(labels) == len(positions):
        raise ValueError("cells, labels, and positions differ in length")
    if any(len(label) != 1 for label in labels):
        raise ValueError("each label is one character, a space for blank")


def allowed_classes(
    labels: Sequence[str],
    positions: Sequence[tuple[int, int]],
    char_class: Callable[[str], str],
    min_share: float,
) -> dict[tuple[int, int], frozenset[str]]:
    """Per position, the character classes reaching at least `min_share` of its labels."""
    seen: dict[tuple[int, int], Counter[str]] = {}
    for label, position in zip(labels, positions, strict=True):
        seen.setdefault(position, Counter())[char_class(label)] += 1
    return {
        position: frozenset(
            c for c, n in counts.items() if n >= min_share * counts.total()
        )
        for position, counts in seen.items()
    }


def named_clusters(
    vectors: np.ndarray,
    labels: np.ndarray,
    centroids: np.ndarray,
    min_members: int,
    min_purity: float = CLUSTER_MIN_PURITY,
) -> tuple[np.ndarray, tuple[str, ...]]:
    """Keep clusters with enough members and majority purity, named by majority label."""
    assigned = np.argmax(vectors @ centroids.T, axis=1)
    kept: list[int] = []
    names: list[str] = []
    for k in range(len(centroids)):
        members = labels[assigned == k]
        if len(members) < min_members:
            continue
        values, counts = np.unique(members, return_counts=True)
        best = int(np.argmax(counts))
        if int(counts[best]) < min_purity * len(members):
            continue
        names.append(str(values[best]))
        kept.append(k)
    return centroids[kept], tuple(names)


def templates_anchored(
    candidate: cs_glyphs.GlyphModel,
    boot_model: cs_glyphs.GlyphModel,
    min_sim: float = ANCHOR_SIM_MIN,
) -> bool:
    """Whether every template in `candidate` stays anchored to its label in `boot_model`.

    Each candidate template must name a label present in `boot_model`, correlate with at
    least one bootstrap template of that same label by at least `min_sim`, and correlate
    strictly better with its own label than with any other label in `boot_model`.
    """
    if (
        len(candidate.labels) == 0
        or len(boot_model.labels) == 0
        or candidate.shape != boot_model.shape
    ):
        return False
    boot_labels = set(boot_model.labels)
    sims = candidate.templates @ boot_model.templates.T
    for i, label in enumerate(candidate.labels):
        if label not in boot_labels:
            return False
        same_best = -np.inf
        other_best = -np.inf
        for j, b_label in enumerate(boot_model.labels):
            score = float(sims[i, j])
            if b_label == label:
                same_best = max(same_best, score)
            else:
                other_best = max(other_best, score)
        if same_best < min_sim or same_best <= other_best:
            return False
    return True


def _fit_unit(cell: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """Fit `cell` to `shape` and return a zero-mean unit vector."""
    rows, cols = shape
    out = np.zeros(shape, np.float32)
    part = np.asarray(cell, np.float32)[:rows, :cols]
    out[: part.shape[0], : part.shape[1]] = part
    vec = out.ravel()
    centered = vec - float(vec.mean())
    return centered / (float(np.linalg.norm(centered)) + _UNIT_EPS)


def _best_label(model: cs_glyphs.GlyphModel, cell: np.ndarray) -> str | None:
    """The highest-correlating template label in `model`, or None when empty."""
    if len(model.labels) == 0:
        return None
    scores = model.templates @ _fit_unit(cell, model.shape)
    return model.labels[int(np.argmax(scores))]


def bootstrap_verified(
    candidate: cs_glyphs.GlyphModel,
    boot_model: cs_glyphs.GlyphModel,
    cells: Sequence[np.ndarray],
    labels: Sequence[str],
    positions: Sequence[tuple[int, int]],
    min_agree: float = BOOTSTRAP_AGREE_MIN,
) -> bool:
    """Whether `candidate` preserves accuracy on bootstrap-verified inked cells.

    Only inked bootstrap cells whose label exists in `boot_model` and that `boot_model`
    itself classifies correctly are checked; `candidate` must match at least `min_agree`
    of them.
    """
    boot_labels = set(boot_model.labels)
    checked = 0
    matched = 0
    for cell, label, _pos in zip(cells, labels, positions, strict=True):
        if label == _BLANK or label not in boot_labels:
            continue
        if _best_label(boot_model, cell) != label:
            continue
        checked += 1
        if _best_label(candidate, cell) == label:
            matched += 1
    if checked == 0:
        return True
    return matched >= min_agree * checked


def retrain_anchored(
    boot_labeled: cs_bootstrap.TrainingSet,
    again: cs_bootstrap.TrainingSet,
    model: cs_glyphs.GlyphModel,
    boot_model: cs_glyphs.GlyphModel,
) -> cs_glyphs.GlyphModel | None:
    """Train a bootstrap-anchored model from `again`, or return None to keep `model`."""
    import cs_bootstrap as _cs_bootstrap
    import cs_glyphs as _cs_glyphs

    if not again.labels:
        return None
    counts = Counter(ch for ch in again.labels if ch != _BLANK)
    confirmed = {ch for ch, n in counts.items() if n >= _cs_bootstrap.MIN_LABELS}
    if set(model.labels) - confirmed:
        return None
    anchored = _cs_bootstrap.combine_training(boot_labeled, again)
    new = _cs_glyphs.train(anchored.cells, anchored.labels, anchored.positions)
    if set(model.labels) - set(new.labels):
        return None
    if not templates_anchored(new, boot_model):
        return None
    if not bootstrap_verified(
        new, boot_model, boot_labeled.cells, boot_labeled.labels, boot_labeled.positions
    ):
        return None
    return new
