"""Worker-prepared artist derivations after durable track metadata admission."""
from collections import Counter
from copy import copy, deepcopy
from dataclasses import dataclass

from soundbox import engine, metadata
from .prepared_browser import registry_inputs


@dataclass(frozen=True)
class RegistryPresentation:
    registry: object
    unaliased: object
    context: object
    prepared: dict
    inputs: tuple
    rows: dict | None = None


def prepare_registry(library, origins, overrides, aliases, *, cleanup_enabled, previous=None,
                     titles=None, junk=None, previous_rows=None):
    """Detach display inputs on the worker; the GUI checks its original owners.

    This computes presentation only. The result contains no source, permission,
    native request or canonical publication capability.
    """
    # Only the presentation container is assigned here. registry_inputs detaches
    # changed scalar/origin/info inputs; GUI generation guards reject stale work.
    private = copy(library)
    private.metadata_cleanup_enabled = cleanup_enabled
    bases, trusted, prepared = registry_inputs(private, deepcopy(origins), overrides,
                                              previous.prepared if previous is not None else None)
    inputs = (frozenset(Counter(bases).items()), frozenset(Counter(trusted).items()),
              frozenset(aliases.items()), cleanup_enabled)
    if previous is not None and inputs == previous.inputs:
        return RegistryPresentation(previous.registry, previous.unaliased, private.metadata_context, prepared, inputs)
    registry = metadata.build_registry(bases, trusted, aliases, cleanup_enabled=cleanup_enabled)
    unaliased = (metadata.build_registry(bases, trusted, cleanup_enabled=cleanup_enabled)
                 if aliases and private.source_kind == 'rekordbox-db' else registry)
    rows = None
    if titles is not None and (previous is None or not metadata.registry_context_equal(previous.registry, registry)):
        # A global lookup change can affect any song. Derive every base row on
        # this worker and publish only actual differences under the GUI owner
        # guard. Pending fields, live grids and artwork stay with their owners.
        baseline = previous_rows or {}
        rows = {}
        for identity, track in private.tracks_by_id.items():
            row = engine.track_row(track, overrides, titles, registry=registry, junk=junk,
                                   cleanup=cleanup_enabled, library=private)
            if baseline.get(identity) != row:
                rows[identity] = row
    return RegistryPresentation(registry, unaliased, private.metadata_context, prepared, inputs, rows)
