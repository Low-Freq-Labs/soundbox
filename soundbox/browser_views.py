"""Disposable browser projections over prepared display rows, never write proofs.

The desktop publishes a complete inventory after source/curation changes. A view
visit only selects a retained projection; native catalogs are indexed once here.
"""
from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterator, MutableMapping
from collections.abc import Mapping, Sequence
from bisect import bisect_left
from dataclasses import dataclass, field
from array import array
import sys

from . import smart_playlist_order
from .browser_rows import RowStore


def row_identity(row):
    occurrence = row.get('_native_occurrence')
    if occurrence is not None:
        return occurrence
    pin = row.get('_native_membership')
    if isinstance(pin, dict):
        return ('native-membership', pin.get('source'), pin.get('library_id'), pin.get('playlist_id'),
                pin.get('playlist_uuid'), pin.get('ID'), pin.get('UUID'), pin.get('ContentID'), pin.get('track_uuid'))
    return ('track', row.get('id'))


def object_positions(rows):
    result: dict[int, int | tuple[int, ...]] = {}
    duplicates: dict[int, list[int]] = {}
    for index, row in enumerate(rows):
        key = id(row)
        previous = result.get(key)
        if isinstance(previous, int):
            duplicates.setdefault(key, [previous]).append(index)
        else:
            result[key] = index
    for key, values in duplicates.items():
        result[key] = tuple(values)
    return result


class ProjectedPositions(Mapping):
    """Look up retained identities through compact result offsets."""
    def __init__(self, baseline, offsets, reverse=None):
        self.baseline, self.offsets, self.reverse = baseline, offsets, reverse

    def _position(self, offset):
        if self.reverse is not None:
            if not 0 <= offset < len(self.reverse):
                return None
            position = self.reverse[offset]
            return position if position >= 0 else None
        position = bisect_left(self.offsets, offset)
        return position if position < len(self.offsets) and self.offsets[position] == offset else None

    def __getitem__(self, key):
        value = self.baseline[key]
        if isinstance(value, tuple):
            positions = sorted(position for offset in value if (position := self._position(offset)) is not None)
            if not positions:
                raise KeyError(key)
            return positions[0] if len(positions) == 1 else tuple(positions)
        position = self._position(value)
        if position is None:
            raise KeyError(key)
        return position

    def __iter__(self):
        return (key for key in self.baseline if key in self)

    def __len__(self):
        return sum(1 for _key in self)


class ProjectedRows(Sequence):
    """A query retains offsets, rather than copying every row and identity map."""
    def __init__(self, projection, offsets, *, sorted_rows=False):
        self.baseline = projection.rows
        self.offsets = offsets
        reverse = None
        if sorted_rows:
            reverse = array('i', [-1]) * len(projection.rows)
            if not _fill_compact_reverse(reverse, offsets):
                for index, offset in enumerate(offsets):
                    reverse[offset] = index
        self.seats = ProjectedPositions(projection.seats, offsets, reverse)
        self.objects = ProjectedPositions(projection.objects, offsets, reverse)

    def __len__(self):
        return len(self.offsets)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self.baseline[offset] for offset in self.offsets[index]]
        return self.baseline[self.offsets[index]]

    def __iter__(self):
        return (self.baseline[offset] for offset in self.offsets)

    def position_of_base(self, offset):
        return self.seats._position(offset)


def _fill_compact_reverse(reverse, offsets):
    """Fill large validated offsets in C; retain ordinary array mapping values.

    The desktop prepares NumPy before interaction and the query worker already
    uses it. A lightweight engine/CLI caller never imports it here. Unsupported
    inputs retain the original indexing, negative-offset and error semantics.
    The round trip also detects repeated offsets, whose last-wins behavior is
    deliberately left to the original sequential assignment.
    """
    numpy = sys.modules.get('numpy')
    if (numpy is None or type(offsets) is not array or offsets.typecode != 'I'
            or offsets.itemsize != 4 or reverse.itemsize != 4
            or not 10_000 <= len(offsets) <= 2**31):
        return False
    selected = numpy.frombuffer(offsets, dtype=numpy.uint32)
    if int(selected.max()) >= len(reverse):
        return False
    positions = numpy.arange(len(offsets), dtype=numpy.int32)
    packed = numpy.frombuffer(reverse, dtype=numpy.int32)
    packed[selected] = positions
    return bool(numpy.array_equal(packed[selected], positions))


class OccurrenceRow(MutableMapping):
    """Share musical cells while retaining a distinct authored occurrence."""
    __slots__ = ('base', 'overlay')

    def __init__(self, base, membership, occurrence=None):
        self.base = base
        self.overlay = {'_native_membership': membership}
        if occurrence is not None:
            self.overlay['_native_occurrence'] = occurrence

    def __getitem__(self, key):
        return self.overlay[key] if key in self.overlay else self.base[key]

    def __setitem__(self, key, value):
        if key in ('_native_membership', '_native_occurrence'):
            self.overlay[key] = value
        else:
            self.base[key] = value

    def __delitem__(self, key):
        self[key]
        if key in self.overlay:
            del self.overlay[key]
        else:
            del self.base[key]

    def __iter__(self) -> Iterator:
        yield from (key for key in self.base if key not in self.overlay)
        yield from self.overlay

    def __len__(self):
        return len(self.base) + sum(key not in self.base for key in self.overlay)

    def get(self, key, default=None):
        return self.overlay.get(key, default) if key in self.overlay else self.base.get(key, default)


@dataclass(eq=False)
class ViewProjection:
    rows: list
    positions: dict = field(init=False)
    seats: dict = field(init=False)
    objects: dict = field(init=False)
    filtered: dict = field(default_factory=dict)
    filtered_positions: dict = field(default_factory=dict)
    filtered_objects: dict = field(default_factory=dict)
    revision: int = 0
    complete: bool = False
    native_playlist_id: str | None = None
    duplicate_positions: dict = field(init=False)
    _order_ids: tuple = field(init=False, repr=False)

    def __post_init__(self):
        self.positions = {}
        self.seats = {}
        duplicates: dict[str, list[int]] = {}
        authored = []
        for index, row in enumerate(self.rows):
            identity = row['id']
            authored.append(identity)
            if identity in self.positions:
                duplicates.setdefault(identity, [self.positions[identity]]).append(index)
            else:
                self.positions[identity] = index
            self.seats[row_identity(row)] = index
        self.duplicate_positions = {identity: tuple(values) for identity, values in duplicates.items()}
        self.objects = object_positions(self.rows)
        self._order_ids = tuple(authored)

    def invalidate_queries(self):
        """Discard the result and both position maps as one revision."""
        self.revision += 1
        self.filtered.clear()
        self.filtered_positions.clear()
        self.filtered_objects.clear()

    @property
    def order_ids(self):
        """Captured authored order; valid only with this owned row projection."""
        return self._order_ids


def _same_rows(projection, rows):
    return len(projection.rows) == len(rows) and all(
        left is right for left, right in zip(projection.rows, rows))


class BrowserViews:
    """One source-generation display inventory with bounded query retention."""
    def __init__(self, library, generation, rows, collection_ids, custom, *, sort_keys, recency=None,
                 occurrence_aliases=None, previous=None, updates=None):
        # Synchronous presentation owner only. Re-derive all ordering and
        # membership decisions before publishing any changes to shared cells.
        if previous is not None and rows.keys() != previous.rows_by_id.keys():
            previous = None
        self.row_store = previous.row_store if previous else RowStore(rows)
        replacement = None
        if previous and updates is None:
            replacement = self.row_store.prepare_replace(rows)

        rows = self.row_store.rows
        self.library = library
        self.generation = generation
        self.signature = None
        self.rows_by_id = rows
        collection = [rows[identity] for identity in collection_ids]
        self.collection = (previous.collection if previous and
                           _same_rows(previous.collection, collection) else ViewProjection(collection))
        self.custom = {}
        for name, keys in custom.items():
            selected = [rows[key] for key in keys if key in rows]
            prior = previous.custom.get(name) if previous else None
            self.custom[name] = prior if prior and _same_rows(prior, selected) else ViewProjection(selected)
        self.native = {}
        self.paths: dict[str, ViewProjection] = {}
        self.native_paths = {}
        nodes: dict[str, dict | None] = {}
        for node in library.source_playlist_catalog.get('nodes', ()):
            if isinstance(node, dict) and type(node.get('ID')) is str:
                identity = node['ID']
                # Ambiguous/minimal observations remain browseable. They cannot
                # supply an authored native occurrence's exact identity.
                nodes[identity] = None if identity in nodes else node
        aliases = {track.native_id: track.track_id for track in library.tracks_by_id.values()}
        members = defaultdict(list)
        incomplete_memberships = set()
        member_catalog_complete = True
        for member in library.source_playlist_catalog.get('members', ()):
            if not isinstance(member, dict) or type(member.get('PlaylistID')) is not str:
                member_catalog_complete = False
                continue
            playlist_id = member['PlaylistID']
            if type(member.get('rb_local_deleted')) is not int:
                incomplete_memberships.add(playlist_id)
            elif member['rb_local_deleted'] == 0:
                if (type(member.get('TrackNo')) is not int or member['TrackNo'] < 1
                        or type(member.get('ContentID')) is not str or not member['ContentID']):
                    incomplete_memberships.add(playlist_id)
                else:
                    members[playlist_id].append(member)
        occurrence_aliases = occurrence_aliases or {}
        for playlist in library.playlists:
            prior = previous.native.get(playlist.pid) if previous else None
            node = nodes.get(playlist.pid)
            tracks = library.resolve(playlist)
            attribute = node.get('Attribute') if node else None
            if type(attribute) is int and attribute == 4:
                tracks.sort(key=lambda track: sort_keys[track.track_id])
            selected = [rows[track.track_id] for track in tracks if track.track_id in rows]
            if (library.source_kind == 'rekordbox-db' and node
                    and type(attribute) is int and attribute == 0
                    and type(node.get('UUID')) is str and node['UUID']
                    and type(library.source_library_id) is str and library.source_library_id
                    and member_catalog_complete
                    and playlist.pid not in incomplete_memberships):
                # Most tracks appear once. Only allocate a FIFO when a second
                # occurrence needs to wait behind the first authored slot.
                first = {}
                repeats: defaultdict[str, deque[dict]] = defaultdict(deque)
                for member in sorted(members[playlist.pid], key=lambda row: row['TrackNo']):
                    identity = aliases.get(member['ContentID'], member['ContentID'])
                    if type(identity) is str:
                        if identity in first:
                            repeats[identity].append(member)
                        else:
                            first[identity] = member
                occurrences = []
                for row in selected:
                    member = first.pop(row['id'], None)
                    if member is None:
                        choices = repeats.get(row['id'])
                        if not choices:
                            occurrences.append(row)
                            continue
                        member = choices.popleft()
                    track = library.tracks_by_id.get(row['id'])
                    if (not all(type(member.get(key)) is str and member[key]
                                for key in ('ID', 'UUID', 'PlaylistID', 'ContentID'))
                            or track is None or type(track.source_uuid) is not str or not track.source_uuid
                            or track.native_id != member['ContentID']):
                        # Consume this slot even when its UUID is unavailable;
                        # a later duplicate cannot lend its pin to this row.
                        occurrences.append(row)
                        continue
                    pin = dict(source=str(library.source), library_id=library.source_library_id,
                               playlist_id=playlist.pid, playlist_uuid=node['UUID'], ID=member['ID'],
                               UUID=member['UUID'], PlaylistID=member['PlaylistID'],
                               ContentID=member['ContentID'], track_uuid=track.source_uuid)
                    identity = ('native-membership', pin['source'], pin['library_id'], pin['playlist_id'],
                                pin['playlist_uuid'], pin['ID'], pin['UUID'], pin['ContentID'], pin['track_uuid'])
                    alias = occurrence_aliases.get(identity)
                    index = len(occurrences)
                    old = prior.rows[index] if prior and index < len(prior.rows) else None
                    if (isinstance(old, OccurrenceRow) and old.base is row
                            and old.get('_native_membership') == pin
                            and old.get('_native_occurrence') == alias):
                        occurrences.append(old)
                    else:
                        occurrences.append(OccurrenceRow(row, pin, alias))
                selected = occurrences
            selected = smart_playlist_order.order_rows(selected, library, playlist.pid, recency)
            projection = prior if prior and _same_rows(prior, selected) else ViewProjection(selected)
            projection.native_playlist_id = playlist.pid
            self.native[playlist.pid] = projection
            self.native_paths[playlist.pid] = playlist.display_path
            self.paths.setdefault(playlist.display_path, projection)
        complete = all((track := library.tracks_by_id.get(identity)) is not None
                       and track.track_id == identity for identity in rows)
        if previous:
            if replacement is not None:
                self.row_store.replace(replacement)
                previous.invalidate_queries()
            else:
                changed = self.row_store.patch_changed(updates)
                if changed:
                    previous.invalidate_queries(changed)
        for projection in (self.collection, *self.custom.values(), *self.native.values()):
            projection.complete = complete

    def playlist(self, path, identity=None):
        return self.native[identity] if self.native_paths.get(identity) == path else self.paths.get(path)

    def invalidate_queries(self, changed=None):
        for projection in (self.collection, *self.custom.values(), *self.native.values()):
            if changed is not None and projection.positions.keys().isdisjoint(changed):
                continue
            projection.invalidate_queries()

    def patch_rows(self, updates):
        """Keep authored occurrences and update only detached musical cells."""
        self.row_store.patch(updates)
        if updates:
            # One changed song costs one lookup per playlist. For batches,
            # keep the existing sweep instead of testing each song per list.
            self.invalidate_queries(updates.keys() if len(updates) == 1 else None)


@dataclass
class PreparedViews:
    views: BrowserViews | None
    inputs: dict
    collection_sort_keys: dict
    signature: str | None
    updates: dict
    retained_views: BrowserViews | None = None
    replacement: object | None = None

    def publish_rows(self):
        """Consume prepared cells after the caller's source/generation guard.

        The caller still owns library/generation assignment, query reindexing
        and Artists publication from detached preparation inputs. Return old
        scalar data so its potentially large retirement stays off the GUI.
        """
        if self.replacement is None:
            return None
        retained = self.retained_views
        if retained is None or retained.signature != self.signature:
            raise ValueError('Prepared rows lost their exact retained browser organization')
        previous = retained.row_store.replace(self.replacement)
        self.replacement = None
        retained.invalidate_queries()
        return previous


def prepare_views(library, generation, rows, tracks, custom, *, previous_inputs=None,
                  landed_cache=None, recency=None, occurrence_aliases=None,
                  retained_signature=None, updates=None, capture_signature=False,
                  retained_views=None, synchronous_previous=None):
    """Prepare pure display inputs on the caller's owned preparation lane."""
    from .paths import file_landed_time
    previous_inputs = previous_inputs or {}
    landed_cache = landed_cache or {}
    inputs = {}
    sort_keys = {}
    for track in tracks:
        scalar = (track.added_ts, track.name, track.location_uri)
        before = previous_inputs.get(track.track_id)
        if before is not None and before[0] == scalar:
            key = before[1]
        else:
            landed = track.added_ts
            if not landed:
                path = str(track.path)
                landed = landed_cache.get(path)
                if landed is None:
                    landed = file_landed_time(path)
            key = (-landed, track.name.casefold())
        inputs[track.track_id] = scalar, key
        sort_keys[track.track_id] = key
    ordered = sorted(tracks, key=lambda track: (sort_keys[track.track_id][0], track.name.lower()))
    ordered.sort(key=lambda track: sort_keys[track.track_id])
    collection_ids = [track.track_id for track in ordered]
    positions = {identity: index for index, identity in enumerate(library.tracks_by_id)}
    collection_sort_keys = {
        track.track_id: (*sort_keys[track.track_id], track.name.lower(), positions[track.track_id])
        for track in tracks}
    signature = None
    if capture_signature:
        from .browser_structure import structure_signature
        signature = structure_signature(library, custom, collection_ids=collection_ids,
            sort_keys=sort_keys, recency=recency, occurrence_aliases=occurrence_aliases)
    replacement = None
    reused = None
    if (signature is not None and signature == retained_signature
            and retained_views is not None and retained_views.signature == signature):
        # Read no live display cells or authored occurrence graph. Only this
        # retained store's immutable ID inventory participates in preparation.
        replacement = retained_views.row_store.prepare_replace(rows)
        reused = retained_views
        views = None
    elif signature is not None and signature == retained_signature and updates is not None:
        views = None
    else:
        views = BrowserViews(library, generation, rows, collection_ids, custom,
                             sort_keys=sort_keys, recency=recency, occurrence_aliases=occurrence_aliases,
                             previous=synchronous_previous if not capture_signature else None, updates=updates)
        views.signature = signature
    if capture_signature:
        after = structure_signature(library, custom, collection_ids=collection_ids,
            sort_keys=sort_keys, recency=recency, occurrence_aliases=occurrence_aliases)
        if signature != after:
            from .browser_structure import BrowserStructureChanged
            raise BrowserStructureChanged('Browser organization changed during preparation')
    return PreparedViews(views, inputs, collection_sort_keys, signature,
                         dict(updates or {}), reused, replacement)
