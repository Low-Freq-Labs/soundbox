//! Merge changed track rows into copied native catalogs; never open media.
use std::{collections::{BTreeMap, BTreeSet}, error::Error, path::{Path, PathBuf}};
use rbl_pdb::{Pdb, PageType};
use rusqlite::{Connection, types::Value, params_from_iter};
use serde::Deserialize;

type Result<T> = std::result::Result<T, Box<dyn Error>>;

#[derive(Deserialize)]
pub struct Node { pub id:u32, pub parent:u32, pub name:String, pub folder:bool, pub tracks:Vec<u32> }
#[derive(Deserialize)]
pub struct Image { pub id:u32, pub path:String }
#[derive(Deserialize)]
pub struct Request {
    pub baseline:PathBuf, pub partial:Option<PathBuf>, pub output:PathBuf,
    pub playlists:Vec<Node>, pub track_ids:BTreeSet<u32>,
    pub artwork:BTreeMap<u32,Image>,
    pub my_tags:Vec<rbl_export::SourceMyTag>,
    #[serde(default)] pub preserve_playlists:BTreeSet<u32>,
    #[serde(default)] pub tag_assignments:BTreeMap<u32,Vec<u64>>,
    #[serde(default)] pub selected_only:bool,
    #[serde(default)] pub selected_track_ids:BTreeSet<u32>,
    #[serde(default)] pub selected_playlist_ids:BTreeSet<u32>,
    #[serde(default)] pub playlist_order:Option<Vec<u32>>,
    #[serde(skip)] pub retired_classic_ids:BTreeSet<u32>,
    #[serde(skip)] pub retired_plus_ids:BTreeSet<u32>,
}

/// Compare admitted device-root references without resolving '..' or changing
/// raw catalog paths. Use the pinned exporter's NFC/lowercase device path policy.
fn reference_key(path:&str)->String {
    use unicode_normalization::UnicodeNormalization;
    path.split('/').filter(|part|!part.is_empty() && *part!=".").collect::<Vec<_>>().join("/")
        .nfc().collect::<String>().to_lowercase()
}

/// Only old members of the playlists being replaced can become cleanup candidates.
/// Count references in both firmware catalogs, including unrelated playlists.
fn retired_tracks(request:&Request,before:&rbl_export::snapshot::Snapshot)->(BTreeSet<u32>,BTreeSet<u32>) {
    let mut used_paths=BTreeSet::new();
    for library in [&before.legacy,&before.one].into_iter().flatten() {
        let tracks=library.tracks.iter().map(|t|(t.id,t)).collect::<BTreeMap<_,_>>();
        for playlist in &library.playlists {
            if !request.selected_playlist_ids.contains(&playlist.id) {
                for id in &playlist.tracks {
                    if let Some(track)=tracks.get(id){used_paths.insert(reference_key(&track.path));}
                }
            }
        }
    }
    let mut selected=request.selected_track_ids.clone();
    for node in request.playlists.iter().filter(|n|request.selected_playlist_ids.contains(&n.id)) {selected.extend(node.tracks.iter().copied());}
    let retired=|library:&Option<rbl_export::snapshot::Library>| {
        let Some(library)=library else{return BTreeSet::new();};
        let candidates=library.playlists.iter().filter(|p|request.selected_playlist_ids.contains(&p.id))
            .flat_map(|p|p.tracks.iter().copied()).collect::<BTreeSet<_>>();
        library.tracks.iter().filter(|t|candidates.contains(&t.id) && !selected.contains(&t.id) && !used_paths.contains(&reference_key(&t.path)))
            .map(|t|t.id).collect()
    };
    (retired(&before.legacy),retired(&before.one))
}

fn read_rows(db:&Connection, table:&str) -> Result<(Vec<String>,Vec<Vec<Value>>)> {
    let mut statement=db.prepare(&format!("SELECT * FROM {table}"))?;
    let names=statement.column_names().iter().map(|s|s.to_string()).collect::<Vec<_>>();
    let n=names.len();
    let rows=statement.query_map([],|r|(0..n).map(|i|r.get(i)).collect::<rusqlite::Result<Vec<Value>>>())?
        .collect::<std::result::Result<Vec<_>,_>>()?;
    Ok((names,rows))
}
fn insert(db:&Connection, table:&str, row:&[Value]) -> Result<()> {
    db.execute(&format!("INSERT OR REPLACE INTO {table} VALUES ({})",vec!["?";row.len()].join(",")),params_from_iter(row))?;
    Ok(())
}
fn text(v:&Value)->Result<&str>{match v{Value::Text(s)=>Ok(s),_=>Err("non-text native field".into())}}
fn integer(v:&Value) -> Result<u32> {
    match v {Value::Integer(n)=>Ok(u32::try_from(*n)?),Value::Null=>Ok(0),_=>Err("non-integer native identity".into())}
}
fn remap(v:&mut Value, map:&BTreeMap<u32,u32>) -> Result<()> {
    let old=integer(v)?;
    if old!=0 {*v=Value::Integer(i64::from(*map.get(&old).ok_or("unresolved native lookup")?));}
    Ok(())
}
fn native_rows(bytes:&[u8], kind:PageType) -> Result<Vec<Vec<u8>>> {
    soundbox_cdj::table_rows(bytes,kind)
}

fn entries_by_playlist(rows:Vec<Vec<u8>>) -> BTreeMap<u32,Vec<Vec<u8>>> {
    let mut grouped:BTreeMap<u32,Vec<Vec<u8>>>=BTreeMap::new();
    for row in rows {
        // Historical preservation ignored rows too short to name a playlist.
        if let Ok(id)=word(&row,8) {grouped.entry(id).or_default().push(row);}
    }
    grouped
}
fn replace(bytes:&mut Vec<u8>, kind:u32, mut rows:Vec<Vec<u8>>, typed:bool) -> Result<()> {
    if typed {soundbox_cdj::number_track_slots(&mut rows)?;}
    *bytes=rbl_pdb::build::replace_table(bytes,kind,&rows).ok_or("cannot merge native table")?;
    Ok(())
}
fn word(row:&[u8],at:usize)->Result<u32>{Ok(u32::from_le_bytes(row.get(at..at+4).ok_or("short native row")?.try_into()?))}
fn put(row:&mut [u8],at:usize,value:u32){row[at..at+4].copy_from_slice(&value.to_le_bytes());}

// A deletion leaves holes. Untouched siblings keep their native ranks, which
// can differ between Classic and Plus. Count-based insertion can collide.
fn playlist_positions(request: &Request, previous: BTreeMap<u32, (u32, u32)>, base: u32)
    -> Result<BTreeMap<u32, u32>>
{
    let mut next = BTreeMap::new();
    // Full merges can also retain playlists added by rekordbox. Their
    // siblings must not be renumbered across those fixed positions.
    let fixed_parents = request.preserve_playlists.iter()
        .filter_map(|id| previous.get(id).map(|&(parent, _)| parent))
        .collect::<BTreeSet<_>>();
    for &(parent, rank) in previous.values() {
        if request.selected_only || fixed_parents.contains(&parent) {
            let slot = next.entry(parent).or_insert(base);
            *slot = (*slot).max(rank.saturating_add(1));
        }
    }
    let mut positions = BTreeMap::new();
    for node in &request.playlists {
        if request.selected_only && !request.selected_playlist_ids.contains(&node.id) { continue; }
        if request.selected_only || fixed_parents.contains(&node.parent) {
            if let Some(&(parent, rank)) = previous.get(&node.id) {
                if parent == node.parent {
                    positions.insert(node.id, rank);
                    continue;
                }
            }
        }
        let slot = next.entry(node.parent).or_insert(base);
        positions.insert(node.id, *slot);
        *slot = slot.checked_add(1).ok_or("playlist sequence overflow")?;
    }
    Ok(positions)
}

fn classic(request:&Request, partial:Option<&[u8]>, output:&Path) -> Result<()> {
    use rbl_pdb::rows::*;
    let mut bytes=std::fs::read(output)?;
    if let Some(changed)=partial {
        let mut mappings=BTreeMap::new();
        for (kind,number) in [(PageType::Genres,1),(PageType::Artists,2),(PageType::Albums,3),(PageType::Labels,4),(PageType::Keys,5)] {
            let pdb=Pdb::parse(&bytes)?;
            let old=pdb.named_rows(pdb.table(kind).ok_or("missing lookup")?);
            let mut by_name=old.iter().map(|r|(r.name.clone(),r.id)).collect::<BTreeMap<_,_>>();
            let mut next=old.iter().map(|r|r.id).max().unwrap_or(0).checked_add(1).ok_or("lookup overflow")?;
            let source=Pdb::parse(changed)?;
            let mut rows=native_rows(&bytes,kind)?;
            let mut map=BTreeMap::new();
            for row in source.named_rows(source.table(kind).ok_or("missing changed lookup")?) {
                let id=if let Some(id)=by_name.get(&row.name){*id}else{
                    let id=next;next=next.checked_add(1).ok_or("lookup overflow")?;
                    rows.push(match kind {PageType::Artists=>artist_row(id,&row.name),PageType::Albums=>album_row(id,0,&row.name),PageType::Keys=>key_row(id,&row.name),_=>simple_named_row(id,&row.name)});
                    by_name.insert(row.name,id);id
                };
                map.insert(row.id,id);
            }
            replace(&mut bytes,number,rows,number==2 || number==3)?;
            mappings.insert(number,map);
        }
        let mut art=native_rows(&bytes,PageType::Artwork)?;
        let existing=art.iter().map(|r|word(r,0)).collect::<Result<BTreeSet<_>>>()?;
        let art_map=request.artwork.iter().map(|(id,image)|(*id,image.id)).collect::<BTreeMap<_,_>>();
        let mut added=existing;
        for image in request.artwork.values() {
            if added.insert(image.id){art.push(artwork_row(image.id,&image.path));}
        }
        replace(&mut bytes,13,art,false)?;
        let mut tracks=native_rows(&bytes,PageType::Tracks)?.into_iter().map(|r|Ok((word(&r,0x48)?,r)))
            .collect::<Result<BTreeMap<_,_>>>()?;
        for mut row in native_rows(changed,PageType::Tracks)? {
            for (at,kind) in [(0x0c,2),(0x24,2),(0x2c,2),(0x44,2),(0x40,3),(0x3c,1),(0x28,4),(0x20,5)] {
                let id=word(&row,at)?;
                if id!=0 {put(&mut row,at,*mappings[&kind].get(&id).ok_or("unresolved classic lookup")?);}
            }
            let id=word(&row,0x1c)?;
            if id!=0 {put(&mut row,0x1c,*art_map.get(&id).ok_or("unresolved classic artwork")?);}
            tracks.insert(word(&row,0x48)?,row);
        }
        tracks.retain(|id,_|!request.retired_classic_ids.contains(id) && (request.selected_only || request.track_ids.contains(id)));
        replace(&mut bytes,0,tracks.into_values().collect(),true)?;
    } else {
        let tracks=native_rows(&bytes,PageType::Tracks)?.into_iter().filter(|r|word(r,0x48).is_ok_and(|id|!request.retired_classic_ids.contains(&id) && (request.selected_only || request.track_ids.contains(&id)))).collect();
        replace(&mut bytes,0,tracks,true)?;
    }
    let old_nodes=native_rows(&bytes,PageType::PlaylistTree)?.into_iter().map(|row|Ok((word(&row,12)?,row))).collect::<Result<BTreeMap<_,_>>>()?;
    let previous = old_nodes.iter().map(|(&id,row)| Ok((id,(word(row,0)?,word(row,8)?))))
        .collect::<Result<BTreeMap<_,_>>>()?;
    let positions = playlist_positions(request, previous, 0)?;
    let old_entries=entries_by_playlist(native_rows(&bytes,PageType::PlaylistEntries)?);
    let mut nodes=Vec::new();let mut entries=Vec::new();
    if request.selected_only {
        for (id,row) in &old_nodes {
            if !request.selected_playlist_ids.contains(id) {
                nodes.push(row.clone());
                if let Some(prior)=old_entries.get(id){entries.extend(prior.iter().cloned());}
            }
        }
    }
    for node in &request.playlists {
        if request.selected_only && !request.selected_playlist_ids.contains(&node.id){continue;}
        if request.preserve_playlists.contains(&node.id) {
            nodes.push(old_nodes.get(&node.id).ok_or("missing external playlist")?.clone());
            if let Some(prior)=old_entries.get(&node.id) {entries.extend(prior.iter().cloned());}
            continue;
        }
        nodes.push(playlist_row(node.id,node.parent,positions[&node.id],node.folder,&node.name));
        for (position,id) in node.tracks.iter().enumerate(){
            if !request.track_ids.contains(id){return Err("playlist references missing track".into());}
            entries.push(playlist_entry_row(u32::try_from(position+1)?,*id,node.id));
        }
    }
    replace(&mut bytes,7,nodes,false)?;replace(&mut bytes,8,entries,false)?;
    let mut property=Pdb::parse(&bytes)?.property().ok_or("missing native property")?;
    property.contents=if request.selected_only {
        u32::try_from(native_rows(&bytes,PageType::Tracks)?.len())?
    } else {u32::try_from(request.track_ids.len())?};
    replace(&mut bytes,19,vec![property_row(&property).ok_or("invalid native property")?],true)?;
    std::fs::write(output,bytes)?;
    Ok(())
}

fn plus(request:&Request, partial:Option<&Path>, output:&Path) -> Result<()> {
    let mut db=rbl_onelibrary::playlists::open_read_write(output)?;
    let transaction=db.transaction()?;
    if let Some(path)=partial {
        let source=rbl_onelibrary::ExportLibrary::open_read_only(path)?;
        let source=source.connection();
        let mut maps=BTreeMap::new();
        for table in ["artist","album","genre","label","key"] {
            let (_,old)=read_rows(&transaction,table)?;
            let mut names=old.iter().map(|r|(text(&r[1]).unwrap_or_default().to_owned(),integer(&r[0]).unwrap_or(0))).collect::<BTreeMap<_,_>>();
            let mut next=old.iter().map(|r|integer(&r[0])).collect::<Result<Vec<_>>>()?.into_iter().max().unwrap_or(0).checked_add(1).ok_or("lookup overflow")?;
            let (_,rows)=read_rows(source,table)?;let mut map=BTreeMap::new();
            for mut row in rows {
                let old_id=integer(&row[0])?;
                let name=text(&row[1])?.to_owned();
                let id=if let Some(id)=names.get(&name){*id}else{
                    let id=next;next=next.checked_add(1).ok_or("lookup overflow")?;row[0]=Value::Integer(i64::from(id));
                    insert(&transaction,table,&row)?;names.insert(name,id);id
                };
                map.insert(old_id,id);
            }
            maps.insert(table,map);
        }
        let art_map=request.artwork.iter().map(|(id,image)|(*id,image.id)).collect::<BTreeMap<_,_>>();
        for image in request.artwork.values(){transaction.execute("INSERT OR IGNORE INTO image VALUES (?1,?2)",rusqlite::params![image.id,image.path])?;}
        let (names,rows)=read_rows(source,"content")?;
        for mut row in rows {
            let id=integer(&row[0])?;
            for (at,name) in names.iter().enumerate() {
                let table=if name.starts_with("artist_id_"){Some("artist")}else{match name.as_str(){"album_id"=>Some("album"),"genre_id"=>Some("genre"),"label_id"=>Some("label"),"key_id"=>Some("key"),_=>None}};
                if let Some(table)=table{remap(&mut row[at],&maps[table])?;}
                if name=="image_id"{remap(&mut row[at],&art_map)?;}
            }
            transaction.execute("DELETE FROM cue WHERE content_id=?1",[id])?;
            transaction.execute("DELETE FROM myTag_content WHERE content_id=?1",[id])?;
            insert(&transaction,"content",&row)?;
        }
        let mut next:u32=transaction.query_row("SELECT COALESCE(MAX(cue_id),0)+1 FROM cue",[],|r|r.get(0))?;
        for mut row in read_rows(source,"cue")?.1 {row[0]=Value::Integer(i64::from(next));next=next.checked_add(1).ok_or("cue overflow")?;insert(&transaction,"cue",&row)?;}
    }
    // Tag IDs belong to a desktop library. The parent maps incoming tags into
    // the current USB namespace; never replace another library's definitions.
    for tag in &request.my_tags {
        transaction.execute("INSERT OR REPLACE INTO myTag VALUES (?1,?2,?3,?4,?5)",rusqlite::params![i64::try_from(tag.id)?,tag.seq,tag.name,tag.attribute,i64::try_from(tag.parent)?])?;
    }
    for (content,tags) in &request.tag_assignments {
        transaction.execute("DELETE FROM myTag_content WHERE content_id=?1",[content])?;
        for tag in tags {transaction.execute("INSERT INTO myTag_content VALUES (?1,?2)",rusqlite::params![i64::try_from(*tag)?,content])?;}
    }
    let ids=read_rows(&transaction,"content")?.1.into_iter().map(|r|integer(&r[0])).collect::<Result<Vec<_>>>()?;
    for id in ids.into_iter().filter(|id|request.retired_plus_ids.contains(id) || (!request.selected_only && !request.track_ids.contains(id))) {
        transaction.execute("DELETE FROM cue WHERE content_id=?1",[id])?;
        transaction.execute("DELETE FROM myTag_content WHERE content_id=?1",[id])?;
        transaction.execute("DELETE FROM content WHERE content_id=?1",[id])?;
    }
    let previous = read_rows(&transaction,"playlist")?.1.iter()
        .map(|r| Ok((integer(&r[0])?,(integer(&r[5])?,integer(&r[1])?))))
        .collect::<Result<BTreeMap<_,_>>>()?;
    for &id in previous.keys() {
        if !request.preserve_playlists.contains(&id) && (!request.selected_only || request.selected_playlist_ids.contains(&id)) {
            transaction.execute("DELETE FROM playlist_content WHERE playlist_id=?1",[id])?;
            transaction.execute("DELETE FROM playlist WHERE playlist_id=?1",[id])?;
        }
    }
    let positions = playlist_positions(request, previous, 1)?;
    for node in &request.playlists {
        if request.selected_only && !request.selected_playlist_ids.contains(&node.id){continue;}
        if request.preserve_playlists.contains(&node.id){continue;}
        transaction.execute("INSERT INTO playlist VALUES (?1,?2,?3,0,?4,?5)",rusqlite::params![node.id,positions[&node.id],node.name,i64::from(node.folder),node.parent])?;
        for (position,id) in node.tracks.iter().enumerate(){transaction.execute("INSERT INTO playlist_content VALUES (?1,?2,?3)",rusqlite::params![node.id,*id,i64::try_from(position+1)?])?;}
    }
    transaction.execute("UPDATE property SET numberOfContents=(SELECT count(*) FROM content)",[])?;
    transaction.commit()?;
    Ok(())
}

/// Change only the sibling sequence fields on copied native catalogs. Preserve
/// playlist IDs, all unknown row fields and both sets of membership records.
fn reorder(request:&Request, order:&[u32], before:&rbl_export::snapshot::Snapshot, dir:&Path) -> Result<()> {
    use rbl_export::snapshot::{Library, Snapshot};
    let (Some(classic),Some(plus))=(&before.legacy,&before.one) else {
        return Err("playlist ordering needs both native catalogs".into());
    };
    let by_id=|lib:&Library| lib.playlists.iter().map(|p|(p.id,p.parent)).collect::<BTreeMap<_,_>>();
    let parents=by_id(plus);
    if parents!=by_id(classic) || parents.len()!=order.len() || order.is_empty()
        || classic.playlists.len()!=order.len() || plus.playlists.len()!=order.len() {
        return Err("playlist order does not cover both native trees".into());
    }
    let mut positions=BTreeMap::new();
    let mut sequences=BTreeMap::new();
    for &id in order {
        let parent=parents.get(&id).ok_or("unknown playlist in requested order")?;
        let sequence=positions.entry(*parent).or_insert(0u32);
        if sequences.insert(id,*sequence).is_some(){return Err("duplicate playlist in requested order".into());}
        *sequence+=1;
    }
    let path=dir.join("export.pdb");
    let mut bytes=std::fs::read(&path)?;
    let mut rows=native_rows(&bytes,PageType::PlaylistTree)?;
    for row in &mut rows {
        let id=word(row,12)?;
        put(row,8,*sequences.get(&id).ok_or("unexpected classic playlist")?);
    }
    replace(&mut bytes,7,rows,false)?;
    std::fs::write(path,bytes)?;
    {
        let mut db=rbl_onelibrary::playlists::open_read_write(&dir.join("exportLibrary.db"))?;
        let transaction=db.transaction()?;
        let mut update=transaction.prepare("UPDATE playlist SET sequenceNo=?1 WHERE playlist_id=?2")?;
        for (&id,&sequence) in &sequences {
            if update.execute([sequence+1,id])?!=1 {return Err("missing OneLibrary playlist".into());}
        }
        drop(update);
        transaction.commit()?;
    }
    let after=Snapshot::read(&request.output)?;
    // Snapshot normalizes both on-disk encodings to one-based sibling positions.
    for (original,current) in [(classic,after.legacy),(plus,after.one)] {
        let mut expected=original.clone();
        for playlist in &mut expected.playlists {playlist.sequence=sequences[&playlist.id]+1;}
        let mut current=current.ok_or("reordered catalog disappeared")?;
        expected.playlists.sort_by_key(|p|p.id);
        current.playlists.sort_by_key(|p|p.id);
        if current!=expected {return Err("native playlist order readback failed".into());}
    }
    Ok(())
}

pub fn merge(request:&mut Request) -> Result<()> {
    // This copied baseline belongs to one local merge. Reuse its parsed rows
    // for retirement and preservation checks; candidate readback stays fresh.
    let before=rbl_export::snapshot::Snapshot::read(&request.baseline)?;
    (request.retired_classic_ids,request.retired_plus_ids)=retired_tracks(request,&before);
    let dir=request.output.join("PIONEER/rekordbox");std::fs::create_dir_all(&dir)?;
    for name in ["export.pdb","exportExt.pdb","exportLibrary.db"] {std::fs::copy(request.baseline.join("PIONEER/rekordbox").join(name),dir.join(name))?;}
    if let Some(order)=&request.playlist_order {
        return reorder(request,order,&before,&dir);
    }
    let partial=request.partial.as_ref().map(|p|p.join("PIONEER/rekordbox"));
    let changed=partial.as_ref().map(|p|std::fs::read(p.join("export.pdb"))).transpose()?;
    classic(request,changed.as_deref(),&dir.join("export.pdb"))?;
    plus(request,partial.as_ref().map(|p|p.join("exportLibrary.db")).as_deref(),&dir.join("exportLibrary.db"))?;
    // Preserve native recommendation/history/options, alongside merged tags.
    let db=rbl_onelibrary::ExportLibrary::open_read_only(&dir.join("exportLibrary.db"))?;
    let tags=read_rows(db.connection(),"myTag")?.1.into_iter().map(|r|Ok(rbl_export::SourceMyTag{
        id:u64::from(integer(&r[0])?),seq:integer(&r[1])?.checked_add(1).ok_or("tag sequence overflow")?,name:text(&r[2])?.to_owned(),attribute:u8::try_from(integer(&r[3])?)?,parent:u64::from(integer(&r[4])?)})).collect::<Result<Vec<_>>>()?;
    let mut by_track:BTreeMap<u32,Vec<u64>>=BTreeMap::new();
    for row in read_rows(db.connection(),"myTag_content")?.1 {by_track.entry(integer(&row[1])?).or_default().push(u64::from(integer(&row[0])?));}
    let tagged=by_track.iter().map(|(id,tags)|(*id,tags.as_slice())).collect::<Vec<_>>();
    let master:u32=db.connection().query_row("SELECT myTagMasterDBID FROM property",[],|r|r.get(0))?;
    let generated=rbl_export::ext_pdb::build(&tags,&tagged,master);
    let ext=std::fs::read(dir.join("exportExt.pdb"))?;
    let baseline=rbl_onelibrary::ExportLibrary::open_read_only(&request.baseline.join("PIONEER/rekordbox/exportLibrary.db"))?;
    let old_tags=read_rows(baseline.connection(),"myTag")?.1.into_iter().map(|r|Ok((integer(&r[0])?,r))).collect::<Result<BTreeMap<_,_>>>()?;
    let new_tags=read_rows(db.connection(),"myTag")?.1.into_iter().map(|r|Ok((integer(&r[0])?,r))).collect::<Result<BTreeMap<_,_>>>()?;
    let raw_tags=native_rows(&ext,PageType::Albums)?.into_iter().map(|r|Ok((word(&r,20)?,r))).collect::<Result<BTreeMap<_,_>>>()?;
    let raw_members=native_rows(&ext,PageType::Labels)?.into_iter().map(|r|Ok(((word(&r,4)?,word(&r,8)?),r))).collect::<Result<BTreeMap<_,_>>>()?;
    let old_master:u32=baseline.connection().query_row("SELECT myTagMasterDBID FROM property",[],|r|r.get(0))?;
    let mut file=rbl_pdb::build::FileBuilder::new(4096);file.write_order(&[7,3]);
    for (number,kind) in [PageType::Tracks,PageType::Genres,PageType::Artists,PageType::Albums,
            PageType::Labels,PageType::Keys,PageType::Colors,PageType::PlaylistTree,PageType::PlaylistEntries].into_iter().enumerate() {
        let mut rows=native_rows(if [3,4,7].contains(&number){&generated}else{&ext},kind)?;
        for row in &mut rows {
            if number==3 {
                let id=word(row,20)?;
                if old_tags.get(&id)==new_tags.get(&id) {if let Some(original)=raw_tags.get(&id){*row=original.clone();}}
            } else if number==4 {
                if let Some(original)=raw_members.get(&(word(row,4)?,word(row,8)?)){*row=original.clone();}
            }
        }
        if request.selected_only && number==3 {
            let generated_ids=rows.iter().map(|r|word(r,20)).collect::<Result<BTreeSet<_>>>()?;
            rows.extend(raw_tags.iter().filter(|(id,_)|!generated_ids.contains(id)).map(|(_,r)|r.clone()));
        }
        if request.selected_only && number==4 {
            rows.retain(|r|word(r,4).is_ok_and(|id|request.selected_track_ids.contains(&id)));
            rows.extend(raw_members.iter().filter(|((id,_),_)|!request.selected_track_ids.contains(id) && !request.retired_classic_ids.contains(id)).map(|(_,r)|r.clone()));
        }
        if number==7 && old_master==master {rows=native_rows(&ext,kind)?;}
        if number==4 {file.add_table_styled(number as u32,&rows,|_,_|{},rbl_pdb::build::PageStyle::LastRowIndex);}
        else {file.add_table_numbered(number as u32,&rows,|row,index|rbl_pdb::rows::set_index_shift(row,index));}
    }
    std::fs::write(dir.join("exportExt.pdb"),file.finish())?;
    if request.selected_only {
        verify_selected(request,&before)?;
    } else {
        let report=rbl_export::verify_databases(&request.output)?;
        if !report.is_ok(){return Err(rbl_export::verification_failure(&report).into());}
    }
    Ok(())
}

fn verify_selected(request:&Request,before:&rbl_export::snapshot::Snapshot)->Result<()> {
    use rbl_export::snapshot::Snapshot;
    let after=Snapshot::read(&request.output)?;
    let (Some(classic),Some(plus))=(&after.legacy,&after.one) else {
        return Err("selected export needs both native catalogs".into());
    };
    let left=classic.tracks.iter().map(|t|(t.id,t)).collect::<BTreeMap<_,_>>();
    let right=plus.tracks.iter().map(|t|(t.id,t)).collect::<BTreeMap<_,_>>();
    let left_playlists=classic.playlists.iter().map(|p|(p.id,p)).collect::<BTreeMap<_,_>>();
    let right_playlists=plus.playlists.iter().map(|p|(p.id,p)).collect::<BTreeMap<_,_>>();
    let raw=std::fs::read(request.output.join("PIONEER/rekordbox/export.pdb"))?;
    let pdb=Pdb::parse(&raw)?;
    let db=rbl_onelibrary::ExportLibrary::open_read_only(&request.output.join("PIONEER/rekordbox/exportLibrary.db"))?;
    for row in pdb.rows(pdb.table(PageType::Tracks).ok_or("missing exported tracks")?) {
        let id=pdb.u4_at(row,0x48);
        if !request.selected_track_ids.contains(&id){continue;}
        let filename=pdb.string_ref(row,0x5e+19*2);
        let format=rbl_pdb::rows::audio_file_type(&filename);
        let auto_load=pdb.string_ref(row,0x5e+rbl_pdb::rows::slot::HOT_CUE_AUTO_LOAD*2)=="ON";
        let flag:bool=db.connection().query_row("SELECT COALESCE(isHotCueAutoLoadOn,0) FROM content WHERE content_id=?1",[id],|r|r.get(0))?;
        if pdb.u2_at(row,0)!=0x24 || pdb.u2_at(row,0x56)==0 || pdb.u2_at(row,0x5c)==0
            || (format!=0 && pdb.u2_at(row,0x5a)!=format) || auto_load!=flag {
            return Err(format!("exported track {id} has an invalid native playback record").into());
        }
    }
    for id in &request.selected_track_ids {
        if !left.contains_key(id) || left.get(id)!=right.get(id) {
            return Err(format!("exported track {id} did not match in both catalogs").into());
        }
    }
    for node in request.playlists.iter().filter(|n|request.selected_playlist_ids.contains(&n.id)) {
        for (playlists,tracks) in [(&left_playlists,&left),(&right_playlists,&right)] {
            let row=playlists.get(&node.id).ok_or("exported playlist is missing")?;
            if row.parent!=node.parent || row.name!=node.name || row.folder!=node.folder || row.tracks!=node.tracks {
                return Err(format!("exported playlist '{}' did not match its requested contents",node.name).into());
            }
            if node.tracks.iter().any(|id|!tracks.contains_key(id)) {
                return Err("exported playlist references a missing track".into());
            }
        }
    }
    // Each firmware's unrelated state is its own baseline. Existing differences
    // between the two catalogs never authorize repairing or rejecting that state.
    // Reuse indexes of this same fresh candidate; retain raw vectors below so
    // duplicate IDs cannot hide a surviving reference to a retired track.
    for (old,new,tracks,playlists,retired) in [
        (&before.legacy,classic,&left,&left_playlists,&request.retired_classic_ids),
        (&before.one,plus,&right,&right_playlists,&request.retired_plus_ids),
    ] {
        let Some(old)=old else {return Err("native baseline disappeared".into());};
        for track in old.tracks.iter().filter(|t|!request.selected_track_ids.contains(&t.id) && !retired.contains(&t.id)) {
            if tracks.get(&track.id).copied()!=Some(track){return Err("unselected native track was changed".into());}
        }
        for playlist in old.playlists.iter().filter(|p|!request.selected_playlist_ids.contains(&p.id)) {
            let current=playlists.get(&playlist.id).ok_or("unselected native playlist disappeared")?;
            // Absolute sibling sequence values can move when adding a sibling;
            // all existing names, parents, flags and exact memberships remain.
            if current.parent!=playlist.parent || current.name!=playlist.name || current.folder!=playlist.folder || current.tracks!=playlist.tracks {
                return Err("unselected native playlist was changed".into());
            }
        }
        if new.tracks.iter().any(|t|retired.contains(&t.id)) || new.playlists.iter().any(|p|p.tracks.iter().any(|id|retired.contains(id))) {
            return Err("removed track is still referenced".into());
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn reference_comparison_matches_device_root_aliases_without_resolving_traversal() {
        assert_eq!(reference_key("/Contents/Artist/song.wav"),reference_key("Contents//./Artist/song.wav"));
        assert_ne!(reference_key("Contents/Artist/../song.wav"),reference_key("Contents/song.wav"));
        assert_ne!(reference_key("Contents\\Artist\\song.wav"),reference_key("Contents/Artist/song.wav"));
        assert_eq!(reference_key("Contents/ARTIST/song.wav"),reference_key("Contents/Artist/song.wav"));
        assert_eq!(reference_key("/Contents/Caf\u{e9}/song.wav"),reference_key("Contents/Cafe\u{301}/song.wav"));
    }
    #[test]
    fn preserved_entry_grouping_keeps_opaque_bytes_and_ignores_short_rows() {
        let first=rbl_pdb::rows::playlist_entry_row(3,11,7);
        let second=rbl_pdb::rows::playlist_entry_row(2,12,9);
        let mut duplicate=rbl_pdb::rows::playlist_entry_row(3,11,7);
        duplicate.extend_from_slice(b"opaque-native-tail");
        let grouped=entries_by_playlist(vec![first.clone(),vec![0;8],second.clone(),duplicate.clone()]);
        assert_eq!(grouped[&7],vec![first,duplicate]);
        assert_eq!(grouped[&9],vec![second]);
        assert_eq!(grouped.len(),2);
    }
}
