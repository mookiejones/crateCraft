# What djay reads from Serato (#559)

Research note. It records how djay Pro's External Apps view reads a Serato library, so `djay_view.py` can apply the same rules. It is not user documentation.

## Method

Probed on 2026-12-04 with djay Pro 6.0.1 for macOS and a Serato DJ Pro 5.1 library (`master.sqlite` `user_version` 203). Every read was of a copy. The live Serato library and djay's own library were never opened with SQLite and were never written.

1. Read the SQL and file-format strings that ship inside `djay Pro.app/Contents/Frameworks/ARMediaLibraryCore.framework` (`LTCSeratoLibraryDatabaseReader`, `LTCSeratoDataImporter`, `LTCSeratoParserHelper`).
2. Copied djay's `~/Music/djay/djay Media Library.djayMediaLibrary/MediaLibrary.db` (YapDatabase, `TSAF` blobs) and compared the cues djay had stored for Serato-sourced tracks with the Serato Markers2 cues in those files.

## What djay reads

Tracks:

```sql
SELECT asset.id, asset.portable_id, asset.name, asset.artist, asset.album, asset.genre,
       asset.comments, asset.grouping, asset.composer, asset.year, asset.key,
       asset.length_ms, asset.length_sec, asset.file_bit_rate, asset.file_sample_rate,
       asset.time_added, asset.rating, asset.dj_play_count
FROM asset JOIN space_asset ON space_asset.asset_id = asset.id
WHERE space_asset.space_id = ?1 AND asset.portable_id <> '';
```

- A track whose `portable_id` is NULL or empty is not listed.
- Rating and play count come from `asset.rating` and `asset.dj_play_count`. crateCraft does not write either field, so no write path was added.
- BPM, colour, label, and remixer are not in the query.

Crates:

```sql
SELECT id, parent_id, type, <name cut at char(1072778)>, list_order FROM container
WHERE type IN (1, 2) AND space_id IN (SELECT id FROM space WHERE name = 'Serato Library');
```

- Only the `Serato Library` space is read. Serato Video crates are not shown.
- Type 1 is a crate and type 2 a smart crate. Other container types are not shown.
- The name is cut at U+105E8A. Serato stores a smart crate's id after that character, so djay shows the same name Serato does.

Crate membership:

```sql
SELECT container_asset.container_id, space_asset.asset_id, container_asset.id
FROM container_asset
JOIN space_asset ON space_asset.id = container_asset.space_asset_id
JOIN container ON container.id = container_asset.container_id
WHERE container.space_id = ?1 ...
```

The probed Serato 5.1 library has no `container_asset.container_id` column. Its membership lives in `container_asset.location_container_id`. djay also has queries through `location_container` for drive crates. Whether djay falls back to them, or lists those crates empty, is **unverified**. `djay_view.py` reports this as `membership_query: column_missing`.

Legacy libraries: djay also names `~/Music/_Serato_`, `database V2`, `Subcrates/%@.crate`, `SmartCrates/%@.scrate`, and `neworder.pref`.

## Cues

djay parses Serato cues from the file: ID3 `GEOB` `Serato Markers2` and `Serato Markers_`, MP4 `----:com.serato.dj:markersv2`, and FLAC `SERATO_MARKERS_V2`. No Serato BeatGrid parser string was found, so the Serato beatgrid is treated as not read.

Comparison of 15 Serato-sourced tracks that djay had stored:

- 13 had the same cue count and the same colours as the Serato Markers2 cues in the file.
- 1 file was not found at its stored path.
- 1 track had 3 Serato cues in the file and none of them in djay. djay held its own cues for it (`Mix In`, `Mix Out`) and the record was marked `magicCuePointsSuperseded`. This matches the forum report that some Serato cue edits do not show in djay. It is one track. Why djay kept its own cues is **unverified**.

AIFF and WAV were not in the sample. Whether djay reads Serato cues from an ID3 chunk inside those files is **unverified**, so the check reports them as `format_unconfirmed`.

## Not done

- djay's stored copy of cues (`TSAF` blobs) is not parsed by crateCraft. Spotting a track where djay kept its own cues needs that parser.
- Nothing was confirmed on Windows or in another djay version.
