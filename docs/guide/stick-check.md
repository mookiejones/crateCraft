# Stick check

**Stick check** times a sample of tracks on the gig drive and reads those same bytes again. Run it before you export. A red line means the stick is slow or returned read errors: a dying-stick warning. The check also shows the partition map (MBR or GUID), the file system, and free space.

It does not write the stick or the library. It does not format or repair the drive. A drive that holds a Time Machine backup or a `_Serato_` folder is named, and formatting is still not offered.

CDJ-3000X, CDJ-1500X, XDJ-AZ, XDJ-AN, OPUS-QUAD, and OMNIS-DUO need a OneLibrary stick. This check names those players. It does not build that stick.

**Stick cleanup** stays off. **List files** names `.DS_Store`, `Thumbs.db`, and AppleDouble `._` files before anything is deleted. A `._` name without an AppleDouble header stays. Turn **Clean stick clutter** on after that list, then confirm. Quit Serato DJ and rekordbox first. Audio, crates, and export databases stay. **Undo cleanup** puts those files back.

## Run the check

1. Open crateCraft.
2. Click **Gig** in the drawer, then **Stick check**. On Crates, **Stick check** sits before **Export** and opens the same screen.
3. Pick the gig drive. Click **Check stick**.

The coverage line names `export.pdb`, OneLibrary, and `_Serato_`. Each one is **Checked** or **Not checked**. **Not checked** is never a pass. A drive that is not plugged in stays not checked.

A stick with no audio files says the sample is not a pass. It is not marked as dying.

The same check from a terminal, in the repository directory:

```bash
python3 stick_health.py /path/to/drive
```

The command prints the report. It does not write the drive.

## What the report lists

| What you see | What it means |
| --- | --- |
| **Dying stick** | The sample was slow, or a read failed. Nothing was changed. |
| **The sample read matched** | The timed read and the second read agreed. |
| **No audio files were sampled** | There was nothing to time. This is not a pass. |
| **Partition map** | MBR, GUID, or unknown. |
| **File system** | The name the computer reports, or unknown. |
| **Free space** | Space left on the drive. |
| **Not checked** | That artifact was not looked at. It is not a pass. |
| **Formatting is not offered** | The check never formats a drive. |

[Check drive](files.md#check-a-portable-drive) is a different report. It lists tracks that are missing from a Serato stick. Stick check is speed and read errors.
