"""Stable codes for the error sentences the server sends to the page.

The server keeps sending the English sentence in ``error`` so older pages
and logs still read. When that sentence is one of the known ones below,
``send_json`` also adds ``code``. The page looks up ``error.<code>`` in
its locale file and falls back to the English text when the code is
missing or unknown. A sentence with a path or other changing part never
gets a code, so it is never mistaken for a fixed one.

``PARAM_CODES`` is the exception: a sentence with a placeholder, such as
the unknown Serato version notice. The page receives ``code`` and
``params`` and fills ``error.<code>``. The English ``error`` or
``message`` is still the filled sentence.

``tests/test_language.py`` checks that every code has an
``error.<code>`` entry in ``locales/en.json`` whose text is the same
sentence, or the same template for a parameterized code, so the two
cannot drift.
"""

from __future__ import annotations

from collections.abc import Mapping

import app_trash
import batch_run
import crate_pins
import never_export
import crate_trees
import crate_relink
import cull
import dev_library
import folder_sync
import version_family
import played_tonight
import venue_repeat
import legacy_library
import lan_stage
import music_mirror
import other_dj
import smart_presets
import sample_run
import cue_edit
import mix_compat
import acoustid
import key_timeline
import track_shapes
import auto_cues
import path_forms
import stick_cleanup
import stick_cues
import suspicious_cues
import tag_cleanup
import write_queue
import library_guard
import library_readable

REGISTRATION_NO_SPACE = (
    "Crates were not registered. This library has no Serato Library space, "
    "so Serato may remove those crate files the next time it opens."
)
"""Plan warning when crate files cannot be stored in the Serato Library space."""

# English sentence -> code. Codes are lowercase words joined by
# underscores and never change once shipped.
ERROR_CODES: dict[str, str] = {
    "Something went wrong. The details are in the local log.": "internal",
    "There is not enough disk space to back up the library.": "backup_no_space",
    "Quit Serato DJ Pro before backing up drive crates. "
    "Serato DJ is still running, so nothing was copied.": "backup_serato_running",
    "Quit Serato DJ Pro before this snapshot. "
    "Serato DJ is still running, so nothing was copied.": "rollback_serato_running",
    "The snapshot was not finished.": "rollback_snapshot_unfinished",
    "The snapshot did not include both databases and every connected drive's _Serato_ folder.": "rollback_snapshot_incomplete",
    "The library could not be read for the rollback check.": "rollback_library_unreadable",
    "That request is not valid.": "invalid_request",
    "That export preview is no longer open. Export again.": "rekordbox_record_expired",
    "Name the rekordbox collection with a full path.": "rekordbox_collection_relative",
    "That rekordbox collection file was not found.": "rekordbox_collection_missing",
    "Choose a rekordbox collection .xml file in your user folder.": "rekordbox_collection_outside",
    "That file is not rekordbox XML.": "rekordbox_collection_not_xml",
    "That step is filled in by a check.": "checklist_auto",
    "That checklist step is not on this list.": "checklist_unknown",
    "That note is too long.": "checklist_note",
    "That checklist change could not be saved.": "checklist_save",
    "The request body is not JSON.": "body_not_json",
    "The request body is not an object.": "body_not_object",
    "That upload is too large.": "upload_too_large",
    version_family.CONFIRM: "version_needs_confirm",
    played_tonight.UNDO_MISSING: "played_tonight_undo_missing",
    played_tonight.UNDO_STALE: "played_tonight_undo_stale",
    cull.NEEDS_CRATE: "cull_needs_crate",
    cull.NOT_IN_CRATE: "cull_track_not_in_crate",
    cull.UNDO_MISSING: "cull_undo_missing",
    cull.UNDO_STALE: "cull_undo_stale",
    crate_relink.NEEDS_CRATE: "crate_relink_needs_crate",
    crate_relink.UNDO_MISSING: "crate_relink_undo_missing",
    crate_relink.UNDO_STALE: "crate_relink_undo_stale",
    crate_relink.MISMATCH: "crate_relink_mismatch",
    played_tonight.OVERLAY_FAILED: "played_tonight_not_saved",
    venue_repeat.SAVE_FAILED: "venue_repeat_not_saved",
    venue_repeat.NEEDS_VENUE: "venue_repeat_needs_venue",
    venue_repeat.NEEDS_CRATE: "venue_repeat_needs_crate",
    venue_repeat.UNDO_MISSING: "venue_repeat_undo_missing",
    venue_repeat.UNDO_STALE: "venue_repeat_undo_stale",
    venue_repeat.SESSION_MISSING: "history_session_missing",
    crate_pins.SAVE_FAILED: "crate_pins_not_saved",
    crate_pins.TOO_MANY: "crate_pins_too_many",
    never_export.SAVE_FAILED: "never_export_not_saved",
    never_export.TOO_MANY: "never_export_too_many",
    never_export.KIND_BAD: "never_export_kind",
    never_export.FOLDER_BAD: "never_export_folder",
    never_export.TAG_BAD: "never_export_tag",
    "That action is not available.": "action_unavailable",
    dev_library.REFUSED: "real_library_guarded",
    "No Serato library was found on this computer.": "no_library",
    "No older Serato library was found.": "no_legacy_library",
    "Choose a crate for a bitrate check.": "bitrate_needs_crate",
    "Choose a crate for an energy check.": "energy_needs_crate",
    "Confirm before tracks are marked for re-analyze.": "reanalyze_needs_confirm",
    "Choose a crate for re-analyze.": "reanalyze_needs_crate",
    "The unanalyzed mark did not stick. The library was put back.": "reanalyze_did_not_stick",
    "Those beatgrids are locked. Turn on Include locked beatgrids to unlock them.": "reanalyze_locked",
    suspicious_cues.NEEDS_CONFIRM: "cues_needs_confirm",
    cue_edit.NEEDS_CONFIRM: "cue_edit_needs_confirm",
    cue_edit.NEEDS_UNDO: "cue_edit_needs_undo",
    cue_edit.MISSING_UNDO: "cue_edit_missing_undo",
    cue_edit.PROTECTED: "cue_edit_protected",
    cue_edit.UNSUPPORTED: "cue_edit_unsupported",
    cue_edit.MISSING_FILE: "cue_edit_missing",
    cue_edit.CORRUPT: "cue_edit_corrupt",
    cue_edit.OUTSIDE_CHANGE: "cue_edit_outside_change",
    cue_edit.BAD_PADS: "cue_edit_bad_pads",
    mix_compat.SAVE_FAILED: "mix_compat_not_saved",
    key_timeline.SAVE_FAILED: "key_timeline_not_saved",
    key_timeline.UNAVAILABLE: "key_timeline_unavailable",
    acoustid.USER_KEY_REQUIRED: "acoustid_user_key_required",
    acoustid.CLIENT_MISSING: "acoustid_client_missing",
    acoustid.LOOKUP_FAILED: "acoustid_lookup_failed",
    acoustid.NO_MATCH: "acoustid_no_match",
    acoustid.SAVE_FAILED: "acoustid_not_saved",
    acoustid.KEY_NOT_SAVED: "acoustid_key_not_saved",
    track_shapes.TOO_MANY: "track_shapes_too_many",
    auto_cues.NEEDS_CRATE: "auto_cues_needs_crate",
    auto_cues.TOO_MANY: "auto_cues_too_many",
    auto_cues.SAVE_FAILED: "auto_cues_not_saved",
    "Confirm before stored gain is reset to 0 dB.": "gain_needs_confirm",
    "Confirm before carried values are written.": "carried_tags_needs_confirm",
    "Confirm before carried values are put back.": "carried_tags_needs_restore",
    "Choose a rekordbox collection .xml file in your user folder.": "carried_tags_needs_collection",
    "A carried value did not read back, so the library was put back.": "carried_tags_did_not_stick",
    "Quit rekordbox before carried values are written.": "carried_tags_rekordbox_open",
    "Confirm before the key you wrote is put back.": "key_changes_needs_confirm",
    "The key did not read back, so the library was put back.": "key_changes_did_not_stick",
    "Serato changed this file after crateCraft wrote it, so that undo was refused.": "key_changes_outside",
    "That list is out of date. Check again before restoring a key.": "key_changes_list_stale",
    library_guard.EMPTY: "library_guard_empty",
    library_guard.UNREADABLE: "library_guard_unreadable",
    library_guard.NO_SNAPSHOT: "library_guard_no_snapshot",
    library_guard.NEEDS_CONFIRM: "library_guard_needs_confirm",
    library_guard.NO_DATABASE: "library_guard_no_database",
    library_guard.DIFFERENT: "library_guard_different",
    library_guard.NOT_LATEST: "library_guard_not_latest",
    library_readable.NO_SNAPSHOT: "library_readable_no_snapshot",
    library_readable.NEEDS_CONFIRM: "library_readable_confirm",
    "That repair does not match the current list.": "streams_mismatch",
    "The gain did not read back as 0 dB, so the files were put back.": "gain_did_not_stick",
    "The write did not match what was asked, so the library was put back. "
    "The smart-crate rules are still missing.": "broken_rules_rolled_back",
    "The write did not match what was asked, so the library was put back. "
    "The Live Update flag did not read back.": "live_update_rolled_back",
    "Other Serato tags would have changed, so the files were put back.": "gain_frames_moved",
    "Stored gain could not be rewritten, so nothing was kept.": "gain_cannot_rewrite",
    path_forms.NEEDS_CONFIRM: "path_forms_needs_confirm",
    stick_cleanup.CHOOSE_STICK: "stick_cleanup_need_drive",
    stick_cleanup.NEED_OPT_IN: "stick_cleanup_need_opt_in",
    stick_cleanup.NEED_CONFIRM: "stick_cleanup_needs_confirm",
    stick_cleanup.FINGERPRINT: "stick_cleanup_fingerprint",
    stick_cleanup.STICK_SHORTCUT: "stick_cleanup_stick_link",
    stick_cleanup.NOT_STICK_ROOT: "stick_cleanup_not_root",
    stick_cleanup.UNDO_MISSING: "stick_cleanup_undo_missing",
    stick_cleanup.UNDO_CHANGED: "stick_cleanup_undo_changed",
    stick_cleanup.VERIFY: "stick_cleanup_verify",
    stick_cues.NEEDS_CONFIRM: "stick_cues_needs_confirm",
    stick_cues.NEEDS_DRIVE: "stick_needs_drive",
    "Choose a stick to import.": "stick_import_need_drive",
    "Confirm before the stick is imported into the library.": "stick_import_needs_confirm",
    "Choose a folder for the copied tracks.": "stick_import_need_dest",
    "The copy folder cannot be on the stick. Nothing was written.": "stick_import_dest_stick",
    "The copy folder cannot be inside the Serato library. Nothing was written.": "stick_import_dest_library",
    "The copy folder cannot be a _Serato_ folder. Nothing was written.": "stick_import_dest_serato",
    "That copy folder is a shortcut. Nothing was written.": "stick_import_dest_link",
    "That stick path is a shortcut. Nothing was written.": "stick_import_stick_link",
    "That folder is not a Serato or rekordbox stick.": "stick_import_not_stick",
    "An existing library file would be overwritten. Nothing was written.": "stick_import_overwrite",
    "Nothing new to import from this stick.": "stick_import_empty",
    "That stick import cannot be undone.": "stick_import_undo_missing",
    "The library changed after the stick import. Nothing was written.": "stick_import_undo_changed",
    "Quit rekordbox before importing this stick. Nothing was changed.": "stick_import_rekordbox",
    "The stick import did not match. The library was put back.": "stick_import_verify",
    "The stick import plan changed. Review it again. Nothing was written.": "stick_import_fingerprint",
    "Choose a drive folder.": "stick_needs_folder",
    "Choose a crate for a tempo check.": "tempo_needs_crate",
    "Choose a crate for a BPM check.": "bpm_needs_crate",
    "Confirm the seek-table write before it is saved.": "flac_seek_needs_confirm",
    "Choose a stick to scan for FLAC seek tables.": "flac_seek_needs_drive",
    "This FLAC file does not have enough padding for a seek table.": "flac_seek_padding",
    "No FLAC file in this list can take a seek table.": "flac_seek_nothing",
    "The seek table did not stick. The file was put back.": "flac_seek_did_not_stick",
    "The audio frames changed, so the file was put back.": "flac_seek_audio_changed",
    "Preview the seek-table write before it is saved.": "flac_seek_needs_preview",
    "The seek-table preview changed. Review it again. Nothing was written.": "flac_seek_preview_stale",
    "The file is no longer the one this write saved. Nothing was put back.": "flac_seek_undo_stale",
    "Choose a crate, or scan the whole library.": "player_needs_crate",
    "That player is not in the list.": "player_unknown",
    "That track is not half or double the crate.": "bpm_not_flagged",
    "That fix does not match this track.": "bpm_fix_mismatch",
    "Confirm the BPM change before it is saved.": "bpm_needs_confirm",
    "The BPM did not stick. The library was put back.": "bpm_did_not_stick",
    "Choose a quick or full check.": "scan_depth",
    "Choose a crate for a full decode check.": "scan_full_needs_crate",
    legacy_library.WRITE_BLOCKED: "legacy_read_only",
    "The library could not be saved.": "library_not_saved",
    "Track id is required.": "track_id_required",
    "This file already has artwork.": "artwork_already",
    "This file format cannot take artwork yet.": "artwork_format",
    "Cover lookup failed.": "artwork_lookup",
    "No cover was found for this track.": "artwork_no_cover",
    "This track has no title or artist to search.": "artwork_no_search",
    "That image is not a JPEG or PNG cover.": "artwork_not_image",
    "Confirm the cover before it is saved.": "artwork_needs_confirm",
    "Choose a cover before it is saved.": "artwork_needs_release",
    "The artwork could not be written.": "artwork_write_failed",
    "The drive file could not be written.": "drive_file_not_written",
    "The drive file could not be put back.": "drive_file_not_restored",
    "Track is not in this space.": "track_not_in_space",
    "That track is not in this space.": "track_not_in_space_alt",
    "That track is not in the library.": "track_not_in_library",
    "That space is not available here.": "space_unavailable",
    "That crate is not in this space.": "crate_not_in_space",
    "The window could not be focused.": "focus_failed",
    "Choose whether to share stats before finishing setup.": "setup_needs_consent",
    "Setup could not be saved.": "setup_not_saved",
    "The layout could not be saved.": "layout_not_saved",
    "The sharing choice could not be saved.": "consent_not_saved",
    "The language could not be saved.": "language_not_saved",
    "The copies setting could not be saved.": "copies_not_saved",
    "Can't verify, not deleting. A snapshot's hash check failed.": "copies_hash_failed",
    "The shortcuts could not be saved.": "shortcuts_not_saved",
    "The theme could not be saved.": "theme_not_saved",
    "The logs folder could not be opened.": "logs_not_opened",
    "The Windows Security page could not be opened.": "folder_access_not_opened",
    "Confirm undo before it is saved.": "undo_needs_confirm",
    "There is no outside change to undo.": "nothing_to_undo",
    "That folder could not be read.": "folder_unreadable",
    "That folder is outside the music folders.": "folder_outside_roots",
    "That folder is not the Serato library on this computer.": "folder_not_library",
    "Shortcuts are left alone.": "shortcut_skipped",
    "That path could not be read.": "path_unreadable",
    "That file is not on disk.": "file_not_on_disk",
    "The file could not be moved to the Trash.": "trash_failed",
    "The file could not be moved to the Recycle Bin.": "recycle_failed",
    app_trash.TRASH_CANCELLED: "trash_cancelled",
    app_trash.TRASH_IN_PLACE: "trash_in_place",
    app_trash.TRASH_INSIDE: "trash_inside",
    app_trash.TRASH_MISSING: "trash_missing",
    app_trash.TRASH_NOT_DUE: "trash_not_due",
    app_trash.TRASH_OTHER_DJ: "trash_other_dj",
    app_trash.TRASH_PROTECTED: "trash_protected",
    app_trash.TRASH_SHORTCUT: "trash_shortcut",
    REGISTRATION_NO_SPACE: "registration_no_space",
    "The file could not be moved. Nothing was changed.": "move_failed",
    "The file could not be moved.": "move_skipped",
    "A later change is not overwritten until you confirm.": "restore_needs_overwrite",
    "That unfinished write is not in the list.": "unfinished_missing",
    sample_run.MISSING: "sample_missing",
    sample_run.STALE: "sample_stale",
    sample_run.NEEDS_ACCEPT: "sample_needs_accept",
    "That track is not in a duplicate group.": "not_duplicate",
    other_dj.OTHER_DJ_OPEN: "other_dj_open",
    "Choose the copy to keep.": "choose_copy",
    "Choose the track to replace.": "choose_replace_from",
    "Choose the track to put in those crates.": "choose_replace_to",
    "Those two tracks are the same.": "replace_same_track",
    "Confirm the crate update before it runs.": "replace_needs_confirm",
    "Choose a folder.": "choose_folder",
    tag_cleanup.CHOOSE_FIELD: "choose_genre_or_artist",
    tag_cleanup.CHOOSE_SPELLING: "choose_spelling",
    tag_cleanup.CHOOSE_TRACKS: "choose_tracks",
    tag_cleanup.NOT_IN_GROUP: "spelling_not_in_group",
    "That genre is not in this library.": "genre_not_in_library",
    "A genre cannot sit under itself.": "genre_cycle",
    "Choose Grouping or Comment.": "genre_family_field",
    "That genre map is not valid.": "genre_map_invalid",
    "Confirm the genre family write before it is saved.": "genre_family_needs_confirm",
    "Choose fewer files at once.": "too_many_files",
    "Choose tracks to relink.": "relink_needs_tracks",
    "Two of those tracks are the same.": "relink_duplicate_tracks",
    "Two of those files are the same.": "relink_duplicate_files",
    "That track is still on disk.": "relink_still_on_disk",
    "That file is not an audio file.": "relink_not_audio",
    "Another library track already uses that file.": "file_already_used",
    "That file is already this track.": "file_already_this_track",
    "A track path is required.": "track_path_required",
    "A track cannot be related to itself.": "related_self",
    "Choose a one-way or two-way link.": "related_direction",
    "That link is not in the related tracks.": "related_missing",
    "The related-tracks file could not be saved.": "related_not_saved",
    "The related-tracks file could not be read.": "related_unreadable",
    "That snapshot could not be read.": "snapshot_unreadable",
    "That snapshot is incomplete.": "snapshot_incomplete",
    "That snapshot id is not valid.": "snapshot_id_invalid",
    "That crate is not in this backup.": "crate_not_in_backup",
    "The restored crate did not match the backup.": "crate_restore_mismatch",
    "That field cannot be edited.": "field_readonly",
    "Rating needs a whole number from 1 to 5.": "rating_invalid",
    "Length needs a whole number of milliseconds.": "length_invalid",
    "Color needs a number.": "color_not_number",
    "Color is out of range.": "color_out_of_range",
    "Smart crate rules need a rules list.": "smart_rules_list",
    smart_presets.BAD_BAND: "preset_bad_band",
    smart_presets.BAD_GENRE: "preset_bad_genre",
    crate_trees.UNKNOWN_TREE: "tree_unknown",
    crate_trees.BAD_BANDS: "tree_bad_bands",
    crate_trees.BAD_GENRES: "tree_bad_genres",
    crate_trees.EMPTY_TREE: "tree_empty",
    "No tracks fit tonight crates.": "tonight_empty",
    "There is no tonight-crates snapshot to undo.": "tonight_undo_missing",
    "The library changed since tonight crates were built.": "tonight_undo_stale",
    folder_sync.SMART: "smart_crate_tracks",
    folder_sync.ROOT_CRATE: "crate_not_root",
    lan_stage.CHOOSE_CRATES: "stage_choose_crates",
    lan_stage.TOO_MANY: "stage_too_many",
    lan_stage.FINGERPRINT: "stage_fingerprint",
    lan_stage.BAD_CODE: "stage_bad_code",
    lan_stage.LOCKED: "stage_locked",
    lan_stage.EXPIRED: "stage_expired",
    lan_stage.BAD_HOST: "stage_bad_host",
    lan_stage.BAD_PORT: "stage_bad_port",
    lan_stage.NOT_LISTENING: "stage_not_listening",
    lan_stage.NOT_STAGED: "stage_not_found",
    lan_stage.ALREADY: "stage_already",
    lan_stage.IN_PROGRESS: "stage_in_progress",
    lan_stage.STAGE_SNAPSHOT: "stage_snapshot",
    lan_stage.STAGE_LIBRARY: "stage_dest_library",
    lan_stage.STAGE_SERATO: "stage_dest_serato",
    lan_stage.LISTEN_FAILED: "stage_listen_failed",
    lan_stage.NO_SPACE: "stage_no_space",
    lan_stage.STAGE_NAME: "stage_name",
    music_mirror.DEST_SERATO: "mirror_dest_serato",
    music_mirror.DEST_LIBRARY: "mirror_dest_library",
    music_mirror.DEST_MUSIC: "mirror_dest_music",
    # laptop_sync and drive_roles stay as literals. Importing them pulls
    # snapshots, which imports this module.
    "Choose a backup drive.": "laptop_choose_drive",
    "That drive is not a backup. Nothing was written.": "laptop_not_backup",
    "There is not enough free space on the drive. Nothing was copied.": "laptop_no_space_drive",
    "There is not enough free space on this Mac. Nothing was copied.": "laptop_no_space_mac",
    "Free space could not be checked. Nothing was copied.": "laptop_space_unreadable",
    "This drive was filled from another Mac. Nothing was written.": "laptop_one_way_publish",
    "This Mac is the source. Changes are not copied back.": "laptop_one_way_pull",
    "That drive has no backup-laptop copy. Nothing was written.": "laptop_no_shuttle",
    "That shuttle record could not be read. Nothing was written.": "laptop_bad_shuttle",
    "That shuttle is not a one-way backup. Nothing was written.": "laptop_not_one_way",
    "The library copy could not be read. Nothing was replaced.": "laptop_library_copy",
    "Saved in the main library. The location database was not updated.": "laptop_location",
    "There is no backup-laptop snapshot to undo.": "laptop_undo_missing",
    "That action is not valid.": "action_invalid",
    "Those folders overlap. Nothing was written.": "laptop_overlap",
    "A backup laptop copy cannot go into the Serato folder.": "laptop_dest_serato",
    "An archive drive is never written. Nothing was changed.": "drive_archive",
    "That drive has no role. Nothing was written.": "drive_unset",
    "That path is not a drive. Nothing was saved.": "drive_not_a_drive",
    "That drive is not connected. Nothing was written.": "drive_not_connected",
    "Quit Serato DJ Pro first. Nothing was changed.": "drive_serato_running",
    # Stick backup and history rescue sentences are literals here so
    # error_codes does not import those modules (they pull snapshots).
    "Choose a Serato stick.": "stick_backup_source",
    "Choose a gig stick to copy from.": "stick_clone_source",
    "That stick has no Serato or rekordbox library.": "stick_clone_empty",
    "Choose a second USB stick.": "stick_clone_dest",
    "The target stick cannot be the source stick.": "stick_clone_same",
    "The target cannot be the same disk as the source stick.": "stick_clone_same_disk",
    "The target stick does not have enough free space. Nothing was written.": "stick_clone_space",
    "A different library is already on the target. Confirm to snapshot it, then write.": "stick_clone_different",
    "Confirm before the target stick is written.": "stick_clone_confirm",
    "Choose at least one crate or playlist to copy.": "stick_clone_selection",
    "The target stick snapshot could not be saved. Nothing was written.": "stick_clone_snapshot",
    "The copy did not match. The previous target stick was put back.": "stick_clone_verify",
    "That stick clone cannot be undone.": "stick_clone_undo_missing",
    "The target stick changed after the clone. Nothing was written.": "stick_clone_undo_changed",
    "The clone plan changed. Review it again. Nothing was written.": "stick_clone_fingerprint",
    "A folder or file on the target is a shortcut. Nothing was written.": "stick_clone_shortcut",
    "The target has files added after the clone. Confirm to keep them, then undo.": "stick_clone_undo_extra",
    "The previous target stick could not be put back completely.": "stick_clone_restore_left",
    "Choose a rekordbox stick.": "stick_rekordbox_source",
    "This stick has no PIONEER/rekordbox folder.": "stick_rekordbox_missing",
    "Confirm before the stick databases are restored.": "stick_rekordbox_confirm",
    "Snapshot this stick before a restore.": "stick_rekordbox_needs_snapshot",
    "That stick snapshot is incomplete or does not match. Nothing was written.": "stick_rekordbox_incomplete",
    "Choose a DeviceLibBackupPreMerge folder.": "stick_rekordbox_premerge",
    "That DeviceLibBackupPreMerge folder was not found.": "stick_rekordbox_premerge_missing",
    "That DeviceLibBackupPreMerge folder is missing an export file.": "stick_rekordbox_premerge_incomplete",
    "The restore did not match. The stick was put back.": "stick_rekordbox_verify",
    "The stick was not fully put back.": "stick_rekordbox_put_back_incomplete",
    "That stick restore cannot be undone.": "stick_rekordbox_undo_missing",
    "The stick changed after the restore. Nothing was written.": "stick_rekordbox_undo_changed",
    "The stick snapshot could not be saved. Nothing was written.": "stick_rekordbox_snapshot",
    "Write export.pdb. Nothing was written.": "stick_rekordbox_needs_export",
    "crateCraft does not write OneLibrary. Nothing was written.": "stick_rekordbox_no_onelibrary",
    "The stick write did not match. The stick was put back.": "stick_rekordbox_export_verify",
    "Choose a gig or backup stick.": "stick_masters_source",
    "Choose WAV or AIFF for the stick copies.": "stick_masters_format",
    "Quit rekordbox first. Nothing was changed.": "stick_masters_rekordbox",
    "Give this USB preset a name. Nothing was saved.": "usb_preset_name",
    "A USB preset with that name is already saved. Nothing was saved.": "usb_preset_name_taken",
    "That USB preset is not saved.": "usb_preset_missing",
    "Choose at least one crate for this USB preset.": "usb_preset_crates",
    "That music folder is not allowed on the stick. Nothing was written.": "usb_preset_music",
    "That music folder is a shortcut. Nothing was written.": "usb_preset_music_link",
    "That write would leave the DJ folders and the chosen music folder. Nothing was written.": "usb_preset_outside",
    "Playlists already on the stick stay until you confirm clearing them.": "usb_preset_clear_needed",
    "A playlist already on the stick could not be read. Nothing was written.": "usb_preset_unreadable",
    "The stick plan changed. Review it again. Nothing was written.": "usb_preset_fingerprint",
    "That PIONEER folder is a shortcut. Nothing was written.": "usb_preset_pioneer_link",
    "That USB preset write cannot be undone.": "usb_preset_undo_missing",
    "The stick changed after the preset write. Nothing was written.": "usb_preset_undo_changed",
    "The stick write did not match. The stick was put back.": "usb_preset_verify",
    "Nothing to write for this USB preset.": "usb_preset_empty",
    "This stick is APFS or NTFS. Use FAT32 or exFAT. Nothing was written.": "usb_preset_filesystem",
    "This stick is read-only. Nothing was written.": "usb_preset_readonly",
    "Finish or undo the last USB preset write first. Nothing was written.": "usb_preset_unfinished",
    "There is no unfinished USB preset write to finish.": "usb_preset_resume_missing",
    "That saved stick layout is not on this computer.": "stick_layout_missing",
    "Choose a saved stick layout.": "stick_layout_choose",
    "That stick path is the Serato library folder. Nothing was written.": "stick_layout_library",
    "Enter a name, a phone, or other contact text. Nothing was written.": "lost_found_contact",
    "Turn on lost-and-found before writing the file. Nothing was written.": "lost_found_opt_in",
    "A lost-and-found file is already on this stick. Confirm to replace it. Nothing was written.": "lost_found_exists",
    "The lost-and-found plan changed. Review it again. Nothing was written.": "lost_found_fingerprint",
    "That lost-and-found file is a shortcut. Nothing was written.": "lost_found_file_link",
    "That lost-and-found temp file is a shortcut. Nothing was written.": "lost_found_partial_link",
    "Choose the stick itself. Nothing was written.": "lost_found_stick_root",
    "That contact text is not allowed. Nothing was written.": "lost_found_contact_bad",
    "The lost-and-found write did not match. The stick was put back.": "lost_found_verify",
    "That lost-and-found write cannot be undone.": "lost_found_undo_missing",
    "The stick changed after the lost-and-found write. Nothing was written.": "lost_found_undo_changed",
    "Confirm to put the previous lost-and-found file back.": "lost_found_undo_confirm",
    "The beatgrid on the copy shifted. The stick was put back.": "stick_masters_drift",
    "The cue points on the copy do not match. The stick was put back.": "stick_masters_cues",
    "The colour on the copy does not match. The stick was put back.": "stick_masters_colour",
    "The key on the copy does not match. The stick was put back.": "stick_masters_key",
    "The stick plan changed. Review it again. Nothing was written.": "stick_masters_fingerprint",
    "That _Serato_ folder is a shortcut. Nothing was written.": "stick_masters_serato_link",
    "That stick path is a shortcut. Nothing was written.": "stick_masters_shortcut",
    "That stick copy cannot be undone.": "stick_masters_undo_missing",
    "The stick changed after the copy. Nothing was written.": "stick_masters_undo_changed",
    "The copy did not match. The stick was put back.": "stick_masters_verify",
    "The safety snapshot could not be saved. Nothing was written.": "stick_masters_snapshot",
    "That folder has no _Serato_ library.": "stick_backup_no_serato",
    "A stick backup cannot go into the Serato folder.": "stick_backup_dest_serato",
    "A stick backup cannot go into the Serato library.": "stick_backup_dest_library",
    "A stick backup cannot go onto the source stick.": "stick_backup_dest_source",
    "A stick backup cannot go onto the same disk as the source stick.": (
        "stick_backup_same_disk"
    ),
    "History write-back was not checked for this Serato version. "
    "Rebuild as crates instead.": "history_write_unprobed",
    "That history source is not available.": "history_rescue_source",
    "Choose at least one history session.": "history_rescue_sessions",
    "Nothing to change.": "history_rescue_nothing",
    "Choose a backup or snapshot to compare.": "history_rescue_compare_live",
    "Serato 3.x History/Sessions is not checked yet. "
    "Use a backup or snapshot database, or rebuild as crates from live history.": (
        "history_rescue_folder"
    ),
    "That file is not inside a _Serato_ folder.": "crate_salvage_outside",
    "Choose a database V2 file or a .crate file.": "crate_salvage_name",
    "That file is not on disk.": "crate_salvage_missing",
    "That shortcut points outside the _Serato_ folder.": "crate_salvage_symlink",
    "Confirm before the salvaged file replaces the damaged one.": "crate_salvage_confirm",
    "Confirm before the salvaged file is put back.": "crate_salvage_undo",
    "The salvage snapshot is missing.": "crate_salvage_undo_missing",
    "Nothing readable was found, and no backup has those tracks.": "crate_salvage_empty",
    "The rebuilt file did not match, so the original was left unchanged.": "crate_salvage_verify",
    smart_presets.UNKNOWN_PRESET: "preset_unknown",
    write_queue.CONFIRM_NEEDED: "queue_confirm",
    write_queue.QUEUE_LOCKED: "queue_locked",
    write_queue.UNKNOWN_ITEM: "queue_unknown",
    write_queue.GIG_LOCK_NOT_SAVED: "gig_lock_not_saved",
    batch_run.BATCH_EMPTY: "batch_empty",
    batch_run.BATCH_NEEDS_DEST: "batch_needs_dest",
    batch_run.BATCH_STALE: "batch_stale",
    batch_run.BATCH_NO_PREVIEW: "batch_no_preview",
    batch_run.BATCH_NEEDS_CONFIRM: "batch_needs_confirm",
    batch_run.BATCH_NOTHING: "batch_nothing",
    batch_run.BATCH_NO_UNDO: "batch_no_undo",
    batch_run.BATCH_UNDO_STALE: "batch_undo_stale",
    batch_run.BATCH_SAME: "batch_same",
    batch_run.BATCH_MISSING: "batch_missing",
    "That job is not in the list.": "job_unknown",
    "That write cannot be undone.": "job_cannot_undo",
    "Confirm the restore before it is saved.": "job_restore_confirm",
    "Confirm exact rewind before it is saved.": "snapshot_exact_confirm",
    "This backup looks like it's from a different library or drive": "snapshot_different_library",
    "That later crate could not be kept.": "snapshot_keep_collision",
    "Later crates could not be read. Nothing was restored.": "snapshot_keep_unreadable",
    smart_presets.BAD_KEY: "preset_bad_key",
    smart_presets.BAD_BPM: "preset_bad_bpm",
    smart_presets.BAD_MONTHS: "preset_bad_months",
    smart_presets.BAD_RULES: "preset_bad_rules",
    smart_presets.NOT_A_PRESET_CRATE: "preset_not_a_preset_crate",
    smart_presets.PRESET_CRATE_GONE: "preset_crate_gone",
    "Smart crate rules need to be JSON.": "smart_rules_json",
    "That crate name is too long.": "crate_name_too_long",
    "Use a crate name without the Serato name separator.": "crate_name_separator",
    "The space root cannot be renamed.": "root_rename",
    "The space root cannot be deleted.": "root_delete",
    "The space root has no color.": "root_color",
    "The playlist is empty.": "playlist_empty",
    "The note is too long.": "note_too_long",
    "The write did not match, and putting the library back failed.": "write_rollback_failed",
    "The write failed, and putting the library back failed.": "write_undo_failed",
    "The pre-write snapshot does not match its hash.": "write_preimage_mismatch",
    "The library files changed on disk since they were loaded. "
    "Confirm to write anyway.": "library_changed",
    "This backup is held. Release the hold before pruning it.": "snapshot_held",
    "A backup label cannot contain a new line.": "snapshot_label",
}

# Code -> English template. ``{name}`` is filled from the params the page
# receives. These are not in ERROR_CODES, because the filled sentence changes.
PARAM_CODES: dict[str, str] = {
    "serato_version_unknown": (
        "Serato version is unknown (build {build}). "
        "Writes and restores are off until the installed Serato version can be read. "
        "A value that is not a dotted number, including an unreadable plist, is unknown. "
        "Snapshots can still be taken and read."
    ),
    "serato_version_unprobed": (
        "Serato {version} (build {build}) is listed but its library schema has not been probed. "
        "Writes and restores are off until a schema probe is recorded. "
        "Snapshots can still be taken and read."
    ),
    "serato_schema_mismatch": (
        "Serato {version} (build {build}) was probed at library schema {expected}. "
        "This library is schema {found}. "
        "Writes and restores are off. Snapshots can still be taken and read."
    ),
    "serato_schema_unreadable": (
        "Serato {version} (build {build}) was probed at library schema {expected}, "
        "and this library's schema could not be read. "
        "Writes and restores are off. Snapshots can still be taken and read."
    ),
    "library_log_unconfirmed": (
        "The session log does not confirm this library file ({database}). "
        "Writes and restores are off. Snapshots can still be taken and read."
    ),
    "restore_outside": (
        "Could not put {name} back. Open the local log from Settings, or "
        "read the operation log on Backups."
    ),
    "copies_unplugged": (
        "Can't verify, not deleting. The copy on {drive} is unplugged."
    ),
    "copies_untrusted": (
        "Can't verify, not deleting. The copy on {drive} is marked untrusted."
    ),
    "copies_need_more": (
        "Need {n} verified copies before deleting."
    ),
    "write_type_no_fixture": (
        "{action} is off. It has not been checked against what Serato writes "
        "for the same edit, because there is no Serato fixture for it yet."
    ),
    "write_type_mismatch": (
        "{action} is off. It does not match what Serato writes for the same edit. "
        "Fields that differ: {fields}."
    ),
    "format_upgrade_incomplete": (
        "The write-format upgrade did not finish. Snapshot {snapshot} is still saved. "
        "Quit Serato DJ Pro, open Backups, and restore that snapshot. "
        "A later library is not overwritten until you confirm."
    ),
}


def render(code: str, params: Mapping[str, str]) -> str:
    """Fill one parameterized English template.

    Args:
        code: A key of :data:`PARAM_CODES`.
        params: Placeholder values. A missing name raises ``KeyError``.

    Returns:
        The English sentence with the placeholders filled.

    Raises:
        KeyError: If ``code`` is not a parameterized notice, or a
            placeholder has no value.
    """
    return PARAM_CODES[code].format_map(dict(params))


def code_for(message: object) -> str | None:
    """Return the code for one error sentence.

    Args:
        message: The ``error`` value about to be sent.

    Returns:
        The stable code, or None when the sentence is not a known one.
    """
    if not isinstance(message, str):
        return None
    return ERROR_CODES.get(message)


def with_code(payload: object) -> object:
    """Add ``code`` beside a known ``error`` sentence.

    Args:
        payload: The JSON object about to be sent.

    Returns:
        A copy with ``code`` added when ``payload`` is a dict whose
        ``error`` is a known sentence and that has no ``code`` yet.
        Otherwise ``payload`` itself, unchanged.
    """
    if not isinstance(payload, dict) or "code" in payload:
        return payload
    code = code_for(payload.get("error"))
    if code is None:
        return payload
    return {**payload, "code": code}
