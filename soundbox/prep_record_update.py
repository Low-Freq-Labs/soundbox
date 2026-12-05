"""Closed process-local prep updates and scalar durable commit receipts.

These objects carry no source authority or public canonical data. Repository
registries own update recipes; ordinary state patches keep their separate wire.
"""

_ISSUER = object()


class _ClosedRecordResult:
    __slots__ = ()

    def __setattr__(self, name, value):
        raise TypeError('Prep record results are readonly')

    def __delattr__(self, name):
        raise TypeError('Prep record results are readonly')

    def __copy__(self):
        raise TypeError('Prep record results cannot be copied')

    def __deepcopy__(self, memo):
        raise TypeError('Prep record results cannot be copied')

    def __reduce__(self):
        raise TypeError('Prep record results cannot be serialized')

    def __reduce_ex__(self, protocol):
        raise TypeError('Prep record results cannot be serialized')


class PrepRecordUpdate(_ClosedRecordResult):
    """Opaque, single-use update issued by an owning repository worker."""
    __slots__ = ('_issuer', '__weakref__')
    _issuer: object

    def __init__(self, *, _issuer=None):
        if _issuer is not _ISSUER:
            raise TypeError('Prep record updates require repository issuance')
        object.__setattr__(self, '_issuer', _issuer)


class PrepRecordCommit(_ClosedRecordResult):
    """Owned durability receipt; it retains no update, patch or record recipe."""
    __slots__ = ('_issuer', '_owner', '_generation', '_revision', '_backup_warning')
    _issuer: object
    _owner: object
    _generation: int
    _revision: int
    _backup_warning: str

    def __init__(self, owner, generation, revision, backup_warning, *, _issuer=None):
        if _issuer is not _ISSUER:
            raise TypeError('Prep record commits require repository issuance')
        object.__setattr__(self, '_issuer', _issuer)
        object.__setattr__(self, '_owner', owner)
        object.__setattr__(self, '_generation', generation)
        object.__setattr__(self, '_revision', revision)
        object.__setattr__(self, '_backup_warning', backup_warning)

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def backup_warning(self) -> str:
        return self._backup_warning


def _new_record_update() -> PrepRecordUpdate:
    return PrepRecordUpdate(_issuer=_ISSUER)


def _is_record_update(value) -> bool:
    return type(value) is PrepRecordUpdate and getattr(value, '_issuer', None) is _ISSUER


def _new_record_commit(owner: object, generation: int, revision: int, backup_warning: str) -> PrepRecordCommit:
    return PrepRecordCommit(owner, generation, revision, backup_warning, _issuer=_ISSUER)


def _owns_record_commit(value, owner: object, generation: int, revision: int) -> bool:
    return (type(value) is PrepRecordCommit and getattr(value, '_issuer', None) is _ISSUER
            and value._owner is owner and value.generation == generation
            and value.revision == revision)
