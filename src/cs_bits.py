"""Hold many small pictures in little memory: packed eight pixels to a byte, made on read.

Pure numpy, no I/O. The clock reader keeps a stroke map and an ink mask for every crop of
a tape, two crops for each second of it; as boolean arrays they cost a byte a pixel, and
packed an eighth of that. `Lazy` is a read-only sequence whose items are made when read,
so a list of shifted masks, or of OCR pictures, never exists whole.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import overload

import numpy as np


def pack(picture: np.ndarray) -> np.ndarray:
    """A boolean picture's pixels, eight to a byte, row by row."""
    return np.packbits(np.asarray(picture, bool), axis=None)


def unpack(packed: np.ndarray, shape: tuple[int, ...]) -> np.ndarray:
    """The boolean picture of `shape` that `pack` packed."""
    size = int(np.prod(shape))
    return np.unpackbits(packed, count=size).astype(bool).reshape(shape)


class Lazy(Sequence[np.ndarray]):
    """A sequence of `length` arrays, item i made by `make(i)` each time it is read."""

    def __init__(self, length: int, make: Callable[[int], np.ndarray]) -> None:
        """Hold the length and the maker; nothing is made until an item is read."""
        self._length = length
        self._make = make

    def __len__(self) -> int:
        """How many items the sequence holds."""
        return self._length

    @overload
    def __getitem__(self, index: int) -> np.ndarray: ...

    @overload
    def __getitem__(self, index: slice) -> list[np.ndarray]: ...

    def __getitem__(self, index: int | slice) -> np.ndarray | list[np.ndarray]:
        """Item `index` made now, or a list of the items a slice names.

        An index past either end raises IndexError, which also ends iteration.
        """
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(self._length))]
        if not -self._length <= index < self._length:
            raise IndexError(f"index {index} out of range for {self._length} items")
        return self._make(index % self._length)


def packed_stack(pictures: Iterable[np.ndarray]) -> Lazy:
    """Same-shape boolean pictures kept packed, read back one at a time as they were."""
    packed: list[np.ndarray] = []
    shape: tuple[int, ...] = ()
    for picture in pictures:
        shape = picture.shape
        packed.append(pack(picture))
    return Lazy(len(packed), lambda i: unpack(packed[i], shape))
