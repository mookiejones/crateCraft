# Backup laptop

<figure>
  <img alt="Backup laptop on Backups, with Preview to drive before Copy to drive." src="images/features/backup-laptop.png">
  <figcaption>Example data. Backup laptop is on Backups. Preview to drive waits until a backup drive is typed.</figcaption>
</figure>

```mermaid
flowchart TD
  role["Drive role is backup"] --> previewDrive["Preview to drive"]
  previewDrive --> space["Free space on the drive and this Mac"]
  space --> copyDrive["Copy to drive, Serato quit"]
  copyDrive --> shuttle["crateCraft-shuttle on the drive"]
  shuttle --> previewMac["Preview to this Mac"]
  previewMac --> paths["/Users names that would change"]
  paths --> copyMac["Copy to this Mac, Serato quit"]
  copyMac --> undo["Undo on this Mac puts the pointers back"]
  archive["Archive drive"] --> refused["Refused, nothing written"]
```

**Backup laptop** is on **Backups**. It copies this Mac to a drive whose role is backup, then that drive onto the other Mac. The copy is one way. Nothing runs until you preview and then confirm.

**Preview to drive** counts new files, changed files, and files that would go to the Trash. It also shows free space on the drive and on this Mac. **Copy to drive** writes only after that preview, and only while Serato is quit. The copy is `crateCraft-shuttle` on the drive. It is not inside `_Serato_`.

On the other Mac, **Preview to this Mac** lists `/Users` names that would change. **Copy to this Mac** rewrites those pointers and copies the files. A file already on this Mac that crateCraft did not copy is moved to the Trash first, so **Undo on this Mac** can put it back. Undo is saved even when the two account names are the same. **Verify copies** reads each file back.

An archive drive is refused. A drive with no role is refused. Only files crateCraft itself copied can go to the Trash. A file a library row still names stays. A file that fails or is skipped is listed.

This is not **Backup Mac**, which sends selected crates over the local network. It is not **Prep for gig**.
