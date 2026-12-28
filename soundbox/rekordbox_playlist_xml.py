"""Native-reference playlist XML edits in memory; no file/publication API.

Patch only the selected NODE token or append one root node. Retained entries,
unknown attributes, product version, comments, whitespace and all other bytes
remain intact. Timestamp is an independent clock value, never a SQL conversion.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from types import MappingProxyType

_NODE = re.compile(rb'<NODE\b(?:"[^"]*"|\'[^\']*\'|[^\'">])*/>')
_CLOSE = re.compile(rb'(?m)^[\t ]*</PLAYLISTS[\t ]*>')
_TIME = re.compile(rb'(\bTimestamp\s*=\s*)([\'"])([0-9]+)\2')
_PARENT = re.compile(rb"""(\bParentId\s*=\s*)([\'"])([0-9a-fA-F]+)\2""")
_PARSE_SESSION: ContextVar[OrderedDict|None]=ContextVar('soundbox_playlist_xml_parse_session',default=None)


@contextmanager
def parsing_session():
    """Reuse four exact immutable XML inputs during one plan/transaction only."""
    if _PARSE_SESSION.get() is not None:
        yield;return
    token=_PARSE_SESSION.set(OrderedDict())
    try:yield
    finally:_PARSE_SESSION.reset(token)


def _id(value):
    if (type(value) is not str or not value.isascii() or not value.isdecimal()
            or not 0 < int(value) < 2**32 or str(int(value)) != value):
        raise ValueError('Expected canonical uint32 playlist identity')
    return int(value)


def _element(payload):
    """Use the same validation error for the document and isolated node tokens."""
    try:
        return ET.fromstring(payload)
    except (ET.ParseError, LookupError) as exc:
        raise ValueError('Invalid playlist XML') from exc


def _parse(payload):
    if type(payload) is not bytes:raise ValueError('Unverified playlist XML framing')
    cache=_PARSE_SESSION.get()
    if cache is not None and payload in cache:
        cache.move_to_end(payload)
        return cache[payload]
    result=_parse_uncached(payload)
    if cache is not None:
        cache[payload]=result
        if len(cache)>4:cache.popitem(last=False)
    return result


def _parse_uncached(payload):
    if (type(payload) is not bytes or len(payload) > 4*1024*1024
            or re.search(rb'<!\s*(?:DOCTYPE|ENTITY)\b', payload, re.I)):
        raise ValueError('Unverified playlist XML framing')
    root = _element(payload)
    lists = root.findall('PLAYLISTS')
    if (root.tag != 'MASTER_PLAYLIST' or root.get('Version') != '3.0.0'
            or root.get('AutomaticSync') != '0' or len(lists) != 1
            or any(e.tag != 'NODE' or len(e) for e in lists[0])):
        raise ValueError('Unverified playlist XML schema/sync state')
    tokens = list(_NODE.finditer(payload));closes = list(_CLOSE.finditer(payload))
    if len(tokens) != len(lists[0]) or len(closes) != 1:
        raise ValueError('Unverified playlist XML node framing')
    rows = {}
    for node, token in zip(lists[0], tokens, strict=True):
        try:
            identity = int(node.attrib['Id'], 16)
        except (ValueError, KeyError) as exc:
            raise ValueError('Invalid XML playlist identity') from exc
        # Other library kinds can carry 64-bit IDs. Preserve those opaque rows;
        # only a selected local-library target is constrained to uint32 below.
        if not 0 < identity < 2**64 or identity in rows:
            raise ValueError('Ambiguous XML playlist identity')
        # A token appearing inside an opaque field/comment must not be mistaken
        # for the parsed node. Independently parse each lexical token.
        if _element(token.group()).attrib != node.attrib:
            raise ValueError('XML lexical/semantic node mismatch')
        rows[identity] = (MappingProxyType(dict(node.attrib)), token.span())
    return MappingProxyType(rows), closes[0]


def identities(payload):
    return frozenset(_parse(payload)[0])


def _target(payload, playlist_id, *, created_smart=False):
    rows, _ = _parse(payload)
    try:
        attributes, span = rows[_id(playlist_id)]
    except KeyError as exc:
        raise ValueError('Expected XML playlist disappeared') from exc
    if (attributes.get('Attribute') not in (('4',) if created_smart else ('0','1'))
            or any(attributes.get(k)!=v for k,v in (('Lib_Type','0'),('CheckType','0')))):
        raise ValueError('Only local regular playlist/folder XML is accepted')
    try:
        parent=int(attributes.get('ParentId',''),16)
    except ValueError as exc:raise ValueError('Unverified XML parent identity') from exc
    if not 0<=parent<2**32:raise ValueError('Unverified XML parent identity')
    old = attributes.get('Timestamp', '')
    if not old.isascii() or not old.isdecimal() or str(int(old)) != old:
        raise ValueError('Unverified XML clock')
    return attributes, span


def _append_node(payload, playlist_id, parent, attribute, *, smart=False):
    rows, closing = _parse(payload)
    identity = _id(playlist_id)
    if identity in rows:
        raise ValueError('Playlist ID collides with a retained XML entry')
    newline = b'\r\n' if payload[:closing.start()].endswith(b'\r\n') else b'\n'
    if closing.start() and not payload[:closing.start()].endswith(newline):
        raise ValueError('Unverified XML append location')
    parent_id=0 if parent=='root' else _id(parent)
    if attribute not in ((4,) if smart else (0,1)):raise ValueError('Unverified XML node type')
    node = (f'    <NODE Id="{identity:X}" ParentId="{parent_id:X}" Attribute="{attribute}" Timestamp="0" '
            'Lib_Type="0" CheckType="0"/>').encode()+newline
    result = payload[:closing.start()]+node+payload[closing.start():]
    _target(result, playlist_id, created_smart=smart)
    if identities(result) != identities(payload) | {identity}:
        raise ValueError('XML append changed unrelated identities')
    return result


def append_node(payload, playlist_id, parent='root', attribute=0):
    return _append_node(payload, playlist_id, parent, attribute)


def append_smart_node(payload, playlist_id, parent='root', *, timestamp=0):
    """Append one absent local Attribute4 identity; never edit an existing list.

    This byte-only helper proves the referenced XML shape, not source-write or
    native counter acceptance. Ordinary target/touch helpers remain type0/1.
    """
    if type(timestamp) is not int or not 0 <= timestamp < 2**63:
        raise ValueError('Unverified smart XML clock')
    result = _append_node(payload, playlist_id, parent, 4, smart=True)
    if timestamp:
        result = _touch(result, playlist_id, timestamp, created_smart=True)
    return result


def append_root(payload, playlist_id):
    return append_node(payload,playlist_id)


def _touch(payload, playlist_id, timestamp, *, created_smart=False):
    attributes, (start, end) = _target(payload, playlist_id, created_smart=created_smart)
    if type(timestamp) is not int or not int(attributes['Timestamp']) < timestamp < 2**63:
        raise ValueError('Expected a newer independent XML clock value')
    token = payload[start:end]
    replacement, count = _TIME.subn(lambda m:m[1]+m[2]+str(timestamp).encode()+m[2], token)
    if count != 1:
        raise ValueError('Unverified XML timestamp token')
    result = payload[:start]+replacement+payload[end:]
    _target(result, playlist_id, created_smart=created_smart)
    return result


def touch(payload, playlist_id, timestamp):
    return _touch(payload, playlist_id, timestamp)


def reparent_smart(payload,playlist_id,parent):
    """Patch only an existing local smart token's parent; no write authority."""
    attributes,(start,end)=_target(payload,playlist_id,created_smart=True)
    identity=0 if parent=='root' else _id(parent)
    if int(attributes['ParentId'],16)==identity:raise ValueError('Smart reparent must change its parent')
    token,count=_PARENT.subn(lambda match:match[1]+match[2]+f'{identity:X}'.encode()+match[2],payload[start:end])
    if count!=1:raise ValueError('Unverified XML parent token')
    result=payload[:start]+token+payload[end:]
    _target(result,playlist_id,created_smart=True)
    return result


def reparent_node(payload,playlist_id,parent,*,attribute):
    """Lexical parent change for one independently authorized existing node."""
    if type(attribute) is not int or attribute not in (0,1,4):
        raise ValueError('Unverified native placement node type')
    attributes,(start,end)=_target(payload,playlist_id,created_smart=attribute==4)
    if int(attributes['Attribute'])!=attribute:raise ValueError('Native placement XML type changed')
    identity=0 if parent=='root' else _id(parent)
    if int(attributes['ParentId'],16)==identity:return payload
    token,count=_PARENT.subn(lambda match:match[1]+match[2]+f'{identity:X}'.encode()+match[2],payload[start:end])
    if count!=1:raise ValueError('Unverified XML parent token')
    return payload[:start]+token+payload[end:]


def retain_deleted(payload, playlist_id):
    _target(payload, playlist_id)
    return payload


def validate_transition(before, after, changes, *, missing_targets=(),touched_playlists=(),
                        smart_created=(),smart_deleted=(),smart_modified=(),smart_moved=(),node_moved=()):
    """Prove the complete lexical XML delta is confined to planned root IDs."""
    final, _ = _parse(after)
    original, _ = _parse(before)
    smart_created = tuple(smart_created)
    if (len(set(smart_created)) != len(smart_created)
            or any(_id(identity) in original for identity in smart_created)):
        raise ValueError('Smart XML creation requires a distinct absent identity')
    smart_ids = set(smart_created)
    smart_deleted = tuple(smart_deleted)
    if (len(set(smart_deleted)) != len(smart_deleted) or set(smart_deleted) & smart_ids):
        raise ValueError('Smart XML deletion requires distinct existing identities')
    for identity in smart_deleted:_target(before, identity, created_smart=True)
    smart_delete_ids = set(smart_deleted)
    smart_modified = tuple(smart_modified)
    modified = set(smart_modified)
    if len(modified)!=len(smart_modified) or modified & (smart_ids|smart_delete_ids):
        raise ValueError('Smart metadata XML requires distinct existing identities')
    for identity in modified:_target(before,identity,created_smart=True)
    moved=set(smart_moved);move_parents={}
    if len(moved)!=len(smart_moved) or moved & (smart_ids|smart_delete_ids|modified):
        raise ValueError('Smart moves require distinct existing identities')
    for identity in moved:_target(before,identity,created_smart=True)
    placed=set(node_moved);placed_types={}
    if len(placed)!=len(node_moved) or placed & (smart_ids|smart_delete_ids|modified|moved):
        raise ValueError('Node placement requires distinct existing identities')
    for identity in placed:
        attrs=original.get(_id(identity),({},None))[0]
        if attrs.get('Attribute') not in ('0','1','4'):raise ValueError('Unverified placement XML type')
        placed_types[identity]=int(attrs['Attribute'])
        _target(before,identity,created_smart=placed_types[identity]==4)
    deleted_smart_rows = set()
    smart_after: dict[str, dict] = {}
    created = [];targets: dict[str, None] = {};deleted = set()
    for identity in touched_playlists:_target(before,identity,created_smart=identity in modified|moved);targets[identity]=None
    for change in changes:
        if change['table'] not in ('djmdPlaylist', 'djmdSongPlaylist'):
            continue
        old, new = change['before'], change['after']
        rows = [r for r in (old, new) if r is not None]
        if change['table'] == 'djmdPlaylist':
            if old is not None and new is not None:
                fields={k for k in old.keys()|new.keys() if old.get(k)!=new.get(k)}
                if fields<={'Seq','updated_at','rb_local_usn'} and change['id'] not in smart_ids|placed:
                    continue  # Native sibling renumbering leaves its XML untouched.
            identity = change['id']
            smart = identity in smart_ids
            smart_delete = identity in smart_delete_ids
            smart_edit = identity in modified
            smart_move = identity in moved
            node_move=identity in placed
            if node_move:
                fields={key for key in (old or {}).keys() | (new or {}).keys() if (old or {}).get(key)!=(new or {}).get(key)}
                if (old is None or new is None or old.get('Attribute')!=placed_types[identity]
                        or new.get('Attribute')!=placed_types[identity] or identity in move_parents
                        or not fields<={'ParentID','Seq','updated_at','rb_local_usn'}):
                    raise ValueError('Node placement changed identity, rule or descendants')
                move_parents[identity]=new['ParentID']
            if smart_move:
                fields={key for key in (old or {}).keys() | (new or {}).keys() if (old or {}).get(key)!=(new or {}).get(key)}
                if (old is None or new is None or old.get('Attribute')!=4 or new.get('Attribute')!=4
                        or old['ParentID']==new['ParentID'] or identity in move_parents
                        or not fields<={'ParentID','Seq','updated_at','rb_local_usn'}):
                    raise ValueError('Smart move changed its rule or identity')
                move_parents[identity]=new['ParentID']
            if smart_edit:
                fields={key for key in (old or {}).keys() | (new or {}).keys() if (old or {}).get(key)!=(new or {}).get(key)}
                if (old is None or new is None or old.get('Attribute')!=4 or new.get('Attribute')!=4
                        or not fields <= {'Name','Seq','updated_at','rb_local_usn'}):
                    raise ValueError('Smart metadata operation changed its rule or identity')
            if smart_delete:
                if old is None or old.get('Attribute') != 4 or identity in deleted_smart_rows:
                    raise ValueError('Smart XML deletion requires one exact existing target')
                if old.get('rb_local_synced') == 0:
                    if new is not None:
                        raise ValueError('Unsynced smart XML deletion requires a hard-delete row')
                elif old.get('rb_local_synced') == 1:
                    fields = {key for key in old.keys() | (new or {}).keys() if old.get(key) != (new or {}).get(key)}
                    if (new is None or not fields <= {'rb_data_status', 'rb_local_deleted', 'rb_local_usn', 'updated_at'}
                            or new.get('rb_data_status') != 2 or new.get('rb_local_deleted') != 1):
                        raise ValueError('Synced smart XML deletion requires its retained native tombstone')
                else:
                    raise ValueError('Unverified smart XML deletion history')
                deleted_smart_rows.add(identity)
            if (smart and (new is None or new.get('Attribute') != 4
                          or old != smart_after.get(identity))
                    or any(r.get('ID') != identity or r.get('Attribute') not in
                           ((placed_types[identity],) if node_move else (4,) if smart or smart_delete or smart_edit or smart_move else (0,1)) for r in rows)):
                raise ValueError('Unverified XML playlist operation')
            if smart:
                if old is None and identity in smart_after:
                    raise ValueError('Repeated smart XML creation identity')
                smart_after[identity] = new
            if old is None:created.append((identity,new['ParentID'],new['Attribute']))
            if new is None or new.get('rb_local_deleted')==1:deleted.add(identity)
        else:
            ids = {r['PlaylistID'] for r in rows}
            if len(ids) != 1:raise ValueError('Unproven membership transfer')
            identity = ids.pop()
        _id(identity);targets[identity] = None
    if {r[0] for r in created} & deleted:
        raise ValueError('Unproven create/delete batch')
    if {identity for identity, _parent, attribute in created if attribute == 4} != smart_ids:
        raise ValueError('Smart XML creation differs from its exact new identities')
    if deleted_smart_rows != smart_delete_ids:
        raise ValueError('Smart XML deletion differs from its exact selected identities')
    if set(move_parents)!=moved|placed:raise ValueError('Smart XML movement differs from exact selected identities')
    candidate = before
    for identity,parent,attribute in created:
        candidate = (append_smart_node(candidate,identity,parent) if attribute == 4 else
                     append_node(candidate,identity,parent,attribute))
    for identity in targets:
        if identity in placed:
            candidate=reparent_node(candidate,identity,move_parents[identity],attribute=placed_types[identity])
        elif identity in move_parents:candidate=reparent_smart(candidate,identity,move_parents[identity])
        if _id(identity) not in original and identity in missing_targets:
            if _id(identity) not in final:continue
            if not isinstance(missing_targets,dict):raise ValueError('Legacy XML parent/type proof is missing')
            parent,attribute=missing_targets[identity]
            candidate=append_node(candidate,identity,parent,attribute)
        if identity in deleted:
            if identity in smart_delete_ids:_target(candidate, identity, created_smart=True)
            else:retain_deleted(candidate, identity)
            continue
        attributes, _ = _target(candidate, identity, created_smart=identity in smart_ids|modified|moved or placed_types.get(identity)==4)
        try:timestamp = int(final[_id(identity)][0]['Timestamp'])
        except (KeyError, ValueError) as exc:raise ValueError('Missing XML target clock') from exc
        if timestamp != int(attributes['Timestamp']):
            candidate = _touch(candidate, identity, timestamp, created_smart=identity in smart_ids|modified|moved or placed_types.get(identity)==4)
    if candidate != after:
        raise ValueError('XML transition changed unplanned bytes')
