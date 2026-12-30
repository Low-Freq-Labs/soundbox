"""Read historical conversion grants without opening a writer or recovery store."""
from dataclasses import dataclass
import json

from .rekordbox_cue_store import CueWriteAuthority
from .rekordbox_tags import NATIVE_VERSION
from .rekordbox_write import (WriteProofError)

FORMAT='soundbox-native-media-conversion-v1'
AUTHORITY_FORMAT='soundbox-media-conversion-authority-v1'


@dataclass(frozen=True)
class ConversionAuthority:
    database:str
    library_id:str
    schema_sha256:str
    accepted_reference_sha256:str
    accepted:bool
    application_version:str=NATIVE_VERSION

    def __post_init__(self):
        CueWriteAuthority(self.database,self.library_id,self.schema_sha256,'media-conversion',self.application_version)
        if (self.accepted is not True or not isinstance(self.accepted_reference_sha256,str)
                or len(self.accepted_reference_sha256)!=64
                or any(v not in '0123456789abcdef' for v in self.accepted_reference_sha256)):
            raise WriteProofError('Existing media conversion requires separate native acceptance')


def load_authority(path,source,library_id):
    try:
        from .native_permission_repository import read_authority_payload
        value=json.loads(read_authority_payload(path,source,library_id,'conversion'))
        if value.pop('format',None)!=AUTHORITY_FORMAT:return None
        result=ConversionAuthority(**value)
        return result if (result.database,result.library_id)==(str(source),library_id) else None
    except (OSError,ValueError,TypeError,WriteProofError):return None
