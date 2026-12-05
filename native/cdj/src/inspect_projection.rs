//! OneLibrary inspection's SELECT-to-JSON boundary.
//!
//! These positions name the unchanged content SELECT in main::inspect. Keep its
//! column order and this map together; joined names intentionally have no aliases.
use rusqlite::{types::Value, Row};
use serde_json::{json, Map};

mod column {
    pub const CONTENT_ID: usize = 0;
    pub const MASTER_CONTENT_ID: usize = 1;
    pub const AUDIO_PATH: usize = 2;
    pub const ANALYSIS_PATH: usize = 3;
    pub const MASTER_DATABASE_ID: usize = 4;
    pub const TITLE: usize = 5;
    pub const ARTIST_NAME: usize = 6;
    pub const BPM_X100: usize = 7;
    pub const DURATION: usize = 8;
    pub const KEY_NAME: usize = 9;
    pub const BITRATE: usize = 10;
    pub const GENRE_NAME: usize = 11;
    pub const DATE_ADDED: usize = 12;
    pub const ARTWORK_PATH: usize = 13;
    pub const FILE_SIZE: usize = 14;
    pub const CUE_UPDATE_COUNT: usize = 15;
    pub const ANALYSIS_UPDATE_COUNT: usize = 16;
    pub const INFORMATION_UPDATE_COUNT: usize = 17;
    pub const ALBUM_NAME: usize = 18;
    pub const RELEASE_YEAR: usize = 19;
    pub const RELEASE_DATE: usize = 20;
    pub const COMMENTS: usize = 21;
    pub const PLAY_COUNT: usize = 22;
    pub const RATING: usize = 23;
    pub const LABEL_NAME: usize = 24;
    pub const COLOR_ID: usize = 25;
    pub const DELIVERY_COMMENT: usize = 26;
    pub const HOT_CUE_AUTO_LOAD: usize = 27;
    pub const PUBLISH_INFO: usize = 28;
    pub const DATE_CREATED: usize = 29;
    pub const SAMPLE_RATE: usize = 30;
    pub const BIT_DEPTH: usize = 31;
    pub const LYRICIST_NAME: usize = 32;
    pub const MY_TAG_NAMES: usize = 33;
}

const TEXT_METADATA_COLUMNS: [(&str, usize); 14] = [
    ("album", column::ALBUM_NAME),
    ("year", column::RELEASE_YEAR),
    ("releaseDate", column::RELEASE_DATE),
    ("comments", column::COMMENTS),
    ("playCount", column::PLAY_COUNT),
    ("rating", column::RATING),
    ("label", column::LABEL_NAME),
    ("color", column::COLOR_ID),
    ("message", column::DELIVERY_COMMENT),
    ("dateCreated", column::DATE_CREATED),
    ("sampleRate", column::SAMPLE_RATE),
    ("bitDepth", column::BIT_DEPTH),
    ("lyricist", column::LYRICIST_NAME),
    ("myTags", column::MY_TAG_NAMES),
];

fn metadata_text(row: &Row<'_>, column: usize) -> rusqlite::Result<String> {
    // Preserve the display contract: unsupported SQLite scalar kinds are blank,
    // rather than normalized into text or admitted as native writer values.
    Ok(match row.get::<_, Value>(column)? {
        Value::Integer(value) => value.to_string(),
        Value::Text(value) => value,
        _ => String::new(),
    })
}

fn switch_text(row: &Row<'_>, column: usize) -> rusqlite::Result<&'static str> {
    Ok(if row.get::<_, Option<i64>>(column)?.unwrap_or(0) != 0 {
        "On"
    } else {
        "Off"
    })
}

pub(super) fn track_row(row: &Row<'_>) -> rusqlite::Result<serde_json::Value> {
    let mut info = Map::new();
    for (key, column) in TEXT_METADATA_COLUMNS {
        info.insert(key.to_owned(), json!(metadata_text(row, column)?));
    }
    info.insert(
        "hotCueAutoLoad".into(),
        json!(switch_text(row, column::HOT_CUE_AUTO_LOAD)?),
    );
    info.insert(
        "publishInfo".into(),
        json!(switch_text(row, column::PUBLISH_INFO)?),
    );
    info.insert(
        "size".into(),
        json!(row.get::<_, i64>(column::FILE_SIZE)?.to_string()),
    );
    Ok(json!({
        "id": row.get::<_, i64>(column::CONTENT_ID)?,
        "source_id": row.get::<_, i64>(column::MASTER_CONTENT_ID)?,
        "audio": row.get::<_, String>(column::AUDIO_PATH)?,
        "analysis": row.get::<_, String>(column::ANALYSIS_PATH)?,
        "master_db_id": row.get::<_, i64>(column::MASTER_DATABASE_ID)?,
        "title": row.get::<_, String>(column::TITLE)?,
        "artist": row.get::<_, String>(column::ARTIST_NAME)?,
        "bpm": row.get::<_, i64>(column::BPM_X100)?,
        "duration": row.get::<_, i64>(column::DURATION)?,
        "key": row.get::<_, String>(column::KEY_NAME)?,
        "bitrate": row.get::<_, i64>(column::BITRATE)?,
        "genre": row.get::<_, String>(column::GENRE_NAME)?,
        "date_added": row.get::<_, String>(column::DATE_ADDED)?,
        "artwork": row.get::<_, String>(column::ARTWORK_PATH)?,
        "file_size": row.get::<_, i64>(column::FILE_SIZE)?,
        "cue_update_count": row.get::<_, i64>(column::CUE_UPDATE_COUNT)?,
        "analysis_data_update_count": row.get::<_, i64>(column::ANALYSIS_UPDATE_COUNT)?,
        "information_update_count": row.get::<_, i64>(column::INFORMATION_UPDATE_COUNT)?,
        "info": info
    }))
}
