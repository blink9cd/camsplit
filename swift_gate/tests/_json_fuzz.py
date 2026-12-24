"""JSON-shaped Hypothesis inputs for the two parsers of SwiftPM's JSON output.

Arbitrary text is almost never a JSON object, so a property fed ``st.text()`` exercises
only ``json.loads``'s error path and never the parser behind it. These strategies give
the parsers something to parse: any JSON value (:data:`JSON_VALUES`), and a captured
fixture with one value somewhere inside it replaced (:func:`mutated`), which keeps every
other key the parser asks for in place.
"""

from __future__ import annotations

import copy

from hypothesis import strategies as st

#: How deep and wide a generated JSON value may grow; small, since only its shape matters.
_MAX_LEAVES = 12
_MAX_ITEMS = 4
_MAX_TEXT = 12

#: Every JSON scalar, non-finite floats included: ``json.dumps`` writes them and
#: ``json.loads`` reads them back, so a parser meets them in a hostile export.
JSON_SCALARS = (
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats()
    | st.text(max_size=_MAX_TEXT)
)
#: Any JSON value: a scalar, or lists and objects of them, nested.
JSON_VALUES = st.recursive(
    JSON_SCALARS,
    lambda inner: (
        st.lists(inner, max_size=_MAX_ITEMS)
        | st.dictionaries(st.text(max_size=_MAX_TEXT), inner, max_size=_MAX_ITEMS)
    ),
    max_leaves=_MAX_LEAVES,
)


Container = dict[str, object] | list[object]


def _step(draw: st.DrawFn, node: Container) -> Container | None:
    """Descend from *node* into a drawn child container, or replace a drawn child.

    Returns the child to walk into next, or None once a value has been replaced.
    """
    if isinstance(node, dict):
        name = draw(st.sampled_from(sorted(node)))
        child = node[name]
        if isinstance(child, (dict, list)) and child and draw(st.booleans()):
            return child
        node[name] = draw(JSON_VALUES)
        return None
    index = draw(st.integers(min_value=0, max_value=len(node) - 1))
    item = node[index]
    if isinstance(item, (dict, list)) and item and draw(st.booleans()):
        return item
    node[index] = draw(JSON_VALUES)
    return None


@st.composite
def mutated(draw: st.DrawFn, original: dict[str, object]) -> dict[str, object]:
    """A deep copy of *original* with one value, at a drawn depth, replaced by any JSON.

    The walk starts at the top object, which must not be empty, and at each container
    either descends into a non-empty child container or replaces a child and stops.
    """
    data = copy.deepcopy(original)
    node: Container | None = data
    while node is not None:
        node = _step(draw, node)
    return data
