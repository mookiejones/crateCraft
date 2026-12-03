# Backup laptop

**Backup laptop** copies this Mac to an external drive, then that drive onto the other Mac. The copy is one way. The main Mac is the source. Changes made only on the backup Mac are not copied back. Nothing is mirrored on its own.

The drive's role has to be backup. An archive drive is refused, and so is a drive with no role. Tag the shuttle drive as backup under **Prep for gig** before you use it here. This is not **Prep for gig**, and it is not **Backup Mac** on the local network.

## Copy to the drive

1. Quit Serato DJ Pro.
2. Open **Backups**.
3. Under **Backup laptop**, type the backup drive.
4. Click **Preview to drive**. The page shows how many files are new, changed, or would go to the Trash, and the free space on the drive and on this Mac. A `/Users` name is not changed on this leg. Nothing is copied.
5. Click **Copy to drive**.

The copy lands in `crateCraft-shuttle` on that drive, not inside `_Serato_`. A file is replaced only after the new copy matches. If the copy stops, the previous library file on the drive stays readable. **Verify copies** reads each file back.

## Copy onto the backup Mac

1. Plug the same drive into the other Mac and open crateCraft there.
2. Quit Serato DJ Pro.
3. Under **Backup laptop**, type that drive and click **Preview to this Mac**.
4. Read the `/Users` names that would change, the free space, and the Trash count. Nothing is written.
5. Click **Copy to this Mac**.

Only a `/Users/<name>` prefix is rewritten, and only when the two account names differ. Other paths stay as they are and are listed when they are not copied. Pointers in the library are updated while Serato is quit. A file already on this Mac that crateCraft did not copy is moved to the Trash before it is replaced. **Undo on this Mac** puts the pointers and that file back, including when the account names are the same.

On either computer, Trash is limited to files crateCraft itself copied onto that drive or that Mac. A file you put there yourself stays. A file a crate or library row still points at stays.
