# Cloud-only

**Cloud-only** lists tracks whose path is in the library but whose audio is not fully on this computer. The list does not download them, pin them, or change the Serato library. You can run it while Serato DJ Pro is open. **Download** reads each cloud-only file after you confirm.

## Run the check

1. Open crateCraft.
2. Click **Gig** in the drawer, then **Cloud-only**.
3. Click **All tracks** to check the space, or click one crate to check that crate and the crates inside it. **Scope** shows All tracks or the crate.
4. Read the five lines. They keep four states apart, plus an unplugged drive:
   - **On this computer** means the audio is here and can play without a download.
   - **Cloud-only** means the path is here, but the audio is not fully on this computer. macOS marks that with a dataless file. Windows marks it when opening or reading the file would download it. An older iCloud placeholder named `.song.mp3.icloud` counts too.
   - **Missing** means the file is not on a connected drive. That is not a cloud placeholder. [Missing files](missing.md) is where you point a track at a file that moved.
   - **Not checked** means this check cannot tell, so the file is not counted as on this computer. A folder this check does not fully know, such as Google Drive under CloudStorage, is never treated as local.
   - **Unplugged drive** means the track stays in the crate. It is named under [Ready](gig-check.md), not as a missing file.
5. **Check again** looks at the files once more. It still does not download them.
6. When the count is above zero, the line says how many tracks are only in iCloud. **Download** asks first. Confirm reads each of those files until it is on this computer, then shows **done / total**. A file that stays cloud-only, cannot be read, or is missing is named under that line. A file that is already local is skipped. Cancel leaves the files in the cloud.

## What to do

**Download** reads the file that is already in the library. It does not move, rename, or retag it, and it does not write a second copy beside the audio or inside `_Serato_`. A missing file is not downloaded. Nothing is read until you confirm.

A placeholder is not copied onto a stick or into an export folder. **Export** and **Rekordbox** leave a still-cloud file out and name it in the loss report.

If the Serato library folder itself sits inside iCloud Drive, Dropbox, or OneDrive, the line says so. **Ready** is then **Not ready**. Optimize Mac Storage is named only when crateCraft can read that it is on. If it cannot tell, it does not say the switch is on or off. When it is on, a note says macOS can remove local copies after you download them. The note shows once. **Dismiss** hides it on this computer and does not change the Serato library.

A file that is only **Not checked** does not by itself make the gig **Not ready**. A cloud-only file does. **Ready** lists the paths on the **Cloud-only** step, separate from **Missing files**.

The same check from a terminal, in the repository directory, is part of the gig check:

```bash
python3 gig_check.py
```

The report includes **Cloud-only files** and **Could not check**. The scan does not write a file. **Dismiss** writes only `icloud-optimize-warning.json` beside crateCraft's settings. A confirmed download reads the existing audio and does not change the Serato library.
