"""Prepare compatible large browser refreshes without rebuilding on a visit."""
from __future__ import annotations

from .browser_preparation import BrowserPreparation, BrowserPreparationScope


class BrowserRefresh:
    def __init__(self, window):
        self.window = window
        self.preparation = BrowserPreparation(window)
        self.debt = None

    @property
    def pending(self):
        return self.preparation.pending

    def owes(self):
        window = self.window
        return (self.debt is not None and self.debt[0] is window.lib
                and self.debt[1] is window._prep_source_occurrence()
                and self.debt[2] == window._browser_structure_revision)

    def scope(self):
        window = self.window
        repository = window._state_repository
        library = window.lib
        return BrowserPreparationScope(repository, repository.generation, repository.area.generation,
            library, (library.source_kind, str(library.source), library.source_library_id),
            window._cache_gen, window._browser_structure_revision,
            cache_owner=window._prep_source_occurrence())

    def current(self, scope):
        window = self.window
        return (not window._shutting_down and not window._state_maintenance
                and window.lib is scope.source_owner
                and window._prep_source_occurrence() is scope.cache_owner and self.scope() == scope)

    def remember(self, views, sort_keys, custom, recency, aliases):
        """Fingerprint an already complete baseline on its owned worker."""
        from soundbox.browser_structure import structure_signature, BrowserStructureChanged
        scope = self.scope()
        self.debt = None
        library = views.library
        collection = [row['id'] for row in views.collection.rows]
        def build():
            signature = structure_signature(library, custom, collection_ids=collection,
                sort_keys=sort_keys, recency=recency, occurrence_aliases=aliases)
            after = structure_signature(library, custom, collection_ids=collection,
                sort_keys=sort_keys, recency=recency, occurrence_aliases=aliases)
            if signature != after:
                raise BrowserStructureChanged('Browser baseline changed during preparation')
            return signature
        def publish(result):
            if self.window._browser_views is views:
                views.signature = result.value
        self.preparation.submit(scope, build, publish, self.current)

    def refresh(self, library, tracks, rows, custom, retained, *, before, landed, recency, aliases):
        from soundbox.browser_views import prepare_views
        window = self.window
        scope = self.scope()
        generation = scope.row_generation
        self.debt = (window.lib, window._prep_source_occurrence(), window._browser_structure_revision)
        signature = retained.signature
        def build():
            return prepare_views(library, generation, rows, tracks, custom,
                previous_inputs=before, landed_cache=landed, recency=recency,
                occurrence_aliases=aliases, retained_signature=signature,
                retained_views=retained, capture_signature=True)
        def publish(result):
            prepared = result.value
            views = prepared.views
            if views is None:
                old = prepared.publish_rows()
                self.preparation.retire_rows(old)
                views = retained
                views.library = library
                views.generation = generation
                views.signature = prepared.signature
            self.debt = None
            window._publish_browser_views(views, prepared.inputs, prepared.collection_sort_keys)
            window._reload_current_view()
            window._update_player_navigation()
        def failed(error):
            window._flash_status('Browser refresh needs attention — '+str(error), 15)
        return self.preparation.submit(scope, build, publish, self.current, failed)

    def close(self):
        self.preparation.close()

    def suspend(self):
        self.preparation.invalidate()
        self.preparation.owner.join()
        self.preparation.retirement.join()
